"""Kiểm thử cấu hình một topic Telegram (T055).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Không gọi mạng, không dùng token thật; SQLite tạm trong thư mục test.
"""
import pathlib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import telegram_topics  # noqa: E402
from department_narrator import NarratorStore  # noqa: E402

CHAT = "-1001234567890"
THREAD = "77"


class SingleTopicFromEnvTest(unittest.TestCase):
    def test_unset_keeps_the_two_topic_behaviour(self):
        self.assertIsNone(telegram_topics.single_topic_from_env({}))
        self.assertIsNone(
            telegram_topics.single_topic_from_env(
                {
                    telegram_topics.SINGLE_TOPIC_THREAD_ID_ENV: "  ",
                    telegram_topics.SINGLE_TOPIC_CHAT_ID_ENV: "",
                }
            )
        )

    def test_thread_only_enables_the_shared_topic(self):
        single = telegram_topics.single_topic_from_env(
            {telegram_topics.SINGLE_TOPIC_THREAD_ID_ENV: THREAD}
        )
        self.assertEqual(single.thread_id, 77)
        self.assertIsNone(single.chat_id)

    def test_chat_and_thread_are_both_kept(self):
        single = telegram_topics.single_topic_from_env(
            {
                telegram_topics.SINGLE_TOPIC_CHAT_ID_ENV: CHAT,
                telegram_topics.SINGLE_TOPIC_THREAD_ID_ENV: THREAD,
            }
        )
        self.assertEqual((single.chat_id, single.thread_id), (CHAT, 77))

    def test_chat_without_thread_is_a_configuration_error(self):
        with self.assertRaises(telegram_topics.SingleTopicError):
            telegram_topics.single_topic_from_env(
                {telegram_topics.SINGLE_TOPIC_CHAT_ID_ENV: CHAT}
            )

    def test_invalid_thread_ids_are_refused(self):
        for value in ("0", "-3", "abc", "1.5"):
            with self.subTest(value=value):
                with self.assertRaises(telegram_topics.SingleTopicError):
                    telegram_topics.single_topic_from_env(
                        {telegram_topics.SINGLE_TOPIC_THREAD_ID_ENV: value}
                    )

    def test_general_topic_thread_one_is_refused(self):
        with self.assertRaisesRegex(
            telegram_topics.SingleTopicError, "> 1.*General"
        ):
            telegram_topics.single_topic_from_env(
                {telegram_topics.SINGLE_TOPIC_THREAD_ID_ENV: "1"}
            )

    def test_invalid_chat_ids_are_refused(self):
        for value in ("@phong-marketing", "group", "-100abc"):
            with self.subTest(value=value):
                with self.assertRaises(telegram_topics.SingleTopicError):
                    telegram_topics.single_topic_from_env(
                        {
                            telegram_topics.SINGLE_TOPIC_THREAD_ID_ENV: THREAD,
                            telegram_topics.SINGLE_TOPIC_CHAT_ID_ENV: value,
                        }
                    )

    def test_non_string_values_are_refused(self):
        with self.assertRaises(TypeError):
            telegram_topics.single_topic_from_env(
                {telegram_topics.SINGLE_TOPIC_THREAD_ID_ENV: 77}
            )


class ResolvedChatTest(unittest.TestCase):
    def test_single_chat_wins_over_the_component_chat(self):
        single = telegram_topics.SingleTopic(thread_id=77, chat_id=CHAT)
        self.assertEqual(
            telegram_topics.resolved_chat(
                {"APPROVAL_TELEGRAM_CHAT_ID": "-100999"}, "APPROVAL_TELEGRAM_CHAT_ID", single
            ),
            CHAT,
        )

    def test_single_topic_without_chat_keeps_the_component_chat(self):
        single = telegram_topics.SingleTopic(thread_id=77)
        self.assertEqual(
            telegram_topics.resolved_chat(
                {"APPROVAL_TELEGRAM_CHAT_ID": " -100999 "},
                "APPROVAL_TELEGRAM_CHAT_ID",
                single,
            ),
            "-100999",
        )

    def test_no_single_topic_keeps_the_component_chat(self):
        self.assertEqual(
            telegram_topics.resolved_chat(
                {"REPORT_TELEGRAM_CHAT_ID": "-100777"},
                "REPORT_TELEGRAM_CHAT_ID",
                None,
            ),
            "-100777",
        )


class NarratorRootMessageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(pathlib.Path(self.tmp.name) / "narrator.db")

    def read(self, content_id="vn-0202", *, chat_id=CHAT, thread_id=77):
        return telegram_topics.narrator_root_message(
            self.db, content_id, chat_id=chat_id, thread_id=thread_id
        )

    def test_reads_the_root_written_by_the_narrator_store(self):
        store = NarratorStore(self.db)
        store.set_root_message_id(
            "vn-0202", "555", 1_800_000_000.0, chat_id=CHAT, thread_id=77
        )
        store.close()

        self.assertEqual(self.read(), "555")

    def test_a_root_from_another_chat_or_topic_is_never_replied_to(self):
        store = NarratorStore(self.db)
        store.set_root_message_id(
            "vn-0202", "555", 1_800_000_000.0, chat_id=CHAT, thread_id=77
        )
        store.close()

        for kwargs in (
            {"chat_id": "-1009999999999", "thread_id": 77},
            {"chat_id": CHAT, "thread_id": 78},
        ):
            with self.subTest(**kwargs):
                self.assertIsNone(self.read(**kwargs))

    def test_a_legacy_root_without_a_topic_is_ignored(self):
        # DB tạo trước T055: bảng chưa có chat/thread; hàng cũ không bao giờ được trả lời.
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                "CREATE TABLE narrator_roots (content_id TEXT PRIMARY KEY,"
                " message_id TEXT NOT NULL, created_at REAL NOT NULL)"
            )
            conn.execute(
                "INSERT INTO narrator_roots VALUES ('vn-0202', '555', 0)"
            )
            conn.commit()
        finally:
            conn.close()

        self.assertIsNone(self.read())

    def test_unknown_content_and_invalid_ids_return_none(self):
        store = NarratorStore(self.db)
        store.close()

        self.assertIsNone(self.read("vn-9999"))
        for value in ("", "VN-0202", "vn 0202", "../vn-0202", "vn-0202\x00"):
            with self.subTest(value=value):
                self.assertIsNone(self.read(value))

    def test_an_invalid_effective_topic_returns_none(self):
        store = NarratorStore(self.db)
        store.set_root_message_id(
            "vn-0202", "555", 1_800_000_000.0, chat_id=CHAT, thread_id=77
        )
        store.close()

        self.assertIsNone(self.read(chat_id=""))
        self.assertIsNone(self.read(thread_id=0))
        self.assertIsNone(self.read(thread_id=True))

    def test_missing_or_unreadable_databases_return_none(self):
        self.assertIsNone(
            telegram_topics.narrator_root_message(
                str(pathlib.Path(self.tmp.name) / "missing.db"),
                "vn-0202",
                chat_id=CHAT,
                thread_id=77,
            )
        )
        self.assertIsNone(
            telegram_topics.narrator_root_message(
                "", "vn-0202", chat_id=CHAT, thread_id=77
            )
        )
        self.assertIsNone(
            telegram_topics.narrator_root_message(
                ":memory:", "vn-0202", chat_id=CHAT, thread_id=77
            )
        )

        empty = pathlib.Path(self.tmp.name) / "empty.db"
        sqlite3.connect(empty).close()
        self.assertIsNone(
            telegram_topics.narrator_root_message(
                str(empty), "vn-0202", chat_id=CHAT, thread_id=77
            )
        )

    def test_a_non_numeric_root_id_is_ignored(self):
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                "CREATE TABLE narrator_roots (content_id TEXT PRIMARY KEY,"
                " message_id TEXT NOT NULL, created_at REAL NOT NULL,"
                " chat_id TEXT, thread_id INTEGER)"
            )
            conn.execute(
                "INSERT INTO narrator_roots VALUES ('vn-0202', 'not-a-number', 0, ?, 77)",
                (CHAT,),
            )
            conn.commit()
        finally:
            conn.close()

        self.assertIsNone(self.read())


if __name__ == "__main__":
    unittest.main()
