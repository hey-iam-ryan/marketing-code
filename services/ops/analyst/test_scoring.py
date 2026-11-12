"""Kiểm thử xếp hạng tất định và tiến độ ngưỡng kiếm tiền."""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from analyst.scoring import (  # noqa: E402
    MONETISATION_SUBSCRIBERS,
    MONETISATION_WATCH_HOURS,
    VideoPerformance,
    load_weekly_performances,
    monetisation_progress,
    normalise_title,
    performance_for,
    rank,
)
from analyst.store import (  # noqa: E402
    AnalystStore,
    ChannelSnapshotRow,
    SnapshotRow,
    VideoRow,
)

NOW = 1_800_000_000.0


def video(video_id="v1", title="Tiêu đề", published_at=NOW - 86_400.0):
    return VideoRow(
        platform="youtube",
        video_id=video_id,
        account="youtube-main",
        title=title,
        published_at=published_at,
    )


def snapshot(
    checkpoint="72h",
    views=1000,
    retention=40.0,
    captured_at=NOW,
    video_id="v1",
):
    return SnapshotRow(
        platform="youtube",
        video_id=video_id,
        checkpoint=checkpoint,
        captured_at=captured_at,
        views=views,
        likes=10,
        comments=2,
        minutes_watched=10.0,
        avg_view_duration=30.0,
        avg_view_percentage=retention,
        subscribers_gained=1,
        statistics_status="ok",
        analytics_status="ok",
    )


class PerformanceTest(unittest.TestCase):
    def test_score_formula_is_documented_and_deterministic(self):
        perf = performance_for(video(), [snapshot(views=500, retention=40.0)])
        assert perf is not None
        self.assertAlmostEqual(perf.score, 0.7 * 40.0 + 500 / 10.0)
        self.assertEqual(perf.views, 500)
        self.assertEqual(perf.retention, 40.0)
        self.assertEqual(perf.checkpoint, "72h")

    def test_latest_snapshot_with_numbers_wins(self):
        snapshots = [
            snapshot("24h", views=10, retention=10.0, captured_at=NOW - 300),
            snapshot("72h", views=20, retention=20.0, captured_at=NOW - 200),
            snapshot("7d", views=9999, retention=99.0, captured_at=NOW),
        ]
        perf = performance_for(video(), snapshots)
        assert perf is not None
        self.assertEqual(perf.checkpoint, "7d")
        self.assertEqual(perf.views, 9999)

    def test_empty_newer_snapshot_does_not_hide_older_numbers(self):
        snapshots = [
            snapshot("24h", views=100, retention=40.0, captured_at=NOW - 300),
            SnapshotRow(
                platform="youtube",
                video_id="v1",
                checkpoint="7d",
                captured_at=NOW,
                views=None,
                likes=None,
                comments=None,
                minutes_watched=None,
                avg_view_duration=None,
                avg_view_percentage=None,
                subscribers_gained=None,
                statistics_status="unavailable",
                analytics_status="unavailable",
            ),
        ]
        perf = performance_for(video(), snapshots)
        assert perf is not None
        self.assertEqual(perf.views, 100)
        self.assertEqual(perf.retention, 40.0)
        self.assertEqual(perf.checkpoint, "24h")

    def test_fields_are_taken_independently_from_latest_available(self):
        snapshots = [
            snapshot("24h", views=500, retention=None, captured_at=NOW - 300),
            snapshot("72h", views=None, retention=55.0, captured_at=NOW - 100),
        ]
        perf = performance_for(video(), snapshots)
        assert perf is not None
        self.assertEqual(perf.views, 500)
        self.assertEqual(perf.retention, 55.0)

    def test_pending_snapshot_is_ignored(self):
        pending = SnapshotRow(
            platform="youtube",
            video_id="v1",
            checkpoint="72h",
            captured_at=NOW,
            views=9999,
            likes=None,
            comments=None,
            minutes_watched=None,
            avg_view_duration=None,
            avg_view_percentage=99.0,
            subscribers_gained=None,
            statistics_status="ok",
            analytics_status="pending",
        )
        perf = performance_for(video(), [pending, snapshot("24h", views=100)])
        assert perf is not None
        self.assertEqual(perf.views, 100)
        self.assertEqual(perf.checkpoint, "24h")

    def test_falls_back_to_latest_snapshot_without_72h(self):
        snapshots = [
            snapshot("24h", views=10, captured_at=NOW - 100),
            snapshot("7d", views=50, captured_at=NOW),
        ]
        perf = performance_for(video(), snapshots)
        assert perf is not None
        self.assertEqual(perf.checkpoint, "7d")
        self.assertEqual(perf.views, 50)

    def test_views_only_when_retention_unavailable(self):
        perf = performance_for(video(), [snapshot(views=300, retention=None)])
        assert perf is not None
        self.assertIsNone(perf.retention)
        self.assertAlmostEqual(perf.score, 30.0)

    def test_video_without_numbers_is_excluded(self):
        self.assertIsNone(
            performance_for(video(), [snapshot(views=None, retention=None)])
        )
        self.assertIsNone(performance_for(video(), []))


