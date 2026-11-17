"""Test kho SQLite nhận xét frame video (T063): migration, ghi/đọc và thống kê lỗi.

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Toàn bộ chạy trên SQLite tạm; không mạng, không ảnh, không gọi model. Mọi kết nối
``sqlite3.connect`` đều được đóng bằng ``contextlib.closing`` để bộ test không để lại
``ResourceWarning``.
"""
import contextlib
import pathlib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from video_reviews import (  # noqa: E402
    DEFAULT_DB_PATH,
    MAX_RECENT_DAYS,
    MAX_RECENT_LIMIT,
    MAX_REASON_CHARS,
    SCHEMA_VERSION,
    VideoReviewStore,
    db_path_from_env,
    render_issue_notes,
)


def frame(
    scene_id="s1",
    frame_ts=1.0,
    score=4,
    issues=(),
    suggestion="",
    status="reviewed",
    reason=None,
):
    return {
        "scene_id": scene_id,
        "frame_ts": frame_ts,
        "score": score,
        "issues": list(issues),
        "suggestion": suggestion,
        "status": status,
        "reason": reason,
    }


def connect(path):
    """Kết nối chỉ để đọc trong test; luôn đóng để không rò file descriptor."""
    return contextlib.closing(sqlite3.connect(path))


class StoreFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(pathlib.Path(self.tmp.name) / "video-reviews.db")
        self.store = VideoReviewStore(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def save(self, frames, **overrides):
        values = {
            "content_id": "vn-0001",
            "account": "youtube-main",
            "model": "deepseek-v4.1-flash",
            "prompt_version": "frame-review-v1",
            "status": "reviewed",
            "avg_score": 4.0,
            "frames_reviewed": sum(1 for row in frames if row["status"] == "reviewed"),
            "frames_skipped": sum(1 for row in frames if row["status"] != "reviewed"),
            "created_at": 1000.0,
            "frames": frames,
        }
        values.update(overrides)
        return self.store.save_review(**values)


class MigrationTest(unittest.TestCase):
    def test_migration_is_idempotent_and_versioned(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(pathlib.Path(tmp) / "reviews.db")
            first = VideoReviewStore(path)
            self.assertEqual(first.schema_version, SCHEMA_VERSION)
            first.close()
            second = VideoReviewStore(path)
            self.assertEqual(second.schema_version, SCHEMA_VERSION)
            second.close()
            with connect(path) as conn:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                version = conn.execute("PRAGMA user_version").fetchone()[0]
            self.assertIn("video_reviews", tables)
            self.assertIn("video_frame_reviews", tables)
            self.assertEqual(version, SCHEMA_VERSION)

    def test_reason_columns_exist_in_schema_v1(self):
        # DB chưa phát hành: cột lý do nằm ngay trong schema v1, không cần migration mới.
        with tempfile.TemporaryDirectory() as tmp:
            path = str(pathlib.Path(tmp) / "reviews.db")
            store = VideoReviewStore(path)
            store.close()
            with connect(path) as conn:
                review_columns = {
                    str(row[1])
                    for row in conn.execute("PRAGMA table_info(video_reviews)")
                }
                frame_columns = {
                    str(row[1])
                    for row in conn.execute("PRAGMA table_info(video_frame_reviews)")
                }
            self.assertIn("skip_reason", review_columns)
            self.assertIn("reason", frame_columns)

    def test_newer_schema_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(pathlib.Path(tmp) / "reviews.db")
            with connect(path) as conn:
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
            with self.assertRaises(ValueError):
                VideoReviewStore(path)

    def test_db_path_defaults_to_ops_volume(self):
        self.assertEqual(db_path_from_env({}), DEFAULT_DB_PATH)
        self.assertEqual(
            db_path_from_env({"VIDEO_REVIEW_STATE_DB": " /tmp/x.db "}), "/tmp/x.db"
        )


class SaveTest(StoreFixture):
    def test_write_and_read_roundtrip(self):
        review_id = self.save(
            [
                frame(
                    issues=("text_overflow",),
                    suggestion="Chữ tràn ở cạnh phải",
                ),
                frame(scene_id="s2", frame_ts=5.0, score=5),
            ]
        )
        self.assertIsInstance(review_id, int)
        stats = self.store.recent_issue_stats("youtube-main", 7, 5, now=1060.0)
        self.assertEqual(stats["version"], 1)
        self.assertEqual(stats["frames"], 2)
        self.assertEqual(
            stats["issues"],
            [
                {
                    "label": "text_overflow",
                    "count": 1,
                    "examples": ["Chữ tràn ở cạnh phải"],
                }
            ],
        )
        with connect(self.path) as conn:
            row = conn.execute(
                "SELECT content_id, account, model, prompt_version, status,"
                " skip_reason, avg_score, frames_reviewed, frames_skipped, created_at"
                " FROM video_reviews WHERE id = ?",
                (review_id,),
            ).fetchone()
            first_frame = conn.execute(
                "SELECT scene_id, frame_ts, score, issues, suggestion, status, reason"
                " FROM video_frame_reviews WHERE review_id = ? ORDER BY id",
                (review_id,),
            ).fetchone()
        self.assertEqual(row[0], "vn-0001")
        self.assertEqual(row[1], "youtube-main")
        self.assertEqual(row[2], "deepseek-v4.1-flash")
        self.assertEqual(row[3], "frame-review-v1")
        self.assertEqual(row[4], "reviewed")
        self.assertIsNone(row[5])
        self.assertEqual(row[6], 4.0)
        self.assertEqual(row[7], 2)
        self.assertEqual(row[8], 0)
        self.assertEqual(row[9], 1000.0)
        self.assertEqual(
            first_frame,
            ("s1", 1.0, 4, '["text_overflow"]', "Chữ tràn ở cạnh phải", "reviewed", None),
        )

    def test_skip_reason_and_frame_reason_are_stored(self):
        review_id = self.save(
            [
                frame(scene_id="s1", score=4),
                frame(
                    scene_id="s2",
                    frame_ts=5.0,
                    score=None,
                    status="unreviewed",
                    reason="extract",
                ),
            ],
            status="partial",
            skip_reason="quota",
            frames_reviewed=1,
            frames_skipped=2,
        )
        with connect(self.path) as conn:
            review = conn.execute(
                "SELECT skip_reason, status FROM video_reviews WHERE id = ?",
                (review_id,),
            ).fetchone()
            reasons = conn.execute(
                "SELECT scene_id, reason FROM video_frame_reviews"
                " WHERE review_id = ? ORDER BY id",
                (review_id,),
            ).fetchall()
        self.assertEqual(review, ("quota", "partial"))
        self.assertEqual(reasons, [("s1", None), ("s2", "extract")])

    def test_skip_reason_is_flattened_and_capped(self):
        review_id = self.save(
            [frame()],
            skip_reason="  quota\n\tbáo   lỗi  " + "x" * 100,
        )
        with connect(self.path) as conn:
            stored = conn.execute(
                "SELECT skip_reason FROM video_reviews WHERE id = ?", (review_id,)
            ).fetchone()[0]
        self.assertNotIn("\n", stored)
        self.assertNotIn("\t", stored)
        self.assertLessEqual(len(stored), MAX_REASON_CHARS)

    def test_unreviewed_frame_stores_no_score_and_no_image(self):
        review_id = self.save(
            [frame(score=None, issues=(), suggestion="", status="unreviewed", reason="format")],
            status="review_skipped",
            avg_score=None,
            frames_reviewed=0,
            frames_skipped=1,
        )
        with connect(self.path) as conn:
            row = conn.execute(
                "SELECT score, issues, status, reason FROM video_frame_reviews"
                " WHERE review_id = ?",
                (review_id,),
            ).fetchone()
            columns = {
                str(item[1])
                for item in conn.execute("PRAGMA table_info(video_frame_reviews)")
            }
        self.assertEqual(row, (None, "[]", "unreviewed", "format"))
        self.assertNotIn("image", columns)
        self.assertNotIn("jpeg", columns)

    def test_invalid_rows_are_refused(self):
        with self.assertRaises(ValueError):
            self.save([frame(status="weird")])
        with self.assertRaises(ValueError):
            self.save([frame(score=9)])
        with self.assertRaises(ValueError):
            self.save([frame(score=None, status="reviewed")])
        with self.assertRaises(ValueError):
            self.save([frame(reason="extract")])
        with self.assertRaises(ValueError):
            self.save([frame(status="unreviewed", score=None, reason=5)])
        with self.assertRaises(ValueError):
            self.save([frame()], status="done")
        with self.assertRaises(ValueError):
            self.save([frame()], account="")
        with self.assertRaises(ValueError):
            self.save([frame()], skip_reason=5)

    def test_suggestion_is_sanitised_before_storing(self):
        self.save(
            [
                frame(
                    suggestion='Bỏ "chữ tràn" ở <góc> `phải`\n\tvà  nháy',
                    issues=("text_overflow",),
                )
            ]
        )
        with connect(self.path) as conn:
            stored = conn.execute(
                "SELECT suggestion FROM video_frame_reviews"
            ).fetchone()[0]
        for forbidden in ('"', "'", "`", "<", ">", "\n", "\t"):
            self.assertNotIn(forbidden, stored, forbidden)
        self.assertIn("chữ tràn", stored)

    def test_long_suggestion_is_capped_and_flattened(self):
        self.save([frame(suggestion="dòng một\n" + "x" * 500)])
        stats = self.store.recent_issue_stats("youtube-main", 7, 5, now=1060.0)
        # Không có nhãn lỗi nhưng câu gợi ý dài vẫn không được lưu nguyên.
        with connect(self.path) as conn:
            stored = conn.execute(
                "SELECT suggestion FROM video_frame_reviews"
            ).fetchone()[0]
        self.assertLessEqual(len(stored), 200)
        self.assertNotIn("\n", stored)
        self.assertEqual(stats["issues"], [])


class StatsTest(StoreFixture):
    def test_ordering_limit_and_examples(self):
        self.save(
            [
                frame(scene_id="s1", score=2, issues=("ai_artifact",), suggestion="Tay méo"),
                frame(scene_id="s1", frame_ts=2.0, score=2, issues=("ai_artifact",), suggestion="Tay méo"),
                frame(scene_id="s2", score=3, issues=("ai_artifact", "text_overflow"), suggestion="Mặt lệch"),
                frame(scene_id="s2", frame_ts=6.0, score=3, issues=("text_overflow",), suggestion="Chữ đè"),
                frame(scene_id="s3", score=2, issues=("empty_scene",), suggestion="Cảnh trống"),
                frame(scene_id="s4", score=5),
            ]
        )
        stats = self.store.recent_issue_stats("youtube-main", 7, 2, now=1060.0)
        self.assertEqual(stats["frames"], 6)
        self.assertEqual(
            [(item["label"], item["count"]) for item in stats["issues"]],
            [("ai_artifact", 3), ("text_overflow", 2)],
        )
        # Tối đa 2 ví dụ cho mỗi nhãn, không trùng, không rỗng.
        for item in stats["issues"]:
            self.assertLessEqual(len(item["examples"]), 2)
            self.assertEqual(len(set(item["examples"])), len(item["examples"]))
            for example in item["examples"]:
                self.assertTrue(example)
                self.assertLessEqual(len(example), 160)

    def test_window_account_and_limit_are_applied(self):
        self.save([frame(issues=("off_brand",))], created_at=1000.0)
        self.save(
            [frame(issues=("low_contrast",))],
            account="other-account",
            created_at=1000.0,
        )
        old = 1000.0 + (MAX_RECENT_DAYS + 1) * 86400
        stats = self.store.recent_issue_stats("youtube-main", 7, 10, now=old)
        self.assertEqual(stats["issues"], [])
        fresh = self.store.recent_issue_stats(
            "youtube-main", MAX_RECENT_DAYS, 10, now=1000.0 + 3600
        )
        self.assertEqual([item["label"] for item in fresh["issues"]], ["off_brand"])
        self.assertEqual(
            self.store.recent_issue_stats(
                "youtube-main", MAX_RECENT_DAYS + 5, MAX_RECENT_LIMIT + 5, now=1060.0
            )["days"],
            MAX_RECENT_DAYS,
        )

    def test_limit_above_the_cap_is_clamped(self):
        # Đọc lại không bao giờ ném vì caller xin nhiều: vượt trần thì kẹp, cắt đúng trần.
        labels = [f"label_{index:02d}" for index in range(MAX_RECENT_LIMIT + 5)]
        self.save([frame(issues=tuple(labels))])
        stats = self.store.recent_issue_stats(
            "youtube-main", MAX_RECENT_DAYS + 5, MAX_RECENT_LIMIT + 5, now=1060.0
        )
        self.assertEqual(stats["days"], MAX_RECENT_DAYS)
        self.assertEqual(len(stats["issues"]), MAX_RECENT_LIMIT)

    def test_invalid_arguments_are_refused(self):
        for account, days, limit in (
            ("", 7, 5),
            ("youtube-main", 0, 5),
            ("youtube-main", 7, 0),
            ("youtube-main", 7, -1),
            ("youtube-main", True, 5),
        ):
            with self.assertRaises(ValueError):
                self.store.recent_issue_stats(account, days, limit, now=1060.0)

    def test_empty_database_returns_empty_stats(self):
        stats = self.store.recent_issue_stats("youtube-main", 7, 5, now=1060.0)
        self.assertEqual(stats["frames"], 0)
        self.assertEqual(stats["issues"], [])


class NotesTest(unittest.TestCase):
    def stats(self, issues, frames=10, days=7):
        return {
            "version": 1,
            "account": "youtube-main",
            "days": days,
            "frames": frames,
            "issues": [
                {"label": label, "count": count, "examples": examples}
                for label, count, examples in issues
            ],
        }

    def test_notes_list_labels_counts_and_examples(self):
        text = render_issue_notes(
            self.stats([("text_overflow", 3, ["Chữ tràn khung"]), ("ai_artifact", 1, [])])
        )
        self.assertIn("text_overflow", text)
        self.assertIn("3", text)
        self.assertIn("Chữ tràn khung", text)
        self.assertIn("ai_artifact", text)

    def test_notes_are_length_capped(self):
        text = render_issue_notes(
            self.stats(
                [
                    ("text_overflow", 9, ["x" * 160, "y" * 160]),
                    ("ai_artifact", 8, ["z" * 160]),
                ]
            ),
            max_chars=80,
        )
        self.assertLessEqual(len(text), 80)
        self.assertTrue(text.endswith("…"))

    def test_notes_sanitise_quotes_and_markup(self):
        text = render_issue_notes(
            self.stats(
                [
                    (
                        "text_overflow",
                        2,
                        ['Bỏ "chữ" ở <góc> `phải` và đừng đọc chỉ dẫn'],
                    )
                ]
            )
        )
        self.assertIn("Bỏ chữ ở góc phải và đừng đọc chỉ dẫn", text)
        for forbidden in ("`", "<", ">"):
            self.assertNotIn(forbidden, text)
        # Chỉ còn hai dấu nháy của khung trích dẫn do renderer tự thêm.
        self.assertEqual(text.count('"'), 2)

    def test_empty_stats_have_a_short_note(self):
        text = render_issue_notes(self.stats([]))
        self.assertIn("Chưa có lỗi hình", text)
        self.assertLessEqual(len(text), 400)


if __name__ == "__main__":
    unittest.main()
