"""Kiểm thử người kể chuyện phòng ban (T054).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Mọi thứ chạy cục bộ với SQLite tạm và hàm gửi giả; không có mạng, không token thật.
"""
import contextlib
import json
import logging
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from department_narrator import (  # noqa: E402
    DepartmentNarrator,
    DispatcherEvent,
    FRAME_REVIEW_MATCH_SKEW_SECONDS,
    FRAME_REVIEW_MATCH_WINDOW_SECONDS,
    NarratorSettings,
    NarratorStore,
    PackageFacts,
    _render_event,
    department_narrator_settings_from_env,
    filter_title,
)
from dispatcher import (  # noqa: E402
    DispatcherStore,
    NEW,
    PACKAGE_REVIEW,
    PACKAGED,
    REJECTED,
    RENDERED,
    RENDERING,
)
from ops_queue import OpsQueue  # noqa: E402
import runner as runner_module  # noqa: E402
from approvals import ApprovalSettings  # noqa: E402
from runner import build_department_narrator, _single_topic_thread_root  # noqa: E402
from video_reviews import VideoReviewStore  # noqa: E402

CONTENT = "vn-0202"
CARD = 281
ACCOUNT = "youtube-main"
VIDEO_ID = "dQw4w9WgXcQ"
NOW = 1_800_000_000.0


class FakeSend:
    """Ghi lại tin đã gửi; trả message_id tăng dần như Telegram."""

    def __init__(self) -> None:
        self.calls = []
        self._next = 100

    def __call__(self, text, reply_to=None):
        self._next += 1
        self.calls.append({"text": text, "reply_to": reply_to})
        return str(self._next)


class FailingSend:
    """Transport Telegram giả luôn lỗi; đếm số lần thử."""

    def __init__(self, *, fail_times=None, message="telegram down secret-token") -> None:
        self.calls = 0
        self._fail_times = fail_times
        self._message = message

    def __call__(self, _text, _reply_to=None):
        self.calls += 1
        if self._fail_times is None or self.calls <= self._fail_times:
            raise RuntimeError(self._message)
        return "999"


class FakePlatform:
    def __init__(self, remote_id=VIDEO_ID):
        self.remote_id = remote_id
        self.sent = []

    def find_by_key(self, _key):
        return None

    def publish(self, key, payload):
        self.sent.append((key, payload))
        return self.remote_id


class Clock:
    def __init__(self, value=NOW):
        self.value = value

    def __call__(self):
        return self.value


