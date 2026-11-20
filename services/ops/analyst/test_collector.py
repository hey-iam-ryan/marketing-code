"""Kiểm thử lịch checkpoint, pending Analytics và tính idempotent (không có mạng)."""
import pathlib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from analyst.collector import (  # noqa: E402
    CollectionReport,
    PublishedVideo,
    checkpoints_for,
    collect_channel,
    collect_due,
    due_checkpoints,
    load_published_videos,
    platform_of_account,
    read_captured_checkpoints,
)
from analyst.metrics import (  # noqa: E402
    ChannelMetrics,
    MetricsAuthError,
    MetricsQuotaExhausted,
    MetricsTransient,
    STATUS_NO_DATA,
    STATUS_OK,
    STATUS_PENDING,
    STATUS_UNAVAILABLE,
    VideoMetrics,
)
from analyst.store import AnalystStore  # noqa: E402
from ops_queue import OpsQueue  # noqa: E402

DAY = 86_400.0
NOW = 1_800_000_000.0


def make_queue(path, rows):
    """Tạo DB hàng đợi thật với các job cho trước."""
    queue = OpsQueue(path)
    queue.close()
    conn = sqlite3.connect(path)
    try:
        for content_id, account, remote_id, state, updated_at in rows:
            conn.execute(
                "INSERT INTO jobs (content_id, account, approved_hash, state,"
                " remote_id, attempts, next_attempt_at, run_at, last_error, updated_at)"
                " VALUES (?, ?, 'hash', ?, ?, 0, 0, 0, NULL, ?)",
                (content_id, account, state, remote_id, updated_at),
            )
        conn.commit()
    finally:
        conn.close()


class FakeFetcher:
    def __init__(self, result=None, error=None):
        self.calls = []
        self.result = result or VideoMetrics(
            title="Video A",
            views=100,
            likes=5,
            comments=2,
            minutes_watched=10.0,
            average_view_duration=30.0,
            average_view_percentage=40.0,
            subscribers_gained=1,
            ctr=4.0,
            ctr_status=STATUS_OK,
        )
        self.error = error

    def __call__(self, video_id, published_at, captured_at):
        self.calls.append((video_id, published_at, captured_at))
        if self.error is not None:
            raise self.error
        return self.result


class CheckpointTest(unittest.TestCase):
    def test_youtube_due_checkpoints_in_order(self):
        self.assertEqual(due_checkpoints(NOW - 4 * DAY, NOW), ["24h", "72h"])
        self.assertEqual(
            due_checkpoints(NOW - 30 * DAY, NOW), ["24h", "72h", "7d", "28d"]
        )
        self.assertEqual(due_checkpoints(NOW, NOW), [])
        self.assertEqual(
            due_checkpoints(NOW - 4 * DAY, NOW, ["24h"]), ["72h"]
        )

    def test_x_only_reads_once_after_seven_days(self):
        self.assertEqual(checkpoints_for("x"), ("7d",))
        self.assertEqual(
            due_checkpoints(NOW - 30 * DAY, NOW, platform="x"), ["7d"]
        )
        self.assertEqual(due_checkpoints(NOW - 4 * DAY, NOW, platform="x"), [])

    def test_account_platform(self):
        self.assertEqual(platform_of_account("youtube-main"), "youtube")
        self.assertEqual(platform_of_account("telegram-main"), None)
        self.assertEqual(platform_of_account("x-main"), "x")


class CollectDueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(pathlib.Path(self.tmp.name) / "analyst.db")
        self.store = AnalystStore(self.db)
        self.addCleanup(self.store.close)

    def video(self, published_at=NOW - 4 * DAY, video_id="vid-1"):
        return PublishedVideo(
            platform="youtube",
            video_id=video_id,
            account="youtube-main",
            content_id="c1",
            published_at=published_at,
        )

    def test_collects_each_due_checkpoint_once_and_survives_restart(self):
        fetcher = FakeFetcher()
        report = collect_due(self.store, [self.video()], fetcher, NOW)

        self.assertEqual(report.checkpoints_saved, 2)
        self.assertEqual(len(fetcher.calls), 1)  # một lời gọi cho cả hai checkpoint
        self.assertEqual(
            self.store.captured_checkpoints("youtube", "vid-1"), {"24h", "72h"}
        )
        self.assertEqual(self.store.get_video("youtube", "vid-1").title, "Video A")

        again = collect_due(self.store, [self.video()], fetcher, NOW + 60)
        self.assertEqual(again.checkpoints_saved, 0)
        self.assertEqual(len(fetcher.calls), 1)

        restarted = AnalystStore(self.db)
        self.addCleanup(restarted.close)
        after_restart = collect_due(restarted, [self.video()], fetcher, NOW + 120)
        self.assertEqual(after_restart.checkpoints_saved, 0)
        self.assertEqual(len(fetcher.calls), 1)

        later = collect_due(restarted, [self.video()], fetcher, NOW + 4 * DAY)
        self.assertEqual(later.checkpoints_saved, 1)
        self.assertEqual(
            restarted.captured_checkpoints("youtube", "vid-1"), {"24h", "72h", "7d"}
        )

    def test_late_start_collects_all_missed_checkpoints_with_one_call(self):
        fetcher = FakeFetcher()
        report = collect_due(
            self.store, [self.video(NOW - 10 * DAY)], fetcher, NOW
        )

        self.assertEqual(report.checkpoints_saved, 3)
        self.assertEqual(len(fetcher.calls), 1)
        self.assertEqual(
            self.store.captured_checkpoints("youtube", "vid-1"),
            {"24h", "72h", "7d"},
        )

    def test_transient_failure_does_not_record_and_retries(self):
        fetcher = FakeFetcher(error=MetricsTransient("503"))
        first = collect_due(self.store, [self.video()], fetcher, NOW)
        self.assertEqual(first.checkpoints_saved, 0)
        self.assertEqual(first.transient_errors, 1)
        self.assertEqual(self.store.captured_checkpoints("youtube", "vid-1"), set())

        fetcher.error = None
        second = collect_due(self.store, [self.video()], fetcher, NOW + 60)
        self.assertEqual(second.checkpoints_saved, 2)
        self.assertEqual(len(fetcher.calls), 2)

    def test_401_stops_run_early_and_records_token_expired(self):
        fetcher = FakeFetcher(error=MetricsAuthError("401"))
        second = self.video(NOW - 4 * DAY, video_id="vid-2")
        report = collect_due(self.store, [self.video(), second], fetcher, NOW)

        self.assertEqual(report.stop_reason, "token_expired")
        self.assertEqual(report.status, "token_expired")
        self.assertEqual(len(fetcher.calls), 1)
        self.assertEqual(self.store.captured_checkpoints("youtube", "vid-1"), set())

    def test_quota_stops_run_early(self):
        fetcher = FakeFetcher(error=MetricsQuotaExhausted("quota"))
        second = self.video(NOW - 4 * DAY, video_id="vid-2")
        report = collect_due(self.store, [self.video(), second], fetcher, NOW)
        self.assertEqual(report.stop_reason, "quota")
        self.assertEqual(len(fetcher.calls), 1)

    def test_unavailable_is_recorded_once_without_retry_forever(self):
        fetcher = FakeFetcher(
            result=VideoMetrics(
                statistics_status=STATUS_UNAVAILABLE,
                analytics_status=STATUS_UNAVAILABLE,
                ctr_status=STATUS_UNAVAILABLE,
                revenue_status=STATUS_UNAVAILABLE,
            )
        )
        first = collect_due(self.store, [self.video()], fetcher, NOW)
        self.assertEqual(first.checkpoints_saved, 2)
        self.assertEqual(first.unavailable, 2)
        snapshots = self.store.list_snapshots("youtube", "vid-1")
        self.assertEqual(len(snapshots), 2)
        self.assertTrue(all(s.views is None for s in snapshots))
        self.assertEqual(snapshots[0].statistics_status, STATUS_UNAVAILABLE)

        second = collect_due(self.store, [self.video()], fetcher, NOW + 120)
        self.assertEqual(second.checkpoints_saved, 0)
        self.assertEqual(len(fetcher.calls), 1)

    def test_unavailable_reason_is_saved_per_snapshot(self):
        fetcher = FakeFetcher(
            result=VideoMetrics(
                statistics_status=STATUS_UNAVAILABLE,
                analytics_status=STATUS_UNAVAILABLE,
                statistics_reason="statistics: HTTP 403 forbidden",
                analytics_reason="analytics: HTTP 403 insufficientPermissions",
            )
        )

        collect_due(self.store, [self.video()], fetcher, NOW)

        for snapshot in self.store.list_snapshots("youtube", "vid-1"):
            self.assertEqual(
                snapshot.statistics_reason, "statistics: HTTP 403 forbidden"
            )
            self.assertEqual(
                snapshot.analytics_reason,
                "analytics: HTTP 403 insufficientPermissions",
            )

    def test_pending_snapshot_update_records_reason(self):
        pending = FakeFetcher(
            result=VideoMetrics(analytics_status=STATUS_PENDING)
        )
        collect_due(self.store, [self.video(NOW - 2 * DAY)], pending, NOW)
        unavailable = FakeFetcher(
            result=VideoMetrics(
                statistics_status=STATUS_UNAVAILABLE,
                analytics_status=STATUS_UNAVAILABLE,
                statistics_reason="statistics: not in response",
                analytics_reason="analytics: HTTP 403 forbidden",
            )
        )

        collect_due(
            self.store, [self.video(NOW - 2 * DAY)], unavailable, NOW + 3_600
        )

        snapshot = self.store.list_snapshots("youtube", "vid-1")[0]
        self.assertEqual(
            snapshot.statistics_reason, "statistics: not in response"
        )
        self.assertEqual(snapshot.analytics_reason, "analytics: HTTP 403 forbidden")

    def test_analytics_pending_is_retried_then_completed(self):
        pending = FakeFetcher(
            result=VideoMetrics(
                title="Video A",
                views=100,
                analytics_status=STATUS_PENDING,
                ctr_status=STATUS_PENDING,
            )
        )
        first = collect_due(self.store, [self.video(NOW - 2 * DAY)], pending, NOW)
        self.assertEqual(first.checkpoints_pending, 1)
        snapshots = self.store.list_snapshots("youtube", "vid-1")
        self.assertEqual({s.analytics_status for s in snapshots}, {STATUS_PENDING})

        # Sau 1 giờ: Analytics đã có dữ liệu -> cập nhật, không tạo checkpoint mới.
        ready = FakeFetcher()
        second = collect_due(self.store, [self.video(NOW - 2 * DAY)], ready, NOW + 3_600)
        self.assertEqual(second.checkpoints_saved, 1)
        self.assertEqual(len(ready.calls), 1)
        snapshots = self.store.list_snapshots("youtube", "vid-1")
        self.assertEqual({s.analytics_status for s in snapshots}, {STATUS_OK})
        self.assertEqual(snapshots[0].views, 100)

    def test_pending_becomes_no_data_after_next_checkpoint_window(self):
        pending = FakeFetcher(
            result=VideoMetrics(views=100, analytics_status=STATUS_PENDING)
        )
        collect_due(self.store, [self.video(NOW - 2 * DAY)], pending, NOW)
        # 24h hết hạn chờ ở mốc 72h (sau publish 3 ngày); 72h bắt đầu thu ở mốc đó.
        later = FakeFetcher()
        report = collect_due(
            self.store, [self.video(NOW - 2 * DAY)], later, NOW + 2 * DAY
        )
        snapshots = {
            item.checkpoint: item
            for item in self.store.list_snapshots("youtube", "vid-1")
        }
        self.assertEqual(snapshots["24h"].analytics_status, STATUS_NO_DATA)
        self.assertEqual(snapshots["72h"].analytics_status, STATUS_OK)
        self.assertGreaterEqual(report.checkpoints_no_data, 1)

    def test_ok_snapshot_keeps_numbers(self):
        collect_due(self.store, [self.video()], FakeFetcher(), NOW)
        snapshot = self.store.list_snapshots("youtube", "vid-1")[0]
        self.assertEqual(snapshot.views, 100)
        self.assertEqual(snapshot.avg_view_percentage, 40.0)
        self.assertEqual(snapshot.statistics_status, STATUS_OK)
        self.assertEqual(snapshot.ctr, 4.0)


class LoadPublishedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(pathlib.Path(self.tmp.name) / "ops.db")

    def test_only_sent_youtube_jobs_with_safe_remote_id(self):
        make_queue(
            self.db,
            [
                ("c1", "youtube-main", "vid-1", "sent", NOW - 2 * DAY),
                ("c2", "telegram-main", "msg-1", "sent", NOW - 2 * DAY),
                ("c3", "youtube-main", "vid-3", "failed", NOW - 2 * DAY),
                ("c4", "youtube-main", "", "sent", NOW - 2 * DAY),
                ("c5", "youtube-main", "bad id/../x", "sent", NOW - 2 * DAY),
                ("c6", "youtube-main", "vid-6", "queued", NOW - 2 * DAY),
            ],
        )
        report = CollectionReport()
        videos = load_published_videos({"youtube": self.db}, report=report)

        self.assertEqual([video.video_id for video in videos], ["vid-1"])
        self.assertEqual(videos[0].published_at, NOW - 2 * DAY)
        self.assertEqual(report.skipped_videos, 1)

    def test_duplicate_video_ids_keep_earliest_publication(self):
        make_queue(
            self.db,
            [
                ("c1", "youtube-main", "vid-1", "sent", NOW - 2 * DAY),
                ("c2", "youtube-main", "vid-1", "sent", NOW - 5 * DAY),
            ],
        )
        videos = load_published_videos({"youtube": self.db})
        self.assertEqual(len(videos), 1)
        self.assertEqual(videos[0].published_at, NOW - 5 * DAY)

    def test_missing_database_is_reported_not_created(self):
        missing = str(pathlib.Path(self.tmp.name) / "missing.db")
        report = CollectionReport()
        videos = load_published_videos({"youtube": missing}, report=report)
        self.assertEqual(videos, [])
        self.assertEqual(report.skipped_queues, ["youtube"])
        self.assertFalse(pathlib.Path(missing).exists())

    def test_read_captured_checkpoints_does_not_create_db(self):
        missing = str(pathlib.Path(self.tmp.name) / "missing.db")
        self.assertEqual(
            read_captured_checkpoints(missing, "youtube", "vid-1"), set()
        )
        self.assertFalse(pathlib.Path(missing).exists())


class CollectChannelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = AnalystStore(str(pathlib.Path(self.tmp.name) / "analyst.db"))
        self.addCleanup(self.store.close)

    def test_saves_usable_channel_snapshot(self):
        metrics = collect_channel(
            self.store,
            lambda now: ChannelMetrics(subscribers=500, watch_minutes=600.0),
            NOW,
        )
        self.assertEqual(metrics.subscribers, 500)
        stored = self.store.latest_channel_snapshot()
        self.assertEqual(stored.subscribers, 500)
        self.assertEqual(stored.watch_minutes, 600.0)

    def test_transient_and_unusable_are_not_saved(self):
        def boom(_now):
            raise MetricsTransient("500")

        self.assertIsNone(collect_channel(self.store, boom, NOW))
        self.assertIsNone(
            collect_channel(
                self.store,
                lambda now: ChannelMetrics(
                    statistics_status=STATUS_UNAVAILABLE,
                    analytics_status=STATUS_UNAVAILABLE,
                ),
                NOW,
            )
        )
        self.assertIsNone(self.store.latest_channel_snapshot())

    def test_auth_error_propagates_for_run_status(self):
        def unauthorized(_now):
            raise MetricsAuthError("401")

        with self.assertRaises(MetricsAuthError):
            collect_channel(self.store, unauthorized, NOW)


class TransientReasonTest(unittest.TestCase):
    def test_reasons_are_kept_unique_capped_and_shown_in_summary(self):
        from analyst.collector import CollectionReport

        report = CollectionReport()
        for reason in (
            "đọc thống kê video: HTTP 403 không rõ nguyên nhân, thử lại sau",
            "đọc thống kê video: HTTP 403 không rõ nguyên nhân, thử lại sau",
            "đọc Analytics: HTTP 503, thử lại sau",
            "a", "b",
        ):
            report.note_transient(reason)

        self.assertEqual(report.transient_errors, 5)
        self.assertEqual(report.status, "partial")
        self.assertEqual(len(report.transient_reasons), 3)
        self.assertIn("HTTP 403 không rõ nguyên nhân", report.summary())
        self.assertIn("lý do:", report.summary())


if __name__ == "__main__":
    unittest.main()
