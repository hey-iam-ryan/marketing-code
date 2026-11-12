"""Kiểm thử kho SQLite: idempotent, cột mới, learning trial."""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from analyst.store import AnalystStore  # noqa: E402

NOW = 1_800_000_000.0


class VideoStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = AnalystStore(str(pathlib.Path(self.tmp.name) / "analyst.db"))
        self.addCleanup(self.store.close)

    def test_upsert_skips_unchanged_rows(self):
        self.assertTrue(
            self.store.upsert_video(
                "youtube", "vid-1", "youtube-main", NOW, title="A"
            )
        )
        self.assertFalse(
            self.store.upsert_video(
                "youtube", "vid-1", "youtube-main", NOW, title="A"
            )
        )
        self.assertTrue(
            self.store.upsert_video(
                "youtube", "vid-1", "youtube-main", NOW, title="B"
            )
        )
        self.assertTrue(
            self.store.upsert_video(
                "youtube", "vid-1", "youtube-other", NOW, title="B"
            )
        )
        self.assertEqual(self.store.get_video("youtube", "vid-1").title, "B")

    def test_save_snapshot_is_idempotent_and_pending_can_be_updated(self):
        self.assertTrue(
            self.store.save_snapshot(
                "youtube",
                "vid-1",
                "24h",
                NOW,
                views=10,
                analytics_status="pending",
                ctr_status="pending",
            )
        )
        self.assertFalse(
            self.store.save_snapshot(
                "youtube", "vid-1", "24h", NOW, views=99
            )
        )
        self.assertEqual(self.store.list_snapshots("youtube", "vid-1")[0].views, 10)
        self.assertEqual(
            set(self.store.pending_snapshots("youtube", "vid-1")), {"24h"}
        )

        self.assertTrue(
            self.store.update_snapshot(
                "youtube",
                "vid-1",
                "24h",
                NOW + 60,
                views=20,
                avg_view_percentage=50.0,
                analytics_status="ok",
                ctr_status="ok",
            )
        )
        snapshot = self.store.list_snapshots("youtube", "vid-1")[0]
        self.assertEqual(snapshot.views, 20)
        self.assertEqual(snapshot.analytics_status, "ok")
        self.assertEqual(self.store.pending_snapshots("youtube", "vid-1"), {})

    def test_mark_no_data_finishes_pending_only(self):
        self.store.save_snapshot(
            "youtube",
            "vid-1",
            "24h",
            NOW,
            views=10,
            analytics_status="pending",
        )
        self.assertTrue(self.store.mark_snapshot_no_data("youtube", "vid-1", "24h"))
        self.assertFalse(self.store.mark_snapshot_no_data("youtube", "vid-1", "24h"))
        snapshot = self.store.list_snapshots("youtube", "vid-1")[0]
        self.assertEqual(snapshot.analytics_status, "no_data")

    def test_collector_run_and_learning_trial(self):
        self.store.save_collector_run(NOW, "token_expired", "")
        self.assertEqual(self.store.latest_collector_run()["status"], "token_expired")

        self.store.save_learning_trial(
            NOW, NOW + 7 * 86_400.0, {"proposal": {"rule": "A"}}, NOW
        )
        active = self.store.active_learning_trial(NOW + 7 * 86_400.0)
        self.assertEqual(active["payload"]["proposal"]["rule"], "A")
        self.assertIsNone(
            self.store.active_learning_trial(NOW + 14 * 86_400.0)
        )

    def test_channel_snapshots_list_newest_first(self):
        self.store.save_channel_snapshot(NOW - 10, subscribers=100)
        self.store.save_channel_snapshot(NOW, watch_minutes=60.0)
        rows = self.store.list_channel_snapshots()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].captured_at, NOW)

    def test_latest_channel_snapshot_skips_empty_newer_read(self):
        self.store.save_channel_snapshot(NOW - 10, subscribers=100)
        self.store.save_channel_snapshot(NOW, statistics_status="unavailable")
        self.assertEqual(self.store.latest_channel_snapshot().subscribers, 100)


if __name__ == "__main__":
    unittest.main()