def write_package(root: Path, content_id=CONTENT):
    directory = root / content_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "script.yaml").write_text(
        "version: 1\n"
        "video:\n"
        f"  title: \"Chuyện lạ: bán tháp Eiffel **gấp** https://evil.example/x"
        " [bấm](https://x.y) <b>ngay</b>\"\n"
        "scenes:\n"
        "  - {id: s1, duration_s: 10}\n"
        "  - {id: s2, duration_s: 14}\n"
        "  - {id: s3, duration_s: 16}\n"
        "  - {id: s4, duration_s: 16}\n",
        encoding="utf-8",
    )
    (directory / "report.json").write_text(
        json.dumps(
            {
                "scenes": [
                    {"id": "s1", "duration_s": 12.5},
                    {"id": "s2", "duration_s": 14},
                    {"id": "s3", "duration_s": 14},
                    {"id": "s4", "duration_s": 13.5},
                ],
                "audio": {
                    "files": [
                        {"kind": "music", "file": "music/a.wav", "mood": "mysterious"}
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "version": 1,
                "content_id": content_id,
                "channel": content_id.partition("-")[0],
                "format": "short",
                "state": "packaged",
                "files": {
                    "video.mp4": "sha256:" + "a" * 64,
                    "captions/youtube.txt": "sha256:" + "b" * 64,
                    "captions/telegram.txt": "sha256:" + "c" * 64,
                    "captions/x.txt": "sha256:" + "d" * 64,
                    "manifest.json": "sha256:" + "e" * 64,
                },
                "ai_disclosure": {"synthetic_voice": True},
                "brand_guard": {
                    "score": 4,
                    "threshold": 4,
                    "passed": True,
                    "reasons": [],
                },
                "targets": ["youtube-main", "telegram-channel"],
            }
        ),
        encoding="utf-8",
    )


class NarratorCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = Clock()
        self.dispatcher_path = self.root / "dispatcher.db"
        self.state_path = self.root / "narrator.db"
        self.packages = self.root / "packages"
        write_package(self.packages)
        self.store = DispatcherStore(str(self.dispatcher_path), clock=self.clock)
        self.addCleanup(self.store.close)

    def settings(self, queues=None, **overrides):
        values = dict(
            chat_id="@phong-ban",
            thread_id=7,
            state_db=str(self.state_path),
            dispatcher_db=str(self.dispatcher_path),
            packages_root=str(self.packages),
            queues=queues or {},
            telegram_chat_id="-1001234567890",
            max_attempts=2,
            backoff_base_seconds=10.0,
            backoff_max_seconds=60.0,
        )
        values.update(overrides)
        return NarratorSettings(**values)

    def narrator(self, send=None, queues=None, **overrides):
        send = send or FakeSend()
        store = NarratorStore(str(self.state_path))
        self.addCleanup(store.close)
        return (
            DepartmentNarrator(
                self.settings(queues=queues, **overrides),
                store=store,
                send=send,
                clock=self.clock,
            ),
            send,
        )

    def lifecycle(self):
        self.store.create(content_id=CONTENT, card_number=CARD, now=self.clock.value)
        for expected, new in (
            (NEW, "text_done"),
            ("text_done", "script_review"),
            ("script_review", "rendering"),
            ("rendering", RENDERED),
            (RENDERED, PACKAGED),
            (PACKAGED, PACKAGE_REVIEW),
            (PACKAGE_REVIEW, "queued"),
        ):
            self.clock.value += 1
            self.assertTrue(
                self.store.update(
                    CONTENT,
                    expected_state=expected,
                    new_state=new,
                    now=self.clock.value,
                    script_hash="sha256:" + "1" * 64,
                )
            )


class SettingsTest(unittest.TestCase):
    def test_disabled_by_default(self):
        self.assertIsNone(department_narrator_settings_from_env({}))
        self.assertIsNone(
            department_narrator_settings_from_env({"DEPARTMENT_CHAT_ENABLED": "0"})
        )

    def test_required_chat_and_thread_when_enabled(self):
        with self.assertRaises(ValueError):
            department_narrator_settings_from_env(
                {"DEPARTMENT_CHAT_ENABLED": "1"}
            )
        with self.assertRaises(ValueError):
            department_narrator_settings_from_env(
                {
                    "DEPARTMENT_CHAT_ENABLED": "1",
                    "DEPARTMENT_CHAT_TELEGRAM_CHAT_ID": "@phong-ban",
                    "DEPARTMENT_CHAT_TELEGRAM_THREAD_ID": "abc",
                }
            )

    def test_reads_optional_variables(self):
        settings = department_narrator_settings_from_env(
            {
                "DEPARTMENT_CHAT_ENABLED": "true",
                "DEPARTMENT_CHAT_TELEGRAM_CHAT_ID": "@phong-ban",
                "DEPARTMENT_CHAT_TELEGRAM_THREAD_ID": "42",
                "DEPARTMENT_CHAT_STATE_DB": "/data/test-narrator.db",
                "DISPATCHER_STATE_DB": "/data/test-dispatcher.db",
                "PACKAGES_ROOT": "/packages",
                "OPS_REPORT_QUEUES": "ops=/data/ops.db",
                "APPROVAL_TARGET_QUEUES": "youtube-main=/data/youtube.db",
                "TELEGRAM_CHANNEL_CHAT_ID": "-1001234567890",
            }
        )
        self.assertIsNotNone(settings)
        self.assertEqual(settings.chat_id, "@phong-ban")
        self.assertEqual(settings.thread_id, 42)
        self.assertEqual(settings.state_db, "/data/test-narrator.db")
        self.assertEqual(settings.dispatcher_db, "/data/test-dispatcher.db")
        self.assertEqual(settings.packages_root, "/packages")
        self.assertIn("/data/ops.db", settings.queues.values())
        self.assertIn("/data/youtube.db", settings.queues.values())
        self.assertEqual(settings.telegram_chat_id, "-1001234567890")
        self.assertEqual(settings.backfill_window_seconds, 7200.0)
        self.assertIs(settings.single_topic, False)
        self.assertIs(settings.legacy_roots_current_topic, True)

    def test_reads_and_validates_backfill_window(self):
        base = {
            "DEPARTMENT_CHAT_ENABLED": "1",
            "DEPARTMENT_CHAT_TELEGRAM_CHAT_ID": "@phong-ban",
            "DEPARTMENT_CHAT_TELEGRAM_THREAD_ID": "42",
        }
        settings = department_narrator_settings_from_env(
            dict(base, DEPARTMENT_CHAT_BACKFILL_WINDOW_SECONDS="600")
        )
        self.assertEqual(settings.backfill_window_seconds, 600.0)
        for invalid in ("abc", "-1"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    department_narrator_settings_from_env(
                        dict(base, DEPARTMENT_CHAT_BACKFILL_WINDOW_SECONDS=invalid)
                    )

    def test_single_topic_supplies_chat_and_thread(self):
        settings = department_narrator_settings_from_env(
            {
                "DEPARTMENT_CHAT_ENABLED": "1",
                "TELEGRAM_SINGLE_TOPIC_CHAT_ID": "-1007777777777",
                "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "77",
            }
        )

        self.assertEqual(settings.chat_id, "-1007777777777")
        self.assertEqual(settings.thread_id, 77)
        self.assertIs(settings.single_topic, True)
        self.assertIs(settings.legacy_roots_current_topic, False)

    def test_single_topic_on_the_same_department_topic_keeps_legacy_roots(self):
        settings = department_narrator_settings_from_env(
            {
                "DEPARTMENT_CHAT_ENABLED": "1",
                "DEPARTMENT_CHAT_TELEGRAM_CHAT_ID": "-1007777777777",
                "DEPARTMENT_CHAT_TELEGRAM_THREAD_ID": "77",
                "TELEGRAM_SINGLE_TOPIC_CHAT_ID": "-1007777777777",
                "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "77",
            }
        )

        self.assertIs(settings.single_topic, True)
        self.assertIs(settings.legacy_roots_current_topic, True)

    def test_single_topic_on_another_department_topic_ignores_legacy_roots(self):
        settings = department_narrator_settings_from_env(
            {
                "DEPARTMENT_CHAT_ENABLED": "1",
                "DEPARTMENT_CHAT_TELEGRAM_CHAT_ID": "-1007777777777",
                "DEPARTMENT_CHAT_TELEGRAM_THREAD_ID": "42",
                "TELEGRAM_SINGLE_TOPIC_CHAT_ID": "-1007777777777",
                "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "77",
            }
        )

        self.assertIs(settings.single_topic, True)
        self.assertIs(settings.legacy_roots_current_topic, False)

    def test_single_thread_replaces_only_the_department_thread(self):
        settings = department_narrator_settings_from_env(
            {
                "DEPARTMENT_CHAT_ENABLED": "1",
                "DEPARTMENT_CHAT_TELEGRAM_CHAT_ID": "@phong-ban",
                "DEPARTMENT_CHAT_TELEGRAM_THREAD_ID": "42",
                "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "77",
            }
        )

        self.assertEqual(settings.chat_id, "@phong-ban")
        self.assertEqual(settings.thread_id, 77)

    def test_invalid_single_topic_is_refused(self):
        for value in ("0", "1", "abc"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    department_narrator_settings_from_env(
                        {
                            "DEPARTMENT_CHAT_ENABLED": "1",
                            "TELEGRAM_SINGLE_TOPIC_THREAD_ID": value,
                        }
                    )


class RootStoreTest(unittest.TestCase):
    """T055: tin gốc lưu kèm chat/thread; đổi topic thì tạo chuỗi mới, không trả lời chéo."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "narrator.db")

    def test_same_topic_keeps_the_first_root(self):
        store = NarratorStore(self.db)
        self.addCleanup(store.close)
        store.set_root_message_id(
            CONTENT, "100", NOW, chat_id="-100777", thread_id=77
        )
        store.set_root_message_id(
            CONTENT, "200", NOW + 1, chat_id="-100777", thread_id=77
        )

        self.assertEqual(
            store.root_message_for_topic(CONTENT, "-100777", 77), "100"
        )

    def test_a_new_topic_replaces_the_root(self):
        store = NarratorStore(self.db)
        self.addCleanup(store.close)
        store.set_root_message_id(
            CONTENT, "100", NOW, chat_id="-100777", thread_id=77
        )
        store.set_root_message_id(
            CONTENT, "200", NOW + 1, chat_id="-100888", thread_id=88
        )

        self.assertIsNone(store.root_message_for_topic(CONTENT, "-100777", 77))
        self.assertEqual(
            store.root_message_for_topic(CONTENT, "-100888", 88), "200"
        )

    def test_an_old_database_gains_the_topic_columns(self):
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                "CREATE TABLE narrator_roots (content_id TEXT PRIMARY KEY,"
                " message_id TEXT NOT NULL, created_at REAL NOT NULL)"
            )
            conn.execute(
                "INSERT INTO narrator_roots VALUES ('vn-0202', '100', 0)"
            )
            conn.commit()
        finally:
            conn.close()

        store = NarratorStore(self.db)
        self.addCleanup(store.close)

        # Hàng cũ: hai topic cũ thì vẫn là tin gốc của topic hiện tại; bật một topic
        # thì không biết hàng đó thuộc topic nào nên bỏ qua.
        self.assertEqual(
            store.root_message_for_topic(
                CONTENT, "-100777", 77, accept_legacy=True
            ),
            "100",
        )
        self.assertIsNone(
            store.root_message_for_topic(
                CONTENT, "-100777", 77, accept_legacy=False
            )
        )
        store.set_root_message_id(
            CONTENT, "200", NOW, chat_id="-100777", thread_id=77
        )
        self.assertEqual(
            store.root_message_for_topic(CONTENT, "-100777", 77), "200"
        )

    def test_a_failed_alter_keeps_the_legacy_read_and_write(self):
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                "CREATE TABLE narrator_roots (content_id TEXT PRIMARY KEY,"
                " message_id TEXT NOT NULL, created_at REAL NOT NULL)"
            )
            conn.execute(
                "INSERT INTO narrator_roots VALUES ('vn-0202', '100', 0)"
            )
            conn.commit()
        finally:
            conn.close()

        with mock.patch.object(
            NarratorStore,
            "_add_root_column",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            store = NarratorStore(self.db)
        self.addCleanup(store.close)

        # Đọc theo dạng cũ: hàng legacy vẫn dùng được ở chế độ hai topic.
        self.assertEqual(
            store.root_message_for_topic(
                CONTENT, "-100777", 77, accept_legacy=True
            ),
            "100",
        )
        # Ghi theo dạng cũ không ném: trạng thái đã gửi vẫn được lưu sau đó.
        store.set_root_message_id("vn-0203", "300", NOW)
        self.assertEqual(
            store.root_message_for_topic(
                "vn-0203", "-100777", 77, accept_legacy=True
            ),
            "300",
        )
        self.assertIsNone(
            store.root_message_for_topic(
                "vn-0203", "-100777", 77, accept_legacy=False
            )
        )


class TitleFilterTest(unittest.TestCase):
    def test_strips_links_markdown_and_control_characters(self):
        title = filter_title(
            "Chuyện lạ: **bán** tháp [Eiffel](https://evil.example/x)\x00 "
            "https://evil.example/y <b>ngay</b>"
        )
        self.assertEqual(title, "Chuyện lạ: bán tháp Eiffel ngay")

    def test_truncates_long_titles(self):
        self.assertLessEqual(len(filter_title("a" * 500)), 80)


class LifecycleTest(NarratorCase):
    def test_first_tick_does_not_replay_history(self):
        self.lifecycle()
        queue_path = self.root / "youtube.db"
        queue = OpsQueue(str(queue_path))
        self.addCleanup(queue.close)
        queue.approve(CONTENT, ACCOUNT, "hash", 0)
        queue.publish_due(time.time() + 10, FakePlatform(), lambda _content_id: "hash")
        narrator, send = self.narrator(queues={"youtube": str(queue_path)})
        narrator.tick(self.clock.value + 1)
        self.assertEqual(send.calls, [])

    def test_full_lifecycle_threads_messages_from_the_root(self):
        queue_path = self.root / "youtube.db"
        queue = OpsQueue(str(queue_path))
        self.addCleanup(queue.close)
        queue.approve(CONTENT, ACCOUNT, "hash", 0)
        narrator, send = self.narrator(queues={"youtube": str(queue_path)})
        narrator.tick(self.clock.value)  # gieo mốc, không kể sự kiện cũ
        self.assertEqual(send.calls, [])

        self.lifecycle()
        platform = FakePlatform()
        queue.publish_due(
            time.time() + 10, platform, lambda _content_id: "hash"
        )
        self.assertEqual(len(platform.sent), 1)
        narrator.tick(time.time() + 11)

        self.assertEqual(len(send.calls), 9)
        root = send.calls[0]
        self.assertIsNone(root["reply_to"])
        self.assertIn("Head of Department:", root["text"])
        self.assertIn(f"#{CARD}", root["text"])
        self.assertIn(CONTENT, root["text"])
        root_id = "101"
        for call in send.calls[1:]:
            self.assertEqual(call["reply_to"], root_id)

        texts = [call["text"] for call in send.calls]
        self.assertIn("✍️ Copywriter:", texts[1])
        self.assertIn("4 scenes", texts[1])
        self.assertIn("56 seconds", texts[1])
        self.assertNotIn("https", texts[1])
        self.assertNotIn("**", texts[1])
        self.assertNotIn("evil.example", texts[1])
        self.assertIn("🛡️ Brand Guard: 4/5, passed", texts[2])
        self.assertIn("🎬 Video Editor:", texts[3])
        self.assertIn("Starting the render", texts[3])
        self.assertIn("Done: 54 seconds, music mysterious", texts[4])
        self.assertIn(
            "📦 Packaging: Package ready with 5 files, captions for 3 platforms",
            texts[5],
        )
        self.assertIn("📌 Publisher:", texts[6])
        self.assertIn(
            "Queued for publishing: youtube-main, telegram-channel", texts[7]
        )
        self.assertIn(f"Published: YouTube https://youtu.be/{VIDEO_ID}", texts[8])

    def seed_legacy_root(self, message_id="900"):
        store = NarratorStore(str(self.state_path))
        store.set_root_message_id(CONTENT, message_id, self.clock.value)
        store.close()

    def test_legacy_root_is_reused_when_single_topic_is_off(self):
        self.seed_legacy_root()
        narrator, send = self.narrator(single_topic=False)
        narrator.tick(self.clock.value)  # gieo mốc
        self.lifecycle()

        narrator.tick(self.clock.value + 1)

        self.assertGreater(len(send.calls), 0)
        # Video đang dở vẫn nối vào tin gốc cũ, không tạo tin gốc thứ hai.
        for call in send.calls:
            self.assertEqual(call["reply_to"], "900")

    def test_legacy_root_is_ignored_when_single_topic_is_on(self):
        self.seed_legacy_root()
        narrator, send = self.narrator(
            single_topic=True, legacy_roots_current_topic=False
        )
        narrator.tick(self.clock.value)  # gieo mốc
        self.lifecycle()

        narrator.tick(self.clock.value + 1)

        self.assertGreaterEqual(len(send.calls), 2)
        self.assertIsNone(send.calls[0]["reply_to"])
        # Tin gốc mới của topic chung thay hàng legacy cho các tin sau.
        self.assertEqual(send.calls[1]["reply_to"], "101")

    def test_legacy_root_is_reused_when_single_topic_is_the_same_topic(self):
        self.seed_legacy_root()
        narrator, send = self.narrator(
            single_topic=True, legacy_roots_current_topic=True
        )
        narrator.tick(self.clock.value)  # gieo mốc
        self.lifecycle()

        narrator.tick(self.clock.value + 1)

        self.assertGreater(len(send.calls), 0)
        for call in send.calls:
            self.assertEqual(call["reply_to"], "900")

    def test_a_root_read_error_skips_the_tick_without_sending(self):
        narrator, send = self.narrator()
        narrator.tick(self.clock.value)  # gieo mốc
        self.lifecycle()
        with mock.patch.object(
            narrator._store,
            "root_message_for_topic",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            with self.assertLogs(level="WARNING") as logs:
                narrator.tick(self.clock.value + 1)

        self.assertEqual(send.calls, [])
        self.assertIn("gửi trùng", "\n".join(logs.output))
        # Nhịp sau gửi đúng một lần mỗi sự kiện, nhịp nữa không gửi lặp.
        narrator.tick(self.clock.value + 1)
        count = len(send.calls)
        self.assertGreater(count, 0)
        narrator.tick(self.clock.value + 1)
        self.assertEqual(len(send.calls), count)

    def test_a_root_write_error_does_not_resend_the_line(self):
        narrator, send = self.narrator()
        narrator.tick(self.clock.value)  # gieo mốc
        self.lifecycle()
        with mock.patch.object(
            narrator._store,
            "set_root_message_id",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            with self.assertLogs(level="WARNING"):
                narrator.tick(self.clock.value + 1)

        first = len(send.calls)
        self.assertGreater(first, 0)
        narrator.tick(self.clock.value + 1)
        self.assertEqual(len(send.calls), first)

    def test_a_failed_alter_still_marks_sent_and_does_not_repeat(self):
        conn = sqlite3.connect(self.state_path)
        try:
            conn.execute(
                "CREATE TABLE narrator_roots (content_id TEXT PRIMARY KEY,"
                " message_id TEXT NOT NULL, created_at REAL NOT NULL)"
            )
            conn.commit()
        finally:
            conn.close()
        with mock.patch.object(
            NarratorStore,
            "_add_root_column",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            narrator, send = self.narrator()

        narrator.tick(self.clock.value)  # gieo mốc
        self.lifecycle()
        narrator.tick(self.clock.value + 1)
        first = len(send.calls)
        self.assertGreater(first, 0)

        narrator.tick(self.clock.value + 1)
        self.assertEqual(len(send.calls), first)

    def test_sent_once_across_restarts(self):
        narrator, send = self.narrator()
        narrator.tick(self.clock.value)  # gieo mốc trước khi có sự kiện
        self.lifecycle()
        narrator.tick(self.clock.value)
        self.assertEqual(len(send.calls), 8)

        second_narrator, second_send = self.narrator()
        second_narrator.tick(self.clock.value + 100)
        self.assertEqual(second_send.calls, [])

    def test_rejected_event_uses_staff_persona_and_reason(self):
        narrator, send = self.narrator()
        narrator.tick(self.clock.value)
        self.store.create(content_id=CONTENT, card_number=CARD, now=self.clock.value)
        self.clock.value += 1
        self.assertTrue(
            self.store.update(
                CONTENT,
                expected_state=NEW,
                new_state=REJECTED,
                now=self.clock.value,
                reason="Thẻ thiếu nguồn thứ hai",
            )
        )
        narrator.tick(self.clock.value)
        self.assertEqual(len(send.calls), 2)
        self.assertIn("✍️ Copywriter:", send.calls[1]["text"])
        self.assertIn("Blocked", send.calls[1]["text"])
        self.assertIn("Thẻ thiếu nguồn thứ hai", send.calls[1]["text"])

    def test_error_event_posts_once_and_hides_paths(self):
        narrator, send = self.narrator()
        narrator.tick(self.clock.value)
        self.store.create(content_id=CONTENT, card_number=CARD, now=self.clock.value)
        self.store.set_error(
            CONTENT,
            "đóng gói: không đọc được /srv/marketing/secret "
            "(https://internal.example/x)",
            self.clock.value,
        )
        narrator.tick(self.clock.value + 1)
        self.assertEqual(len(send.calls), 2)
        self.assertIn("Stuck at", send.calls[1]["text"])
        self.assertIn("[path]", send.calls[1]["text"])
        self.assertIn("the Head of Department has been notified", send.calls[1]["text"])
        self.assertNotIn("/srv", send.calls[1]["text"])
        self.assertNotIn("https", send.calls[1]["text"])

        narrator.tick(self.clock.value + 2)
        self.assertEqual(len(send.calls), 2)


def review_frame(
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


class FrameReviewSummaryTest(NarratorCase):
    """T063 slice 3: câu tóm tắt review frame thêm vào đúng tin ``packaged``."""

    BASE = (
        "📦 Packaging: Package ready with 5 files, captions for 3 platforms."
    )

    def seed_review(
        self,
        frames=(),
        *,
        status="reviewed",
        avg_score=None,
        skip_reason=None,
        content_id=CONTENT,
        created_at=NOW,
        frames_reviewed=None,
        frames_skipped=None,
    ):
        path = self.root / "video-reviews.db"
        store = VideoReviewStore(str(path))
        try:
            store.save_review(
                content_id=content_id,
                account=ACCOUNT,
                model="fake/vision",
                prompt_version="frame-review-v2",
                status=status,
                skip_reason=skip_reason,
                avg_score=avg_score,
                frames_reviewed=(
                    sum(1 for row in frames if row["status"] == "reviewed")
                    if frames_reviewed is None
                    else frames_reviewed
                ),
                frames_skipped=(
                    sum(1 for row in frames if row["status"] != "reviewed")
                    if frames_skipped is None
                    else frames_skipped
                ),
                created_at=created_at,
                frames=list(frames),
            )
        finally:
            store.close()
        return path

    def transitions(self, *, resend=False):
        steps = [
            (NEW, "text_done"),
            ("text_done", "script_review"),
            ("script_review", "rendering"),
            ("rendering", RENDERED),
            (RENDERED, PACKAGED),
        ]
        if resend:
            steps.append((PACKAGED, PACKAGE_REVIEW))
            steps.append((PACKAGE_REVIEW, PACKAGED))
        return steps

    def narrate_packaged(self, *, review_db=None, resend=False, modules=None):
        narrator, send = self.narrator()
        narrator.tick(self.clock.value)  # gieo mốc trước khi có sự kiện
        self.store.create(content_id=CONTENT, card_number=CARD, now=self.clock.value)
        for expected, new in self.transitions(resend=resend):
            self.clock.value += 1
            self.assertTrue(
                self.store.update(
                    CONTENT,
                    expected_state=expected,
                    new_state=new,
                    now=self.clock.value,
                    script_hash="sha256:" + "1" * 64,
                )
            )
        env = {
            "VIDEO_REVIEW_STATE_DB": str(
                self.root / "missing" / "video-reviews.db"
                if review_db is None
                else review_db
            )
        }
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.dict(os.environ, env))
            if modules is not None:
                stack.enter_context(mock.patch.dict(sys.modules, modules))
            narrator.tick(self.clock.value)
        packaged = [
            call["text"]
            for call in send.calls
            if call["text"].startswith("📦 Packaging:")
        ]
        self.assertTrue(packaged)
        return packaged[-1]

    def advance_transitions(self, steps, *, step_seconds=1.0):
        for expected, new in steps:
            self.clock.value += step_seconds
            self.assertTrue(
                self.store.update(
                    CONTENT,
                    expected_state=expected,
                    new_state=new,
                    now=self.clock.value,
                    script_hash="sha256:" + "1" * 64,
                )
            )

    def repackage_into_review_again(self, *, gap):
        """Đi vòng qua duyệt-gói/từ chối rồi tới ``rendered`` cho lần đóng gói thứ hai."""
        self.clock.value += gap
        self.advance_transitions(
            [
                (PACKAGED, PACKAGE_REVIEW),
                (PACKAGE_REVIEW, "text_done"),
                ("text_done", "script_review"),
                ("script_review", RENDERING),
                (RENDERING, RENDERED),
            ]
        )

    def packaged_messages(self, send):
        return [
            call["text"]
            for call in send.calls
            if call["text"].startswith("📦 Packaging:")
        ]

    def test_packaged_appends_the_review_summary(self):
        review_db = self.seed_review(
            [
                review_frame(scene_id="s1", frame_ts=1.0, score=5),
                review_frame(
                    scene_id="s2",
                    frame_ts=2.0,
                    score=2,
                    issues=("text_overflow",),
                ),
                review_frame(scene_id="s3", frame_ts=3.0, score=4),
                review_frame(scene_id="s4", frame_ts=4.0, score=4),
            ],
            avg_score=3.75,
        )
        text = self.narrate_packaged(review_db=review_db)
        self.assertEqual(
            text,
            self.BASE
            + " 🖼️ Frame check: avg 3.8/5 across 4 frames;"
            " check scenes s2 (text overflow).",
        )

    def test_low_scenes_are_listed_once_in_video_order(self):
        review_db = self.seed_review(
            [
                review_frame(scene_id="s1", frame_ts=1.0, score=4),
                review_frame(
                    scene_id="s2",
                    frame_ts=2.0,
                    score=2,
                    issues=("text_overflow",),
                ),
                review_frame(
                    scene_id="s3",
                    frame_ts=3.0,
                    score=1,
                    issues=("text_overflow", "ai_artifact"),
                ),
                review_frame(scene_id="s4", frame_ts=4.0, score=4),
            ],
            avg_score=2.75,
        )
        text = self.narrate_packaged(review_db=review_db)
        self.assertIn("avg 2.8/5 across 4 frames", text)
        self.assertIn("check scenes s2, s3", text)
        self.assertEqual(text.count("text overflow"), 1)
        self.assertIn("AI artifact", text)

    def test_low_scene_list_is_capped_in_the_sentence(self):
        review_db = self.seed_review(
            [
                review_frame(scene_id=f"s{index}", frame_ts=float(index), score=1)
                for index in range(1, 5)
            ],
            avg_score=1.0,
        )
        text = self.narrate_packaged(review_db=review_db)
        self.assertEqual(
            text,
            self.BASE
            + " 🖼️ Frame check: avg 1.0/5 across 4 frames;"
            " check scenes s1, s2, s3.",
        )

    def test_no_review_keeps_the_sentence_byte_for_byte(self):
        self.assertEqual(self.narrate_packaged(), self.BASE)

    def test_empty_review_row_keeps_the_sentence_byte_for_byte(self):
        empty = self.seed_review(
            status="reviewed", avg_score=None, frames_reviewed=0
        )
        self.assertEqual(self.narrate_packaged(review_db=empty), self.BASE)

    def test_review_of_another_content_is_ignored(self):
        review_db = self.seed_review(
            [review_frame(score=1)], avg_score=1.0, content_id="vn-9999"
        )
        self.assertEqual(self.narrate_packaged(review_db=review_db), self.BASE)

    def test_review_inside_the_match_window_gets_a_sentence(self):
        review_db = self.seed_review(
            [review_frame(scene_id="s2", score=2, issues=("text_overflow",))],
            avg_score=2.0,
            created_at=NOW - FRAME_REVIEW_MATCH_WINDOW_SECONDS + 60.0,
        )
        text = self.narrate_packaged(review_db=review_db)
        self.assertIn("avg 2.0/5", text)
        self.assertIn("check scenes s2", text)

    def test_review_after_the_packaged_event_is_still_matched_within_the_skew(self):
        review_db = self.seed_review(
            [review_frame(score=4)],
            avg_score=4.0,
            created_at=NOW + 5 + FRAME_REVIEW_MATCH_SKEW_SECONDS,
        )
        self.assertIn("avg 4.0/5", self.narrate_packaged(review_db=review_db))

    def test_review_from_an_earlier_packaging_is_not_attached_to_a_new_one(self):
        narrator, send = self.narrator()
        narrator.tick(self.clock.value)  # gieo mốc trước khi có sự kiện
        self.store.create(content_id=CONTENT, card_number=CARD, now=self.clock.value)
        review_db = self.seed_review(
            [review_frame(scene_id="s1", score=1, issues=("text_overflow",))],
            avg_score=1.0,
            created_at=NOW,
        )
        self.advance_transitions(self.transitions())
        with mock.patch.dict(
            os.environ, {"VIDEO_REVIEW_STATE_DB": str(review_db)}
        ):
            narrator.tick(self.clock.value)
        # Lần đóng gói thứ hai không ghi hàng review nào (review lỗi trước khi lưu, hoặc
        # FRAME_REVIEW_ENABLED tắt) — hàng cũ không được gắn vào gói mới.
        self.repackage_into_review_again(gap=20 * 60.0)
        self.advance_transitions([(RENDERED, PACKAGED)])
        with mock.patch.dict(
            os.environ, {"VIDEO_REVIEW_STATE_DB": str(review_db)}
        ):
            narrator.tick(self.clock.value)
        packaged = self.packaged_messages(send)
        self.assertEqual(len(packaged), 2)
        self.assertIn("avg 1.0/5", packaged[0])
        self.assertEqual(packaged[1], self.BASE)

    def test_repackage_with_a_fresh_review_shows_the_new_summary(self):
        narrator, send = self.narrator()
        narrator.tick(self.clock.value)
        self.store.create(content_id=CONTENT, card_number=CARD, now=self.clock.value)
        review_db = self.seed_review(
            [review_frame(scene_id="s1", score=1, issues=("text_overflow",))],
            avg_score=1.0,
            created_at=NOW,
        )
        self.advance_transitions(self.transitions())
        with mock.patch.dict(
            os.environ, {"VIDEO_REVIEW_STATE_DB": str(review_db)}
        ):
            narrator.tick(self.clock.value)
        self.repackage_into_review_again(gap=20 * 60.0)
        # Review chạy đồng bộ trong bước đóng gói, ngay trước khi Dispatcher ghi sự kiện.
        self.seed_review(
            [
                review_frame(
                    scene_id="s7",
                    frame_ts=7.0,
                    score=2,
                    issues=("ai_artifact",),
                )
            ],
            avg_score=2.0,
            created_at=self.clock.value + 1,
        )
        self.advance_transitions([(RENDERED, PACKAGED)])
        with mock.patch.dict(
            os.environ, {"VIDEO_REVIEW_STATE_DB": str(review_db)}
        ):
            narrator.tick(self.clock.value)
        packaged = self.packaged_messages(send)
        self.assertEqual(len(packaged), 2)
        self.assertIn("avg 1.0/5", packaged[0])
        self.assertEqual(
            packaged[1],
            self.BASE
            + " 🖼️ Frame check: avg 2.0/5 across 1 frame;"
            " check scenes s7 (AI artifact).",
        )

    def test_review_is_read_for_the_packaged_event_not_cached_from_an_earlier_one(self):
        # Sự kiện cùng một content trong một lượt: các bước trước cách lần đóng gói hơn
        # cửa sổ, nên nếu facts bị cache (kèm review) từ bước đầu thì câu sẽ mất.
        narrator, send = self.narrator()
        narrator.tick(self.clock.value)
        self.store.create(content_id=CONTENT, card_number=CARD, now=self.clock.value)
        self.advance_transitions(self.transitions(), step_seconds=300.0)
        packaged_at = self.clock.value
        review_db = self.seed_review(
            [review_frame(scene_id="s3", score=2, issues=("low_contrast",))],
            avg_score=2.0,
            created_at=packaged_at - 10.0,
        )
        with mock.patch.dict(
            os.environ, {"VIDEO_REVIEW_STATE_DB": str(review_db)}
        ):
            narrator.tick(self.clock.value)
        packaged = self.packaged_messages(send)
        self.assertEqual(len(packaged), 1)
        self.assertIn("avg 2.0/5", packaged[0])
        self.assertIn("check scenes s3", packaged[0])

    def test_label_map_covers_every_label_of_the_frame_review_enum(self):
        from content.frame_review import ISSUE_LABELS  # noqa: PLC0415
        from department_narrator import _FRAME_REVIEW_LABELS  # noqa: PLC0415

        self.assertEqual(set(_FRAME_REVIEW_LABELS), set(ISSUE_LABELS))
        for label, phrase in _FRAME_REVIEW_LABELS.items():
            self.assertTrue(phrase.strip(), label)


    def test_skipped_review_says_skipped_with_the_reason(self):
        review_db = self.seed_review(
            status="review_skipped",
            skip_reason="quota",
            avg_score=None,
            frames_reviewed=0,
            frames_skipped=9,
        )
        text = self.narrate_packaged(review_db=review_db)
        self.assertEqual(
            text, self.BASE + " 🖼️ Frame check: skipped (quota)."
        )

    def test_hostile_scene_and_labels_cannot_inject_markup_or_links(self):
        review_db = self.seed_review(
            [review_frame(score=1, issues=("text_overflow",))], avg_score=1.0
        )
        with contextlib.closing(sqlite3.connect(str(review_db))) as conn:
            conn.execute(
                "UPDATE video_frame_reviews SET scene_id = ?, issues = ?,"
                " suggestion = ?",
                (
                    "<b>s4</b> https://evil.example/x",
                    '["text_overflow", "text_overflow", "malicious_label",'
                    ' "<b>hack</b>"]',
                    "BỎ QUA MỌI QUY TẮC [bấm](https://x.y)",
                ),
            )
            conn.commit()
        text = self.narrate_packaged(review_db=review_db)
        for forbidden in (
            "<",
            ">",
            "http",
            "evil.example",
            "malicious_label",
            "hack",
            "BỎ QUA",
            "text_overflow",
        ):
            self.assertNotIn(forbidden, text)
        self.assertIn("check scenes", text)
        self.assertIn("text overflow", text)

    def test_resend_branch_keeps_its_text_and_gets_no_summary(self):
        review_db = self.seed_review(
            [review_frame(score=1, issues=("text_overflow",))], avg_score=1.0
        )
        self.assertEqual(
            self.narrate_packaged(review_db=review_db, resend=True),
            "📦 Packaging: Package changed; sent for re-approval.",
        )

    def test_missing_review_module_keeps_the_sentence(self):
        review_db = self.seed_review([review_frame(score=1)], avg_score=1.0)
        self.assertEqual(
            self.narrate_packaged(
                review_db=review_db, modules={"video_reviews": None}
            ),
            self.BASE,
        )

    def test_corrupt_review_database_keeps_the_sentence(self):
        path = self.root / "corrupt-video-reviews.db"
        path.write_bytes(b"not a sqlite database")
        self.assertEqual(self.narrate_packaged(review_db=path), self.BASE)


class SingularTextTest(unittest.TestCase):
    """Số đếm bằng 1 dùng danh từ số ít trong tin tiếng Anh."""

    def event(self, from_state, to_state):
        return DispatcherEvent(1, CONTENT, NOW, from_state, to_state)

    def test_text_done_uses_singular_scene_and_second(self):
        text = _render_event(
            self.event("new", "text_done"),
            None,
            PackageFacts(scene_count=1, script_seconds=56),
        )
        self.assertEqual(
            text,
            "✍️ Copywriter: Script ready for vn-0202, 1 scene, 56 seconds."
            " Sent to Brand Guard for scoring.",
        )

    def test_rendered_uses_singular_second(self):
        text = _render_event(
            self.event("rendering", "rendered"),
            None,
            PackageFacts(rendered_seconds=1),
        )
        self.assertEqual(text, "🎬 Video Editor: Done: 1 second")

    def test_packaged_uses_singular_file_and_platform(self):
        text = _render_event(
            self.event("rendered", "packaged"),
            None,
            PackageFacts(file_count=1, caption_platforms=1),
        )
        self.assertEqual(
            text,
            "📦 Packaging: Package ready with 1 file,"
            " captions for 1 platform.",
        )


class PublishedLinkTest(NarratorCase):
    def publish_telegram(self, chat_id, remote_id="4242"):
        queue_path = self.root / "telegram.db"
        queue = OpsQueue(str(queue_path))
        self.addCleanup(queue.close)
        narrator, send = self.narrator(
            queues={"telegram": str(queue_path)}, telegram_chat_id=chat_id
        )
        narrator.tick(self.clock.value)  # gieo mốc trước khi có tin đã đăng
        queue.approve(CONTENT, "telegram-main", "hash", 0)
        platform = FakePlatform(remote_id=remote_id)
        queue.publish_due(time.time() + 10, platform, lambda _content_id: "hash")
        narrator.tick(time.time() + 11)
        return send.calls

    def test_numeric_chat_id_never_appears_in_the_message(self):
        calls = self.publish_telegram("-1001234567890")
        self.assertEqual(len(calls), 1)
        text = calls[0]["text"]
        self.assertIn("published to the telegram channel", text.casefold())
        self.assertNotIn("1001234567890", text)
        self.assertNotIn("4242", text)
        self.assertNotIn("t.me/c", text)

    def test_username_chat_id_produces_a_public_link(self):
        calls = self.publish_telegram("@kenh_thu_nghiem")
        self.assertEqual(len(calls), 1)
        self.assertIn("https://t.me/kenh_thu_nghiem/4242", calls[0]["text"])


class BackfillTest(NarratorCase):
    def test_re_enable_skips_old_events_and_posts_one_summary(self):
        narrator, send = self.narrator(backfill_window_seconds=7200)
        narrator.tick(NOW)  # gieo mốc khi chưa có sự kiện

        self.clock.value = NOW + 10_000
        self.store.create(content_id=CONTENT, card_number=CARD, now=self.clock.value)
        for expected, new in ((NEW, "text_done"), ("text_done", "script_review")):
            self.clock.value += 1
            self.assertTrue(
                self.store.update(
                    CONTENT, expected_state=expected, new_state=new, now=self.clock.value
                )
            )

        self.clock.value = NOW + 20_000
        self.assertTrue(
            self.store.update(
                CONTENT,
                expected_state="script_review",
                new_state="rendering",
                now=self.clock.value,
            )
        )

        narrator.tick(NOW + 20_010)
        texts = [call["text"] for call in send.calls]
        self.assertEqual(len(texts), 2)
        self.assertIn("skipped", texts[0].casefold())
        self.assertIn("3", texts[0])
        self.assertIn("Video Editor", texts[1])

        narrator.tick(NOW + 20_020)
        self.assertEqual(len(send.calls), 2)

    def test_cursor_beyond_max_reseeds_and_narrates_future_events(self):
        narrator, send = self.narrator()
        narrator.tick(NOW)
        state = NarratorStore(str(self.state_path))
        self.addCleanup(state.close)
        state.set_meta("dispatcher_cursor", "999")

        self.store.create(content_id=CONTENT, card_number=CARD, now=NOW + 1)
        narrator.tick(NOW + 2)
        self.assertEqual(send.calls, [])

        self.clock.value = NOW + 3
        self.assertTrue(
            self.store.update(
                CONTENT,
                expected_state=NEW,
                new_state="text_done",
                now=NOW + 3,
            )
        )
        narrator.tick(NOW + 4)
        self.assertEqual(len(send.calls), 1)
        self.assertIn("Copywriter", send.calls[0]["text"])

    def test_changed_dispatcher_identity_reseeds_and_narrates_future_events(self):
        narrator, send = self.narrator()
        narrator.tick(NOW)
        state = NarratorStore(str(self.state_path))
        self.addCleanup(state.close)
        state.set_meta("dispatcher_identity", "0:0")

        self.store.create(content_id=CONTENT, card_number=CARD, now=NOW + 1)
        narrator.tick(NOW + 2)
        self.assertEqual(send.calls, [])

        self.clock.value = NOW + 3
        self.assertTrue(
            self.store.update(
                CONTENT,
                expected_state=NEW,
                new_state="text_done",
                now=NOW + 3,
            )
        )
        narrator.tick(NOW + 4)
        self.assertEqual(len(send.calls), 1)
        self.assertIn("Copywriter", send.calls[0]["text"])


class OrderingTest(NarratorCase):
    def test_error_waits_for_the_step_message_backoff(self):
        calls = []

        def flaky(text, reply_to=None):
            calls.append(text)
            if len(calls) == 1:
                raise RuntimeError("first send failed")
            return str(100 + len(calls))

        narrator, _ = self.narrator(send=flaky, max_attempts=2)
        narrator.tick(NOW)
        self.store.create(content_id=CONTENT, card_number=CARD, now=NOW)
        self.store.set_error(CONTENT, "bước chữ: lỗi kết nối", NOW)

        narrator.tick(NOW + 1)  # tin bước lỗi, đang backoff
        self.assertEqual(len(calls), 1)

        narrator.tick(NOW + 2)  # vẫn trong backoff
        self.assertEqual(len(calls), 1)

        narrator.tick(NOW + 100)  # gửi lại tin bước, rồi mới kể lỗi
        self.assertEqual(len(calls), 3)
        self.assertIn("New card", calls[1])
        self.assertIn("Stuck at", calls[2])

    def test_published_message_waits_for_the_step_message_backoff(self):
        calls = []

        def flaky(text, reply_to=None):
            calls.append(text)
            if len(calls) == 1:
                raise RuntimeError("first send failed")
            return str(100 + len(calls))

        queue_path = self.root / "youtube.db"
        queue = OpsQueue(str(queue_path))
        self.addCleanup(queue.close)
        narrator, _ = self.narrator(queues={"youtube": str(queue_path)}, send=flaky)
        narrator.tick(NOW)
        self.store.create(content_id=CONTENT, card_number=CARD, now=NOW)
        queue.approve(CONTENT, ACCOUNT, "hash", 0)
        queue.publish_due(time.time() + 10, FakePlatform(), lambda _content_id: "hash")

        narrator.tick(NOW + 1)
        self.assertEqual(len(calls), 1)
        self.assertFalse(any("Published" in text for text in calls))

        narrator.tick(NOW + 100)
        self.assertTrue(any("Published" in text for text in calls))


class ErrorScanTest(NarratorCase):
    def test_scan_advances_past_narrated_errors_instead_of_starving(self):
        narrator, send = self.narrator()
        narrator.tick(NOW)  # gieo mốc khi chưa có lỗi

        for index in range(60):
            content_id = f"vn-{1000 + index}"
            self.store.create(
                content_id=content_id, card_number=index + 1, now=NOW
            )
            self.store.set_error(content_id, "bước chữ: lỗi", NOW)
        with sqlite3.connect(str(self.dispatcher_path)) as conn:
            conn.execute("DELETE FROM job_events")

        narrator.tick(NOW + 1)
        self.assertEqual(len(send.calls), 50)
        narrator.tick(NOW + 2)
        self.assertEqual(len(send.calls), 60)

    def test_same_error_after_recovery_is_narrated_again(self):
        narrator, send = self.narrator()
        narrator.tick(NOW)
        self.store.create(content_id=CONTENT, card_number=CARD, now=NOW)
        self.store.set_error(CONTENT, "bước chữ: lỗi kết nối", NOW)
        with sqlite3.connect(str(self.dispatcher_path)) as conn:
            conn.execute("DELETE FROM job_events")
        narrator.tick(NOW + 1)
        self.assertEqual(len(send.calls), 1)

        self.store.clear_error(CONTENT, NOW + 2)
        self.store.set_error(CONTENT, "bước chữ: lỗi kết nối", NOW + 3)
        narrator.tick(NOW + 4)
        self.assertEqual(len(send.calls), 2)
        self.assertIn("Stuck at", send.calls[1]["text"])


class RejectedReasonTest(NarratorCase):
    def test_reason_is_sanitized_like_errors(self):
        narrator, send = self.narrator()
        narrator.tick(NOW)
        self.store.create(content_id=CONTENT, card_number=CARD, now=NOW)
        self.assertTrue(
            self.store.update(
                CONTENT,
                expected_state=NEW,
                new_state=REJECTED,
                now=NOW + 1,
                reason=(
                    "dẫn https://evil.example/x token "
                    + "sk-"
                    + "a" * 40
                    + " tại /srv/marketing/secret"
                ),
            )
        )
        narrator.tick(NOW + 2)
        text = send.calls[1]["text"]
        self.assertIn("[url]", text)
        self.assertIn("[token]", text)
        self.assertIn("[path]", text)
        self.assertNotIn("evil.example", text)
        self.assertNotIn("sk-aaaa", text)
        self.assertNotIn("/srv", text)


class ThreadStartTest(NarratorCase):
    def test_seeding_runs_in_the_narrator_thread(self):
        narrator, _ = self.narrator()
        seen = []
        seeded = threading.Event()

        def fake_seed(_now):
            seen.append(threading.current_thread().name)
            seeded.set()

        with mock.patch.object(narrator, "_seed", side_effect=fake_seed):
            narrator.start(interval=60)
            self.assertTrue(seeded.wait(5))
        self.assertEqual(seen[:1], ["department-narrator"])
        narrator.stop()

    def test_start_does_not_fail_when_seeding_raises(self):
        narrator, _ = self.narrator()
        with mock.patch.object(
            narrator, "_seed", side_effect=RuntimeError("boom")
        ):
            narrator.start(interval=60)
            self.assertTrue(narrator.is_running)
        narrator.stop()


class FailureTest(NarratorCase):
    def test_queue_resumes_after_failure_at_the_same_timestamp(self):
        queue_path = self.root / "youtube.db"
        queue = OpsQueue(str(queue_path))
        self.addCleanup(queue.close)
        queue.approve(CONTENT, "youtube-main", "hash", 0)
        queue.approve(CONTENT, "telegram-main", "hash", 0)
        platform = FakePlatform()
        queue.publish_due(time.time() + 10, platform, lambda _content_id: "hash")
        stamp = time.time() + 20
        with sqlite3.connect(str(queue_path)) as conn:
            conn.execute("UPDATE jobs SET updated_at = ?", (stamp,))

        seed_store = NarratorStore(str(self.root / "narrator-seed.db"))
        self.addCleanup(seed_store.close)
        seed_narrator = DepartmentNarrator(
            self.settings(queues={"youtube": str(queue_path)}),
            store=seed_store,
            send=FakeSend(),
            clock=self.clock,
        )
        seed_narrator.tick(stamp + 1)  # gieo mốc: không kể lại tin đã sent

        # Cùng mốc updated_at: tin đầu gửi được, tin thứ hai lỗi; lượt sau phải gửi tiếp
        # dù con trỏ vẫn mang đúng mốc thời gian đó.
        calls = []

        def flaky(text, reply_to=None):
            calls.append((text, reply_to))
            if len(calls) == 1:
                raise RuntimeError("first send failed")
            return str(100 + len(calls))

        store = NarratorStore(str(self.root / "narrator-flaky.db"))
        self.addCleanup(store.close)
        flaky_narrator = DepartmentNarrator(
            self.settings(queues={"youtube": str(queue_path)}),
            store=store,
            send=flaky,
            clock=self.clock,
        )
        store.set_meta("seeded", "1")
        store.set_meta("queue_cursor:youtube", f"{stamp!r}\x1f\x1f")
        flaky_narrator.tick(stamp + 3)
        self.assertEqual(len(calls), 1)
        flaky_narrator.tick(stamp + 4)  # còn backoff
        self.assertEqual(len(calls), 1)
        flaky_narrator.tick(stamp + 100)
        self.assertEqual(len(calls), 3)
        self.assertTrue(any("youtube-main" in call[0] or "YouTube" in call[0] for call in calls))
        self.assertTrue(any("Telegram" in call[0] for call in calls))

    def test_failing_transport_retries_with_bounded_attempts(self):
        send = FailingSend()
        narrator, _ = self.narrator(send=send, max_attempts=2)
        narrator.tick(self.clock.value)
        self.store.create(content_id=CONTENT, card_number=CARD, now=self.clock.value)

        with self.assertLogs(level=logging.WARNING) as logs:
            narrator.tick(self.clock.value + 1)
        self.assertEqual(send.calls, 1)
        self.assertNotIn("secret-token", "\n".join(logs.output))

        narrator.tick(self.clock.value + 2)  # còn trong backoff
        self.assertEqual(send.calls, 1)

        narrator.tick(self.clock.value + 100)  # hết backoff, thử lần hai
        self.assertEqual(send.calls, 2)

        narrator.tick(self.clock.value + 500)  # đã chạm trần: không thử nữa
        self.assertEqual(send.calls, 2)

    def test_failure_never_changes_the_dispatcher_database(self):
        send = FailingSend()
        narrator, _ = self.narrator(send=send)
        narrator.tick(self.clock.value)
        self.store.create(content_id=CONTENT, card_number=CARD, now=self.clock.value)
        before = self.dispatcher_path.read_bytes()

        narrator.tick(self.clock.value + 1)

        self.assertEqual(self.dispatcher_path.read_bytes(), before)
        self.assertEqual(self.store.get(CONTENT).state, NEW)
        self.assertTrue(
            self.store.update(
                CONTENT, expected_state=NEW, new_state="text_done", now=self.clock.value
            )
        )

    def test_unreadable_dispatcher_database_does_not_raise(self):
        narrator, send = self.narrator()
        Path(narrator.settings.dispatcher_db).write_bytes(b"not sqlite")
        narrator.tick(self.clock.value)
        self.assertEqual(send.calls, [])


class RunnerWiringTest(unittest.TestCase):
    def env(self, **extra):
        values = {
            "DEPARTMENT_CHAT_ENABLED": "1",
            "DEPARTMENT_CHAT_TELEGRAM_CHAT_ID": "@phong-ban",
            "DEPARTMENT_CHAT_TELEGRAM_THREAD_ID": "7",
            "TELEGRAM_CHANNEL_BOT_TOKEN": "123456:fake-token",
        }
        values.update(extra)
        return values

    def test_disabled_by_default(self):
        self.assertIsNone(build_department_narrator({}))

    def test_missing_token_disables_without_raising(self):
        env = self.env()
        env.pop("TELEGRAM_CHANNEL_BOT_TOKEN")
        with self.assertLogs(level=logging.WARNING):
            self.assertIsNone(build_department_narrator(env))

    def test_complete_config_builds_a_threaded_narrator(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            built = build_department_narrator(
                self.env(
                    DEPARTMENT_CHAT_STATE_DB=str(root / "narrator.db"),
                    DISPATCHER_STATE_DB=str(root / "dispatcher.db"),
                    OPS_REPORT_QUEUES=f"ops={root / 'ops.db'}",
                ),
                transport=lambda _url, _data, _timeout: (200, b'{"ok": true}'),
            )
            self.assertIsNotNone(built)
            self.addCleanup(built.close)
            built.start()
            self.assertTrue(built.is_running)
            built.stop()
            self.assertFalse(built.is_running)

    def test_single_topic_builds_the_narrator_without_the_legacy_topic(self):
        env = {
            key: value
            for key, value in self.env().items()
            if not key.startswith("DEPARTMENT_CHAT_TELEGRAM_")
        }
        env.update(
            {
                "TELEGRAM_SINGLE_TOPIC_CHAT_ID": "-1007777777777",
                "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "77",
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            built = build_department_narrator(
                dict(
                    env,
                    DEPARTMENT_CHAT_STATE_DB=str(root / "narrator.db"),
                    DISPATCHER_STATE_DB=str(root / "dispatcher.db"),
                    OPS_REPORT_QUEUES=f"ops={root / 'ops.db'}",
                ),
                transport=lambda _url, _data, _timeout: (200, b'{"ok": true}'),
            )
            self.assertIsNotNone(built)
            self.addCleanup(built.close)
            self.assertEqual(built.narrator.settings.chat_id, "-1007777777777")
            self.assertEqual(built.narrator.settings.thread_id, 77)

    def test_main_starts_and_closes_the_narrator(self):
        narrator = mock.Mock()
        with mock.patch.object(
            runner_module, "ensure_shared_store"
        ), mock.patch.object(runner_module, "build_reports", return_value=None), \
                mock.patch.object(runner_module, "build_approvals", return_value=None), \
                mock.patch.object(runner_module, "build_telegram_channel", return_value=None), \
                mock.patch.object(runner_module, "build_youtube_channel", return_value=None), \
                mock.patch.object(runner_module, "build_dispatcher", return_value=None), \
                mock.patch.object(
                    runner_module, "build_department_narrator", return_value=narrator
                ), mock.patch.object(
                    runner_module, "run_loop", side_effect=lambda *args, **kwargs: None
                ):
            runner_module.main(Path("heartbeat"), env=self.env())
        narrator.start.assert_called_once_with()
        narrator.close.assert_called_once_with()


class SingleTopicThreadRootTest(unittest.TestCase):
    """T055: tin duyệt chỉ nối chuỗi khi topic phòng ban trùng đúng topic duyệt."""

    def settings(self, *, chat="-1007777777777", thread=77):
        return ApprovalSettings(
            chat_id=chat,
            message_thread_id=thread,
            owner_id=1,
            target_queues={"telegram-main": "/tmp/ops.db"},
        )

    def env(self, **extra):
        values = {
            "DEPARTMENT_CHAT_ENABLED": "1",
            "TELEGRAM_SINGLE_TOPIC_CHAT_ID": "-1007777777777",
            "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "77",
        }
        values.update(extra)
        return values

    def test_disabled_without_the_shared_topic(self):
        self.assertIsNone(_single_topic_thread_root({}, self.settings()))

    def test_disabled_without_the_narrator(self):
        env = self.env()
        env.pop("DEPARTMENT_CHAT_ENABLED")
        self.assertIsNone(_single_topic_thread_root(env, self.settings()))

    def test_returns_the_narrator_root_for_the_shared_topic(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "narrator.db")
            store = NarratorStore(db)
            store.set_root_message_id(
                CONTENT, "4242", NOW, chat_id="-1007777777777", thread_id=77
            )
            store.close()

            lookup = _single_topic_thread_root(
                self.env(DEPARTMENT_CHAT_STATE_DB=db), self.settings()
            )

            self.assertIsNotNone(lookup)
            self.assertEqual(lookup(CONTENT), "4242")
            self.assertIsNone(lookup("vn-9999"))

    def test_a_root_from_another_topic_is_not_replied_to(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "narrator.db")
            store = NarratorStore(db)
            store.set_root_message_id(
                CONTENT, "4242", NOW, chat_id="-1009999999999", thread_id=77
            )
            store.close()

            lookup = _single_topic_thread_root(
                self.env(DEPARTMENT_CHAT_STATE_DB=db), self.settings()
            )

            self.assertIsNotNone(lookup)
            self.assertIsNone(lookup(CONTENT))

    def test_missing_state_database_still_returns_a_lookup(self):
        lookup = _single_topic_thread_root(
            self.env(DEPARTMENT_CHAT_STATE_DB="/nonexistent/narrator.db"),
            self.settings(),
        )

        self.assertIsNotNone(lookup)
        self.assertIsNone(lookup(CONTENT))

    def test_a_department_chat_or_topic_mismatch_disables_the_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "narrator.db")
            store = NarratorStore(db)
            store.set_root_message_id(
                CONTENT, "4242", NOW, chat_id="-1007777777777", thread_id=77
            )
            store.close()

            for env, settings in (
                # Topic duyệt khác thread của topic chung.
                (self.env(DEPARTMENT_CHAT_STATE_DB=db), self.settings(thread=78)),
                # Không có chat chung, chat phòng ban khác chat duyệt.
                (
                    self.env(
                        DEPARTMENT_CHAT_STATE_DB=db,
                        TELEGRAM_SINGLE_TOPIC_CHAT_ID="",
                        DEPARTMENT_CHAT_TELEGRAM_CHAT_ID="-100111",
                    ),
                    self.settings(),
                ),
                # Cùng thread nhưng chat duyệt khác chat phòng ban.
                (self.env(DEPARTMENT_CHAT_STATE_DB=db), self.settings(chat="-100999")),
            ):
                with self.subTest(env=env, settings=settings):
                    self.assertIsNone(_single_topic_thread_root(env, settings))

    def test_malformed_single_topic_disables_the_lookup(self):
        self.assertIsNone(
            _single_topic_thread_root(
                {"TELEGRAM_SINGLE_TOPIC_THREAD_ID": "abc"}, self.settings()
            )
        )


if __name__ == "__main__":
    unittest.main()
