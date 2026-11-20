"""Kiểm thử kho SQLite: idempotent, cột mới, learning trial."""
import pathlib
import sqlite3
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

    def test_snapshot_reasons_round_trip_and_ok_is_null(self):
        self.store.save_snapshot(
            "youtube",
            "vid-1",
            "24h",
            NOW,
            statistics_status="unavailable",
            analytics_status="unavailable",
            statistics_reason="statistics: HTTP 403 forbidden",
            analytics_reason="analytics: HTTP 403 insufficientPermissions",
        )
        self.store.save_snapshot("youtube", "vid-2", "24h", NOW)
        snapshots = {
            row.video_id: row for row in self.store.list_snapshots("youtube", "vid-1")
        }
        snapshot = snapshots["vid-1"]
        self.assertEqual(
            snapshot.statistics_reason, "statistics: HTTP 403 forbidden"
        )
        self.assertEqual(
            snapshot.analytics_reason,
            "analytics: HTTP 403 insufficientPermissions",
        )
        self.assertEqual(
            self.store.list_snapshots("youtube", "vid-2")[0].statistics_reason, None
        )

    def test_update_snapshot_replaces_reason(self):
        self.store.save_snapshot(
            "youtube", "vid-1", "24h", NOW, analytics_status="pending"
        )
        self.assertTrue(
            self.store.update_snapshot(
                "youtube",
                "vid-1",
                "24h",
                NOW + 60,
                analytics_status="unavailable",
                analytics_reason="analytics: not in response",
            )
        )
        snapshot = self.store.list_snapshots("youtube", "vid-1")[0]
        self.assertEqual(snapshot.analytics_reason, "analytics: not in response")

    def test_migration_tolerates_a_column_added_by_another_process(self):
        # Hai tiến trình mở DB cũ cùng lúc: tiến trình kia đã thêm cột giữa lúc đọc
        # PRAGMA và lúc ALTER; migration không được làm chết lượt chạy.
        from analyst import store as store_module

        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE snapshots (id INTEGER)")
        real_execute = conn.execute
        calls = {"n": 0}

        class RacingConn:
            def execute(self, sql, *args):
                if sql.startswith("ALTER TABLE") and calls["n"] == 0:
                    calls["n"] += 1
                    real_execute(sql, *args)  # tiến trình kia thêm trước
                return real_execute(sql, *args)

        store_module._migrate_snapshots(RacingConn())
        columns = {row[1] for row in conn.execute("PRAGMA table_info(snapshots)")}
        self.assertIn("statistics_reason", columns)
        self.assertIn("analytics_reason", columns)

    def test_non_text_reason_cell_is_read_as_none(self):
        import tempfile as _tf
        with _tf.TemporaryDirectory() as tmp:
            path = str(pathlib.Path(tmp) / "a.db")
            store = AnalystStore(path)
            store.close()
            conn = sqlite3.connect(path)
            cols = [r[1] for r in conn.execute("PRAGMA table_info(snapshots)")]
            conn.close()
            self.assertIn("statistics_reason", cols)
            from analyst import store as store_module
            self.assertIsNone(store_module._optional_reason(b"\x00blob", strict=False))
            self.assertIsNone(store_module._optional_reason(42, strict=False))

    def test_old_schema_database_is_migrated_with_null_reasons(self):
        path = str(pathlib.Path(self.tmp.name) / "old.db")
        conn = sqlite3.connect(path)
        try:
            conn.executescript(
                """
                CREATE TABLE videos (
                    platform TEXT NOT NULL,
                    video_id TEXT NOT NULL,
                    account TEXT NOT NULL,
                    title TEXT,
                    published_at REAL NOT NULL,
                    PRIMARY KEY (platform, video_id)
                ) WITHOUT ROWID;
                CREATE TABLE snapshots (
                    platform TEXT NOT NULL,
                    video_id TEXT NOT NULL,
                    checkpoint TEXT NOT NULL,
                    captured_at REAL NOT NULL,
                    views INTEGER,
                    likes INTEGER,
                    comments INTEGER,
                    minutes_watched REAL,
                    avg_view_duration REAL,
                    avg_view_percentage REAL,
                    subscribers_gained INTEGER,
                    ctr REAL,
                    revenue REAL,
                    statistics_status TEXT NOT NULL,
                    analytics_status TEXT NOT NULL,
                    ctr_status TEXT NOT NULL DEFAULT 'unavailable',
                    revenue_status TEXT NOT NULL DEFAULT 'unavailable',
                    PRIMARY KEY (platform, video_id, checkpoint)
                ) WITHOUT ROWID;
                INSERT INTO snapshots (
                    platform, video_id, checkpoint, captured_at, views,
                    statistics_status, analytics_status
                ) VALUES (
                    'youtube', 'vid-old', '24h', 1800000000.0, 5,
                    'unavailable', 'unavailable'
                );
                """
            )
            conn.commit()
        finally:
            conn.close()

        store = AnalystStore(path)
        self.addCleanup(store.close)
        old = store.list_snapshots("youtube", "vid-old")[0]
        self.assertEqual(old.views, 5)
        self.assertIsNone(old.statistics_reason)
        self.assertIsNone(old.analytics_reason)
        self.assertTrue(
            store.save_snapshot(
                "youtube",
                "vid-new",
                "24h",
                NOW,
                statistics_reason="statistics: HTTP 404 videoNotFound",
            )
        )
        self.assertEqual(
            store.list_snapshots("youtube", "vid-new")[0].statistics_reason,
            "statistics: HTTP 404 videoNotFound",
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