class RankTest(unittest.TestCase):
    def make(self, video_id, score):
        return VideoPerformance(
            video_id=video_id,
            title=video_id,
            published_at=NOW,
            views=int(score * 10),
            retention=None,
            likes=None,
            comments=None,
            checkpoint="72h",
            score=score,
        )

    def test_top_and_bottom_do_not_overlap(self):
        items = [self.make(f"v{i}", i * 10.0) for i in range(8)]
        ranking = rank(items)
        self.assertEqual([item.video_id for item in ranking.top], ["v7", "v6", "v5"])
        self.assertEqual(
            [item.video_id for item in ranking.bottom], ["v0", "v1", "v2"]
        )
        self.assertTrue(
            {item.video_id for item in ranking.top}.isdisjoint(
                {item.video_id for item in ranking.bottom}
            )
        )

    def test_fewer_than_six_videos_have_no_overlap(self):
        items = [self.make("a", 10.0), self.make("b", 20.0)]
        ranking = rank(items)
        self.assertEqual([item.video_id for item in ranking.top], ["b", "a"])
        self.assertEqual(ranking.bottom, ())

    def test_ties_break_by_views_then_video_id(self):
        items = [
            self.make("b", 10.0),
            self.make("a", 10.0),
            self.make("c", 10.0),
        ]
        items[1] = VideoPerformance(
            video_id="a",
            title="a",
            published_at=NOW,
            views=200,
            retention=None,
            likes=None,
            comments=None,
            checkpoint="72h",
            score=10.0,
        )
        ranking = rank(items)
        self.assertEqual(
            [item.video_id for item in ranking.top], ["a", "b", "c"]
        )

    def test_empty_ranking(self):
        self.assertEqual(rank([]).top, ())
        self.assertEqual(rank([]).bottom, ())


class MonetisationTest(unittest.TestCase):
    def test_progress_uses_documented_goals(self):
        progress = monetisation_progress(
            ChannelSnapshotRow(
                captured_at=NOW,
                subscribers=250,
                watch_minutes=1_200.0,
                statistics_status="ok",
                analytics_status="ok",
            )
        )
        self.assertTrue(progress["available"])
        self.assertEqual(progress["subscribers"], 250)
        self.assertEqual(progress["subscribers_goal"], MONETISATION_SUBSCRIBERS)
        self.assertEqual(progress["subscribers_percent"], 25.0)
        self.assertEqual(progress["watch_hours"], 20.0)
        self.assertEqual(progress["watch_hours_goal"], MONETISATION_WATCH_HOURS)
        self.assertEqual(progress["watch_hours_percent"], 0.5)

    def test_missing_snapshot_is_unavailable(self):
        progress = monetisation_progress(None)
        self.assertFalse(progress["available"])
        self.assertIsNone(progress["subscribers"])
        self.assertIsNone(progress["watch_hours"])

    def test_empty_newer_channel_snapshot_does_not_hide_older_fields(self):
        older = ChannelSnapshotRow(
            captured_at=NOW - 100,
            subscribers=400,
            watch_minutes=1_200.0,
            statistics_status="ok",
            analytics_status="ok",
        )
        newer = ChannelSnapshotRow(
            captured_at=NOW,
            subscribers=None,
            watch_minutes=None,
            statistics_status="unavailable",
            analytics_status="pending",
        )
        progress = monetisation_progress([newer, older])
        self.assertEqual(progress["subscribers"], 400)
        self.assertEqual(progress["watch_hours"], 20.0)
        self.assertEqual(progress["subscribers_captured_at"], NOW - 100)

    def test_percent_is_capped(self):
        progress = monetisation_progress(
            ChannelSnapshotRow(
                captured_at=NOW,
                subscribers=2_000,
                watch_minutes=10_000_000.0,
                statistics_status="ok",
                analytics_status="ok",
            )
        )
        self.assertEqual(progress["subscribers_percent"], 100.0)
        self.assertEqual(progress["watch_hours_percent"], 100.0)


class TitleTest(unittest.TestCase):
    def test_flattens_newlines_and_control_characters(self):
        self.assertEqual(normalise_title("a\nb\tc\x00"), "a b c")
        self.assertIsNone(normalise_title("   "))
        self.assertIsNone(normalise_title(None))

    def test_caps_length(self):
        title = normalise_title("x" * 500)
        assert title is not None
        self.assertLessEqual(len(title), 90)
        self.assertTrue(title.endswith("…"))


class WeeklyCandidatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = AnalystStore(str(pathlib.Path(self.tmp.name) / "analyst.db"))
        self.addCleanup(self.store.close)

    def add(self, video_id, published_at, views, retention):
        self.store.upsert_video(
            "youtube", video_id, "youtube-main", published_at, title=video_id
        )
        self.store.save_snapshot(
            "youtube",
            video_id,
            "72h",
            NOW,
            views=views,
            avg_view_percentage=retention,
        )

    def test_only_videos_published_inside_the_week_count(self):
        self.add("inside", NOW - 2 * 86_400.0, 100, 30.0)
        self.add("old", NOW - 10 * 86_400.0, 100, 30.0)

        performances = load_weekly_performances(self.store, NOW)

        self.assertEqual([item.video_id for item in performances], ["inside"])


if __name__ == "__main__":
    unittest.main()
