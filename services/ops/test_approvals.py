"""Kiểm thử nút ✅ Duyệt trên Telegram (T021).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Mọi thứ chạy cục bộ với transport giả và SQLite tạm; không có mạng, không có token thật.
"""
import hashlib
import json
import logging
import pathlib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import package  # noqa: E402
from approvals import (  # noqa: E402
    ACTION_APPROVE,
    ACTION_REJECT,
    MAX_CALLBACK_BYTES,
    ApprovalService,
    ApprovalSettings,
    ApprovalStore,
    approval_settings_from_env,
    callback_data,
    parse_callback_data,
)
from ops_queue import OpsQueue, State  # noqa: E402

TOKEN = "123456:fake-token-for-test"
CHAT_ID = "-1001234567890"
THREAD_ID = 42
OWNER = 111
STRANGER = 424242
CONTENT_ID = "vn-0001"
NOW = 1_800_000_000.0


class FakeTelegram:
    """Transport giả: ghi lời gọi, trả update theo offset như ``getUpdates``."""

    def __init__(self, updates=None):
        self.updates = list(updates or [])
        self.calls = []
        self.answers = []
        self._message_id = 100

    def __call__(self, url, data, timeout):
        method = url.rsplit("/", 1)[-1]
        body = json.loads(data.decode("utf-8"))
        self.calls.append({"method": method, "url": url, "body": body, "timeout": timeout})
        if method == "getUpdates":
            offset = body.get("offset", 0)
            result = [u for u in self.updates if u["update_id"] >= offset]
            return 200, json.dumps({"ok": True, "result": result}).encode("utf-8")
        if method == "sendMessage":
            self._message_id += 1
            return 200, json.dumps(
                {"ok": True, "result": {"message_id": self._message_id}}
            ).encode("utf-8")
        if method == "answerCallbackQuery":
            self.answers.append(body)
            return 200, json.dumps({"ok": True, "result": True}).encode("utf-8")
        return 200, json.dumps({"ok": True, "result": {}}).encode("utf-8")

    def bodies(self, method):
        return [call["body"] for call in self.calls if call["method"] == method]


class FakePlatform:
    def __init__(self):
        self.published = []

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        self.published.append((key, payload))
        return f"remote-{len(self.published)}"


def callback_update(
    update_id,
    data,
    *,
    from_id=OWNER,
    chat_id=CHAT_ID,
    message_id=7,
    thread_id=THREAD_ID,
):
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"callback-{update_id}",
            "from": {"id": from_id},
            "data": data,
            "message": {
                "message_id": int(message_id),
                "chat": {"id": int(chat_id)},
                "message_thread_id": thread_id,
            },
        },
    }


def write_package(root, *, content_id=CONTENT_ID, text="xin chào", targets=None):
    directory = pathlib.Path(root) / content_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "caption.txt").write_text(text, encoding="utf-8")
    digest = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    package.write_manifest(
        root,
        content_id,
        {
            "version": 1,
            "content_id": content_id,
            "channel": content_id.partition("-")[0],
            "format": "short",
            "state": "packaged",
            "files": {"caption.txt": digest},
            "ai_disclosure": {"synthetic_voice": False, "synthetic_images": False},
            "brand_guard": {"score": 4, "passed": True},
            "targets": list(targets or ("telegram-main", "telegram-channel")),
            "package_hash": "",
        },
    )
    return directory


class ApprovalFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()
        self.fake = FakeTelegram()
        self.queue = OpsQueue(str(pathlib.Path(self.tmp.name) / "ops.db"))
        self.addCleanup(self.queue.close)
        self.store = ApprovalStore(str(pathlib.Path(self.tmp.name) / "approvals.db"))
        self.addCleanup(self.store.close)
        self.settings = ApprovalSettings(
            chat_id=CHAT_ID,
            message_thread_id=THREAD_ID,
            owner_id=OWNER,
            state_db=str(pathlib.Path(self.tmp.name) / "approvals.db"),
            queue_db=str(pathlib.Path(self.tmp.name) / "ops.db"),
        )
        self.service = ApprovalService(
            self.settings,
            self.store,
            self.queue,
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: NOW,
        )

    def buttons(self):
        bodies = self.fake.bodies("sendMessage")
        self.assertTrue(bodies)
        return bodies[-1]["reply_markup"]["inline_keyboard"][0]

    def approve_data(self, request):
        return callback_data(ACTION_APPROVE, request.kind, request.short_id)

    def reject_data(self, request):
        return callback_data(ACTION_REJECT, request.kind, request.short_id)

    def press(
        self,
        request,
        *,
        action=ACTION_APPROVE,
        update_id=1,
        message_id=None,
        thread_id=None,
        **kwargs,
    ):
        data = (
            self.approve_data(request)
            if action == ACTION_APPROVE
            else self.reject_data(request)
        )
        if message_id is None:
            message_id = request.message_id
        if thread_id is None:
            thread_id = THREAD_ID
        self.fake.updates.append(
            callback_update(
                update_id,
                data,
                message_id=message_id,
                thread_id=thread_id,
                **kwargs,
            )
        )
        return self.service.tick(NOW)

    def test_post_request_does_not_enqueue_and_uses_the_duyet_topic(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        self.assertEqual(self.queue.list_jobs(), [])
        body = self.fake.bodies("sendMessage")[0]
        self.assertEqual(body["chat_id"], CHAT_ID)
        self.assertEqual(body["message_thread_id"], THREAD_ID)
        self.assertIn(CONTENT_ID, body["text"])
        approve, reject = self.buttons()
        self.assertEqual(approve["text"], "✅ Duyệt")
        self.assertEqual(reject["text"], "❌ Từ chối")
        self.assertEqual(approve["callback_data"], f"approve:package:{request.short_id}")
        for button in (approve, reject):
            self.assertLessEqual(len(button["callback_data"].encode("utf-8")), MAX_CALLBACK_BYTES)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")

    def test_owner_approves_and_enqueues_each_target_with_press_time_hash(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        outcomes = self.press(request)

        self.assertTrue(outcomes[0].authorized)
        self.assertEqual(outcomes[0].accounts, ("telegram-main", "telegram-channel"))
        jobs = self.queue.list_jobs()
        self.assertEqual(len(jobs), 2)
        expected_hash = package.current_hash_of(CONTENT_ID, str(self.root))
        for job in jobs:
            self.assertEqual(job.state, State.QUEUED)
            self.assertEqual(job.approved_hash, expected_hash)
        self.assertEqual(self.store.get_request(request.short_id).state, "approved")
        self.assertIn("Đã duyệt", self.fake.answers[-1]["text"])

    def test_second_owner_press_keeps_one_job_per_target(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        self.press(request, update_id=1)
        self.press(request, update_id=2)

        self.assertEqual(len(self.queue.list_jobs()), 2)
        self.assertEqual(self.store.get_request(request.short_id).state, "approved")

    def test_stranger_press_is_refused_without_jobs_or_enqueue(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        with self.assertLogs(level=logging.WARNING) as logs:
            outcomes = self.press(request, from_id=STRANGER)

        self.assertFalse(outcomes[0].authorized)
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertIn("không có quyền", self.fake.answers[-1]["text"])
        self.assertIn(str(STRANGER), str(logs.output))
        self.assertNotIn(TOKEN, str(logs.output))
        self.assertEqual(self.fake.answers[-1]["callback_query_id"], "callback-1")

    def test_owner_press_from_other_chat_is_refused(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        outcomes = self.press(request, chat_id="-1009999999999")

        self.assertFalse(outcomes[0].authorized)
        self.assertEqual(self.queue.list_jobs(), [])

    def test_reject_records_decision_and_creates_no_job(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        self.press(request, action=ACTION_REJECT)

        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "rejected")
        self.assertIn("Đã từ chối", self.fake.answers[-1]["text"])

    def test_approve_after_reject_does_not_enqueue(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        self.press(request, action=ACTION_REJECT, update_id=1)
        self.press(request, action=ACTION_APPROVE, update_id=2)

        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "rejected")
        self.assertIn("đã bị từ chối", self.fake.answers[-1]["text"])

    def test_reject_after_approve_keeps_the_jobs(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        self.press(request, update_id=1)
        self.press(request, action=ACTION_REJECT, update_id=2)

        self.assertEqual(len(self.queue.list_jobs()), 2)
        self.assertEqual(self.store.get_request(request.short_id).state, "approved")

    def test_unknown_short_id_does_not_enqueue_or_crash(self):
        write_package(self.root)
        update = callback_update(1, "approve:package:abcdefgh")
        self.fake.updates.append(update)

        outcomes = self.service.tick(NOW)

        self.assertTrue(outcomes[0].authorized)
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn("không còn hiệu lực", self.fake.answers[-1]["text"])

    def test_callback_from_wrong_thread_is_refused(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        outcomes = self.press(request, thread_id=THREAD_ID + 1)

        self.assertTrue(outcomes[0].authorized)
        self.assertIsNone(outcomes[0].action)
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertIn("không hợp lệ", self.fake.answers[-1]["text"])

    def test_short_id_pressed_on_a_different_message_is_refused(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        outcomes = self.press(request, message_id=int(request.message_id) + 1)

        self.assertTrue(outcomes[0].authorized)
        self.assertIsNone(outcomes[0].action)
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertIn("không hợp lệ", self.fake.answers[-1]["text"])

    def test_package_change_between_request_and_press_is_refused(self):
        write_package(self.root, text="bản đầu")
        request = self.service.post_request(CONTENT_ID)
        write_package(self.root, text="bản đã sửa trước khi bấm")

        outcomes = self.press(request)

        self.assertTrue(outcomes[0].authorized)
        self.assertEqual(outcomes[0].accounts, ())
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertIn("yêu cầu duyệt mới", self.fake.answers[-1]["text"])

    def test_unchanged_package_queues_the_hash_from_the_request(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        expected_hash = package.current_hash_of(CONTENT_ID, str(self.root))

        self.assertEqual(request.package_hash, expected_hash)
        self.press(request)

        jobs = self.queue.list_jobs()
        self.assertEqual(len(jobs), 2)
        for job in jobs:
            self.assertEqual(job.approved_hash, expected_hash)

    def test_second_press_after_change_keeps_the_queued_hash(self):
        write_package(self.root, text="bản được duyệt")
        request = self.service.post_request(CONTENT_ID)
        posted_hash = request.package_hash
        self.assertIsNotNone(posted_hash)
        self.press(request, update_id=1)
        write_package(self.root, text="bản bị đổi sau khi duyệt")

        outcomes = self.press(request, update_id=2)

        self.assertEqual(outcomes[0].accounts, ())
        self.assertEqual(len(self.queue.list_jobs()), 2)
        for job in self.queue.list_jobs():
            self.assertEqual(job.approved_hash, posted_hash)
        self.assertIn("yêu cầu duyệt mới", self.fake.answers[-1]["text"])

    def test_package_change_after_approval_blocks_publish_via_hash_mismatch(self):
        write_package(self.root, text="bản được duyệt")
        request = self.service.post_request(CONTENT_ID)
        self.press(request)
        write_package(self.root, text="bản bị đổi sau khi duyệt")
        platform = FakePlatform()

        processed = self.queue.publish_due(
            NOW, platform, lambda content_id: package.current_hash_of(content_id, str(self.root))
        )

        self.assertEqual(platform.published, [])
        self.assertTrue(processed)
        for job in self.queue.list_jobs():
            self.assertEqual(job.state, State.FAILED)
            self.assertIn("Hash nội dung không khớp", job.last_error)

    def test_restart_does_not_reprocess_an_old_update(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.press(request, update_id=10)
        self.assertEqual(len(self.queue.list_jobs()), 2)
        self.assertEqual(self.store.offset(), 11)

        self.service.close()
        self.queue.close()
        second_fake = FakeTelegram(self.fake.updates)
        second_queue = OpsQueue(self.settings.queue_db)
        second_store = ApprovalStore(self.settings.state_db)
        self.addCleanup(second_queue.close)
        self.addCleanup(second_store.close)
        second_service = ApprovalService(
            self.settings,
            second_store,
            second_queue,
            bot_token=TOKEN,
            transport=second_fake,
            packages_root=str(self.root),
            clock=lambda: NOW,
        )

        outcomes = second_service.tick(NOW)

        self.assertEqual(outcomes, [])
        self.assertEqual(second_fake.answers, [])
        self.assertEqual(second_fake.bodies("getUpdates")[0]["offset"], 11)
        self.assertEqual(len(second_queue.list_jobs()), 2)


class ApprovalStoreMigrationTest(unittest.TestCase):
    def test_old_database_gets_package_hash_column(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "approvals.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE approval_requests (
                short_id    TEXT PRIMARY KEY,
                kind        TEXT NOT NULL,
                content_id  TEXT NOT NULL,
                state       TEXT NOT NULL,
                message_id  TEXT,
                created_at  REAL NOT NULL,
                decided_at  REAL,
                decided_by  INTEGER
            );
            CREATE TABLE approval_meta (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO approval_requests"
            " (short_id, kind, content_id, state, created_at)"
            " VALUES ('abcdefgh', 'package', 'vn-0001', 'pending', 1.0)"
        )
        conn.commit()
        conn.close()

        store = ApprovalStore(str(path))
        self.addCleanup(store.close)

        request = store.get_request("abcdefgh")
        self.assertIsNotNone(request)
        self.assertIsNone(request.package_hash)


class SettingsTest(unittest.TestCase):
    def test_disabled_by_default(self):
        self.assertIsNone(approval_settings_from_env({}))
        self.assertIsNone(approval_settings_from_env({"APPROVAL_ENABLED": "0"}))
        self.assertIsNone(approval_settings_from_env({"APPROVAL_ENABLED": ""}))

    def test_enabled_reads_required_values(self):
        settings = approval_settings_from_env(
            {
                "APPROVAL_ENABLED": "1",
                "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
                "APPROVAL_TELEGRAM_THREAD_ID": "42",
                "TELEGRAM_OWNER_ID": "111",
                "APPROVAL_STATE_DB": "/tmp/approvals.db",
                "APPROVAL_QUEUE_DB": "/tmp/ops.db",
            }
        )

        self.assertIsNotNone(settings)
        self.assertEqual(settings.chat_id, CHAT_ID)
        self.assertEqual(settings.message_thread_id, 42)
        self.assertEqual(settings.owner_id, 111)
        self.assertEqual(settings.state_db, "/tmp/approvals.db")
        self.assertEqual(settings.queue_db, "/tmp/ops.db")

    def test_enabled_without_required_values_fails_closed(self):
        base = {
            "APPROVAL_ENABLED": "1",
            "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
            "APPROVAL_TELEGRAM_THREAD_ID": "42",
            "TELEGRAM_OWNER_ID": "111",
        }
        for missing in (
            "APPROVAL_TELEGRAM_CHAT_ID",
            "APPROVAL_TELEGRAM_THREAD_ID",
            "TELEGRAM_OWNER_ID",
        ):
            env = dict(base)
            env.pop(missing)
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                approval_settings_from_env(env)

    def test_non_numeric_chat_id_fails_closed(self):
        with self.assertRaises(ValueError):
            approval_settings_from_env(
                {
                    "APPROVAL_ENABLED": "1",
                    "APPROVAL_TELEGRAM_CHAT_ID": "@nhom_duyet",
                    "APPROVAL_TELEGRAM_THREAD_ID": "42",
                    "TELEGRAM_OWNER_ID": "111",
                }
            )

    def test_callback_data_round_trip_and_limit(self):
        value = callback_data(ACTION_APPROVE, "package", "abcdefgh")

        self.assertEqual(parse_callback_data(value), (ACTION_APPROVE, "package", "abcdefgh"))
        self.assertLessEqual(len(value.encode("utf-8")), MAX_CALLBACK_BYTES)
        self.assertIsNone(parse_callback_data("approve:script:"))  # thiếu mã ngắn
        self.assertIsNone(parse_callback_data("x" * 65))
        with self.assertRaises(ValueError):
            callback_data("publish", "package", "abcdefgh")


if __name__ == "__main__":
    unittest.main()
