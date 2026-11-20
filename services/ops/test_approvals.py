"""Kiểm thử nút ✅ Duyệt trên Telegram (T021).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Mọi thứ chạy cục bộ với transport giả và SQLite tạm; không có mạng, không có token thật.
"""
import hashlib
import json
import logging
import multiprocessing
import os
import pathlib
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unicodedata
import unittest
from dataclasses import replace
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import approval_resend  # noqa: E402
import approvals  # noqa: E402
import package  # noqa: E402
from approvals import (  # noqa: E402
    ACTION_APPROVE,
    ACTION_CANCEL,
    ACTION_REJECT,
    KIND_PACKAGE,
    KIND_SCRIPT,
    MAX_CALLBACK_BYTES,
    MAX_UPDATES_PER_TICK,
    MAX_VIDEO_UPLOAD_TIMEOUT_SECONDS,
    MIN_VIDEO_UPLOAD_BYTES_PER_SECOND,
    OWN_BOT_ID_RETRY_SECONDS,
    RESENT_STATUS,
    ApprovalService,
    ApprovalSettings,
    ApprovalStore,
    DispatcherJobView,
    RequestJob,
    approval_settings_from_env,
    callback_data,
    parse_callback_data,
    parse_delegation_intent,
    video_upload_timeout,
    _missing_reply_target,
)
from ops_queue import (  # noqa: E402
    OpsQueue,
    PermanentError,
    State,
    TransientError,
)
from telegram_channel import MAX_TEXT_LENGTH, utf16_length  # noqa: E402

TOKEN = "123456:fake-token-for-test"
CHAT_ID = "-1001234567890"
THREAD_ID = 42
OWNER = 111
APPROVER = 222
SECOND_APPROVER = 333
STRANGER = 424242
BOT_ID = 999001
CONTENT_ID = "vn-0001"
SCRIPT_DIGEST = "sha256:" + "c" * 64
NOW = 1_800_000_000.0
SAIGON = ZoneInfo("Asia/Saigon")
REPLACED_STATUS = (
    "🔁 Yêu cầu này đã được thay bằng yêu cầu mới (gói vừa thay đổi);"
    " duyệt ở tin mới nhất."
)
REPLACED_RESEND_STATUS = (
    "🔁 Yêu cầu đã được gửi lại theo yêu cầu của Giám đốc;"
    " duyệt ở tin mới nhất."
)
INFO_REPLACED = REPLACED_STATUS


def parse_multipart(data):
    """Đọc body multipart/form-data do ``telegram_channel`` dựng; đủ cho test."""
    delimiter, rest = data.split(b"\r\n", 1)
    boundary = b"--" + delimiter[2:]
    fields, files = {}, {}
    for part in rest.split(boundary):
        part = part.lstrip(b"\r\n")
        if not part or part.startswith(b"--"):
            continue
        head, separator, payload = part.partition(b"\r\n\r\n")
        if not separator:
            continue
        if payload.endswith(b"\r\n"):
            payload = payload[:-2]
        text = head.decode("utf-8", "replace")
        name_match = re.search(r'name="([^"]*)"', text)
        if not name_match:
            continue
        name = name_match.group(1)
        filename_match = re.search(r'filename="([^"]*)"', text)
        if filename_match:
            content_type = re.search(r"Content-Type:\s*([^\r\n]+)", text)
            files[name] = {
                "filename": filename_match.group(1),
                "bytes": payload,
                "content_type": content_type.group(1).strip() if content_type else "",
            }
        else:
            fields[name] = payload.decode("utf-8")
    return fields, files


class FakeTelegram:
    """Transport giả: ghi lời gọi, trả update theo offset như ``getUpdates``.

    ``sendVideo`` đi qua multipart/form-data; test đọc lại đúng byte đã tải lên.
    ``failures`` ép một phương thức trả mã lỗi để kiểm nhánh lỗi.
    """

    def __init__(self, updates=None):
        self.updates = list(updates or [])
        self.calls = []
        self.answers = []
        self.failures = {}
        self.answered_at = None
        self.before_call = None
        self.sent_message_ids = {"sendMessage": [], "sendVideo": []}
        self._message_id = 100

    def __call__(self, url, data, timeout):
        method = url.rsplit("/", 1)[-1]
        if self.before_call is not None:
            self.before_call(method)
        call = {
            "method": method,
            "url": url,
            "timeout": timeout,
            "raw": data,
            "body": None,
            "files": {},
        }
        if data.startswith(b"--"):
            call["body"], call["files"] = parse_multipart(data)
        else:
            call["body"] = json.loads(data.decode("utf-8"))
        self.calls.append(call)
        body = call["body"]
        failure = self.failures.get(method)
        if failure is not None:
            return failure
        if method == "getUpdates":
            offset = body.get("offset", 0)
            result = [u for u in self.updates if u["update_id"] >= offset]
            limit = body.get("limit")
            if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
                result = result[:limit]
            return 200, json.dumps({"ok": True, "result": result}).encode("utf-8")
        if method == "getMe":
            return 200, json.dumps(
                {
                    "ok": True,
                    "result": {"id": BOT_ID, "username": "mkt_ops_test", "is_bot": True},
                }
            ).encode("utf-8")
        if method in ("sendMessage", "sendVideo"):
            self._message_id += 1
            self.sent_message_ids[method].append(self._message_id)
            return 200, json.dumps(
                {"ok": True, "result": {"message_id": self._message_id}}
            ).encode("utf-8")
        if method == "answerCallbackQuery":
            self.answers.append(body)
            self.answered_at = time.monotonic()
            return 200, json.dumps({"ok": True, "result": True}).encode("utf-8")
        return 200, json.dumps({"ok": True, "result": {}}).encode("utf-8")

    def bodies(self, method):
        return [call["body"] for call in self.calls if call["method"] == method]

    def video_calls(self):
        return [call for call in self.calls if call["method"] == "sendVideo"]


class ReplyRejectedTelegram(FakeTelegram):
    """Trả một phản hồi lỗi cố định cho mọi lần gọi ``method`` (mô phỏng 400/413/2xx lỗi)."""

    def __init__(
        self,
        *,
        method="sendMessage",
        status=400,
        description="Bad Request: message to be replied not found",
        raw=None,
        require_reply=True,
        updates=None,
    ):
        super().__init__(updates)
        self.reject_method = method
        self.status = status
        self.description = description
        self.raw = raw
        self.require_reply = require_reply
        self.rejections = 0
        self.attempts = []

    def __call__(self, url, data, timeout):
        name = url.rsplit("/", 1)[-1]
        has_reply = (
            b'"reply_parameters"' in data or b'name="reply_parameters"' in data
        )
        self.attempts.append((name, has_reply))
        if name == self.reject_method and (
            not self.require_reply or has_reply
        ):
            self.rejections += 1
            body = self.raw
            if body is None:
                body = json.dumps(
                    {"ok": False, "description": self.description}
                ).encode("utf-8")
            return self.status, body
        return super().__call__(url, data, timeout)


class FakePlatform:
    def __init__(self):
        self.published = []

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        self.published.append((key, payload))
        return f"remote-{len(self.published)}"


class NumericPlatform:
    """Nền tảng trả ``remote_id`` dạng số như Telegram Channel thật."""

    def __init__(self):
        self.published = []

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        self.published.append((key, payload))
        return str(1000 + len(self.published))


def callback_update(
    update_id,
    data,
    *,
    from_id=OWNER,
    username=None,
    first_name=None,
    chat_id=CHAT_ID,
    message_id=7,
    thread_id=THREAD_ID,
):
    sender = {"id": from_id}
    if username is not None:
        sender["username"] = username
    if first_name is not None:
        sender["first_name"] = first_name
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"callback-{update_id}",
            "from": sender,
            "data": data,
            "message": {
                "message_id": int(message_id),
                "chat": {"id": int(chat_id)},
                "message_thread_id": thread_id,
            },
        },
    }


def message_update(
    update_id,
    text,
    *,
    from_id=OWNER,
    chat_id=CHAT_ID,
    thread_id=THREAD_ID,
    message_id=None,
    is_bot=False,
    date=None,
    **extra,
):
    sender = {"id": from_id}
    if is_bot:
        sender["is_bot"] = True
    message = {
        "message_id": int(700 + update_id if message_id is None else message_id),
        "date": int(NOW if date is None else date),
        "text": text,
        "from": sender,
        "chat": {"id": int(chat_id)},
        "message_thread_id": thread_id,
    }
    message.update(extra)
    return {"update_id": update_id, "message": message}


DEFAULT_VIDEO = b"fake-video-bytes"
DEFAULT_CAPTIONS = {
    "captions/youtube.txt": "Caption YouTube mẫu",
    "captions/telegram.txt": "Caption Telegram mẫu",
    "captions/x.txt": "Caption X mẫu",
}


def digest_of(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return "sha256:" + hashlib.sha256(data).hexdigest()


def write_package(
    root,
    *,
    content_id=CONTENT_ID,
    text="xin chào",
    targets=None,
    video=DEFAULT_VIDEO,
    captions=None,
    include_video=True,
    script=None,
    report=None,
    qa=None,
    disclosure=None,
    brand_guard=None,
    state="packaged",
):
    directory = pathlib.Path(root) / content_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "caption.txt").write_text(text, encoding="utf-8")
    files = {"caption.txt": digest_of(text)}
    if include_video:
        (directory / "video.mp4").write_bytes(video)
        files["video.mp4"] = digest_of(video)
    for name, caption in (DEFAULT_CAPTIONS if captions is None else captions).items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(caption, encoding="utf-8")
        files[name] = digest_of(caption)
    if script is not None:
        (directory / "script.yaml").write_text(script, encoding="utf-8")
        files["script.yaml"] = digest_of(script)
    if report is not None:
        encoded = json.dumps(report, ensure_ascii=False, indent=2)
        (directory / "report.json").write_text(encoded, encoding="utf-8")
        files["report.json"] = digest_of(encoded)
    manifest = {
        "version": 1,
        "content_id": content_id,
        "channel": content_id.partition("-")[0],
        "format": "short",
        "state": state,
        "files": files,
        "ai_disclosure": (
            disclosure
            if disclosure is not None
            else {"synthetic_voice": False, "synthetic_images": False}
        ),
        "brand_guard": (
            brand_guard if brand_guard is not None else {"score": 4, "passed": True}
        ),
        "targets": list(targets or ("telegram-main", "telegram-channel")),
        "package_hash": "",
    }
    if qa is not None:
        manifest["qa"] = qa
    package.write_manifest(root, content_id, manifest)
    return directory


class ApprovalFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()
        self.resend_dir = pathlib.Path(self.tmp.name) / "approval-requests"
        self.resend_dir.mkdir()
        self.now = [NOW]
        self.job_state = None
        self.fake = FakeTelegram()
        self.queue_path = str(pathlib.Path(self.tmp.name) / "ops.db")
        self.queue = OpsQueue(self.queue_path)
        self.addCleanup(self.queue.close)
        self.store = ApprovalStore(str(pathlib.Path(self.tmp.name) / "approvals.db"))
        self.addCleanup(self.store.close)
        self.settings = ApprovalSettings(
            chat_id=CHAT_ID,
            message_thread_id=THREAD_ID,
            owner_id=OWNER,
            target_queues={
                "telegram-main": self.queue_path,
                "telegram-channel": self.queue_path,
            },
            state_db=str(pathlib.Path(self.tmp.name) / "approvals.db"),
        )
        self.service = self.make_service(
            {
                "telegram-main": self.queue,
                "telegram-channel": self.queue,
            }
        )
        self.addCleanup(self.service.close)

    def status_time(self, epoch=NOW):
        return datetime.fromtimestamp(epoch, SAIGON).strftime("%H:%M")

    def replies(self):
        return [
            body
            for body in self.fake.bodies("sendMessage")
            if "reply_parameters" in body and "reply_markup" not in body
        ]

    def make_service(self, queues):
        return ApprovalService(
            self.settings,
            self.store,
            queues,
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
            resend_dir=str(self.resend_dir),
            job_state_reader=self.job_state_reader,
        )

    def job_state_reader(self, content_id):
        """Job giả khớp yêu cầu đang chờ, trừ khi test đặt ``self.job_state``."""
        if self.job_state is not None:
            return self.job_state
        pending = self.store.latest_pending_request(content_id, sent_only=False)
        if pending is None:
            return None
        if pending.kind == KIND_SCRIPT:
            return DispatcherJobView("script_review", pending.short_id, None)
        return DispatcherJobView("package_review", None, pending.short_id)

    def service_for(self, target_queues):
        """Dựng service với hàng đợi riêng cho từng tài khoản đích."""
        queues = {}
        for account, path in target_queues.items():
            queue = OpsQueue(path)
            self.addCleanup(queue.close)
            queues[account] = queue
        settings = ApprovalSettings(
            chat_id=CHAT_ID,
            message_thread_id=THREAD_ID,
            owner_id=OWNER,
            target_queues=target_queues,
            state_db=self.settings.state_db,
        )
        service = ApprovalService(
            settings,
            self.store,
            queues,
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
            resend_dir=str(self.resend_dir),
            job_state_reader=self.job_state_reader,
        )
        return service, queues

    def service_with(self, **changes):
        """Service dùng chung store/hàng đợi, đổi cấu hình (ví dụ danh sách duyệt)."""
        settings = replace(self.settings, **changes)
        service = ApprovalService(
            settings,
            self.store,
            {"telegram-main": self.queue, "telegram-channel": self.queue},
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
            resend_dir=str(self.resend_dir),
            job_state_reader=self.job_state_reader,
        )
        self.addCleanup(service.close)
        return service

    def single_topic_service(self, *, thread_id=777, thread_root=None, transport=None):
        """Service ở chế độ một topic (T055): topic chung, tùy chọn tra tin gốc."""
        settings = replace(self.settings, message_thread_id=thread_id)
        service = ApprovalService(
            settings,
            self.store,
            {"telegram-main": self.queue, "telegram-channel": self.queue},
            bot_token=TOKEN,
            transport=transport or self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
            resend_dir=str(self.resend_dir),
            job_state_reader=self.job_state_reader,
            thread_root=thread_root,
        )
        self.addCleanup(service.close)
        return service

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
        service=None,
        now=NOW,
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
        return (service or self.service).tick(now)

    def test_post_request_does_not_enqueue_and_uses_the_duyet_topic(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        self.assertEqual(self.queue.list_jobs(), [])
        body = self.fake.bodies("sendMessage")[0]
        self.assertEqual(body["chat_id"], CHAT_ID)
        self.assertEqual(body["message_thread_id"], THREAD_ID)
        self.assertIn(CONTENT_ID, body["text"])
        self.assertIn("Bấm ✅ để xếp hàng đăng hoặc ❌ để từ chối.", body["text"])
        approve, reject = self.buttons()
        self.assertEqual(approve["text"], "✅ Duyệt")
        self.assertEqual(reject["text"], "❌ Từ chối")
        self.assertEqual(approve["callback_data"], f"approve:package:{request.short_id}")
        for button in (approve, reject):
            self.assertLessEqual(len(button["callback_data"].encode("utf-8")), MAX_CALLBACK_BYTES)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")

    def test_package_video_is_sent_before_the_buttons_and_buttons_reply_to_it(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        methods = [call["method"] for call in self.fake.calls]
        self.assertIn("sendVideo", methods)
        self.assertLess(methods.index("sendVideo"), methods.index("sendMessage"))
        video = self.fake.video_calls()[0]["body"]
        self.assertEqual(video["chat_id"], CHAT_ID)
        self.assertEqual(video["message_thread_id"], str(THREAD_ID))
        self.assertEqual(video["supports_streaming"], "true")
        self.assertIn(CONTENT_ID, video["caption"])
        self.assertIn(request.package_hash[:19], video["caption"])
        self.assertNotIn("reply_markup", video)
        self.assertIsNotNone(request.video_message_id)
        button = self.fake.bodies("sendMessage")[0]
        self.assertEqual(
            button["reply_parameters"],
            {"message_id": int(request.video_message_id)},
        )

    def test_video_upload_sends_exactly_the_declared_bytes_under_the_pinned_hash(self):
        video_bytes = b"\x00\x01pinned-video-bytes"
        write_package(self.root, video=video_bytes)
        request = self.service.post_request(CONTENT_ID)

        uploaded = self.fake.video_calls()[0]["files"]["video"]
        self.assertEqual(uploaded["bytes"], video_bytes)
        self.assertEqual(uploaded["filename"], "video.mp4")
        self.assertEqual(uploaded["content_type"], "video/mp4")
        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertEqual(
            digest_of(uploaded["bytes"]), manifest["files"]["video.mp4"]
        )
        self.assertEqual(request.package_hash, manifest["package_hash"])

    def test_video_upload_timeout_scales_with_the_file_size(self):
        video_bytes = b"v" * (256 * 1024)
        write_package(self.root, video=video_bytes)
        settings = replace(
            self.settings, video_upload_timeout_seconds=30.0
        )
        service = ApprovalService(
            settings,
            self.store,
            {"telegram-main": self.queue, "telegram-channel": self.queue},
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: NOW,
        )

        service.post_request(CONTENT_ID)

        expected = 30.0 + len(video_bytes) / MIN_VIDEO_UPLOAD_BYTES_PER_SECOND
        self.assertAlmostEqual(self.fake.video_calls()[0]["timeout"], expected)
        self.assertGreater(self.fake.video_calls()[0]["timeout"], 15.0)
        self.assertAlmostEqual(
            self.fake.calls[-1]["timeout"], 15.0
        )

    def test_video_upload_timeout_is_capped(self):
        self.assertEqual(
            video_upload_timeout(60.0, 10**12),
            MAX_VIDEO_UPLOAD_TIMEOUT_SECONDS,
        )
        self.assertGreater(
            video_upload_timeout(60.0, 50 * 1024 * 1024), 60.0
        )

    def test_upload_recheck_hashes_the_in_memory_video_bytes(self):
        video_bytes = b"\x00pinned-video"
        write_package(self.root, video=video_bytes)
        seen = {}
        original = package.package_hash_with_bytes

        def capture(root, content_id, files, relpath, data):
            seen["content_id"] = content_id
            seen["relpath"] = relpath
            seen["data"] = data
            return original(root, content_id, files, relpath, data)

        with mock.patch.object(
            package, "package_hash_with_bytes", side_effect=capture
        ):
            self.service.post_request(CONTENT_ID)

        self.assertEqual(seen["content_id"], CONTENT_ID)
        self.assertEqual(seen["relpath"], "video.mp4")
        self.assertEqual(seen["data"], video_bytes)

    def test_package_changing_before_the_upload_refuses_to_post_and_stores_nothing(self):
        write_package(self.root)
        other_hash = "sha256:" + "0" * 64

        with mock.patch.object(
            package, "package_hash_with_bytes", return_value=other_hash
        ), self.assertRaises(package.PackageError):
            self.service.post_request(CONTENT_ID)

        self.assertEqual(self.fake.calls, [])
        self.assert_no_requests_stored()

    def test_oversize_video_is_refused_and_nothing_is_stored(self):
        write_package(self.root, video=b"0123456789")

        with mock.patch.object(approvals, "MAX_VIDEO_BYTES", 8), self.assertRaises(
            package.PackageError
        ) as caught:
            self.service.post_request(CONTENT_ID)

        message = str(caught.exception)
        self.assertIn(CONTENT_ID, message)
        self.assertIn("vượt", message)
        self.assertNotIn(str(self.root), message)
        self.assertNotIn(TOKEN, message)
        self.assertEqual(self.fake.calls, [])
        self.assert_no_requests_stored()

    def test_text_only_package_with_text_targets_posts_without_a_video(self):
        write_package(
            self.root,
            include_video=False,
            targets=("telegram-main", "telegram-channel"),
        )

        request = self.service.post_request(CONTENT_ID)

        self.assertIsNone(request.video_message_id)
        self.assertEqual(self.fake.video_calls(), [])
        body = self.fake.bodies("sendMessage")[0]
        self.assertNotIn("reply_parameters", body)
        self.assertIn("telegram-main", body["text"])
        self.assertIn("telegram-channel", body["text"])
        self.assertIn("YouTube", body["text"])
        self.assertIn("Caption Telegram mẫu", body["text"])
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")

    def test_text_only_package_targeting_x_posts_without_a_video(self):
        write_package(
            self.root, include_video=False, targets=("x-main", "telegram-main")
        )

        request = self.service.post_request(CONTENT_ID)

        self.assertIsNone(request.video_message_id)
        self.assertEqual(self.fake.video_calls(), [])
        self.assertNotIn(
            "reply_parameters", self.fake.bodies("sendMessage")[0]
        )

    def test_video_target_without_a_declared_video_is_refused_and_stores_nothing(self):
        write_package(
            self.root, include_video=False, targets=("youtube-main",)
        )

        with self.assertRaises(package.PackageError) as caught:
            self.service.post_request(CONTENT_ID)

        message = str(caught.exception)
        self.assertIn("video", message)
        self.assertIn(CONTENT_ID, message)
        self.assertIn("youtube-main", message)
        self.assertEqual(self.fake.calls, [])
        self.assert_no_requests_stored()

    def test_video_target_with_a_declared_video_still_sends_the_preview(self):
        write_package(self.root, targets=("youtube-main", "telegram-main"))

        request = self.service.post_request(CONTENT_ID)

        self.assertEqual(len(self.fake.video_calls()), 1)
        self.assertIsNotNone(request.video_message_id)
        body = self.fake.bodies("sendMessage")[0]
        self.assertEqual(
            body["reply_parameters"],
            {"message_id": int(request.video_message_id)},
        )

    def test_symlinked_video_is_refused_and_nothing_is_stored(self):
        directory = write_package(self.root)
        outside = pathlib.Path(self.tmp.name) / "outside.mp4"
        outside.write_bytes(DEFAULT_VIDEO)
        (directory / "video.mp4").unlink()
        (directory / "video.mp4").symlink_to(outside)

        with self.assertRaises(package.PackageError):
            self.service.post_request(CONTENT_ID)

        self.assertEqual(self.fake.calls, [])
        self.assert_no_requests_stored()

    def test_video_upload_failure_stores_nothing_and_raises_for_retry(self):
        write_package(self.root)
        self.fake.failures["sendVideo"] = (
            503,
            json.dumps({"ok": False, "description": "tạm lỗi"}).encode("utf-8"),
        )

        with self.assertRaises(TransientError) as caught:
            self.service.post_request(CONTENT_ID)

        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertEqual(self.fake.bodies("sendMessage"), [])
        self.assert_no_requests_stored()

    def test_send_message_failure_deletes_the_uploaded_video(self):
        write_package(self.root)
        self.fake.failures["sendMessage"] = (
            503,
            json.dumps({"ok": False, "description": "tạm lỗi"}).encode("utf-8"),
        )

        with self.assertRaises(TransientError):
            self.service.post_request(CONTENT_ID)

        video_id = self.fake.sent_message_ids["sendVideo"][0]
        deleted = self.fake.bodies("deleteMessage")
        self.assertEqual(len(deleted), 1)
        self.assertEqual(deleted[0]["chat_id"], CHAT_ID)
        self.assertEqual(deleted[0]["message_id"], video_id)
        self.assert_no_requests_stored()

    def test_send_message_failure_keeps_the_original_error_when_cleanup_fails(self):
        write_package(self.root)
        self.fake.failures["sendMessage"] = (
            503,
            json.dumps({"ok": False, "description": "tạm lỗi"}).encode("utf-8"),
        )
        self.fake.failures["deleteMessage"] = (
            500,
            json.dumps({"ok": False, "description": "lỗi xóa"}).encode("utf-8"),
        )

        with self.assertLogs(level=logging.WARNING) as logs:
            with self.assertRaises(TransientError) as caught:
                self.service.post_request(CONTENT_ID)

        self.assertIn("sendMessage", str(caught.exception))
        self.assertNotIn(TOKEN, str(logs.output))
        self.assert_no_requests_stored()

    def test_startup_deletes_orphan_video_messages_it_knows(self):
        self.store.create_request(
            short_id="orphan001",
            kind="package",
            content_id=CONTENT_ID,
            created_at=NOW - 600,
        )
        self.store.set_video_message_id("orphan001", "555")
        self.store.create_request(
            short_id="recent001",
            kind="package",
            content_id=CONTENT_ID,
            created_at=NOW - 10,
        )
        self.store.set_video_message_id("recent001", "556")
        self.store.create_request(
            short_id="orphan002",
            kind="package",
            content_id=CONTENT_ID,
            created_at=NOW - 600,
        )
        fake = FakeTelegram()
        service = ApprovalService(
            self.settings,
            self.store,
            {"telegram-main": self.queue, "telegram-channel": self.queue},
            bot_token=TOKEN,
            transport=fake,
            packages_root=str(self.root),
            clock=lambda: NOW,
        )
        self.addCleanup(service.close)

        self.assertIsNone(self.store.get_request("orphan001"))
        self.assertIsNone(self.store.get_request("orphan002"))
        self.assertIsNotNone(self.store.get_request("recent001"))
        self.assertEqual(
            fake.bodies("deleteMessage"),
            [{"chat_id": CHAT_ID, "message_id": 555}],
        )

    def test_button_message_lists_the_platform_captions_within_the_limit(self):
        long_caption = "Nội dung YouTube " * 400
        write_package(
            self.root,
            captions={
                "captions/youtube.txt": long_caption,
                "captions/telegram.txt": "Bản Telegram",
                "captions/x.txt": "Bản X",
            },
        )
        self.service.post_request(CONTENT_ID)

        text = self.fake.bodies("sendMessage")[0]["text"]
        self.assertIn("YouTube", text)
        self.assertIn("Telegram", text)
        self.assertIn("Bản Telegram", text)
        self.assertIn("…", text)
        self.assertLessEqual(utf16_length(text), MAX_TEXT_LENGTH)

    def test_callback_on_the_video_message_is_refused(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.assertIsNotNone(request.video_message_id)

        outcomes = self.press(request, message_id=int(request.video_message_id))

        self.assertTrue(outcomes[0].authorized)
        self.assertIsNone(outcomes[0].action)
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertIn("không hợp lệ", self.fake.answers[-1]["text"])

    def legacy_request(self, *, targets=("telegram-main", "telegram-channel")):
        current = package.current_hash_of(CONTENT_ID, str(self.root))
        self.assertIsNotNone(current)
        self.store.create_request(
            short_id="legacy01",
            kind="package",
            content_id=CONTENT_ID,
            created_at=NOW,
            package_hash=current,
            targets=targets,
        )
        self.store.set_message_id("legacy01", "55")
        request = self.store.get_request("legacy01")
        self.assertIsNone(request.video_message_id)
        return request

    def test_legacy_package_request_without_video_is_expired_on_approve(self):
        write_package(self.root)
        request = self.legacy_request()

        outcomes = self.press(request)

        self.assertTrue(outcomes[0].authorized)
        self.assertEqual(outcomes[0].action, ACTION_APPROVE)
        self.assertEqual(outcomes[0].accounts, ())
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )
        self.assertIn("Đang xử lý", self.fake.answers[-1]["text"])
        self.assertIn(INFO_REPLACED, self.replies()[-1]["text"])

    def test_legacy_request_for_a_video_target_without_video_is_expired(self):
        write_package(
            self.root, include_video=False, targets=("youtube-main",)
        )
        request = self.legacy_request(targets=("youtube-main",))

        outcomes = self.press(request)

        self.assertEqual(outcomes[0].accounts, ())
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )
        self.assertIn(INFO_REPLACED, self.replies()[-1]["text"])

    def test_legacy_text_only_request_still_approves(self):
        write_package(self.root, include_video=False)
        request = self.legacy_request()

        outcomes = self.press(request)

        self.assertTrue(outcomes[0].authorized)
        self.assertEqual(
            outcomes[0].accounts, ("telegram-main", "telegram-channel")
        )
        self.assertEqual(len(self.queue.list_jobs()), 2)
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )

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
        self.assertIn("Đang xử lý", self.fake.answers[-1]["text"])

    def test_approved_press_edits_the_request_message_and_replies_in_thread(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        message_id = int(request.message_id)
        self.fake.calls.clear()

        self.press(request)

        edits = self.fake.bodies("editMessageText")
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0]["chat_id"], CHAT_ID)
        self.assertEqual(edits[0]["message_id"], message_id)
        self.assertEqual(edits[0]["reply_markup"], {"inline_keyboard": []})
        self.assertIn(CONTENT_ID, edits[0]["text"])
        self.assertIn(
            f"✅ Đã duyệt lúc {self.status_time()} (ID {OWNER})", edits[0]["text"]
        )
        self.assertIn("2 tài khoản xếp hàng", edits[0]["text"])
        replies = self.replies()
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["message_thread_id"], THREAD_ID)
        self.assertEqual(
            replies[0]["reply_parameters"], {"message_id": message_id}
        )
        self.assertIn("✅ Đã duyệt", replies[0]["text"])
        self.assertNotIn("✅ Duyệt", replies[0]["text"])

    def test_reject_press_edits_the_request_message_and_replies_in_thread(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.fake.calls.clear()

        self.press(request, action=ACTION_REJECT)

        edits = self.fake.bodies("editMessageText")
        self.assertEqual(len(edits), 1)
        self.assertIn(
            f"❌ Đã từ chối lúc {self.status_time()} (ID {OWNER})", edits[0]["text"]
        )
        self.assertEqual(
            edits[0]["message_id"], int(request.message_id)
        )
        self.assertEqual(len(self.replies()), 1)
        self.assertIn("❌ Đã từ chối", self.replies()[0]["text"])
        self.assertEqual(self.queue.list_jobs(), [])

    def test_replaced_request_marks_only_the_old_message_once(self):
        write_package(self.root)
        older = self.service.post_request(CONTENT_ID)
        newer = self.service.post_request(CONTENT_ID)
        older_message_id = int(older.message_id)
        self.fake.calls.clear()

        replaced = self.service.expire_other_package_requests(
            CONTENT_ID, newer.short_id
        )

        self.assertEqual(replaced, 1)
        edits = self.fake.bodies("editMessageText")
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0]["message_id"], older_message_id)
        self.assertIn(INFO_REPLACED, edits[0]["text"])
        self.assertNotIn("hết hiệu lực", edits[0]["text"])
        self.assertNotIn("hết hạn", edits[0]["text"])
        self.assertEqual(len(self.replies()), 1)
        self.assertEqual(
            self.replies()[0]["reply_parameters"],
            {"message_id": older_message_id},
        )
        self.assertEqual(self.store.get_request(older.short_id).state, "expired")

        self.fake.calls.clear()
        outcomes = self.press(older)

        self.assertEqual(outcomes[0].authorized, True)
        self.assertEqual(self.fake.bodies("editMessageText"), [])
        self.assertEqual(self.replies(), [])
        self.assertEqual(self.fake.answers[-1]["text"], INFO_REPLACED)
        self.assertEqual(self.queue.list_jobs(), [])

    def test_dispatcher_expire_marks_the_message_and_never_repeats(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.fake.calls.clear()

        expired = self.service.expire(request.short_id)

        self.assertEqual(expired.state, "expired")
        edits = self.fake.bodies("editMessageText")
        self.assertEqual(len(edits), 1)
        self.assertIn(INFO_REPLACED, edits[0]["text"])
        self.assertEqual(len(self.replies()), 1)

        self.fake.calls.clear()
        self.service.expire(request.short_id)

        self.assertEqual(self.fake.bodies("editMessageText"), [])
        self.assertEqual(self.replies(), [])

    def test_edit_failure_keeps_the_decision_and_logs_no_secrets(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.fake.failures["editMessageText"] = (
            500,
            b'{"ok": false, "description": "Internal Server Error"}',
        )

        with self.assertLogs(level=logging.WARNING) as logs:
            outcomes = self.press(request)

        self.assertEqual(outcomes[0].accounts, ("telegram-main", "telegram-channel"))
        self.assertEqual(self.store.get_request(request.short_id).state, "approved")
        self.assertEqual(len(self.queue.list_jobs()), 2)
        joined = "\n".join(logs.output)
        self.assertIn("Không sửa được tin nhắn duyệt", joined)
        self.assertNotIn(TOKEN, joined)
        self.assertNotIn(CHAT_ID, joined)
        self.assertEqual(len(self.replies()), 1)

    def test_unauthorized_press_does_not_edit_or_reply(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.fake.calls.clear()

        with self.assertLogs(level=logging.WARNING):
            outcomes = self.press(request, from_id=STRANGER)

        self.assertFalse(outcomes[0].authorized)
        self.assertEqual(self.fake.bodies("editMessageText"), [])
        self.assertEqual(self.replies(), [])
        self.assertEqual(len(self.fake.answers), 1)
        self.assertIn("không có quyền", self.fake.answers[-1]["text"])

    def test_listed_approver_can_approve_a_package(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service = self.service_with(approver_ids=frozenset({APPROVER}))

        outcomes = self.press(
            request, from_id=APPROVER, service=service, username="alice"
        )

        self.assertTrue(outcomes[0].authorized)
        self.assertEqual(
            outcomes[0].accounts, ("telegram-main", "telegram-channel")
        )
        self.assertEqual(len(self.queue.list_jobs()), 2)
        decided = self.store.get_request(request.short_id)
        self.assertEqual(decided.state, "approved")
        self.assertEqual(decided.decided_by, APPROVER)
        self.assertIn(
            f"✅ Đã duyệt lúc {self.status_time()} (@alice)",
            self.fake.bodies("editMessageText")[-1]["text"],
        )

    def test_listed_approver_can_approve_a_script(self):
        request = self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản vn-0001",
            pinned_hash=SCRIPT_DIGEST,
        )
        service = self.service_with(approver_ids=frozenset({APPROVER}))

        outcomes = self.press(
            request, from_id=APPROVER, service=service, first_name="Bob"
        )

        self.assertTrue(outcomes[0].authorized)
        self.assertEqual(outcomes[0].accounts, ())
        decided = self.store.get_request(request.short_id)
        self.assertEqual(decided.state, "approved")
        self.assertEqual(decided.decided_by, APPROVER)
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn(
            f"✅ Đã duyệt kịch bản lúc {self.status_time()} (Bob)",
            self.fake.bodies("editMessageText")[-1]["text"],
        )

    def test_approver_outside_the_list_is_rejected(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service = self.service_with(approver_ids=frozenset({APPROVER}))

        with self.assertLogs(level=logging.WARNING) as logs:
            outcomes = self.press(
                request,
                from_id=SECOND_APPROVER,
                service=service,
                username="eve",
            )

        self.assertFalse(outcomes[0].authorized)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn("không có quyền", self.fake.answers[-1]["text"])
        self.assertIn(str(SECOND_APPROVER), "\n".join(logs.output))
        self.assertNotIn("eve", "\n".join(logs.output))

    def test_status_line_prefers_the_username_over_the_name(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service = self.service_with(approver_ids=frozenset({APPROVER}))

        self.press(
            request,
            from_id=APPROVER,
            service=service,
            username="alice",
            first_name="Alice Nguyễn",
        )

        line = self.fake.bodies("editMessageText")[-1]["text"]
        self.assertIn(f"✅ Đã duyệt lúc {self.status_time()} (@alice)", line)
        self.assertNotIn("Alice Nguyễn", line)

    def test_status_line_cleans_and_truncates_a_first_name(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service = self.service_with(approver_ids=frozenset({APPROVER}))

        self.press(
            request,
            from_id=APPROVER,
            service=service,
            first_name="\x07" + "Tên\x01 rất dài " * 10,
        )

        line = self.fake.bodies("editMessageText")[-1]["text"]
        self.assertNotIn("\x07", line)
        self.assertNotIn("\x01", line)
        status = line.rsplit("\n", 1)[-1]
        label = status.split("(", 1)[1].rsplit(")", 1)[0]
        self.assertLessEqual(len(label), 64)
        self.assertTrue(label.startswith("Tên rất dài"))

    def test_listed_approver_rejection_status_shows_the_name(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service = self.service_with(approver_ids=frozenset({APPROVER}))

        self.press(
            request,
            action=ACTION_REJECT,
            from_id=APPROVER,
            service=service,
            username="alice",
        )

        self.assertEqual(self.store.get_request(request.short_id).state, "rejected")
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn(
            f"❌ Đã từ chối lúc {self.status_time()} (@alice)",
            self.fake.bodies("editMessageText")[-1]["text"],
        )

    def test_two_approvers_first_click_wins_and_queues_each_target_once(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service = self.service_with(
            approver_ids=frozenset({APPROVER, SECOND_APPROVER})
        )

        with mock.patch.object(
            self.queue, "approve", wraps=self.queue.approve
        ) as approve:
            first = self.press(
                request, from_id=APPROVER, service=service, username="alice"
            )
            second = self.press(
                request,
                update_id=2,
                from_id=SECOND_APPROVER,
                service=service,
                username="bob",
            )

        self.assertEqual(approve.call_count, 2)
        self.assertTrue(first[0].authorized)
        self.assertEqual(first[0].accounts, ("telegram-main", "telegram-channel"))
        self.assertTrue(second[0].authorized)
        self.assertEqual(second[0].accounts, ())
        decided = self.store.get_request(request.short_id)
        self.assertEqual(decided.state, "approved")
        self.assertEqual(decided.decided_by, APPROVER)
        jobs = self.queue.list_jobs()
        self.assertEqual(len(jobs), 2)
        self.assertEqual(
            {job.account for job in jobs},
            {"telegram-main", "telegram-channel"},
        )
        self.assertEqual({job.state for job in jobs}, {State.QUEUED})
        edits = self.fake.bodies("editMessageText")
        self.assertEqual(len(edits), 1)
        self.assertIn("(@alice)", edits[0]["text"])
        self.assertNotIn("(@bob)", edits[0]["text"])
        replies = self.replies()
        self.assertEqual(len(replies), 1)
        self.assertIn("(@alice)", replies[0]["text"])
        self.assertIn("đã được duyệt trước đó", self.fake.answers[-1]["text"])
        self.assertNotIn("Đang xử lý", self.fake.answers[-1]["text"])

    def test_reject_after_approval_keeps_the_approval_and_jobs(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service = self.service_with(
            approver_ids=frozenset({APPROVER, SECOND_APPROVER})
        )

        first = self.press(
            request, from_id=APPROVER, service=service, username="alice"
        )
        with mock.patch.object(
            self.queue, "approve", wraps=self.queue.approve
        ) as approve:
            second = self.press(
                request,
                action=ACTION_REJECT,
                update_id=2,
                from_id=SECOND_APPROVER,
                service=service,
                username="bob",
            )

        self.assertEqual(approve.call_count, 0)
        self.assertTrue(first[0].authorized)
        self.assertEqual(second[0].action, ACTION_REJECT)
        decided = self.store.get_request(request.short_id)
        self.assertEqual(decided.state, "approved")
        self.assertEqual(decided.decided_by, APPROVER)
        jobs = self.queue.list_jobs()
        self.assertEqual(len(jobs), 2)
        self.assertEqual({job.state for job in jobs}, {State.QUEUED})
        self.assertIn("đã được duyệt trước đó", self.fake.answers[-1]["text"])
        self.assertEqual(len(self.replies()), 1)
        self.assertIn("(@alice)", self.fake.bodies("editMessageText")[-1]["text"])

    def test_bool_user_id_is_refused_even_when_one_is_an_approver(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service = self.service_with(approver_ids=frozenset({1}))

        with self.assertLogs(level=logging.WARNING):
            outcomes = self.press(request, from_id=True, service=service)

        self.assertFalse(outcomes[0].authorized)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn("không có quyền", self.fake.answers[-1]["text"])

    def test_package_approve_answers_before_the_slow_queue_work(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        original = self.queue.approve

        def slow_approve(*args, **kwargs):
            time.sleep(0.25)
            return original(*args, **kwargs)

        started = time.monotonic()
        with mock.patch.object(
            self.queue, "approve", side_effect=slow_approve
        ):
            self.press(request)

        self.assertIsNotNone(self.fake.answered_at)
        self.assertLess(self.fake.answered_at - started, 0.2)
        self.assertIn("Đang xử lý", self.fake.answers[-1]["text"])
        self.assertEqual(self.store.get_request(request.short_id).state, "approved")

    def test_poller_answers_while_the_main_loop_is_busy(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        original = self.queue.approve

        def slow_approve(*args, **kwargs):
            time.sleep(0.4)
            return original(*args, **kwargs)

        self.fake.updates.append(
            callback_update(
                1,
                self.approve_data(request),
                message_id=request.message_id,
            )
        )
        with mock.patch.object(
            self.queue, "approve", side_effect=slow_approve
        ):
            self.service.start_polling(interval=0.01)
            try:
                time.sleep(0.2)
                self.assertEqual(len(self.fake.answers), 1)
                self.assertIn("Đang xử lý", self.fake.answers[0]["text"])
            finally:
                self.service.stop_polling()

        self.assertFalse(self.service.is_polling)

    def test_get_updates_failure_logs_the_sanitized_reason(self):
        self.fake.failures["getUpdates"] = (
            409,
            json.dumps(
                {
                    "ok": False,
                    "description": "Conflict: can't use getUpdates method"
                    " while webhook is active",
                }
            ).encode("utf-8"),
        )

        with self.assertLogs(level=logging.WARNING) as logs:
            outcomes = self.service.tick(NOW)

        self.assertEqual(outcomes, [])
        joined = "\n".join(logs.output)
        self.assertIn("409", joined)
        self.assertIn("Conflict", joined)
        self.assertNotIn(TOKEN, joined)
        self.assertNotIn(CHAT_ID, joined)

    def test_each_callback_logs_one_info_line_with_its_outcome(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        with self.assertLogs(level=logging.INFO) as logs:
            self.press(request)

        lines = [
            record.getMessage()
            for record in logs.records
            if "Callback duyệt" in record.getMessage()
        ]
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertIn("action=approve", line)
        self.assertIn(f"content={CONTENT_ID}", line)
        self.assertIn(f"short_id={request.short_id}", line)
        self.assertIn("authorized=yes", line)
        self.assertIn("outcome=approved", line)
        self.assertNotIn(TOKEN, line)
        self.assertNotIn(CHAT_ID, line)

    def test_stranger_callback_logs_unauthorized_outcome(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        with self.assertLogs(level=logging.INFO) as logs:
            self.press(request, from_id=STRANGER)

        lines = [
            record.getMessage()
            for record in logs.records
            if "Callback duyệt" in record.getMessage()
        ]
        self.assertEqual(len(lines), 1)
        self.assertIn("authorized=no", lines[0])
        self.assertIn("outcome=unauthorized", lines[0])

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

    def test_single_topic_package_reply_lands_in_the_video_thread_and_is_pinned(self):
        write_package(self.root)
        looked_up = []

        def thread_root(content_id):
            looked_up.append(content_id)
            return "4242"

        service = self.single_topic_service(thread_root=thread_root)
        request = service.post_request(CONTENT_ID)

        self.assertEqual(looked_up, [CONTENT_ID])
        # Video nối vào tin gốc của chuỗi phòng ban; nút nối tiếp vào video.
        video = self.fake.video_calls()[0]["body"]
        self.assertEqual(
            json.loads(video["reply_parameters"]),
            {"message_id": 4242, "allow_sending_without_reply": True},
        )
        self.assertEqual(video["message_thread_id"], "777")
        button = self.fake.bodies("sendMessage")[0]
        self.assertEqual(button["message_thread_id"], 777)
        self.assertEqual(
            button["reply_parameters"],
            {"message_id": int(request.video_message_id)},
        )
        pins = self.fake.bodies("pinChatMessage")
        self.assertEqual(
            pins[-1],
            {
                "chat_id": CHAT_ID,
                "message_id": int(request.message_id),
                "disable_notification": True,
            },
        )

    def test_single_topic_script_reply_lands_in_the_video_thread_and_is_pinned(self):
        service = self.single_topic_service(thread_root=lambda _content: "4242")

        request = service.post_request(
            CONTENT_ID, kind=KIND_SCRIPT, pinned_hash="sha256:" + "0" * 64
        )

        button = self.fake.bodies("sendMessage")[0]
        self.assertEqual(button["message_thread_id"], 777)
        self.assertEqual(
            button["reply_parameters"],
            {"message_id": 4242, "allow_sending_without_reply": True},
        )
        self.assertEqual(
            self.fake.bodies("pinChatMessage")[-1]["message_id"],
            int(request.message_id),
        )

    def test_single_topic_ignores_an_invalid_thread_root_and_still_posts(self):
        write_package(self.root)

        for index, value in enumerate((None, "", "abc", "-1", 4242)):
            with self.subTest(value=value):
                service = self.single_topic_service(
                    thread_root=lambda _content, value=value: value
                )
                service.post_request(CONTENT_ID, now=NOW + index)

        buttons = self.fake.bodies("sendMessage")
        self.assertEqual(len(buttons), 5)
        for button in buttons:
            self.assertIn("reply_markup", button)
        videos = self.fake.video_calls()
        self.assertEqual(len(videos), 5)
        for video in videos:
            self.assertNotIn("reply_parameters", video["body"])

    def test_single_topic_callback_from_the_old_topic_or_chat_is_rejected(self):
        write_package(self.root)
        service = self.single_topic_service()
        request = service.post_request(CONTENT_ID)

        self.press(request, update_id=1, thread_id=THREAD_ID, service=service)
        self.press(
            request, update_id=2, chat_id="-1009999999999", service=service
        )

        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn(
            "không hợp lệ", self.fake.answers[-2]["text"]
        )
        self.assertIn("không có quyền", self.fake.answers[-1]["text"])

    def test_a_thread_root_in_another_topic_never_blocks_the_approval(self):
        write_package(self.root)
        # Tin gốc của topic cũ: tra cứu đã lọc theo chat/thread nên trả None.
        service = self.single_topic_service(thread_root=lambda _content: None)

        request = service.post_request(CONTENT_ID)

        video = self.fake.video_calls()[0]["body"]
        self.assertNotIn("reply_parameters", video)
        button = self.fake.bodies("sendMessage")[0]
        self.assertIn("reply_markup", button)
        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )
        self.assertEqual(
            self.fake.bodies("pinChatMessage")[-1]["message_id"],
            int(request.message_id),
        )

    def test_a_rejected_reply_is_retried_once_without_reply(self):
        write_package(self.root)
        fake = ReplyRejectedTelegram(method="sendMessage")
        service = self.single_topic_service(
            thread_root=lambda _content: "4242", transport=fake
        )

        request = service.post_request(CONTENT_ID)

        self.assertEqual(fake.rejections, 1)
        bodies = fake.bodies("sendMessage")
        self.assertEqual(len(bodies), 1)
        self.assertNotIn("reply_parameters", bodies[0])
        self.assertIn("reply_markup", bodies[0])
        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )
        self.assertEqual(
            fake.bodies("pinChatMessage")[-1]["message_id"],
            int(request.message_id),
        )

    def test_a_rejected_video_reply_is_retried_once_without_reply(self):
        write_package(self.root)
        fake = ReplyRejectedTelegram(method="sendVideo")
        service = self.single_topic_service(
            thread_root=lambda _content: "4242", transport=fake
        )

        request = service.post_request(CONTENT_ID)

        self.assertEqual(fake.rejections, 1)
        videos = fake.video_calls()
        self.assertEqual(len(videos), 1)
        self.assertNotIn("reply_parameters", videos[0]["body"])
        button = fake.bodies("sendMessage")[0]
        self.assertEqual(
            button["reply_parameters"],
            {"message_id": int(request.video_message_id)},
        )
        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )

    def test_a_thread_not_found_reply_is_retried_once(self):
        write_package(self.root)
        fake = ReplyRejectedTelegram(
            description="Bad Request: message thread not found"
        )
        service = self.single_topic_service(
            thread_root=lambda _content: "4242", transport=fake
        )

        service.post_request(CONTENT_ID)

        self.assertEqual(fake.rejections, 1)
        bodies = fake.bodies("sendMessage")
        self.assertEqual(len(bodies), 1)
        self.assertNotIn("reply_parameters", bodies[0])

    def test_a_400_for_another_reason_is_not_retried(self):
        write_package(self.root)
        fake = ReplyRejectedTelegram(description="Bad Request: chat not found")
        service = self.single_topic_service(
            thread_root=lambda _content: "4242", transport=fake
        )

        with self.assertRaises(PermanentError):
            service.post_request(CONTENT_ID)

        self.assertEqual(fake.rejections, 1)
        attempts = [item for item in fake.attempts if item[0] == "sendMessage"]
        self.assertEqual(len(attempts), 1)
        self.assertIsNone(
            self.store.latest_pending_request(CONTENT_ID, sent_only=False)
        )

    def test_a_413_is_not_retried(self):
        write_package(self.root)
        fake = ReplyRejectedTelegram(
            status=413, description="Request Entity Too Large"
        )
        service = self.single_topic_service(
            thread_root=lambda _content: "4242", transport=fake
        )

        with self.assertRaises(PermanentError):
            service.post_request(CONTENT_ID)

        self.assertEqual(fake.rejections, 1)
        attempts = [item for item in fake.attempts if item[0] == "sendMessage"]
        self.assertEqual(len(attempts), 1)

    def test_a_non_json_200_is_not_retried(self):
        write_package(self.root)
        fake = ReplyRejectedTelegram(status=200, raw=b"not json")
        service = self.single_topic_service(
            thread_root=lambda _content: "4242", transport=fake
        )

        with self.assertRaises(PermanentError):
            service.post_request(CONTENT_ID)

        self.assertEqual(fake.rejections, 1)
        attempts = [item for item in fake.attempts if item[0] == "sendMessage"]
        self.assertEqual(len(attempts), 1)

    def test_an_ok_false_200_is_not_retried(self):
        write_package(self.root)
        fake = ReplyRejectedTelegram(
            status=200,
            raw=b'{"ok": false, "description": "Bad Request: something"}',
        )
        service = self.single_topic_service(
            thread_root=lambda _content: "4242", transport=fake
        )

        with self.assertRaises(PermanentError):
            service.post_request(CONTENT_ID)

        self.assertEqual(fake.rejections, 1)
        attempts = [item for item in fake.attempts if item[0] == "sendMessage"]
        self.assertEqual(len(attempts), 1)

    def test_a_reply_rejected_twice_stores_no_pending_request(self):
        write_package(self.root)
        self.fake.failures["sendMessage"] = (
            400,
            b'{"ok": false, "description": "Bad Request: message to be replied not found"}',
        )

        service = self.single_topic_service(
            thread_root=lambda _content: "4242"
        )
        with self.assertRaises(PermanentError):
            service.post_request(CONTENT_ID)

        self.assertIsNone(
            self.store.latest_pending_request(CONTENT_ID, sent_only=False)
        )
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(len(self.fake.video_calls()), 1)
        self.assertEqual(len(self.fake.bodies("deleteMessage")), 1)

    def test_reject_records_decision_and_creates_no_job(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        self.press(request, action=ACTION_REJECT)

        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "rejected")
        self.assertIn("Đang xử lý", self.fake.answers[-1]["text"])
        self.assertIn("❌ Đã từ chối", self.fake.bodies("editMessageText")[-1]["text"])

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
        self.assertIn("yêu cầu duyệt mới", self.replies()[-1]["text"])

    def test_unchanged_package_queues_the_hash_from_the_request(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        expected_hash = package.current_hash_of(CONTENT_ID, str(self.root))

        self.assertEqual(request.package_hash, expected_hash)
        self.assertEqual(request.pinned_hash, expected_hash)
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
        # Bấm ✅ lần nữa trên yêu cầu đã duyệt là no-op: chỉ trả lời callback,
        # không xếp hàng lại và không đụng hash/run_at của job đã có.
        self.assertIn(
            "đã được duyệt trước đó",
            [body.get("text", "") for body in self.fake.answers][-1],
        )
        self.assertNotIn("yêu cầu duyệt mới", self.fake.answers[-1]["text"])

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

    def test_pressing_expired_package_buttons_creates_no_job_in_any_queue(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        expired = self.service.expire(request.short_id)
        service, queues = self.service_for(
            {
                "telegram-main": str(pathlib.Path(self.tmp.name) / "first.db"),
                "telegram-channel": str(pathlib.Path(self.tmp.name) / "second.db"),
            }
        )

        self.assertEqual(expired.state, "expired")
        self.press(request, service=service, update_id=1)
        self.assertEqual(self.fake.answers[-1]["text"], INFO_REPLACED)
        self.press(request, action=ACTION_REJECT, service=service, update_id=2)
        self.assertEqual(self.fake.answers[-1]["text"], INFO_REPLACED)

        for queue in queues.values():
            self.assertEqual(queue.list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "expired")

    def test_expire_racing_with_approve_creates_no_publish_job(self):
        write_package(self.root, targets=("telegram-main",))
        request = self.service.post_request(CONTENT_ID)
        original = self.service._current_targets_and_hash

        def expire_then_read(*args, **kwargs):
            self.store.expire(request.short_id)
            return original(*args, **kwargs)

        with mock.patch.object(
            self.service,
            "_current_targets_and_hash",
            side_effect=expire_then_read,
        ):
            outcomes = self.press(request)

        self.assertEqual(outcomes[0].accounts, ())
        self.assertEqual(self.store.get_request(request.short_id).state, "expired")
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn("Đang xử lý", self.fake.answers[-1]["text"])
        self.assertIn(INFO_REPLACED, self.replies()[-1]["text"])
        platform = FakePlatform()
        self.queue.publish_due(
            NOW,
            platform,
            lambda content_id: package.current_hash_of(content_id, str(self.root)),
        )
        self.assertEqual(platform.published, [])

    def test_expire_racing_with_approve_keeps_a_job_another_request_queued(self):
        write_package(self.root, targets=("telegram-main",))
        older = self.service.post_request(CONTENT_ID)
        self.press(older, update_id=1)
        self.assertEqual(self.queue.list_jobs()[0].state, State.QUEUED)

        newer = self.service.post_request(CONTENT_ID)
        original = self.service._current_targets_and_hash

        def expire_then_read(*args, **kwargs):
            self.store.expire(newer.short_id)
            return original(*args, **kwargs)

        with mock.patch.object(
            self.service,
            "_current_targets_and_hash",
            side_effect=expire_then_read,
        ):
            outcomes = self.press(newer, update_id=2, now=NOW + 10)

        self.assertEqual(outcomes[0].accounts, ())
        self.assertEqual(self.store.get_request(newer.short_id).state, "expired")
        jobs = self.queue.list_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].state, State.QUEUED)
        platform = FakePlatform()
        self.queue.publish_due(
            NOW + 10,
            platform,
            lambda content_id: package.current_hash_of(content_id, str(self.root)),
        )
        self.assertEqual(len(platform.published), 1)

    def test_post_request_shows_pinned_targets_in_the_message(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)

        body = self.fake.bodies("sendMessage")[0]
        self.assertIn("telegram-main", body["text"])
        self.assertIn("telegram-channel", body["text"])
        self.assertEqual(request.targets, ("telegram-main", "telegram-channel"))

    def test_changed_targets_after_post_are_refused_like_a_hash_change(self):
        write_package(self.root, targets=("telegram-main",))
        request = self.service.post_request(CONTENT_ID)
        # Đổi targets không đổi package_hash (hash chỉ phủ files): phải bị chặn riêng.
        write_package(self.root, targets=("telegram-main", "telegram-channel"))

        outcomes = self.press(request)

        self.assertEqual(outcomes[0].accounts, ())
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertIn("yêu cầu duyệt mới", self.replies()[-1]["text"])

    def test_post_request_refuses_package_whose_hash_cannot_be_computed(self):
        write_package(self.root)
        (self.root / CONTENT_ID / "caption.txt").unlink()

        with self.assertRaises(package.PackageError):
            self.service.post_request(CONTENT_ID)

        self.assertEqual(self.fake.bodies("sendMessage"), [])
        self.assert_no_requests_stored()

    def test_post_request_refuses_unreadable_manifest(self):
        write_package(self.root)
        (self.root / CONTENT_ID / "manifest.json").write_text(
            "{not json", encoding="utf-8"
        )

        with self.assertRaises(package.PackageError):
            self.service.post_request(CONTENT_ID)

        self.assertEqual(self.fake.bodies("sendMessage"), [])
        self.assert_no_requests_stored()

    def assert_no_requests_stored(self):
        conn = sqlite3.connect(self.settings.state_db)
        try:
            count = conn.execute("SELECT COUNT(*) FROM approval_requests").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 0)

    def test_second_account_failure_cancels_the_first_job(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service, queues = self.service_for(
            {
                "telegram-main": str(pathlib.Path(self.tmp.name) / "first.db"),
                "telegram-channel": str(pathlib.Path(self.tmp.name) / "second.db"),
            }
        )

        with mock.patch.object(
            queues["telegram-channel"], "approve", side_effect=RuntimeError("boom")
        ):
            outcomes = self.press(request, service=service)

        self.assertEqual(outcomes[0].accounts, ())
        first = queues["telegram-main"].get(CONTENT_ID, "telegram-main")
        self.assertEqual(first.state, State.CANCELLED)
        self.assertEqual(queues["telegram-channel"].list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        platform = FakePlatform()
        for queue in queues.values():
            queue.publish_due(
                NOW,
                platform,
                lambda content_id: package.current_hash_of(content_id, str(self.root)),
            )
        self.assertEqual(platform.published, [])

    def test_reject_after_partial_approve_failure_cancels_the_jobs(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service, queues = self.service_for(
            {
                "telegram-main": str(pathlib.Path(self.tmp.name) / "first.db"),
                "telegram-channel": str(pathlib.Path(self.tmp.name) / "second.db"),
            }
        )
        with mock.patch.object(
            queues["telegram-channel"], "approve", side_effect=RuntimeError("boom")
        ):
            self.press(request, service=service, update_id=1)

        self.press(request, action=ACTION_REJECT, service=service, update_id=2)

        self.assertEqual(
            queues["telegram-main"].get(CONTENT_ID, "telegram-main").state,
            State.CANCELLED,
        )
        platform = FakePlatform()
        for queue in queues.values():
            queue.publish_due(
                NOW,
                platform,
                lambda content_id: package.current_hash_of(content_id, str(self.root)),
            )
        self.assertEqual(platform.published, [])
        self.assertEqual(self.store.get_request(request.short_id).state, "rejected")

    def test_stale_reject_does_not_cancel_a_job_from_a_newer_request(self):
        write_package(self.root, text="bản đầu")
        older = self.service.post_request(CONTENT_ID)
        write_package(self.root, text="bản đã sửa")
        newer = self.service.post_request(CONTENT_ID)
        self.press(newer, update_id=1, now=NOW + 10)
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.QUEUED}
        )

        self.press(older, action=ACTION_REJECT, update_id=2)

        self.assertEqual(self.store.get_request(older.short_id).state, "rejected")
        jobs = self.queue.list_jobs()
        self.assertEqual(len(jobs), 2)
        for job in jobs:
            self.assertEqual(job.state, State.QUEUED)
            self.assertEqual(job.approved_hash, newer.package_hash)
        platform = FakePlatform()
        self.queue.publish_due(
            NOW + 20,
            platform,
            lambda content_id: package.current_hash_of(content_id, str(self.root)),
        )
        self.assertEqual(len(platform.published), 2)

    def test_failed_rollback_keeps_a_job_another_request_queued(self):
        write_package(self.root)
        service, queues = self.service_for(
            {
                "telegram-main": str(pathlib.Path(self.tmp.name) / "older.db"),
                "telegram-channel": str(pathlib.Path(self.tmp.name) / "newer.db"),
            }
        )
        older = service.post_request(CONTENT_ID)
        self.press(older, service=service, update_id=1)

        newer = service.post_request(CONTENT_ID)
        with mock.patch.object(
            queues["telegram-channel"], "approve", side_effect=RuntimeError("boom")
        ):
            outcomes = self.press(newer, service=service, update_id=2, now=NOW + 10)

        self.assertEqual(outcomes[0].accounts, ())
        self.assertEqual(self.store.get_request(newer.short_id).state, "pending")
        job = queues["telegram-main"].get(CONTENT_ID, "telegram-main")
        self.assertEqual(job.state, State.QUEUED)
        self.assertEqual(
            job.approved_hash, package.current_hash_of(CONTENT_ID, str(self.root))
        )
        self.assertEqual(
            queues["telegram-channel"].get(CONTENT_ID, "telegram-channel").state,
            State.QUEUED,
        )
        platform = FakePlatform()
        for queue in queues.values():
            queue.publish_due(
                NOW + 20,
                platform,
                lambda content_id: package.current_hash_of(content_id, str(self.root)),
            )
        self.assertEqual(len(platform.published), 2)

    def test_reject_cancels_the_job_created_by_the_same_request(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service, queues = self.service_for(
            {
                "telegram-main": str(pathlib.Path(self.tmp.name) / "first.db"),
                "telegram-channel": str(pathlib.Path(self.tmp.name) / "second.db"),
            }
        )
        with mock.patch.object(
            queues["telegram-channel"], "approve", side_effect=RuntimeError("boom")
        ), mock.patch.object(
            queues["telegram-main"], "cancel", side_effect=RuntimeError("no rollback")
        ):
            self.press(request, service=service, update_id=1)

        self.assertEqual(
            queues["telegram-main"].get(CONTENT_ID, "telegram-main").state,
            State.QUEUED,
        )

        self.press(request, action=ACTION_REJECT, service=service, update_id=2)

        self.assertEqual(
            queues["telegram-main"].get(CONTENT_ID, "telegram-main").state,
            State.CANCELLED,
        )
        self.assertEqual(self.store.get_request(request.short_id).state, "rejected")

    def test_stale_reject_keeps_a_job_reapproved_at_the_same_hash(self):
        write_package(self.root)
        service, queues = self.service_for(
            {
                "telegram-main": str(pathlib.Path(self.tmp.name) / "older.db"),
                "telegram-channel": str(pathlib.Path(self.tmp.name) / "newer.db"),
            }
        )
        older = service.post_request(CONTENT_ID)
        with mock.patch.object(
            queues["telegram-channel"], "approve", side_effect=RuntimeError("boom")
        ), mock.patch.object(
            queues["telegram-main"], "cancel", side_effect=RuntimeError("no rollback")
        ):
            self.press(older, service=service, update_id=1, now=NOW)
        self.assertEqual(
            queues["telegram-main"].get(CONTENT_ID, "telegram-main").state,
            State.QUEUED,
        )

        newer = service.post_request(CONTENT_ID)
        self.press(newer, service=service, update_id=2, now=NOW + 10)

        self.press(older, action=ACTION_REJECT, service=service, update_id=3)

        job = queues["telegram-main"].get(CONTENT_ID, "telegram-main")
        self.assertEqual(job.state, State.QUEUED)
        self.assertEqual(job.approved_hash, older.package_hash)
        self.assertEqual(job.run_at, NOW + 10)
        self.assertEqual(job.approved_hash, newer.package_hash)
        self.assertEqual(self.store.get_request(older.short_id).state, "rejected")

    def test_each_target_lands_only_in_its_own_queue(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service, queues = self.service_for(
            {
                "telegram-main": str(pathlib.Path(self.tmp.name) / "first.db"),
                "telegram-channel": str(pathlib.Path(self.tmp.name) / "second.db"),
            }
        )

        self.press(request, service=service)

        self.assertEqual(
            [job.account for job in queues["telegram-main"].list_jobs()],
            ["telegram-main"],
        )
        self.assertEqual(
            [job.account for job in queues["telegram-channel"].list_jobs()],
            ["telegram-channel"],
        )
        self.assertEqual(self.store.get_request(request.short_id).state, "approved")

    def test_unmapped_target_refuses_the_whole_approval(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        service, queues = self.service_for(
            {"telegram-main": str(pathlib.Path(self.tmp.name) / "mapped.db")}
        )

        outcomes = self.press(request, service=service)

        self.assertEqual(outcomes[0].accounts, ())
        self.assertEqual(queues["telegram-main"].list_jobs(), [])
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertIn("telegram-channel", self.replies()[-1]["text"])

    def test_tick_limits_updates_and_offset_advances_only_past_processed(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        for update_id in range(1, MAX_UPDATES_PER_TICK + 1):
            self.fake.updates.append({"update_id": update_id})
        self.fake.updates.append(
            callback_update(
                MAX_UPDATES_PER_TICK + 1,
                self.reject_data(request),
                message_id=request.message_id,
            )
        )

        first = self.service.tick(NOW)

        self.assertEqual(first, [])
        self.assertEqual(self.fake.bodies("getUpdates")[0]["limit"], MAX_UPDATES_PER_TICK)
        self.assertEqual(self.store.offset(), MAX_UPDATES_PER_TICK + 1)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")

        second = self.service.tick(NOW)

        self.assertEqual(len(second), 1)
        self.assertEqual(self.store.offset(), MAX_UPDATES_PER_TICK + 2)
        self.assertEqual(self.store.get_request(request.short_id).state, "rejected")

    def test_restart_does_not_reprocess_an_old_update(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.press(request, update_id=10)
        self.assertEqual(len(self.queue.list_jobs()), 2)
        self.assertEqual(self.store.offset(), 11)

        self.service.close()
        self.queue.close()
        second_fake = FakeTelegram(self.fake.updates)
        second_queue = OpsQueue(self.queue_path)
        second_store = ApprovalStore(self.settings.state_db)
        self.addCleanup(second_queue.close)
        self.addCleanup(second_store.close)
        second_service = ApprovalService(
            self.settings,
            second_store,
            {
                "telegram-main": second_queue,
                "telegram-channel": second_queue,
            },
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


    def pin_bodies(self):
        return self.fake.bodies("pinChatMessage")

    def unpin_bodies(self):
        return self.fake.bodies("unpinChatMessage")

    def test_post_request_pins_the_button_message_quietly(self):
        write_package(self.root)

        request = self.service.post_request(CONTENT_ID)

        pins = self.pin_bodies()
        self.assertEqual(len(pins), 1)
        self.assertEqual(
            pins[0],
            {
                "chat_id": CHAT_ID,
                "message_id": int(request.message_id),
                "disable_notification": True,
            },
        )

    def test_pin_failure_only_logs_and_keeps_the_request(self):
        write_package(self.root)
        self.fake.failures["pinChatMessage"] = (
            400,
            b'{"ok": false, "description": "Bad Request: not enough rights"}',
        )

        with self.assertLogs(level=logging.WARNING) as logs:
            request = self.service.post_request(CONTENT_ID)

        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        joined = "\n".join(logs.output)
        self.assertIn("ghim", joined)
        self.assertNotIn(TOKEN, joined)
        self.assertNotIn(CHAT_ID, joined)

    def test_approving_unpins_the_request_message_once(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.fake.calls.clear()

        self.press(request)

        unpins = self.unpin_bodies()
        self.assertEqual(len(unpins), 1)
        self.assertEqual(
            unpins[0],
            {"chat_id": CHAT_ID, "message_id": int(request.message_id)},
        )
        self.assertEqual(self.store.get_request(request.short_id).state, "approved")

    def test_rejecting_unpins_the_request_message(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.fake.calls.clear()

        self.press(request, action=ACTION_REJECT)

        self.assertEqual(len(self.unpin_bodies()), 1)
        self.assertEqual(self.store.get_request(request.short_id).state, "rejected")

    def test_replaced_request_is_unpinned(self):
        write_package(self.root)
        older = self.service.post_request(CONTENT_ID)
        newer = self.service.post_request(CONTENT_ID)
        self.fake.calls.clear()

        self.service.expire_other_package_requests(CONTENT_ID, newer.short_id)

        unpins = self.unpin_bodies()
        self.assertEqual(len(unpins), 1)
        self.assertEqual(unpins[0]["message_id"], int(older.message_id))

    def test_unpin_failure_does_not_undo_the_approval(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.fake.failures["unpinChatMessage"] = (
            400,
            b'{"ok": false, "description": "Bad Request: not enough rights"}',
        )

        with self.assertLogs(level=logging.WARNING) as logs:
            self.press(request)

        self.assertEqual(self.store.get_request(request.short_id).state, "approved")
        self.assertEqual(len(self.queue.list_jobs()), 2)
        self.assertIn("ghim", "\n".join(logs.output))

    def test_resend_expires_the_pending_package_and_never_approves(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.fake.calls.clear()
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)

        self.service.tick(NOW)

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertTrue(reply.ok)
        expired = self.store.get_request(request.short_id)
        self.assertEqual(expired.state, "expired")
        self.assertEqual(
            expired.expire_reason, approval_resend.EXPIRE_REASON_DIRECTOR_RESEND
        )
        self.assertEqual(self.queue.list_jobs(), [])
        edits = self.fake.bodies("editMessageText")
        self.assertEqual(len(edits), 1)
        self.assertIn(REPLACED_RESEND_STATUS, edits[0]["text"])
        self.assertEqual(len(self.unpin_bodies()), 1)
        self.assertEqual(
            self.store.latest_pending_request(CONTENT_ID), None
        )
        self.assertEqual(approval_resend.pending_requests(self.resend_dir), ())

    def test_resend_works_for_a_pending_script_request(self):
        request = self.service.post_request(
            CONTENT_ID, kind=KIND_SCRIPT, pinned_hash=SCRIPT_DIGEST
        )
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)

        self.service.tick(NOW)

        self.assertTrue(
            approval_resend.wait_for_reply(
                self.resend_dir, sent, timeout=1.0
            ).ok
        )
        expired = self.store.get_request(request.short_id)
        self.assertEqual(expired.state, "expired")
        self.assertEqual(
            expired.expire_reason, approval_resend.EXPIRE_REASON_DIRECTOR_RESEND
        )

    def test_resend_unknown_content_id_returns_a_clear_error(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        sent = approval_resend.open_request(self.resend_dir, "vn-9999")

        self.service.tick(NOW)

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("Không có yêu cầu duyệt nào đang chờ", reply.error)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertEqual(self.queue.list_jobs(), [])

    def test_resend_is_limited_to_one_per_content_every_two_minutes(self):
        write_package(self.root)
        first = self.service.post_request(CONTENT_ID)
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)
        self.service.tick(NOW)
        self.assertTrue(
            approval_resend.wait_for_reply(
                self.resend_dir, sent, timeout=1.0
            ).ok
        )
        self.assertEqual(self.store.get_request(first.short_id).state, "expired")
        second = self.service.post_request(CONTENT_ID)
        self.now[0] = NOW + 30

        sent_again = approval_resend.open_request(self.resend_dir, CONTENT_ID)
        self.service.tick(self.now[0])

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent_again, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("chờ", reply.error)
        self.assertEqual(
            self.store.get_request(second.short_id).state, "pending"
        )

        self.now[0] = NOW + 121
        sent_later = approval_resend.open_request(self.resend_dir, CONTENT_ID)
        self.service.tick(self.now[0])
        self.assertTrue(
            approval_resend.wait_for_reply(
                self.resend_dir, sent_later, timeout=1.0
            ).ok
        )
        self.assertEqual(
            self.store.get_request(second.short_id).state, "expired"
        )

    def test_a_malformed_resend_request_keeps_the_pending_request(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        path = self.resend_dir / f"{CONTENT_ID}.{'0' * 16}.json"
        path.write_text(
            json.dumps({"content_id": CONTENT_ID, "message": "hãy duyệt"}),
            encoding="utf-8",
        )
        sent = approval_resend.pending_requests(self.resend_dir)[0]

        self.service.tick(NOW)

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("không hợp lệ", reply.error)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")

    def test_a_stale_resend_request_is_refused(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)
        old = time.time() - approval_resend.REQUEST_MAX_AGE_SECONDS - 5
        os.utime(sent.path, (old, old))

        self.service.tick(NOW)

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("quá cũ", reply.error)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")

    def test_resend_is_refused_when_the_job_is_not_at_a_review_step(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.job_state = DispatcherJobView("rendering")
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)

        self.service.tick(NOW)

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("chưa gửi lại", reply.error)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertIsNone(self.store.resend_requested_at(CONTENT_ID))

        # Lần từ chối không được tiêu hạn mức: job trở lại bước duyệt là gửi được ngay.
        self.job_state = None
        retry = approval_resend.open_request(self.resend_dir, CONTENT_ID)
        self.service.tick(NOW)

        self.assertTrue(
            approval_resend.wait_for_reply(
                self.resend_dir, retry, timeout=1.0
            ).ok
        )
        self.assertEqual(self.store.get_request(request.short_id).state, "expired")

    def test_resend_is_refused_when_the_job_points_to_another_request(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.job_state = DispatcherJobView("package_review", None, "other123")
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)

        self.service.tick(NOW)

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("chưa gửi lại", reply.error)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertIsNone(self.store.resend_requested_at(CONTENT_ID))

    def test_a_raced_expire_does_not_consume_the_rate_limit(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        original = self.store.expire

        def racing(short_id, *, reason=None):
            return None

        self.store.expire = racing
        try:
            sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)
            self.service.tick(NOW)
        finally:
            self.store.expire = original

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("vừa thay đổi", reply.error)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertIsNone(self.store.resend_requested_at(CONTENT_ID))

        retry = approval_resend.open_request(self.resend_dir, CONTENT_ID)
        self.service.tick(NOW)

        self.assertTrue(
            approval_resend.wait_for_reply(
                self.resend_dir, retry, timeout=1.0
            ).ok
        )

    def test_the_resend_result_is_written_before_the_telegram_edits(self):
        write_package(self.root)
        self.service.post_request(CONTENT_ID)
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)
        result_name = (
            f"{sent.content_id}.{sent.request_id}.result.json"
        )
        seen = []

        def record(method):
            if method in (
                "editMessageText",
                "unpinChatMessage",
                "sendMessage",
            ):
                seen.append(
                    (
                        method,
                        sorted(
                            path.name for path in self.resend_dir.iterdir()
                        ),
                    )
                )

        self.fake.before_call = record
        self.service.tick(NOW)

        self.assertTrue(
            approval_resend.wait_for_reply(
                self.resend_dir, sent, timeout=1.0
            ).ok
        )
        first_edit = next(item for item in seen if item[0] == "editMessageText")
        self.assertIn(result_name, first_edit[1])

    def test_a_notify_error_keeps_the_successful_resend_result(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)

        with mock.patch.object(
            self.service, "_notify_terminal", side_effect=RuntimeError("boom")
        ):
            self.service.tick(NOW)

        self.assertTrue(
            approval_resend.wait_for_reply(
                self.resend_dir, sent, timeout=1.0
            ).ok
        )
        self.assertEqual(self.store.get_request(request.short_id).state, "expired")

    def test_a_press_in_the_same_tick_wins_over_a_resend(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)
        self.fake.updates.append(
            callback_update(
                1,
                callback_data(ACTION_APPROVE, request.kind, request.short_id),
                message_id=request.message_id,
            )
        )

        outcomes = self.service.tick(NOW)

        self.assertEqual(len(outcomes), 1)
        self.assertTrue(outcomes[0].authorized)
        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("Không có yêu cầu duyệt nào đang chờ", reply.error)
        self.assertEqual(self.store.get_request(request.short_id).state, "approved")
        self.assertEqual(len(self.queue.list_jobs()), 2)
        buttons = [
            body
            for body in self.fake.bodies("sendMessage")
            if "reply_markup" in body
        ]
        self.assertEqual(len(buttons), 1)

    def test_pressing_an_old_button_after_a_resend_uses_the_resend_wording(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)
        self.service.tick(NOW)
        self.assertTrue(
            approval_resend.wait_for_reply(
                self.resend_dir, sent, timeout=1.0
            ).ok
        )
        self.fake.answers.clear()
        self.fake.updates.append(
            callback_update(
                2,
                callback_data(ACTION_APPROVE, request.kind, request.short_id),
                message_id=request.message_id,
            )
        )

        self.service.tick(NOW)

        self.assertEqual(self.fake.answers[-1]["text"], RESENT_STATUS)

    def test_a_bad_resend_file_does_not_stop_callback_processing(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        bad = self.resend_dir / f"{CONTENT_ID}.{'a' * 16}.json"
        bad.write_text(
            json.dumps({"content_id": CONTENT_ID}), encoding="utf-8"
        )
        self.fake.updates.append(
            callback_update(
                1,
                callback_data(ACTION_APPROVE, request.kind, request.short_id),
                message_id=request.message_id,
            )
        )

        with mock.patch(
            "approvals.read_resend_request", side_effect=RuntimeError("boom")
        ):
            outcomes = self.service.tick(NOW)

        self.assertEqual(len(outcomes), 1)
        self.assertEqual(self.store.get_request(request.short_id).state, "approved")

    def test_orphan_resend_results_are_cleaned_up_on_a_tick(self):
        old = self.resend_dir / f"{CONTENT_ID}.{'a' * 16}.result.json"
        old.write_text('{"ok": true}', encoding="utf-8")
        fresh = self.resend_dir / f"vn-0001.{'b' * 16}.result.json"
        fresh.write_text('{"ok": true}', encoding="utf-8")
        now = time.time()
        stale = now - approval_resend.ORPHAN_REPLY_MAX_AGE_SECONDS - 5.0
        os.utime(old, (stale, stale))
        os.utime(fresh, (now, now))

        self.service.tick(NOW)

        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())

    def test_a_permanent_unpin_error_is_logged_once_and_never_retried(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.fake.failures["unpinChatMessage"] = (
            400,
            b'{"ok": false, "description": "Bad Request: message to unpin not found"}',
        )

        with self.assertLogs(level=logging.WARNING) as logs:
            self.press(request)
            for step in range(approvals.UNPIN_RETRY_MAX_ATTEMPTS + 3):
                self.service.tick(NOW + 60 * (step + 1))

        self.assertEqual(self.store.get_request(request.short_id).state, "approved")
        self.assertEqual(self.store.pending_unpins(), ())
        self.assertEqual(len(self.unpin_bodies()), 1)
        warnings = [line for line in logs.output if "bỏ ghim" in line]
        self.assertEqual(len(warnings), 1)
        joined = "\n".join(logs.output)
        self.assertNotIn(TOKEN, joined)
        self.assertNotIn(CHAT_ID, joined)

    def test_a_transient_unpin_error_is_retried_with_backoff_up_to_the_cap(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        self.fake.failures["unpinChatMessage"] = (
            503,
            b'{"ok": false, "description": "Service Unavailable"}',
        )

        with self.assertLogs(level=logging.WARNING):
            self.press(request)

        self.assertEqual(
            self.store.pending_unpins(), (request.message_id,)
        )
        self.assertEqual(len(self.unpin_bodies()), 1)

        self.service.tick(NOW)
        self.assertEqual(len(self.unpin_bodies()), 1)

        retry_at = NOW + approvals.UNPIN_RETRY_BASE_SECONDS
        self.service.tick(retry_at)
        self.assertEqual(len(self.unpin_bodies()), 2)

        self.service.tick(retry_at + 0.5)
        self.assertEqual(len(self.unpin_bodies()), 2)

        for step in range(approvals.UNPIN_RETRY_MAX_ATTEMPTS + 3):
            self.service.tick(NOW + 120 * (step + 1))

        self.assertLessEqual(
            len(self.unpin_bodies()), 1 + approvals.UNPIN_RETRY_MAX_ATTEMPTS
        )
        self.assertEqual(self.store.pending_unpins(), ())

    def test_a_failed_rate_limit_write_keeps_the_successful_resend_reply(self):
        write_package(self.root)
        request = self.service.post_request(CONTENT_ID)
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)
        original = self.store.record_resend_request

        def unavailable(content_id, when):
            raise sqlite3.OperationalError("database is locked")

        self.store.record_resend_request = unavailable
        try:
            with self.assertLogs(level=logging.WARNING) as logs:
                self.service.tick(NOW)
        finally:
            self.store.record_resend_request = original

        reply_file = approval_resend.reply_path(self.resend_dir, sent)
        self.assertTrue(reply_file.exists())
        self.assertTrue(json.loads(reply_file.read_text(encoding="utf-8"))["ok"])
        self.assertEqual(self.store.get_request(request.short_id).state, "expired")
        self.assertIsNone(self.store.resend_requested_at(CONTENT_ID))
        self.assertTrue(any("hạn mức" in line for line in logs.output))


class ExpireTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = ApprovalStore(str(pathlib.Path(tmp.name) / "approvals.db"))
        self.addCleanup(self.store.close)

    def create(self, short_id="abcdefgh", kind=KIND_SCRIPT):
        return self.store.create_request(
            short_id=short_id,
            kind=kind,
            content_id=CONTENT_ID,
            created_at=NOW,
        )

    def test_expire_moves_a_pending_request_to_expired(self):
        self.create()

        expired = self.store.expire("abcdefgh")

        self.assertEqual(expired.state, "expired")
        self.assertIsNone(expired.expire_reason)
        self.assertEqual(self.store.get_request("abcdefgh").state, "expired")

    def test_expire_records_the_director_resend_reason(self):
        self.create()

        expired = self.store.expire("abcdefgh", reason="director_resend")

        self.assertEqual(expired.state, "expired")
        self.assertEqual(expired.expire_reason, "director_resend")
        self.assertEqual(
            self.store.get_request("abcdefgh").expire_reason, "director_resend"
        )

    def test_expire_is_idempotent(self):
        self.create()

        self.store.expire("abcdefgh")
        again = self.store.expire("abcdefgh")

        self.assertEqual(again.state, "expired")

    def test_expire_is_a_noop_for_approved_and_rejected_requests(self):
        self.create()
        self.store.decide("abcdefgh", "approved", OWNER, NOW)
        self.create("ijklmnop")
        self.store.decide("ijklmnop", "rejected", OWNER, NOW)

        self.assertEqual(self.store.expire("abcdefgh").state, "approved")
        self.assertEqual(self.store.expire("ijklmnop").state, "rejected")

    def test_latest_pending_request_is_scoped_by_content_and_state(self):
        self.create("abcdefgh", KIND_SCRIPT)
        self.create("ijklmnop", "package")
        self.store.decide("abcdefgh", "approved", OWNER, NOW)

        self.assertIsNone(self.store.latest_pending_request(CONTENT_ID))
        self.assertEqual(
            self.store.latest_pending_request(CONTENT_ID, sent_only=False).short_id,
            "ijklmnop",
        )

    def test_resend_timestamp_round_trips_in_meta(self):
        self.assertIsNone(self.store.resend_requested_at(CONTENT_ID))

        self.store.record_resend_request(CONTENT_ID, NOW)

        self.assertEqual(self.store.resend_requested_at(CONTENT_ID), NOW)

    def test_pending_unpins_round_trip_without_duplicates(self):
        self.assertEqual(self.store.pending_unpins(), ())

        self.store.add_pending_unpin("123")
        self.store.add_pending_unpin("123")
        self.store.add_pending_unpin("456")

        self.assertEqual(self.store.pending_unpins(), ("123", "456"))

        self.store.remove_pending_unpin("123")
        self.assertEqual(self.store.pending_unpins(), ("456",))

    def test_old_pending_unpin_table_gains_backoff_columns(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "legacy.db"
        conn = sqlite3.connect(path)
        try:
            conn.executescript(
                "CREATE TABLE approval_unpins (message_id TEXT PRIMARY KEY);"
                " INSERT INTO approval_unpins (message_id) VALUES ('123');"
            )
            conn.commit()
        finally:
            conn.close()

        store = ApprovalStore(str(path))
        self.addCleanup(store.close)

        self.assertEqual(store.pending_unpins(), ("123",))
        self.assertEqual(store.due_pending_unpins(NOW), (("123", 0),))

        store.record_unpin_failure("123", attempts=2, next_attempt_at=NOW + 10)

        self.assertEqual(store.due_pending_unpins(NOW + 9), ())
        self.assertEqual(store.due_pending_unpins(NOW + 10), (("123", 2),))

    def test_expire_unknown_short_id_returns_none(self):
        self.assertIsNone(self.store.expire("does-not-exist"))
        self.assertIsNone(self.store.expire(""))

    def test_decide_after_expire_keeps_the_expired_state(self):
        self.create()
        self.store.expire("abcdefgh")

        decided = self.store.decide("abcdefgh", "approved", OWNER, NOW)

        self.assertEqual(decided.state, "expired")
        self.assertEqual(self.store.get_request("abcdefgh").state, "expired")

    def test_decide_unknown_short_id_returns_none(self):
        self.assertIsNone(self.store.decide("does-not-exist", "approved", OWNER, NOW))
        self.assertIsNone(self.store.decide("", "approved", OWNER, NOW))


class ScriptApprovalTest(unittest.TestCase):
    """T033: loại ``script`` chỉ ghi quyết định, không bao giờ gọi OpsQueue.approve."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.queue = OpsQueue(str(pathlib.Path(self.tmp.name) / "ops.db"))
        self.addCleanup(self.queue.close)
        self.store = ApprovalStore(str(pathlib.Path(self.tmp.name) / "approvals.db"))
        self.addCleanup(self.store.close)
        self.fake = FakeTelegram()
        self.settings = ApprovalSettings(
            chat_id=CHAT_ID,
            message_thread_id=THREAD_ID,
            owner_id=OWNER,
            target_queues={"telegram-main": str(pathlib.Path(self.tmp.name) / "ops.db")},
            state_db=str(pathlib.Path(self.tmp.name) / "approvals.db"),
        )
        self.service = ApprovalService(
            self.settings,
            self.store,
            {"telegram-main": self.queue},
            bot_token=TOKEN,
            transport=self.fake,
            clock=lambda: NOW,
        )

    def press(self, request, *, action=ACTION_APPROVE, from_id=OWNER, update_id=1):
        self.fake.updates.append(
            callback_update(
                update_id,
                callback_data(action, request.kind, request.short_id),
                from_id=from_id,
                message_id=request.message_id,
            )
        )
        return self.service.tick(NOW)

    def post_script(self, pinned_hash=SCRIPT_DIGEST):
        return self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản vn-0001",
            pinned_hash=pinned_hash,
        )

    def test_post_script_request_stores_the_pinned_digest_without_a_manifest(self):
        request = self.post_script()

        self.assertEqual(request.kind, "script")
        self.assertEqual(request.package_hash, SCRIPT_DIGEST)
        self.assertEqual(request.pinned_hash, SCRIPT_DIGEST)
        self.assertIsNone(request.targets)
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(
            self.store.get_request(request.short_id).pinned_hash, SCRIPT_DIGEST
        )
        body = self.fake.bodies("sendMessage")[0]
        self.assertIn("Duyệt kịch bản", body["text"])
        self.assertNotIn("Đăng lên", body["text"])
        self.assertIn("Bấm ✅ để dựng video hoặc ❌ để từ chối.", body["text"])
        self.assertNotIn("xếp hàng đăng", body["text"])
        self.assertEqual(
            body["reply_markup"]["inline_keyboard"][0][0]["callback_data"],
            f"approve:script:{request.short_id}",
        )

    def test_script_request_does_not_upload_a_video(self):
        request = self.post_script()

        self.assertEqual(self.fake.video_calls(), [])
        self.assertIsNone(request.video_message_id)
        body = self.fake.bodies("sendMessage")[0]
        self.assertNotIn("reply_parameters", body)

    def test_script_request_without_a_pinned_digest_is_refused(self):
        for value in (None, "", "   "):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.post_script(pinned_hash=value)

        self.assertEqual(self.fake.bodies("sendMessage"), [])
        conn = sqlite3.connect(self.settings.state_db)
        try:
            count = conn.execute(
                "SELECT COUNT(*) FROM approval_requests"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 0)

    def test_owner_script_approval_records_decision_without_queueing(self):
        request = self.post_script()

        outcomes = self.press(request)

        self.assertTrue(outcomes[0].authorized)
        self.assertEqual(outcomes[0].accounts, ())
        self.assertEqual(self.store.get_request(request.short_id).state, "approved")
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn("Đang xử lý", self.fake.answers[-1]["text"])
        self.assertIn(
            "✅ Đã duyệt kịch bản",
            self.fake.bodies("editMessageText")[-1]["text"],
        )

    def test_stranger_script_press_does_not_approve(self):
        request = self.post_script()

        with self.assertLogs(level=logging.WARNING):
            outcomes = self.press(request, from_id=STRANGER)

        self.assertFalse(outcomes[0].authorized)
        self.assertEqual(self.store.get_request(request.short_id).state, "pending")
        self.assertEqual(self.queue.list_jobs(), [])

    def test_reject_script_records_decision_without_jobs(self):
        request = self.post_script()

        self.press(request, action=ACTION_REJECT)

        self.assertEqual(self.store.get_request(request.short_id).state, "rejected")
        self.assertEqual(self.queue.list_jobs(), [])

    def test_startup_deletes_old_unposted_requests_only(self):
        self.store.create_request(
            short_id="orphan001",
            kind=KIND_SCRIPT,
            content_id=CONTENT_ID,
            created_at=NOW - 600,
        )
        self.store.create_request(
            short_id="recent001",
            kind=KIND_SCRIPT,
            content_id=CONTENT_ID,
            created_at=NOW - 10,
        )
        self.store.create_request(
            short_id="posted001",
            kind=KIND_SCRIPT,
            content_id=CONTENT_ID,
            created_at=NOW - 600,
        )
        self.store.set_message_id("posted001", "1")

        ApprovalService(
            self.settings,
            self.store,
            {"telegram-main": self.queue},
            bot_token=TOKEN,
            transport=self.fake,
            clock=lambda: NOW,
        )

        self.assertIsNone(self.store.get_request("orphan001"))
        self.assertEqual(self.store.get_request("recent001").state, "pending")
        self.assertEqual(self.store.get_request("posted001").state, "pending")

    def test_service_get_request_reads_by_short_id(self):
        request = self.post_script()

        found = self.service.get_request(request.short_id)

        self.assertEqual(found.short_id, request.short_id)
        self.assertEqual(found.pinned_hash, SCRIPT_DIGEST)
        self.assertIsNone(self.service.get_request("does-not-exist"))
        self.assertIsNone(self.service.get_request(""))

    def test_latest_request_is_scoped_by_kind_and_content(self):
        script = self.post_script()

        self.assertEqual(
            self.service.latest_request(KIND_SCRIPT, CONTENT_ID).short_id,
            script.short_id,
        )
        self.assertIsNone(self.service.latest_request("package", CONTENT_ID))
        self.assertIsNone(self.service.latest_request(KIND_SCRIPT, "vn-9999"))

    def test_sent_only_skips_a_request_without_message_id(self):
        self.store.create_request(
            short_id="abcdefgh",
            kind=KIND_SCRIPT,
            content_id=CONTENT_ID,
            created_at=NOW,
        )

        self.assertIsNone(
            self.service.latest_request(KIND_SCRIPT, CONTENT_ID, sent_only=True)
        )
        self.assertEqual(
            self.service.latest_request(KIND_SCRIPT, CONTENT_ID).short_id,
            "abcdefgh",
        )


QA_RULES_OK = (
    "duration",
    "aspect",
    "audio",
    "subtitles",
    "third_party",
    "clip_length",
    "assets",
    "captions",
    "ai_disclosure",
)
AUTO_DISCLOSURE = {
    "synthetic_voice": True,
    "synthetic_images": False,
    "label": "Giọng đọc tạo bằng AI",
}
AUTO_REPORT = {
    "video": {"file": "video.mp4"},
    "assets": [
        {
            "file": "assets/anh.jpg",
            "source": "https://example.com/anh",
            "license": "cc-by",
        }
    ],
    "audio": {
        "files": [
            {
                "file": "music/nhac.wav",
                "source": "https://example.com/nhac",
                "license": "cc0",
            }
        ]
    },
    "ai_disclosure": dict(AUTO_DISCLOSURE),
}
SCRIPT_YAML = (
    "version: 1\n"
    "video:\n"
    "  title: Chuyện lạ hôm nay\n"
    "  ai_disclosure:\n"
    "    synthetic_voice: true\n"
    "    synthetic_images: false\n"
    "    label: Giọng đọc tạo bằng AI\n"
)


class ApprovalDelegationTest(unittest.TestCase):
    """Ủy quyền tự duyệt bằng tin nhắn tự nhiên của Giám đốc (T058)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()
        self.queue_path = str(pathlib.Path(self.tmp.name) / "ops.db")
        self.queue = OpsQueue(self.queue_path)
        self.addCleanup(self.queue.close)
        self.store = ApprovalStore(
            str(pathlib.Path(self.tmp.name) / "approvals.db")
        )
        self.addCleanup(self.store.close)
        self.fake = FakeTelegram()
        self.now = [NOW]
        self.settings = ApprovalSettings(
            chat_id=CHAT_ID,
            message_thread_id=THREAD_ID,
            owner_id=OWNER,
            target_queues={
                "telegram-main": self.queue_path,
                "telegram-channel": self.queue_path,
            },
            state_db=str(pathlib.Path(self.tmp.name) / "approvals.db"),
            delegation_enabled=True,
        )
        self.service = self.make_service()
        self.addCleanup(self.service.close)

    def make_service(
        self,
        settings=None,
        store=None,
        queues=None,
        reader=None,
        telegram_username=None,
    ):
        return ApprovalService(
            settings or self.settings,
            store or self.store,
            queues
            or {"telegram-main": self.queue, "telegram-channel": self.queue},
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
            job_state_reader=reader,
            telegram_username=telegram_username,
        )

    def disabled_service(self):
        return self.make_service(
            replace(self.settings, delegation_enabled=False)
        )

    def send(self, text, *, update_id=1, **kwargs):
        kwargs.setdefault("date", int(self.now[0]))
        self.fake.updates.append(
            message_update(update_id, text, **kwargs)
        )
        return self.service.tick(self.now[0])

    def texts(self):
        return [body.get("text", "") for body in self.fake.bodies("sendMessage")]

    def confirmations(self):
        return [
            text
            for text in self.texts()
            if text.startswith(("Đã ủy quyền", "Đã thu hồi", "Em chưa rõ"))
        ]

    def auto_edits(self):
        return [
            body["text"]
            for body in self.fake.bodies("editMessageText")
            if "Tự duyệt theo ủy quyền" in body.get("text", "")
        ]

    def write_auto_package(self, content_id=CONTENT_ID, **overrides):
        report = json.loads(json.dumps(AUTO_REPORT))
        report.update(overrides.pop("report", {}))
        disclosure = overrides.pop("disclosure", dict(AUTO_DISCLOSURE))
        qa = overrides.pop("qa", {"version": 1, "passed": True, "rules": list(QA_RULES_OK)})
        brand_guard = overrides.pop("brand_guard", {"score": 4, "passed": True})
        return write_package(
            self.root,
            content_id=content_id,
            qa=qa,
            report=report,
            disclosure=disclosure,
            brand_guard=brand_guard,
            **overrides,
        )

    def write_auto_script(self, content_id=CONTENT_ID, **overrides):
        disclosure = overrides.pop("disclosure", dict(AUTO_DISCLOSURE))
        return write_package(
            self.root,
            content_id=content_id,
            script=SCRIPT_YAML,
            state="draft",
            disclosure=disclosure,
            brand_guard=overrides.pop(
                "brand_guard", {"score": 4, "passed": True}
            ),
            **overrides,
        )

    # ------------------------------------------------------------- người gửi

    def test_only_the_owner_in_the_approval_chat_can_grant(self):
        for update_id, kwargs in enumerate(
            (
                {"from_id": STRANGER},
                {"chat_id": "-1009999999999"},
                {"thread_id": THREAD_ID + 1},
            ),
            start=1,
        ):
            with self.subTest(**kwargs):
                self.send("em tự duyệt đi", update_id=update_id, **kwargs)

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(self.confirmations(), [])

    def test_single_topic_grants_only_in_the_shared_topic(self):
        service = self.make_service(
            replace(self.settings, message_thread_id=777)
        )
        self.addCleanup(service.close)

        # Topic cũ không còn là topic duyệt: lệnh cấp quyền ở đó bị bỏ qua.
        self.fake.updates.append(
            message_update(
                1,
                "tự duyệt 24 giờ",
                date=int(self.now[0]),
                thread_id=THREAD_ID,
            )
        )
        service.tick(self.now[0])
        self.assertIsNone(self.store.active_delegation(self.now[0]))

        self.fake.updates.append(
            message_update(
                2,
                "tự duyệt 24 giờ",
                date=int(self.now[0]),
                thread_id=777,
            )
        )
        service.tick(self.now[0])
        delegation = self.store.active_delegation(self.now[0])
        self.assertIsNotNone(delegation)
        self.assertEqual(delegation.max_videos_per_day, 3)

    def staff_line_reply(
        self,
        *,
        sender_id=BOT_ID,
        sender_is_bot=True,
        chat_id=CHAT_ID,
        thread_id=THREAD_ID,
    ):
        reply = {
            "message_id": 500,
            "from": {"id": sender_id},
            "chat": {"id": int(chat_id)},
            "message_thread_id": thread_id,
        }
        if sender_is_bot:
            reply["from"]["is_bot"] = True
        return reply

    def test_replying_to_a_staff_line_grants_in_the_shared_topic(self):
        service = self.make_service(
            replace(self.settings, message_thread_id=777)
        )
        self.addCleanup(service.close)
        self.fake.updates.append(
            message_update(
                1,
                "tự duyệt 24 giờ",
                date=int(self.now[0]),
                thread_id=777,
                reply_to_message=self.staff_line_reply(thread_id=777),
            )
        )

        service.tick(self.now[0])

        delegation = self.store.active_delegation(self.now[0])
        self.assertIsNotNone(delegation)
        self.assertEqual(delegation.max_videos_per_day, 3)

    def test_replying_to_a_person_or_another_bot_never_grants(self):
        service = self.make_service(
            replace(self.settings, message_thread_id=777)
        )
        self.addCleanup(service.close)
        for update_id, sender_id, is_bot in (
            (1, STRANGER, False),
            (2, BOT_ID + 1, True),
        ):
            with self.subTest(sender=sender_id, is_bot=is_bot):
                self.fake.updates.append(
                    message_update(
                        update_id,
                        "tự duyệt 24 giờ",
                        date=int(self.now[0]),
                        thread_id=777,
                        reply_to_message=self.staff_line_reply(
                            sender_id=sender_id,
                            sender_is_bot=is_bot,
                            thread_id=777,
                        ),
                    )
                )
                service.tick(self.now[0])
                self.assertIsNone(self.store.active_delegation(self.now[0]))

        self.assertTrue(
            any(
                "trả lời tin của người khác" in text
                for text in self.texts()
            )
        )

    def test_replying_to_the_bot_in_another_topic_or_chat_never_grants(self):
        service = self.make_service(
            replace(self.settings, message_thread_id=777)
        )
        self.addCleanup(service.close)
        for update_id, reply in enumerate(
            (
                self.staff_line_reply(thread_id=THREAD_ID),
                self.staff_line_reply(
                    chat_id="-1009999999999", thread_id=777
                ),
            ),
            start=1,
        ):
            with self.subTest(reply=reply):
                self.fake.updates.append(
                    message_update(
                        update_id,
                        "tự duyệt 24 giờ",
                        date=int(self.now[0]),
                        thread_id=777,
                        reply_to_message=reply,
                    )
                )
                service.tick(self.now[0])
                self.assertIsNone(self.store.active_delegation(self.now[0]))

    def test_a_non_owner_replying_to_a_staff_line_never_grants(self):
        service = self.make_service(
            replace(self.settings, message_thread_id=777)
        )
        self.addCleanup(service.close)
        self.fake.updates.append(
            message_update(
                1,
                "tự duyệt 24 giờ",
                from_id=STRANGER,
                date=int(self.now[0]),
                thread_id=777,
                reply_to_message=self.staff_line_reply(thread_id=777),
            )
        )

        service.tick(self.now[0])

        self.assertIsNone(self.store.active_delegation(self.now[0]))

    def test_a_failed_get_me_fails_closed_and_is_cached(self):
        service = self.make_service(
            replace(self.settings, message_thread_id=777)
        )
        self.addCleanup(service.close)
        self.fake.failures["getMe"] = (
            500,
            b'{"ok": false, "description": "Internal Server Error"}',
        )

        def send_reply(update_id, date):
            self.fake.updates.append(
                message_update(
                    update_id,
                    "tự duyệt 24 giờ",
                    date=int(date),
                    thread_id=777,
                    reply_to_message=self.staff_line_reply(thread_id=777),
                )
            )
            service.tick(date)

        send_reply(1, self.now[0])
        send_reply(2, self.now[0])
        self.assertIsNone(self.store.active_delegation(self.now[0]))
        # Lỗi getMe được nhớ 5 phút: hai tin liên tiếp chỉ gọi một lần.
        self.assertEqual(len(self.fake.bodies("getMe")), 1)

        self.now[0] += OWN_BOT_ID_RETRY_SECONDS + 1
        send_reply(3, self.now[0])
        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(len(self.fake.bodies("getMe")), 2)

    def test_a_bot_message_never_grants(self):
        self.send("em tự duyệt đi", is_bot=True)

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(self.confirmations(), [])

    def test_card_text_mentioning_delegation_cannot_grant(self):
        write_package(self.root)
        request = self.disabled_service().post_request(CONTENT_ID)
        self.fake.updates.append(
            {
                "update_id": 1,
                "callback_query": {
                    "id": "callback-text",
                    "from": {"id": OWNER},
                    "data": self.reject_data(request),
                    "message": {
                        "message_id": int(request.message_id),
                        "chat": {"id": int(CHAT_ID)},
                        "message_thread_id": THREAD_ID,
                        "text": "ủy quyền tự duyệt 2 ngày",
                    },
                },
            }
        )

        self.service.tick(self.now[0])

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(self.confirmations(), [])

    @staticmethod
    def reject_data(request):
        return callback_data(ACTION_REJECT, request.kind, request.short_id)

    # ---------------------------------------------------------------- ý định

    def test_defaults_are_24_hours_and_3_videos(self):
        self.send("em tự duyệt đi")

        delegation = self.store.active_delegation(self.now[0])
        self.assertIsNotNone(delegation)
        self.assertEqual(delegation.expires_at, NOW + 24 * 3600)
        self.assertEqual(delegation.max_videos_per_day, 3)
        confirmation = self.confirmations()[-1]
        expected = datetime.fromtimestamp(
            NOW + 24 * 3600, SAIGON
        ).strftime("%H:%M ngày %d/%m")
        self.assertIn(expected, confirmation)
        self.assertIn("tối đa 3 video/ngày", confirmation)
        self.assertIn("dừng tự duyệt", confirmation)

    def test_parses_duration_and_video_limit(self):
        self.send("ủy quyền tự duyệt trong 2 ngày, tối đa 5 video/ngày")

        delegation = self.store.active_delegation(self.now[0])
        self.assertEqual(delegation.expires_at, NOW + 48 * 3600)
        self.assertEqual(delegation.max_videos_per_day, 5)

    def test_caps_duration_and_daily_videos(self):
        self.send("ủy quyền 30 ngày, 50 video mỗi ngày")

        delegation = self.store.active_delegation(self.now[0])
        self.assertEqual(delegation.expires_at, NOW + 7 * 24 * 3600)
        self.assertEqual(delegation.max_videos_per_day, 10)

    def test_ambiguous_question_gets_one_clarifying_reply(self):
        self.send("ủy quyền không?")

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(len(self.confirmations()), 1)
        self.assertIn("chưa rõ", self.confirmations()[0])

    def test_mixed_grant_and_revoke_words_never_grant(self):
        self.send("thu hồi hay ủy quyền?")

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(len(self.confirmations()), 1)

    def test_failed_confirmation_means_no_delegation(self):
        self.fake.failures["sendMessage"] = (
            500,
            json.dumps({"ok": False, "description": "lỗi máy chủ"}).encode(),
        )

        self.send("em tự duyệt đi")

        self.assertIsNone(self.store.active_delegation(self.now[0]))

    def test_a_second_grant_replaces_the_first(self):
        self.send("tự duyệt 1 ngày", update_id=1)
        self.send("tự duyệt 2 ngày", update_id=2)

        delegation = self.store.active_delegation(self.now[0])
        self.assertEqual(delegation.expires_at, NOW + 48 * 3600)
        events = [event.event for event in self.store.delegation_events()]
        self.assertIn("superseded", events)
        self.assertEqual(events.count("granted"), 2)

    def pending_package(
        self,
        content_id,
        index,
        *,
        message_id="777",
        video_message_id="778",
    ):
        self.write_auto_package(content_id=content_id)
        digest = package.current_hash_of(content_id, str(self.root))
        short_id = f"pending{index:02d}"
        self.store.create_request(
            short_id=short_id,
            kind=KIND_PACKAGE,
            content_id=content_id,
            created_at=self.now[0],
            package_hash=digest,
            targets=("telegram-main", "telegram-channel"),
        )
        if message_id is not None:
            self.store.set_message_id(short_id, str(message_id), "Duyệt gói")
            self.store.set_video_message_id(short_id, str(video_message_id))
        request = self.store.get_request(short_id)
        assert request is not None
        return request

    def test_stop_phrases_revoke_instead_of_granting(self):
        phrases = (
            "ngưng tự duyệt",
            "ngừng tự duyệt",
            "hủy tự duyệt",
            "huỷ tự duyệt",
            "bỏ tự duyệt",
            "thôi tự duyệt",
            "tạm dừng tự duyệt",
            "dừng tự quyết",
            "đừng ủy quyền",
            "đừng tự quyết",
            "dừng uỷ quyền",
            "không ủy quyền",
            "tắt tự duyệt",
        )
        for index, phrase in enumerate(phrases, start=1):
            with self.subTest(phrase=phrase):
                self.send(
                    "tự duyệt trong 1 giờ",
                    update_id=index * 10,
                    message_id=1000 + index * 10,
                )
                self.assertIsNotNone(
                    self.store.active_delegation(self.now[0])
                )

                self.send(
                    phrase,
                    update_id=index * 10 + 1,
                    message_id=1000 + index * 10 + 1,
                )

                self.assertIsNone(self.store.active_delegation(self.now[0]))
                self.assertIn("Đã thu hồi", self.confirmations()[-1])

    def test_old_and_new_tone_mark_spellings_match(self):
        self.send("uỷ quyền tự duyệt trong 2 ngày", update_id=1)
        delegation = self.store.active_delegation(self.now[0])
        self.assertIsNotNone(delegation)
        self.assertEqual(delegation.expires_at, NOW + 48 * 3600)

        self.send("huỷ uỷ quyền", update_id=2)

        self.assertIsNone(self.store.active_delegation(self.now[0]))

    def test_nfd_input_is_normalized_before_matching(self):
        grant = unicodedata.normalize(
            "NFD", "ủy quyền tự duyệt trong 2 ngày"
        )
        self.send(grant, update_id=1)

        delegation = self.store.active_delegation(self.now[0])
        self.assertIsNotNone(delegation)
        self.assertEqual(delegation.expires_at, NOW + 48 * 3600)

        revoke = unicodedata.normalize("NFD", "dừng tự duyệt")
        self.send(revoke, update_id=2)

        self.assertIsNone(self.store.active_delegation(self.now[0]))

    def test_forwarded_via_bot_and_reply_messages_never_grant(self):
        sources = (
            {"forward_origin": {"type": "user"}},
            {"forward_date": int(NOW) - 10},
            {"forward_from": {"id": OWNER}},
            {"forward_from_chat": {"id": int(CHAT_ID)}},
            {"forward_sender_name": "Ai đó"},
            {"via_bot": {"id": 999}},
            {"reply_to_message": {"message_id": 55, "text": "ủy quyền đi"}},
        )
        for index, extra in enumerate(sources, start=1):
            with self.subTest(source=tuple(extra)):
                self.send(
                    "em tự duyệt đi",
                    update_id=index,
                    message_id=2000 + index,
                    **extra,
                )

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(self.confirmations(), [])

    def test_plain_tu_quyet_about_a_task_asks_instead_of_granting(self):
        for index, text in enumerate(
            ("Hermes tự quyết tiêu đề đi", "tự quyết"), start=1
        ):
            with self.subTest(text=text):
                self.send(text, update_id=index, message_id=3000 + index)
                self.assertIsNone(
                    self.store.active_delegation(self.now[0])
                )
                self.assertIn("chưa rõ", self.confirmations()[-1])

    def test_decimal_durations_round_to_whole_hours(self):
        cases = (
            ("ủy quyền 0,5 ngày", 12 * 3600),
            ("ủy quyền 1.5 giờ", 2 * 3600),
            ("ủy quyền 1,5 ngày", 36 * 3600),
        )
        for index, (text, expected) in enumerate(cases, start=1):
            with self.subTest(text=text):
                self.send(
                    text,
                    update_id=index * 2,
                    message_id=4000 + index,
                )
                delegation = self.store.active_delegation(self.now[0])
                self.assertIsNotNone(delegation)
                self.assertEqual(
                    delegation.expires_at, NOW + expected
                )
                self.send(
                    "dừng tự duyệt",
                    update_id=index * 2 + 1,
                    message_id=4100 + index,
                )

    def test_unparsed_or_partial_durations_ask_instead_of_defaulting(self):
        cases = (
            "tự duyệt 30 phút",
            "tự duyệt 3h30",
            "tự duyệt 1 gio",
            "tự duyệt đến 5pm",
            "tự duyệt 2 tiếng rưỡi",
            "tự duyệt 0 giờ",
            "tự duyệt 0,1 giờ",
            "tự duyệt 0 ngày",
            "tự duyệt 0h",
            "tự duyệt 0,1h",
            "tự duyệt 0,25 giờ",
        )
        for index, text in enumerate(cases, start=1):
            with self.subTest(text=text):
                self.send(text, update_id=index, message_id=4200 + index)
                self.assertIsNone(
                    self.store.active_delegation(self.now[0])
                )
                self.assertIn("chưa rõ", self.confirmations()[-1])

    def test_grant_allowlist_matches_accented_words_not_folded_tones(self):
        cases = {
            "em tự duyệt 2 ngày 3 video nhé": "grant",
            "ủy quyền tự duyệt 24h": "grant",
            "uỷ quyền tự duyệt trong 2 ngày": "grant",
            "từ giờ em tự duyệt nhé": "grant",
            "cho phép tự duyệt 1 ngày 5 video": "grant",
            "em tự duyệt đi": "grant",
            "tự duyệt trong 1 giờ": "grant",
            "ủy quyền 0,5 ngày": "grant",
            "ngưng tự duyệt": "revoke",
            "ngừng tự duyệt": "revoke",
            "hủy tự duyệt": "revoke",
            "huỷ tự duyệt": "revoke",
            "bỏ tự duyệt": "revoke",
            "thôi tự duyệt": "revoke",
            "tạm dừng tự duyệt": "revoke",
            "dừng tự quyết": "revoke",
            "đừng ủy quyền": "revoke",
            "đừng tự quyết": "revoke",
            "dừng uỷ quyền": "revoke",
            "không ủy quyền": "revoke",
            "tắt tự duyệt": "revoke",
            "cấm tự duyệt": "revoke",
            "stop tự duyệt": "revoke",
            "ko tự duyệt": "revoke",
            "k tự duyệt": "revoke",
            "sử dụng bộ tự duyệt": "revoke",
            "tất cả tự duyệt": "revoke",
            "thời hạn tự duyệt": "revoke",
            "chớ tự duyệt": "revoke",
            "chớ ủy quyền nhé": "revoke",
            "chớ cho tự duyệt": "revoke",
            "tự duyệt thì sao": "clarify",
            "có nên ủy quyền tự duyệt": "clarify",
            "tôi đâu có ủy quyền tự duyệt": "clarify",
            "hổng ủy quyền tự duyệt": "clarify",
            "chẳng tự duyệt": "clarify",
            "ủy quyền tự duyệt tối đa bao nhiêu video": "clarify",
            "khi nào tự duyệt": "clarify",
            "tôi sẽ ủy quyền tự duyệt sau": "clarify",
            "Hermes tự quyết tiêu đề đi": "clarify",
            "tự quyết": "clarify",
            "tự duyệt là gì": "clarify",
            "tự duyệt?": "clarify",
            "ủy quyền không?": "clarify",
            "thu hồi hay ủy quyền?": "clarify",
            "chờ ủy quyền": "clarify",
            "chờ tự duyệt": "clarify",
            "chợ tự duyệt": "clarify",
            "dì tự duyệt": "clarify",
            "nhà tự duyệt": "clarify",
            "nhẹ tự duyệt": "clarify",
            "ánh tự duyệt": "clarify",
            "êm tự duyệt": "clarify",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(
                    parse_delegation_intent(text).action, expected
                )

    def test_allowlisted_imperative_grants_are_parsed(self):
        cases = {
            "em tự duyệt 2 ngày 3 video nhé": (48.0, 3),
            "ủy quyền tự duyệt 24h": (24.0, None),
            "từ giờ em tự duyệt nhé": (None, None),
            "cho phép tự duyệt 1 ngày 5 video": (24.0, 5),
        }
        for text, (hours, videos) in cases.items():
            with self.subTest(text=text):
                intent = parse_delegation_intent(text)
                self.assertEqual(intent.action, "grant")
                self.assertEqual(intent.hours, hours)
                self.assertEqual(intent.videos, videos)

        self.send(
            "em tự duyệt 2 ngày 3 video nhé",
            update_id=1,
            message_id=4501,
        )
        delegation = self.store.active_delegation(self.now[0])
        self.assertIsNotNone(delegation)
        self.assertEqual(delegation.expires_at, NOW + 48 * 3600)
        self.assertEqual(delegation.max_videos_per_day, 3)

    def test_non_imperative_delegation_mentions_never_grant(self):
        cases = (
            "tự duyệt thì sao",
            "có nên ủy quyền tự duyệt",
            "tôi đâu có ủy quyền tự duyệt",
            "hổng ủy quyền tự duyệt",
            "chẳng tự duyệt",
            "ủy quyền tự duyệt tối đa bao nhiêu video",
            "khi nào tự duyệt",
            "tôi sẽ ủy quyền tự duyệt sau",
        )
        for index, text in enumerate(cases, start=1):
            with self.subTest(text=text):
                intent = parse_delegation_intent(text)
                self.assertNotEqual(intent.action, "grant")
                self.assertEqual(intent.action, "clarify")
                self.send(text, update_id=index, message_id=4600 + index)
                self.assertIsNone(
                    self.store.active_delegation(self.now[0])
                )
                self.assertIn("chưa rõ", self.confirmations()[-1])
        self.assertFalse(
            any(text.startswith("Đã ủy quyền") for text in self.texts())
        )

    def test_gap_phrases_never_grant(self):
        cases = {
            "stop tự duyệt": "revoke",
            "cấm tự duyệt": "revoke",
            "ko tự duyệt": "revoke",
            "k tự duyệt": "revoke",
            "không tự duyệt": "revoke",
            "tự duyệt là gì": "clarify",
            "tự duyệt?": "clarify",
            "sử dụng bộ tự duyệt": "revoke",
            "tất cả tự duyệt": "revoke",
            "thời hạn tự duyệt": "revoke",
        }
        for index, (text, expected) in enumerate(cases.items(), start=1):
            with self.subTest(text=text):
                intent = parse_delegation_intent(text)
                self.assertNotEqual(intent.action, "grant")
                self.assertEqual(intent.action, expected)
                self.send(text, update_id=index, message_id=4300 + index)
                self.assertIsNone(
                    self.store.active_delegation(self.now[0])
                )

    def test_topic_root_reply_does_not_block_a_delegation_message(self):
        cases = (
            {"reply_to_message": {"message_id": THREAD_ID}},
            {
                "reply_to_message": {"message_id": THREAD_ID},
                "is_topic_message": True,
            },
        )
        for index, extra in enumerate(cases, start=1):
            with self.subTest(extra=tuple(extra)):
                self.send(
                    "em tự duyệt đi",
                    update_id=index * 20,
                    message_id=4400 + index,
                    **extra,
                )
                self.assertIsNotNone(
                    self.store.active_delegation(self.now[0])
                )
                self.send(
                    "dừng tự duyệt",
                    update_id=index * 20 + 1,
                    message_id=4410 + index,
                )

    def test_topic_reply_quoting_other_content_still_blocks(self):
        self.send(
            "em tự duyệt đi",
            update_id=1,
            message_id=4420,
            is_topic_message=True,
            reply_to_message={"message_id": 55, "text": "ủy quyền đi"},
        )

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(self.confirmations(), [])

    def test_messages_older_than_two_minutes_are_ignored(self):
        self.send(
            "em tự duyệt đi",
            update_id=1,
            message_id=5001,
            date=int(NOW) - 121,
        )

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(self.confirmations(), [])

    def test_stale_revoke_is_still_honoured(self):
        self.send("tự duyệt 1 giờ", update_id=1, message_id=5003)
        self.assertIsNotNone(self.store.active_delegation(self.now[0]))

        self.send(
            "dừng tự duyệt",
            update_id=2,
            message_id=5004,
            date=int(NOW) - 3600,
        )

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertIn("Đã thu hồi", self.confirmations()[-1])

    def test_reply_and_forwarded_revoke_are_still_honoured(self):
        for index, extra in enumerate(
            (
                {"reply_to_message": {"message_id": 55, "text": "tin khác"}},
                {"forward_origin": {"type": "user"}},
                {"via_bot": {"id": 999}},
            ),
            start=1,
        ):
            with self.subTest(source=tuple(extra)):
                self.send(
                    "tự duyệt 1 giờ",
                    update_id=index * 10,
                    message_id=5100 + index * 10,
                )
                self.assertIsNotNone(
                    self.store.active_delegation(self.now[0])
                )

                self.send(
                    "dừng tự duyệt",
                    update_id=index * 10 + 1,
                    message_id=5101 + index * 10,
                    **extra,
                )

                self.assertIsNone(self.store.active_delegation(self.now[0]))
                self.assertIn("Đã thu hồi", self.confirmations()[-1])

    def test_a_crash_before_the_revoke_does_not_mark_the_message_seen(self):
        self.send("tự duyệt 1 giờ", update_id=1, message_id=5005)
        message = message_update(
            2, "dừng tự duyệt", message_id=5006
        )["message"]
        original = self.store.revoke_delegation

        def crashing(*args, **kwargs):
            raise RuntimeError("tiến trình chết trước khi thu hồi")

        self.store.revoke_delegation = crashing
        self.addCleanup(setattr, self.store, "revoke_delegation", original)
        with self.assertRaises(RuntimeError):
            self.service._handle_owner_message(message, self.now[0])

        self.store.revoke_delegation = original
        self.service._handle_owner_message(message, self.now[0])

        self.assertIsNone(self.store.active_delegation(self.now[0]))

    def test_a_crash_after_the_revoke_never_loses_the_revoke(self):
        self.send("tự duyệt 1 giờ", update_id=1, message_id=5007)
        message = message_update(
            2, "dừng tự duyệt", message_id=5008
        )["message"]
        original = self.store.mark_delegation_message_seen

        def crashing(*args, **kwargs):
            raise RuntimeError("tiến trình chết sau khi thu hồi")

        self.store.mark_delegation_message_seen = crashing
        self.addCleanup(
            setattr, self.store, "mark_delegation_message_seen", original
        )
        with self.assertRaises(RuntimeError):
            self.service._handle_owner_message(message, self.now[0])

        self.assertIsNone(self.store.active_delegation(self.now[0]))

    def test_a_failed_revoke_is_redelivered_on_the_next_tick(self):
        self.send("tự duyệt 1 giờ", update_id=1, message_id=5009)
        self.fake.updates.append(
            message_update(2, "dừng tự duyệt", message_id=5010)
        )
        original = self.store.revoke_delegation
        calls = {"count": 0}

        def flaky_revoke(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise sqlite3.OperationalError("database is locked")
            return original(*args, **kwargs)

        self.store.revoke_delegation = flaky_revoke
        self.addCleanup(setattr, self.store, "revoke_delegation", original)

        self.service.tick(self.now[0])

        self.assertIsNotNone(self.store.active_delegation(self.now[0]))
        # Offset dừng tại chính update lỗi để getUpdates trả lại lần sau.
        self.assertEqual(self.store.offset(), 2)

        self.service.tick(self.now[0])

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertIn("Đã thu hồi", self.confirmations()[-1])

    def test_expiry_is_measured_from_the_message_date(self):
        self.send(
            "tự duyệt 1 giờ",
            update_id=1,
            message_id=5002,
            date=int(NOW) - 60,
        )

        delegation = self.store.active_delegation(self.now[0])
        self.assertIsNotNone(delegation)
        self.assertEqual(delegation.expires_at, NOW - 60 + 3600)

    def test_stale_and_forwarded_owner_messages_get_one_short_reply(self):
        stale = message_update(
            1,
            "em tự duyệt đi",
            message_id=6400,
            date=int(NOW) - 3600,
        )
        self.fake.updates.append(stale)
        self.fake.updates.append(
            dict(stale, update_id=2)
        )
        self.service.tick(self.now[0])

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        stale_replies = [
            body
            for body in self.fake.bodies("sendMessage")
            if "quá cũ" in body.get("text", "")
        ]
        self.assertEqual(len(stale_replies), 1)
        self.assertEqual(stale_replies[0]["message_thread_id"], THREAD_ID)
        self.assertEqual(
            stale_replies[0]["reply_parameters"]["message_id"], 6400
        )

        forwarded = message_update(
            3,
            "em tự duyệt đi",
            message_id=6401,
            forward_origin={"type": "user"},
        )
        self.fake.updates.append(forwarded)
        self.fake.updates.append(dict(forwarded, update_id=4))
        self.service.tick(self.now[0])

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        forward_replies = [
            body
            for body in self.fake.bodies("sendMessage")
            if "chuyển tiếp" in body.get("text", "")
        ]
        self.assertEqual(len(forward_replies), 1)
        self.assertEqual(forward_replies[0]["message_thread_id"], THREAD_ID)
        self.assertEqual(
            forward_replies[0]["reply_parameters"]["message_id"], 6401
        )

    def test_replayed_owner_message_is_applied_once(self):
        self.send(
            "tự duyệt 1 giờ", update_id=1, message_id=6001
        )
        first = self.store.active_delegation(self.now[0])
        self.assertIsNotNone(first)

        self.fake.updates.append(
            message_update(
                2,
                "tự duyệt 5 giờ",
                message_id=6001,
                date=int(self.now[0]),
            )
        )
        self.service.tick(self.now[0])

        current = self.store.active_delegation(self.now[0])
        self.assertEqual(current.id, first.id)
        self.assertEqual(current.expires_at, first.expires_at)
        events = [event.event for event in self.store.delegation_events()]
        self.assertEqual(events.count("granted"), 1)

    def test_dedupe_survives_a_restart(self):
        self.send(
            "tự duyệt 1 giờ", update_id=1, message_id=6002
        )
        first = self.store.active_delegation(self.now[0])
        self.assertIsNotNone(first)

        restarted = self.make_service()
        self.fake.updates.append(
            message_update(
                2,
                "tự duyệt 5 giờ",
                message_id=6002,
                date=int(self.now[0]),
            )
        )
        restarted.tick(self.now[0])

        current = self.store.active_delegation(self.now[0])
        self.assertEqual(current.id, first.id)
        self.assertEqual(current.expires_at, first.expires_at)

    def test_activation_happens_only_after_the_confirmation_is_sent(self):
        request = self.pending_package(CONTENT_ID, 1)
        states = []
        service = self.service

        def inspect(method):
            if method == "sendMessage" and not states:
                states.append(self.store.get_request(request.short_id).state)
                service.auto_approve_pending(self.now[0])

        self.fake.before_call = inspect

        self.send(
            "tự duyệt 1 ngày, tối đa 3 video/ngày",
            update_id=1,
            message_id=6003,
        )

        self.assertEqual(states, ["pending"])
        self.assertIsNotNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )

    def test_null_message_id_is_never_auto_approved(self):
        request = self.pending_package(
            CONTENT_ID, 1, message_id=None, video_message_id=None
        )
        self.send(
            "tự duyệt 1 ngày", update_id=1, message_id=6004
        )

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )

        self.store.set_message_id(request.short_id, "904", "Duyệt gói")
        self.store.set_video_message_id(request.short_id, "905")
        self.service.auto_approve_pending(self.now[0])

        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )

    def test_scripts_also_have_a_daily_cap(self):
        self.send(
            "tự duyệt 1 ngày, tối đa 1 video/ngày",
            update_id=1,
            message_id=6005,
        )
        requests = []
        for index in (1, 2):
            content_id = f"vn-{index:04d}"
            self.write_auto_script(content_id=content_id)
            requests.append(
                self.service.post_request(
                    content_id,
                    kind=KIND_SCRIPT,
                    summary="Duyệt kịch bản",
                    pinned_hash=digest_of(SCRIPT_YAML),
                )
            )

        self.assertEqual(
            self.store.get_request(requests[0].short_id).state, "approved"
        )
        self.assertEqual(
            self.store.get_request(requests[1].short_id).state, "pending"
        )

    def test_disabled_switch_revokes_active_delegation_on_startup(self):
        self.send(
            "tự duyệt 1 ngày", update_id=1, message_id=6006
        )
        self.assertIsNotNone(self.store.active_delegation(self.now[0]))

        self.disabled_service()

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        revocations = [
            event
            for event in self.store.delegation_events()
            if event.event == "revoked"
        ]
        self.assertTrue(revocations)
        delegation = self.store.get_delegation(revocations[0].delegation_id)
        self.assertEqual(delegation.revoke_reason, "disabled")

        self.make_service()
        self.assertIsNone(self.store.active_delegation(self.now[0]))

    def test_simultaneous_auto_approvals_respect_one_remaining_slot(self):
        self.send(
            "tự duyệt 1 ngày, tối đa 2 video/ngày",
            update_id=1,
            message_id=6007,
        )
        already = self.pending_package("vn-0001", 1)
        self.service.auto_approve_pending(self.now[0])
        self.assertEqual(
            self.store.get_request(already.short_id).state, "approved"
        )

        waiting = [
            self.pending_package("vn-0002", 2),
            self.pending_package("vn-0003", 3),
        ]
        original = self.store.count_auto_approved
        barrier = threading.Barrier(2)

        def counting(*args):
            try:
                barrier.wait(timeout=0.3)
            except threading.BrokenBarrierError:
                pass
            return original(*args)

        self.store.count_auto_approved = counting
        self.addCleanup(
            lambda: setattr(
                self.store, "count_auto_approved", original
            )
        )
        threads = [
            threading.Thread(
                target=self.service.auto_approve_pending,
                args=(self.now[0],),
            )
            for _ in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)

        states = [
            self.store.get_request(request.short_id).state
            for request in waiting
        ]
        self.assertEqual(states.count("approved"), 1)
        self.assertEqual(states.count("pending"), 1)

    def test_revocation_cancels_queued_and_failed_delegated_jobs(self):
        self.send(
            "tự duyệt 1 ngày", update_id=1, message_id=6008
        )
        self.write_auto_package()
        request = self.service.post_request(CONTENT_ID)
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.QUEUED}
        )

        class Broken:
            def find_by_key(self, key):
                return None

            def publish(self, key, payload):
                raise PermanentError("nền tảng từ chối")

        self.queue.publish_due(
            NOW,
            Broken(),
            lambda content_id: package.current_hash_of(
                content_id, str(self.root)
            ),
        )
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.FAILED}
        )
        self.send(
            "dừng tự duyệt", update_id=2, message_id=6009
        )

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()},
            {State.CANCELLED},
        )
        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )
        comments = [
            body.get("text", "")
            for body in self.fake.bodies("sendMessage")
            if "reply_parameters" in body
        ]
        self.assertTrue(any("Đã hủy" in text for text in comments))

    def test_expiry_cancels_queued_delegated_jobs(self):
        self.send(
            "tự duyệt 1 giờ", update_id=1, message_id=6013
        )
        self.write_auto_package()
        request = self.service.post_request(CONTENT_ID)
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.QUEUED}
        )

        self.now[0] = NOW + 3601
        self.service.auto_approve_pending(self.now[0])

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()},
            {State.CANCELLED},
        )
        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )
        # Hạn mức ngày đếm từ sổ quyết định tự duyệt, không bị thu hồi xóa.
        self.assertEqual(
            self.store.count_auto_approved(
                "package", NOW - 3600, NOW + 3600
            ),
            1,
        )

    def test_revocation_never_rewinds_a_published_job(self):
        self.send(
            "tự duyệt 1 ngày", update_id=1, message_id=6010
        )
        self.write_auto_package()
        request = self.service.post_request(CONTENT_ID)
        platform = FakePlatform()
        self.queue.publish_due(
            NOW,
            platform,
            lambda content_id: package.current_hash_of(
                content_id, str(self.root)
            ),
        )
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.SENT}
        )

        self.send(
            "dừng tự duyệt", update_id=2, message_id=6011
        )

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.SENT}
        )
        # Job đã đăng không bao giờ bị tua lại/đăng lại; yêu cầu giữ nguyên
        # "approved" để Dispatcher không coi là hết hiệu lực rồi gửi thẻ mới.
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )

    def test_quota_ledger_counts_a_reapproved_request_again(self):
        short_id = "ledger01"
        digest = "sha256:" + "d" * 64
        self.store.create_request(
            short_id=short_id,
            kind=KIND_PACKAGE,
            content_id=CONTENT_ID,
            created_at=NOW,
            package_hash=digest,
            targets=("telegram-main",),
        )
        self.store.set_message_id(short_id, "999", "Duyệt gói")
        delegation = self.store.grant_delegation(
            granted_at=NOW,
            expires_at=NOW + 3 * 24 * 3600,
            max_videos_per_day=1,
            granted_by=OWNER,
        )
        day_a = datetime(2027, 1, 2, 12, 0, tzinfo=SAIGON).timestamp()
        day_b = datetime(2027, 1, 3, 12, 0, tzinfo=SAIGON).timestamp()

        assert self.store.decide_auto(
            short_id, delegation.id, OWNER, day_a
        )[1]
        self.assertIsNotNone(self.store.reopen_auto_approval(short_id))
        assert self.store.decide_auto(
            short_id, delegation.id, OWNER, day_b
        )[1]

        self.assertEqual(
            self.store.count_auto_approved(
                KIND_PACKAGE, day_a - 1, day_a + 1
            ),
            1,
        )
        self.assertEqual(
            self.store.count_auto_approved(
                KIND_PACKAGE, day_b - 1, day_b + 1
            ),
            1,
        )
        connection = sqlite3.connect(self.settings.state_db)
        try:
            rows = connection.execute(
                "SELECT COUNT(*) FROM approval_auto_decisions"
                " WHERE short_id = ?",
                (short_id,),
            ).fetchone()
        finally:
            connection.close()
        self.assertEqual(rows[0], 2)

    def test_regrant_does_not_reset_the_daily_cap(self):
        self.send(
            "tự duyệt 1 ngày, tối đa 3 video/ngày",
            update_id=1,
            message_id=6014,
        )
        requests = []
        for index in range(3):
            content_id = f"vn-{index + 1:04d}"
            self.write_auto_package(content_id=content_id)
            requests.append(self.service.post_request(content_id))
        self.queue.publish_due(
            NOW,
            FakePlatform(),
            lambda content_id: package.current_hash_of(
                content_id, str(self.root)
            ),
        )
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.SENT}
        )

        self.send(
            "dừng tự duyệt", update_id=2, message_id=6015
        )
        for request in requests:
            self.assertEqual(
                self.store.get_request(request.short_id).state, "approved"
            )
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.SENT}
        )

        self.send(
            "tự duyệt 1 ngày, tối đa 3 video/ngày",
            update_id=3,
            message_id=6016,
        )
        self.write_auto_package(content_id="vn-0004")
        fourth = self.service.post_request("vn-0004")

        self.assertEqual(
            self.store.get_request(fourth.short_id).state, "pending"
        )
        self.assertEqual(len(self.queue.list_jobs()), 6)

    def test_withdraw_retries_a_failed_cancel_on_the_next_tick(self):
        self.send(
            "tự duyệt 1 ngày", update_id=1, message_id=6017
        )
        self.write_auto_package()
        request = self.service.post_request(CONTENT_ID)
        original = self.queue.cancel
        calls = []

        failing = [True]

        def flaky(content_id, account):
            calls.append((content_id, account))
            if failing[0]:
                raise RuntimeError("mạng chập chờn")
            return original(content_id, account)

        self.queue.cancel = flaky
        self.addCleanup(setattr, self.queue, "cancel", original)
        self.send(
            "dừng tự duyệt", update_id=2, message_id=6018
        )

        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.QUEUED}
        )

        failing[0] = False
        self.service.tick(self.now[0])

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.CANCELLED}
        )
        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )

    def test_restart_sweeps_a_crash_between_revoke_and_withdraw(self):
        self.send(
            "tự duyệt 1 ngày", update_id=1, message_id=6019
        )
        self.write_auto_package()
        request = self.service.post_request(CONTENT_ID)
        self.store.revoke_delegation(
            self.now[0], reason="revoked", actor_id=OWNER
        )
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.QUEUED}
        )

        self.make_service()

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.CANCELLED}
        )
        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )

    def test_sweep_cancels_a_job_left_queued_by_an_old_withdraw(self):
        self.send(
            "tự duyệt 1 ngày", update_id=1, message_id=6030
        )
        self.write_auto_package()
        request = self.service.post_request(CONTENT_ID)
        # Bản cũ đánh dấu yêu cầu hết hiệu lực trước khi hủy job (lỗi đã sửa),
        # trong khi ủy quyền đã bị thu hồi và commit xong.
        self.store.revoke_delegation(
            self.now[0], reason="revoked", actor_id=OWNER
        )
        self.store.withdraw_auto_approval(
            request.short_id, reason="delegation_revoked"
        )
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.QUEUED}
        )

        self.service.tick(self.now[0])

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.CANCELLED}
        )

    def test_revocation_cancels_a_queued_job_reapproved_under_a_new_short_id(
        self,
    ):
        self.send(
            "tự duyệt 1 ngày, tối đa 3 video/ngày",
            update_id=1,
            message_id=6020,
        )
        self.write_auto_package()
        first = self.service.post_request(CONTENT_ID)
        self.now[0] = NOW + 10
        digest = package.current_hash_of(CONTENT_ID, str(self.root))
        self.store.create_request(
            short_id="again001",
            kind=KIND_PACKAGE,
            content_id=CONTENT_ID,
            created_at=self.now[0],
            package_hash=digest,
            targets=("telegram-main", "telegram-channel"),
        )
        self.store.set_message_id("again001", "881", "Duyệt gói")
        self.store.set_video_message_id("again001", "882")
        self.service.auto_approve_pending(self.now[0])
        self.assertEqual(
            self.store.get_request("again001").state, "approved"
        )

        self.now[0] = NOW + 20
        self.send(
            "dừng tự duyệt", update_id=2, message_id=6021
        )

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.CANCELLED}
        )
        self.assertEqual(
            self.store.get_request(first.short_id).state, "expired"
        )
        self.assertEqual(
            self.store.get_request("again001").state, "expired"
        )

    def test_disabled_switch_cancels_queued_delegated_jobs(self):
        self.send(
            "tự duyệt 1 ngày", update_id=1, message_id=6022
        )
        self.write_auto_package()
        request = self.service.post_request(CONTENT_ID)
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.QUEUED}
        )

        self.disabled_service()

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.CANCELLED}
        )
        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )

    def test_cancelled_delegated_jobs_are_not_read_forever(self):
        self.send(
            "tự duyệt 1 ngày", update_id=1, message_id=6023
        )
        self.write_auto_package()
        self.service.post_request(CONTENT_ID)
        self.send(
            "dừng tự duyệt", update_id=2, message_id=6024
        )

        # Nhịp vừa hủy job cũng đánh dấu xong, không đọc lại dòng hủy mỗi tick.
        self.assertEqual(self.store.unnotified_delegated_jobs(), ())
        self.service.report_published(self.now[0])
        self.assertEqual(self.store.unnotified_delegated_jobs(), ())

    def test_published_auto_approved_package_posts_links(self):
        queue_path = str(pathlib.Path(self.tmp.name) / "youtube.db")
        queue = OpsQueue(queue_path)
        self.addCleanup(queue.close)
        settings = replace(
            self.settings,
            target_queues={"youtube-main": queue_path},
        )
        service = self.make_service(settings, queues={"youtube-main": queue})
        self.fake.updates.append(
            message_update(
                1,
                "tự duyệt 1 ngày",
                date=int(self.now[0]),
                message_id=6012,
            )
        )
        service.tick(self.now[0])
        self.write_auto_package(targets=("youtube-main",))
        request = service.post_request(CONTENT_ID)
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        queue.publish_due(
            NOW,
            FakePlatform(),
            lambda content_id: package.current_hash_of(
                content_id, str(self.root)
            ),
        )

        service.report_published(self.now[0])
        service.report_published(self.now[0])

        links = [
            body.get("text", "")
            for body in self.fake.bodies("sendMessage")
            if "youtu.be" in body.get("text", "")
        ]
        self.assertEqual(len(links), 1)
        self.assertIn("https://youtu.be/remote-1", links[0])
        self.assertIn("youtube-main", links[0])

    def test_published_link_reply_retries_after_a_transient_failure(self):
        queue_path = str(pathlib.Path(self.tmp.name) / "youtube.db")
        queue = OpsQueue(queue_path)
        self.addCleanup(queue.close)
        settings = replace(
            self.settings,
            target_queues={"youtube-main": queue_path},
        )
        service = self.make_service(settings, queues={"youtube-main": queue})
        self.fake.updates.append(
            message_update(
                1,
                "tự duyệt 1 ngày",
                date=int(self.now[0]),
                message_id=6030,
            )
        )
        service.tick(self.now[0])
        self.write_auto_package(targets=("youtube-main",))
        request = service.post_request(CONTENT_ID)
        queue.publish_due(
            NOW,
            FakePlatform(),
            lambda content_id: package.current_hash_of(
                content_id, str(self.root)
            ),
        )
        self.fake.failures["sendMessage"] = (
            500,
            b'{"ok": false, "description": "Internal Server Error"}',
        )

        service.report_published(self.now[0])

        self.assertEqual(
            len(self.store.unnotified_delegated_jobs()), 1
        )
        self.assertEqual(len(self.store.pending_notifications()), 1)
        before = len(self.fake.bodies("sendMessage"))

        self.fake.failures.clear()
        self.now[0] += 2
        service.report_published(self.now[0])

        self.assertEqual(self.store.unnotified_delegated_jobs(), ())
        self.assertEqual(self.store.pending_notifications(), ())
        after = self.fake.bodies("sendMessage")
        self.assertEqual(len(after), before + 1)
        self.assertIn("https://youtu.be/remote-1", after[-1].get("text", ""))
        fresh = self.store.get_request(request.short_id)
        assert fresh is not None
        self.assertIsNotNone(fresh.settled_at)

    def test_telegram_channel_notice_uses_the_public_link(self):
        queue_path = str(pathlib.Path(self.tmp.name) / "telegram.db")
        queue = OpsQueue(queue_path)
        self.addCleanup(queue.close)
        settings = replace(
            self.settings,
            target_queues={"telegram-channel": queue_path},
        )
        service = self.make_service(
            settings,
            queues={"telegram-channel": queue},
            telegram_username="@kenh_thu",
        )
        self.fake.updates.append(
            message_update(
                1,
                "tự duyệt 1 ngày",
                date=int(self.now[0]),
                message_id=6025,
            )
        )
        service.tick(self.now[0])
        self.write_auto_package(targets=("telegram-channel",))
        request = service.post_request(CONTENT_ID)
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        queue.publish_due(
            NOW,
            NumericPlatform(),
            lambda content_id: package.current_hash_of(
                content_id, str(self.root)
            ),
        )

        service.report_published(self.now[0])

        texts = [body.get("text", "") for body in self.fake.bodies("sendMessage")]
        self.assertTrue(
            any("https://t.me/kenh_thu/1001" in text for text in texts)
        )

    def test_telegram_channel_without_a_username_never_shows_the_raw_id(self):
        queue_path = str(pathlib.Path(self.tmp.name) / "telegram.db")
        queue = OpsQueue(queue_path)
        self.addCleanup(queue.close)
        settings = replace(
            self.settings,
            target_queues={"telegram-channel": queue_path},
        )
        service = self.make_service(settings, queues={"telegram-channel": queue})
        self.fake.updates.append(
            message_update(
                1,
                "tự duyệt 1 ngày",
                date=int(self.now[0]),
                message_id=6026,
            )
        )
        service.tick(self.now[0])
        self.write_auto_package(targets=("telegram-channel",))
        request = service.post_request(CONTENT_ID)
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        queue.publish_due(
            NOW,
            NumericPlatform(),
            lambda content_id: package.current_hash_of(
                content_id, str(self.root)
            ),
        )

        service.report_published(self.now[0])

        notices = [
            body.get("text", "")
            for body in self.fake.bodies("sendMessage")
            if "Đã đăng video theo ủy quyền" in body.get("text", "")
        ]
        self.assertEqual(len(notices), 1)
        self.assertIn("đã đăng lên kênh Telegram", notices[0])
        self.assertNotIn("1001", notices[0])

    def test_slow_telegram_does_not_block_a_concurrent_request(self):
        self.send(
            "tự duyệt 1 ngày", update_id=1, message_id=6027
        )
        self.pending_package(CONTENT_ID, 1)
        gate = threading.Event()
        entered = threading.Event()
        original_before = self.fake.before_call

        def before_call(method):
            if method == "editMessageText" and not entered.is_set():
                entered.set()
                gate.wait(timeout=5)
            if original_before is not None:
                original_before(method)

        self.fake.before_call = before_call
        errors = []

        def auto_approve():
            try:
                self.service.auto_approve_pending(self.now[0])
            except Exception as exc:  # pragma: no cover - chỉ để lộ lỗi
                errors.append(exc)

        slow = threading.Thread(target=auto_approve)
        slow.start()
        self.assertTrue(entered.wait(2))
        self.write_auto_package(
            content_id="vn-0002",
            brand_guard={"score": 3, "passed": False},
        )
        created = {}

        def create():
            created["request"] = self.service.post_request("vn-0002")

        writer = threading.Thread(target=create)
        writer.start()
        writer.join(timeout=1.0)
        blocked = writer.is_alive()
        gate.set()
        slow.join(timeout=5)
        writer.join(timeout=5)

        self.assertFalse(blocked, "post_request bị chặn bởi Telegram chậm")
        self.assertEqual(errors, [])
        self.assertIn("request", created)
        self.assertEqual(
            self.store.get_request(created["request"].short_id).state, "pending"
        )

    def test_slow_telegram_during_revoke_does_not_block_auto_approval(self):
        self.send(
            "tự duyệt 1 ngày", update_id=1, message_id=6028
        )
        self.write_auto_package()
        self.service.post_request(CONTENT_ID)
        gate = threading.Event()
        entered = threading.Event()
        original_before = self.fake.before_call

        def before_call(method):
            if method == "editMessageText" and not entered.is_set():
                entered.set()
                gate.wait(timeout=5)
            if original_before is not None:
                original_before(method)

        self.fake.before_call = before_call
        errors = []

        def revoke():
            try:
                self.send(
                    "dừng tự duyệt", update_id=2, message_id=6029
                )
            except Exception as exc:  # pragma: no cover - chỉ để lộ lỗi
                errors.append(exc)

        slow = threading.Thread(target=revoke)
        slow.start()
        self.assertTrue(entered.wait(2))
        finished = threading.Event()

        def approve():
            self.service.auto_approve_pending(self.now[0])
            finished.set()

        other = threading.Thread(target=approve)
        other.start()
        other.join(timeout=1.0)
        blocked = other.is_alive()
        gate.set()
        slow.join(timeout=5)
        other.join(timeout=5)

        self.assertFalse(blocked, "auto_approve_pending bị chặn khi thu hồi chậm")
        self.assertEqual(errors, [])
        self.assertTrue(finished.is_set())

    def test_slow_callback_answer_does_not_hold_the_delegation_lock(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6030)
        rejected = self.pending_package("vn-0001", 1)
        waiting = self.pending_package("vn-0002", 2)
        gate = threading.Event()
        entered = threading.Event()
        original_before = self.fake.before_call

        def before_call(method):
            if method == "answerCallbackQuery" and not entered.is_set():
                entered.set()
                gate.wait(timeout=5)
            if original_before is not None:
                original_before(method)

        self.fake.before_call = before_call
        self.fake.updates.append(
            callback_update(
                2,
                self.reject_data(rejected),
                message_id=rejected.message_id,
            )
        )
        errors = []

        def press_reject():
            try:
                self.service.tick(self.now[0])
            except Exception as exc:  # pragma: no cover - chỉ để lộ lỗi
                errors.append(exc)

        slow = threading.Thread(target=press_reject)
        slow.start()
        self.assertTrue(entered.wait(2))
        finished = threading.Event()

        def approve():
            self.service.auto_approve_pending(self.now[0])
            finished.set()

        other = threading.Thread(target=approve)
        other.start()
        other.join(timeout=1.0)
        blocked = other.is_alive()
        gate.set()
        slow.join(timeout=5)
        other.join(timeout=5)

        self.assertFalse(
            blocked, "auto_approve_pending bị chặn khi trả lời callback chậm"
        )
        self.assertEqual(errors, [])
        self.assertTrue(finished.is_set())
        self.assertEqual(
            self.store.get_request(waiting.short_id).state, "approved"
        )
        self.assertEqual(
            self.store.get_request(rejected.short_id).state, "rejected"
        )

    # ------------------------------------------------------------ tự duyệt

    def press(self, request, *, action=ACTION_APPROVE, update_id=90):
        self.fake.updates.append(
            callback_update(
                update_id,
                callback_data(action, request.kind, request.short_id),
                message_id=request.message_id,
            )
        )
        return self.service.tick(self.now[0])

    def test_second_approve_click_on_an_auto_approved_card_is_a_noop(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6100)
        self.write_auto_package()
        request = self.service.post_request(CONTENT_ID)
        before = self.queue.get(CONTENT_ID, "telegram-main")
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )

        self.now[0] = NOW + 5
        self.press(request, update_id=2)

        after = self.queue.get(CONTENT_ID, "telegram-main")
        self.assertEqual(after.run_at, before.run_at)
        self.assertTrue(
            any("đã được duyệt trước đó" in body.get("text", "") for body in self.fake.answers)
        )

        self.send("dừng tự duyệt", update_id=3, message_id=6101)

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.CANCELLED}
        )
        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )
        self.queue.publish_due(
            self.now[0] + 10,
            FakePlatform(),
            lambda content_id: package.current_hash_of(
                content_id, str(self.root)
            ),
        )
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.CANCELLED}
        )

    def test_sweep_cancels_a_queued_job_with_no_ownership_row(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6102)
        request = self.pending_package("vn-0006", 6)
        delegation = self.store.active_delegation(self.now[0])
        assert delegation is not None
        self.store.decide_auto(
            request.short_id, delegation.id, OWNER, self.now[0]
        )
        digest = package.current_hash_of("vn-0006", str(self.root))
        self.queue.approve("vn-0006", "telegram-main", digest, self.now[0])
        self.assertEqual(self.store.jobs_for(request.short_id), ())
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.QUEUED}
        )

        self.send("dừng tự duyệt", update_id=2, message_id=6103)

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.CANCELLED}
        )
        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )

    def test_restart_enqueues_a_decision_that_crashed_before_queueing(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6104)
        self.write_auto_package()
        original = self.queue.approve

        def crashing(*args, **kwargs):
            raise KeyboardInterrupt("tiến trình chết trước khi xếp hàng")

        self.queue.approve = crashing
        self.addCleanup(setattr, self.queue, "approve", original)
        with self.assertRaises(KeyboardInterrupt):
            self.service.post_request(CONTENT_ID)
        request = self.store.latest_request(KIND_PACKAGE, CONTENT_ID)
        assert request is not None
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        self.assertEqual(self.queue.list_jobs(), [])

        self.queue.approve = original
        self.make_service()

        jobs = self.queue.list_jobs()
        self.assertEqual(
            {(job.content_id, job.account) for job in jobs},
            {
                (CONTENT_ID, "telegram-main"),
                (CONTENT_ID, "telegram-channel"),
            },
        )
        self.assertEqual(len(self.store.jobs_for(request.short_id)), 2)

    def test_failure_to_queue_and_cancel_keeps_the_request_approved(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6105)
        self.write_auto_package()
        original_approve = self.queue.approve
        original_cancel = self.queue.cancel

        def approve_then_fail(content_id, account, approved_hash, run_at):
            original_approve(content_id, account, approved_hash, run_at)
            raise RuntimeError("xếp hàng lỗi")

        def cancel_fails(content_id, account):
            raise RuntimeError("hủy job lỗi")

        self.queue.approve = approve_then_fail
        self.queue.cancel = cancel_fails
        self.addCleanup(setattr, self.queue, "approve", original_approve)
        self.addCleanup(setattr, self.queue, "cancel", original_cancel)

        request = self.service.post_request(CONTENT_ID)

        fresh = self.store.get_request(request.short_id)
        self.assertEqual(fresh.state, "approved")
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.QUEUED}
        )

        self.queue.approve = original_approve
        self.queue.cancel = original_cancel
        self.send("dừng tự duyệt", update_id=2, message_id=6106)

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.CANCELLED}
        )
        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )

    def test_notification_survives_a_crash_before_the_telegram_call(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6107)
        self.write_auto_package()
        original = self.service._flush_pending_notifications

        def crashing(*args, **kwargs):
            raise KeyboardInterrupt("tiến trình chết trước khi gửi thông báo")

        self.service._flush_pending_notifications = crashing
        with self.assertRaises(KeyboardInterrupt):
            self.service.post_request(CONTENT_ID)
        self.service._flush_pending_notifications = original
        self.assertEqual(self.auto_edits(), [])
        self.assertEqual(len(self.store.pending_notifications()), 1)
        self.assertEqual(
            self.store.latest_request(KIND_PACKAGE, CONTENT_ID).state,
            "approved",
        )

        self.make_service()

        self.assertEqual(len(self.auto_edits()), 1)
        self.assertEqual(self.store.pending_notifications(), ())
        self.service.tick(self.now[0])
        self.assertEqual(len(self.auto_edits()), 1)

    def test_withdraw_notice_retries_after_a_telegram_failure(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6108)
        self.write_auto_package()
        request = self.service.post_request(CONTENT_ID)
        self.fake.failures["editMessageText"] = (
            500,
            b'{"ok": false, "description": "Internal Server Error"}',
        )

        self.send("dừng tự duyệt", update_id=2, message_id=6109)

        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.CANCELLED}
        )
        self.assertEqual(len(self.store.pending_notifications()), 1)
        self.fake.failures.clear()
        before = len(
            [
                body
                for body in self.fake.bodies("editMessageText")
                if "thu hồi hoặc hết hạn" in body.get("text", "")
            ]
        )

        self.now[0] += 2
        self.service.tick(self.now[0])

        self.assertEqual(self.store.pending_notifications(), ())
        after = len(
            [
                body
                for body in self.fake.bodies("editMessageText")
                if "thu hồi hoặc hết hạn" in body.get("text", "")
            ]
        )
        self.assertEqual(after, before + 1)
        self.service.tick(self.now[0])
        self.assertEqual(
            len(
                [
                    body
                    for body in self.fake.bodies("editMessageText")
                    if "thu hồi hoặc hết hạn" in body.get("text", "")
                ]
            ),
            after,
        )

    def pending_auto_notification(self, *, update_id=7000, message_id=7200):
        self.send(
            "tự duyệt 1 ngày",
            update_id=update_id,
            message_id=message_id,
        )
        self.write_auto_package()
        original = self.service._flush_pending_notifications

        def skip(now):
            return []

        self.service._flush_pending_notifications = skip
        try:
            request = self.service.post_request(CONTENT_ID)
        finally:
            self.service._flush_pending_notifications = original
        self.assertEqual(len(self.store.pending_notifications()), 1)
        return request

    def test_a_permanent_notification_error_stops_retrying(self):
        self.pending_auto_notification()
        self.fake.failures["editMessageText"] = (
            400,
            b'{"ok": false, "description": "Bad Request: message to edit not found"}',
        )

        with self.assertLogs(level=logging.WARNING):
            self.service._flush_pending_notifications(self.now[0])

        self.assertEqual(self.store.pending_notifications(), ())
        connection = sqlite3.connect(self.settings.state_db)
        try:
            row = connection.execute(
                "SELECT failed_at, attempts FROM approval_notifications"
            ).fetchone()
        finally:
            connection.close()
        self.assertIsNotNone(row[0])
        self.assertEqual(row[1], 0)

        before = len(self.fake.bodies("editMessageText"))
        self.fake.failures.clear()
        self.service._flush_pending_notifications(self.now[0])
        self.assertEqual(len(self.fake.bodies("editMessageText")), before)

    def test_a_transient_notification_error_retries_with_backoff(self):
        self.pending_auto_notification()
        self.fake.failures["editMessageText"] = (
            500,
            b'{"ok": false, "description": "Internal Server Error"}',
        )
        self.service._flush_pending_notifications(self.now[0])

        rows = self.store.pending_notifications()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].attempts, 1)
        self.assertEqual(rows[0].next_attempt_at, self.now[0] + 1.0)

        before = len(self.fake.bodies("editMessageText"))
        self.service._flush_pending_notifications(self.now[0] + 0.5)
        self.assertEqual(len(self.fake.bodies("editMessageText")), before)

        self.fake.failures.clear()
        self.service._flush_pending_notifications(self.now[0] + 1.1)
        self.assertEqual(self.store.pending_notifications(), ())
        self.assertEqual(
            len(self.fake.bodies("editMessageText")), before + 1
        )

    def test_a_429_retry_after_delays_the_notification_retry(self):
        self.pending_auto_notification()
        self.fake.failures["editMessageText"] = (
            429,
            b'{"ok": false, "description": "Too Many Requests",'
            b' "parameters": {"retry_after": 30}}',
        )
        self.service._flush_pending_notifications(self.now[0])

        rows = self.store.pending_notifications()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].next_attempt_at, self.now[0] + 30.0)

        before = len(self.fake.bodies("editMessageText"))
        self.service._flush_pending_notifications(self.now[0] + 5)
        self.assertEqual(len(self.fake.bodies("editMessageText")), before)

        self.fake.failures.clear()
        self.service._flush_pending_notifications(self.now[0] + 30.1)
        self.assertEqual(self.store.pending_notifications(), ())

    def test_a_transient_notification_stops_after_the_attempt_cap(self):
        self.pending_auto_notification()
        self.fake.failures["editMessageText"] = (
            500,
            b'{"ok": false, "description": "Internal Server Error"}',
        )
        for attempt in range(1, 6):
            self.service._flush_pending_notifications(
                self.now[0] + attempt * 100
            )
        self.assertEqual(self.store.pending_notifications(), ())
        connection = sqlite3.connect(self.settings.state_db)
        try:
            row = connection.execute(
                "SELECT failed_at, attempts FROM approval_notifications"
            ).fetchone()
        finally:
            connection.close()
        self.assertIsNotNone(row[0])
        self.assertEqual(row[1], 5)

        before = len(self.fake.bodies("editMessageText"))
        self.service._flush_pending_notifications(self.now[0] + 1000)
        self.assertEqual(len(self.fake.bodies("editMessageText")), before)

    def test_two_flush_threads_never_send_the_same_notification(self):
        self.pending_auto_notification()
        entered = threading.Event()

        def before_call(method):
            if method == "editMessageText":
                entered.set()
                time.sleep(0.05)

        self.fake.before_call = before_call
        threads = [
            threading.Thread(
                target=self.service._flush_pending_notifications,
                args=(self.now[0],),
            )
            for _ in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        self.assertTrue(entered.is_set())
        self.assertEqual(len(self.fake.bodies("editMessageText")), 1)
        edits = [
            body
            for body in self.fake.bodies("editMessageText")
            if "Tự duyệt theo ủy quyền" in body.get("text", "")
        ]
        self.assertEqual(len(edits), 1)
        self.assertEqual(self.store.pending_notifications(), ())

    def test_slow_upload_checks_the_delegation_at_decision_time(self):
        self.send("tự duyệt 1 giờ", update_id=1, message_id=6110)
        self.write_auto_package()
        original = self.fake.before_call

        def slow(method):
            if method == "sendVideo":
                self.now[0] = NOW + 3601
            if original is not None:
                original(method)

        self.fake.before_call = slow
        self.addCleanup(setattr, self.fake, "before_call", original)

        request = self.service.post_request(CONTENT_ID, now=NOW)

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIsNone(self.store.active_delegation(self.now[0]))

    def test_daily_quota_uses_the_decision_day_not_creation_day(self):
        day_a = datetime(2027, 1, 2, 23, 59, 50, tzinfo=SAIGON).timestamp()
        day_b = datetime(2027, 1, 3, 0, 0, 10, tzinfo=SAIGON).timestamp()
        self.now[0] = day_a - 3600
        self.send(
            "tự duyệt 2 ngày, tối đa 1 video/ngày",
            update_id=1,
            message_id=6111,
        )
        self.write_auto_package(content_id="vn-0001")
        self.now[0] = day_a
        first = self.service.post_request("vn-0001")
        self.assertEqual(
            self.store.get_request(first.short_id).state, "approved"
        )

        self.write_auto_package(content_id="vn-0002")
        self.now[0] = day_a
        original = self.fake.before_call

        def slow(method):
            if method == "sendVideo":
                self.now[0] = day_b
            if original is not None:
                original(method)

        self.fake.before_call = slow
        self.addCleanup(setattr, self.fake, "before_call", original)
        second = self.service.post_request("vn-0002", now=day_a)

        self.assertEqual(
            self.store.get_request(second.short_id).state, "approved"
        )
        self.assertEqual(
            self.store.count_auto_approved(
                KIND_PACKAGE, day_a - 1, day_a + 1
            ),
            1,
        )
        self.assertEqual(
            self.store.count_auto_approved(
                KIND_PACKAGE, day_b, day_b + 60
            ),
            1,
        )

    def test_sweep_excludes_settled_requests_after_all_jobs_are_reported(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6112)
        self.write_auto_package()
        request = self.service.post_request(CONTENT_ID)
        self.queue.publish_due(
            NOW,
            FakePlatform(),
            lambda content_id: package.current_hash_of(
                content_id, str(self.root)
            ),
        )

        self.service.report_published(self.now[0])

        swept = {
            row.short_id
            for row in self.store.delegated_requests_for_sweep(self.now[0])
        }
        self.assertNotIn(request.short_id, swept)
        self.assertIsNotNone(
            self.store.get_request(request.short_id).settled_at
        )

        self.send("dừng tự duyệt", update_id=2, message_id=6113)

        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        self.assertNotIn(
            request.short_id,
            {
                row.short_id
                for row in self.store.delegated_requests_for_sweep(self.now[0])
            },
        )

    def test_consumed_scripts_are_never_withdrawn_or_edited(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6114)
        self.write_auto_script()
        request = self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản",
            pinned_hash=digest_of(SCRIPT_YAML),
        )
        service = self.make_service(
            reader=lambda content_id: DispatcherJobView(
                "script_packaged", None, None
            )
        )
        edits_before = len(self.fake.bodies("editMessageText"))
        self.fake.updates.append(
            message_update(2, "dừng tự duyệt", message_id=6115)
        )

        service.tick(self.now[0])

        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        self.assertIsNotNone(
            self.store.get_request(request.short_id).settled_at
        )
        self.assertNotIn(
            request.short_id,
            {row.short_id for row in self.store.delegated_requests_for_sweep(self.now[0])},
        )
        self.assertEqual(
            len(self.fake.bodies("editMessageText")), edits_before
        )
        self.assertFalse(
            any(
                "Đã hủy 0 job" in body.get("text", "")
                for body in self.fake.bodies("sendMessage")
            )
        )

    def test_unconsumed_script_is_withdrawn_without_a_zero_job_comment(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6116)
        self.write_auto_script()
        request = self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản",
            pinned_hash=digest_of(SCRIPT_YAML),
        )

        def reader(content_id):
            latest = self.store.latest_request(KIND_SCRIPT, content_id)
            return DispatcherJobView(
                "script_review",
                latest.short_id if latest is not None else None,
                None,
            )

        service = self.make_service(reader=reader)
        self.fake.updates.append(
            message_update(2, "dừng tự duyệt", message_id=6117)
        )

        service.tick(self.now[0])

        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )
        self.assertTrue(
            any(
                "thu hồi hoặc hết hạn" in body.get("text", "")
                for body in self.fake.bodies("editMessageText")
            )
        )
        self.assertFalse(
            any(
                "Đã hủy 0 job" in body.get("text", "")
                for body in self.fake.bodies("sendMessage")
            )
        )

    def test_script_revoke_waits_until_the_dispatcher_links_the_request(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6310)
        self.write_auto_script()
        request = self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản",
            pinned_hash=digest_of(SCRIPT_YAML),
        )
        link = {"job": DispatcherJobView("text_done", None, None)}
        service = self.make_service(reader=lambda content_id: link["job"])
        self.addCleanup(service.close)

        self.fake.updates.append(
            message_update(2, "dừng tự duyệt", message_id=6311)
        )
        service.tick(self.now[0])

        fresh = self.store.get_request(request.short_id)
        assert fresh is not None
        self.assertEqual(fresh.state, "approved")
        self.assertIsNone(fresh.settled_at)
        self.assertIn(
            request.short_id,
            {
                row.short_id
                for row in self.store.delegated_requests_for_sweep(self.now[0])
            },
        )

        link["job"] = DispatcherJobView(
            "script_review", request.short_id, None
        )
        service.tick(self.now[0] + 1)

        fresh = self.store.get_request(request.short_id)
        assert fresh is not None
        self.assertEqual(fresh.state, "expired")
        self.assertTrue(
            any(
                "thu hồi hoặc hết hạn" in body.get("text", "")
                for body in self.fake.bodies("editMessageText")
            )
        )

    def test_script_without_a_dispatcher_reader_is_not_withdrawn(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6118)
        self.write_auto_script()
        request = self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản",
            pinned_hash=digest_of(SCRIPT_YAML),
        )

        self.send("dừng tự duyệt", update_id=2, message_id=6119)

        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        self.assertFalse(
            any(
                "thu hồi hoặc hết hạn" in body.get("text", "")
                for body in self.fake.bodies("editMessageText")
            )
        )

    def test_new_grant_supersedes_old_auto_approvals_immediately(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6120)
        self.write_auto_package()
        old = self.service.post_request(CONTENT_ID)
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.QUEUED}
        )

        self.now[0] = NOW + 10
        self.send("tự duyệt 2 ngày", update_id=2, message_id=6121)

        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.CANCELLED}
        )
        self.assertEqual(
            self.store.get_request(old.short_id).state, "expired"
        )
        delegation = self.store.active_delegation(self.now[0])
        self.assertIsNotNone(delegation)
        self.assertEqual(delegation.expires_at, NOW + 10 + 48 * 3600)

    def test_auto_approves_a_package_that_passes_every_check(self):
        self.send("em tự duyệt 24h, 3 video/ngày")
        self.write_auto_package()

        request = self.service.post_request(CONTENT_ID)

        fresh = self.store.get_request(request.short_id)
        self.assertEqual(fresh.state, "approved")
        self.assertIsNotNone(fresh.delegation_id)
        self.assertEqual(len(self.queue.list_jobs()), 2)
        self.assertTrue(self.auto_edits())
        self.assertIn("Tự duyệt theo ủy quyền", self.auto_edits()[-1])
        replies = [
            body
            for body in self.fake.bodies("sendMessage")
            if "reply_parameters" in body and "reply_markup" not in body
        ]
        self.assertTrue(replies)
        self.assertIn("Tự duyệt theo ủy quyền", replies[-1]["text"])
        self.assertEqual(
            self.store.count_auto_approved("package", NOW - 3600, NOW + 3600),
            1,
        )

    def test_auto_approval_is_recorded_with_who_and_scope(self):
        self.send("em tự duyệt đi")
        self.write_auto_package()

        request = self.service.post_request(CONTENT_ID)

        events = [
            event
            for event in self.store.delegation_events()
            if event.event == "auto_approved"
        ]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].content_id, CONTENT_ID)
        self.assertEqual(events[0].kind, "package")
        self.assertEqual(events[0].actor_id, OWNER)
        self.assertEqual(events[0].short_id, request.short_id)
        self.assertEqual(events[0].at, NOW)

    def test_director_press_racing_an_auto_decision_writes_no_auto_event(self):
        self.send("em tự duyệt đi")
        request = self.pending_package("vn-0005", 5)
        original = self.store.decide_auto

        def director_wins(
            short_id, delegation_id, decided_by, decided_at, **kwargs
        ):
            self.store.decide(short_id, "approved", OWNER, decided_at)
            return original(
                short_id,
                delegation_id,
                decided_by,
                decided_at,
                **kwargs,
            )

        with mock.patch.object(
            self.store, "decide_auto", side_effect=director_wins
        ):
            self.service.auto_approve_pending(self.now[0])

        fresh = self.store.get_request(request.short_id)
        self.assertEqual(fresh.state, "approved")
        self.assertIsNone(fresh.delegation_id)
        events = [event.event for event in self.store.delegation_events()]
        self.assertNotIn("auto_approved", events)
        self.assertEqual(self.queue.list_jobs(), [])

    def test_a_manual_click_wins_over_a_racing_auto_approval(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6200)
        request = self.pending_package("vn-0005", 5)
        original = self.queue.approve
        finished = threading.Event()
        errors = []
        workers = []

        def approve_and_auto(content_id, account, approved_hash, run_at):
            def auto():
                try:
                    self.service.auto_approve_pending(self.now[0])
                except Exception as exc:  # pragma: no cover - chỉ để lộ lỗi
                    errors.append(exc)
                finally:
                    finished.set()

            worker = threading.Thread(target=auto)
            worker.start()
            workers.append(worker)
            time.sleep(0.05)
            self.assertFalse(
                finished.is_set(),
                "tự duyệt chen được vào giữa lúc Giám đốc bấm",
            )
            return original(content_id, account, approved_hash, run_at)

        self.queue.approve = approve_and_auto
        self.addCleanup(setattr, self.queue, "approve", original)

        self.fake.updates.append(
            callback_update(
                2,
                callback_data(ACTION_APPROVE, request.kind, request.short_id),
                message_id=int(request.message_id),
            )
        )
        self.service.tick(self.now[0])
        for worker in workers:
            worker.join(timeout=5)

        fresh = self.store.get_request(request.short_id)
        assert fresh is not None
        self.assertEqual(fresh.state, "approved")
        self.assertIsNone(fresh.delegation_id)
        events = [event.event for event in self.store.delegation_events()]
        self.assertNotIn("auto_approved", events)
        self.assertEqual(errors, [])

    def test_reject_press_cancels_a_queued_auto_approval(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6300)
        self.write_auto_package()
        # Lần sửa thẻ "Tự duyệt" lỗi tạm thời: dòng thông báo còn chờ tới lượt ❌.
        self.fake.failures["editMessageText"] = (
            500,
            b'{"ok": false, "description": "Internal Server Error"}',
        )
        request = self.service.post_request(CONTENT_ID)
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        self.assertEqual(len(self.store.pending_notifications()), 1)
        self.fake.failures.clear()

        self.now[0] = NOW + 5
        self.press(request, action=ACTION_REJECT, update_id=2)

        fresh = self.store.get_request(request.short_id)
        assert fresh is not None
        self.assertEqual(fresh.state, "rejected")
        self.assertIsNotNone(fresh.delegation_id)
        self.assertEqual(fresh.decided_at, self.now[0])
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()},
            {State.CANCELLED},
        )
        self.assertIn(
            "Đã từ chối",
            self.fake.bodies("editMessageText")[-1]["text"],
        )
        # Dòng "Tự duyệt" còn chờ bị đóng luôn, không sửa lại thẻ sau đó.
        self.assertEqual(self.store.pending_notifications(), ())
        platform = FakePlatform()
        self.queue.publish_due(
            self.now[0] + 10,
            platform,
            lambda content_id: package.current_hash_of(
                content_id, str(self.root)
            ),
        )
        self.assertEqual(platform.published, [])

    def test_reject_press_after_auto_approval_is_published_only_replies(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6301)
        self.write_auto_package()
        request = self.service.post_request(CONTENT_ID)
        platform = FakePlatform()
        self.queue.publish_due(
            NOW,
            platform,
            lambda content_id: package.current_hash_of(
                content_id, str(self.root)
            ),
        )
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.SENT}
        )

        self.now[0] = NOW + 5
        self.press(request, action=ACTION_REJECT, update_id=2)

        fresh = self.store.get_request(request.short_id)
        assert fresh is not None
        # Job đã đăng: không từ chối, không tua trạng thái job.
        self.assertEqual(fresh.state, "approved")
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()}, {State.SENT}
        )
        replies = [
            body.get("text", "")
            for body in self.fake.bodies("sendMessage")
            if "reply_parameters" in body and "reply_markup" not in body
        ]
        self.assertTrue(
            any("không thể từ chối" in text for text in replies)
        )

    def test_reject_press_beats_an_auto_approval_committed_mid_press(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6302)
        request = self.pending_package("vn-0008", 8)
        original = self.store.decide

        def auto_first(short_id, state, decided_by, decided_at):
            if state == "rejected" and short_id == request.short_id:
                self.service.auto_approve_pending(decided_at)
            return original(short_id, state, decided_by, decided_at)

        with mock.patch.object(self.store, "decide", side_effect=auto_first):
            self.press(request, action=ACTION_REJECT, update_id=2)

        fresh = self.store.get_request(request.short_id)
        assert fresh is not None
        self.assertEqual(fresh.state, "rejected")
        self.assertIsNotNone(fresh.delegation_id)
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()},
            {State.CANCELLED},
        )
        self.assertIn(
            "Đã từ chối",
            self.fake.bodies("editMessageText")[-1]["text"],
        )

    def test_auto_approves_a_script_without_queueing(self):
        self.send("em tự duyệt đi")
        self.write_auto_script()

        request = self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản vn-0001",
            pinned_hash=digest_of(SCRIPT_YAML),
        )

        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn("Tự duyệt theo ủy quyền", self.auto_edits()[-1])

    def test_script_without_ai_label_keeps_the_buttons(self):
        self.send("em tự duyệt đi")
        self.write_auto_script(
            disclosure={
                "synthetic_voice": True,
                "synthetic_images": False,
                "label": "",
            }
        )

        request = self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản",
            pinned_hash=digest_of(SCRIPT_YAML),
        )

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )

    def test_startup_sweep_sqlite_errors_do_not_stop_ops(self):
        self.send("tự duyệt 1 ngày", update_id=1, message_id=6300)
        request = self.pending_package("vn-0009", 9)
        delegation = self.store.active_delegation(self.now[0])
        assert delegation is not None
        self.store.decide_auto(
            request.short_id, delegation.id, OWNER, self.now[0]
        )
        digest = package.current_hash_of("vn-0009", str(self.root))
        self.store.record_job(
            short_id=request.short_id,
            content_id="vn-0009",
            account="telegram-main",
            approved_hash=digest,
            run_at=self.now[0],
            created_at=self.now[0],
        )
        self.queue.approve("vn-0009", "telegram-main", digest, self.now[0])
        self.store.revoke_delegation(
            self.now[0] + 1, reason="test", actor_id=OWNER
        )
        original = self.store.withdraw_auto_approval

        def broken(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")

        self.store.withdraw_auto_approval = broken
        self.addCleanup(
            setattr, self.store, "withdraw_auto_approval", original
        )
        with self.assertLogs(level=logging.WARNING):
            service = self.make_service()
        self.addCleanup(service.close)

        self.store.withdraw_auto_approval = original
        service.tick(self.now[0])

        fresh = self.store.get_request(request.short_id)
        assert fresh is not None
        self.assertEqual(fresh.state, "expired")

    def test_grant_applies_to_a_request_already_waiting(self):
        self.write_auto_package()
        request = self.disabled_service().post_request(CONTENT_ID)
        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )

        self.send("em tự duyệt đi")

        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        self.assertEqual(len(self.queue.list_jobs()), 2)

    # ------------------------------------------------------- chốt điều kiện

    def test_failed_brand_guard_keeps_the_buttons(self):
        self.send("em tự duyệt đi")
        self.write_auto_package(
            brand_guard={"score": 3, "passed": False}
        )

        request = self.service.post_request(CONTENT_ID)

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertFalse(self.auto_edits())

    @unittest.expectedFailure
    def test_old_package_without_audio_credit_is_not_auto_approved(self):
        """Gap tạm thời: approvals.py chưa đưa ``audio_credits`` vào bộ luật bắt buộc.

        Test này mô tả hành vi đúng (gói cũ có CC BY thiếu credit phải chờ nút Giám đốc);
        khi Max cập nhật ``approvals._PACKAGE_QA_REQUIRED_RULES``/kiểm tra attribution,
        test sẽ unexpectedly succeed và cần bỏ ``expectedFailure``.
        """
        self.send("em tự duyệt đi")
        self.write_auto_package(
            report={
                "audio": {
                    "files": [
                        {
                            "file": "music/calm.ogg",
                            "source": "https://commons.wikimedia.org/wiki/File:Calm",
                            "license": "CC BY 4.0",
                        }
                    ]
                }
            }
        )

        request = self.service.post_request(CONTENT_ID)

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )

    def test_failed_package_qa_keeps_the_buttons(self):
        self.send("em tự duyệt đi")
        self.write_auto_package(
            qa={"version": 1, "passed": False, "rules": list(QA_RULES_OK)}
        )

        request = self.service.post_request(CONTENT_ID)

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )
        self.assertEqual(self.queue.list_jobs(), [])

    def test_missing_ai_label_keeps_the_buttons(self):
        self.send("em tự duyệt đi")
        self.write_auto_package(
            disclosure={
                "synthetic_voice": True,
                "synthetic_images": False,
                "label": "",
            }
        )

        request = self.service.post_request(CONTENT_ID)

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )

    def test_missing_asset_licence_keeps_the_buttons(self):
        self.send("em tự duyệt đi")
        self.write_auto_package(
            report={
                "assets": [
                    {
                        "file": "assets/anh.jpg",
                        "source": "https://example.com/anh",
                        "license": "",
                    }
                ]
            }
        )

        request = self.service.post_request(CONTENT_ID)

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )

    def test_unmapped_target_keeps_the_buttons(self):
        self.send("em tự duyệt đi")
        self.write_auto_package()
        service = self.make_service(
            replace(
                self.settings,
                target_queues={"telegram-main": self.queue_path},
            ),
            queues={"telegram-main": self.queue},
        )

        request = service.post_request(CONTENT_ID)

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )
        self.assertEqual(self.queue.list_jobs(), [])

    def test_legacy_package_request_without_video_is_not_auto_approved(self):
        self.send("em tự duyệt đi")
        self.write_auto_package()
        current = package.current_hash_of(CONTENT_ID, str(self.root))
        request = self.store.create_request(
            short_id="legacy01",
            kind="package",
            content_id=CONTENT_ID,
            created_at=NOW,
            package_hash=current,
            targets=("telegram-main", "telegram-channel"),
        )

        self.service.tick(self.now[0])

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )
        self.assertEqual(self.queue.list_jobs(), [])

    def test_script_digest_mismatch_keeps_the_buttons(self):
        self.send("em tự duyệt đi")
        self.write_auto_script()

        request = self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản",
            pinned_hash="sha256:" + "0" * 64,
        )

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )

    def test_daily_cap_is_checked_before_hashing_videos_and_scripts(self):
        self.send(
            "tự duyệt 1 ngày, tối đa 1 video/ngày",
            update_id=1,
            message_id=6130,
        )
        self.write_auto_package("vn-0001")
        self.service.post_request("vn-0001")
        self.write_auto_script("vn-0002")
        self.service.post_request(
            "vn-0002",
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản",
            pinned_hash=digest_of(SCRIPT_YAML),
        )
        self.write_auto_package("vn-0003")
        second = self.service.post_request("vn-0003")
        self.assertEqual(
            self.store.get_request(second.short_id).state, "pending"
        )
        self.write_auto_script("vn-0004")
        script = self.service.post_request(
            "vn-0004",
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản",
            pinned_hash=digest_of(SCRIPT_YAML),
        )
        self.assertEqual(
            self.store.get_request(script.short_id).state, "pending"
        )

        hashes = []
        original_hash = approvals.package.current_hash_of

        def counting_hash(*args, **kwargs):
            hashes.append(args)
            return original_hash(*args, **kwargs)

        script_hashes = []
        original_digest = approvals._script_digest

        def counting_digest(*args, **kwargs):
            script_hashes.append(args)
            return original_digest(*args, **kwargs)

        with mock.patch.object(
            approvals.package, "current_hash_of", side_effect=counting_hash
        ), mock.patch.object(
            approvals, "_script_digest", side_effect=counting_digest
        ):
            self.service.auto_approve_pending(self.now[0])

        self.assertEqual(hashes, [])
        self.assertEqual(script_hashes, [])
        self.assertEqual(
            self.store.get_request(second.short_id).state, "pending"
        )
        self.assertEqual(
            self.store.get_request(script.short_id).state, "pending"
        )

    def test_daily_video_limit_falls_back_to_buttons(self):
        self.send("tự duyệt 2 ngày, tối đa 2 video/ngày")
        requests = []
        for index in range(3):
            content_id = f"vn-{index + 1:04d}"
            self.write_auto_package(content_id=content_id)
            requests.append(self.service.post_request(content_id))

        state = [
            self.store.get_request(request.short_id).state
            for request in requests
        ]
        self.assertEqual(state, ["approved", "approved", "pending"])
        self.assertEqual(len(self.queue.list_jobs()), 4)

        self.now[0] = NOW + 24 * 3600 + 60
        self.write_auto_package(content_id="vn-0004")
        next_day = self.service.post_request("vn-0004")

        self.assertEqual(
            self.store.get_request(next_day.short_id).state, "approved"
        )

    # -------------------------------------------------------- thu hồi/hết hạn

    def test_revocation_stops_future_auto_approval(self):
        self.send("em tự duyệt đi", update_id=1)
        self.send("dừng tự duyệt", update_id=2)
        self.write_auto_package()

        request = self.service.post_request(CONTENT_ID)

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn("Đã thu hồi", self.confirmations()[-1])

    def test_revocation_while_a_request_is_waiting_blocks_it(self):
        self.now[0] = NOW
        self.send("tự duyệt 2 ngày, tối đa 2 video/ngày")
        self.write_auto_package(content_id="vn-0001")
        self.write_auto_package(content_id="vn-0002")
        self.write_auto_package(content_id="vn-0003")
        for index in range(2):
            self.service.post_request(f"vn-{index + 1:04d}")
        waiting = self.write_auto_package(content_id="vn-0003")
        self.assertIsNotNone(waiting)
        request = self.service.post_request("vn-0003")
        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )

        self.send("thu hồi ủy quyền", update_id=2)
        self.now[0] = NOW + 24 * 3600 + 60
        self.service.tick(self.now[0])

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )

    def test_revocation_withdraws_an_auto_approved_job_still_waiting(self):
        def reader(content_id):
            request = self.store.latest_request("package", content_id)
            if request is None or request.state != "approved":
                return None
            return DispatcherJobView("package_review", None, request.short_id)

        service = self.make_service(reader=reader)
        self.fake.updates.append(message_update(1, "em tự duyệt đi"))
        service.tick(self.now[0])
        self.write_auto_package()
        request = service.post_request(CONTENT_ID)
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        self.assertEqual(
            {job.state.value for job in self.queue.list_jobs()}, {"queued"}
        )

        self.fake.updates.append(message_update(2, "dừng tự duyệt"))
        service.tick(self.now[0])

        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )
        self.assertEqual(
            {job.state.value for job in self.queue.list_jobs()}, {"cancelled"}
        )
        self.assertIn(
            "Ủy quyền đã thu hồi hoặc hết hạn",
            self.fake.bodies("editMessageText")[-1]["text"],
        )
        events = [event.event for event in self.store.delegation_events()]
        self.assertIn("withdrawn", events)

    def test_expiry_returns_to_the_buttons(self):
        self.send("tự duyệt 1 giờ")
        self.now[0] = NOW + 3600 + 1
        self.write_auto_package()

        request = self.service.post_request(CONTENT_ID)

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )
        self.assertEqual(self.queue.list_jobs(), [])
        events = [event.event for event in self.store.delegation_events()]
        self.assertIn("expired", events)

    # ------------------------------------------------------------ thứ tự đọc

    def test_callbacks_are_processed_before_messages_in_the_same_tick(self):
        self.write_auto_package()
        request = self.disabled_service().post_request(CONTENT_ID)
        self.fake.updates.append(
            callback_update(
                1,
                self.reject_data(request),
                message_id=request.message_id,
            )
        )
        self.fake.updates.append(message_update(2, "em tự duyệt đi"))

        self.service.tick(self.now[0])

        self.assertEqual(
            self.store.get_request(request.short_id).state, "rejected"
        )
        self.assertIsNotNone(self.store.active_delegation(self.now[0]))

    def test_disabled_switch_ignores_group_messages(self):
        service = self.disabled_service()
        self.fake.updates.append(message_update(1, "em tự duyệt đi"))

        service.tick(self.now[0])

        self.assertIsNone(self.store.active_delegation(self.now[0]))
        self.assertEqual(self.confirmations(), [])
        self.assertEqual(
            self.fake.bodies("getUpdates")[0]["allowed_updates"],
            ["callback_query"],
        )

    def test_enabled_switch_reads_messages_and_callbacks(self):
        self.send("em tự duyệt đi")

        self.assertEqual(
            self.fake.bodies("getUpdates")[0]["allowed_updates"],
            ["callback_query", "message"],
        )


HEAD_APPROVAL_SCHEMA = """
CREATE TABLE approval_requests (
    short_id    TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    content_id  TEXT NOT NULL,
    state       TEXT NOT NULL CHECK (state IN ('pending','approved','rejected')),
    message_id  TEXT,
    package_hash TEXT,
    targets     TEXT,
    created_at  REAL NOT NULL,
    decided_at  REAL,
    decided_by  INTEGER
);
CREATE TABLE approval_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

REQUEST_COLUMNS = (
    "short_id",
    "kind",
    "content_id",
    "state",
    "message_id",
    "package_hash",
    "targets",
    "created_at",
    "decided_at",
    "decided_by",
)


def open_and_close_approval_store(path):
    store = ApprovalStore(path)
    store.close()


def read_request_rows(path):
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute(
            "SELECT " + ", ".join(REQUEST_COLUMNS) + " FROM approval_requests"
            " ORDER BY short_id"
        ).fetchall()
    finally:
        conn.close()
    return rows


class ApprovalStoreMigrationTest(unittest.TestCase):
    def test_two_processes_open_an_old_schema_database(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "approvals.db"
        conn = sqlite3.connect(path)
        conn.executescript(HEAD_APPROVAL_SCHEMA)
        conn.execute(
            "INSERT INTO approval_requests"
            " (short_id, kind, content_id, state, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            ("abcdefgh", "script", CONTENT_ID, "pending", 1.5),
        )
        conn.commit()
        conn.close()

        context = multiprocessing.get_context("spawn")
        processes = [
            context.Process(target=open_and_close_approval_store, args=(str(path),))
            for _ in range(2)
        ]
        for process in processes:
            process.start()
        for process in processes:
            process.join(20)
        try:
            self.assertEqual([process.exitcode for process in processes], [0, 0])
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join(5)

        rows = read_request_rows(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][3], "pending")
        conn = sqlite3.connect(path)
        try:
            table_sql = conn.execute(
                "SELECT sql FROM sqlite_master"
                " WHERE type = 'table' AND name = 'approval_requests'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertIn("expired", table_sql)

    def test_old_quota_ledger_is_rebuilt_with_event_ids(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "approvals.db"
        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE approval_auto_decisions ("
            " short_id TEXT PRIMARY KEY, kind TEXT NOT NULL,"
            " delegation_id INTEGER NOT NULL, decided_at REAL NOT NULL,"
            " decided_by INTEGER)"
        )
        conn.execute(
            "INSERT INTO approval_auto_decisions"
            " (short_id, kind, delegation_id, decided_at, decided_by)"
            " VALUES (?, ?, ?, ?, ?)",
            ("abcdefgh", "package", 1, 100.0, OWNER),
        )
        conn.commit()
        conn.close()

        store = ApprovalStore(str(path))
        self.addCleanup(store.close)
        self.assertEqual(
            store.count_auto_approved("package", 99.0, 101.0), 1
        )
        conn = sqlite3.connect(path)
        try:
            columns = {
                row[1]: row[5]
                for row in conn.execute(
                    "PRAGMA table_info(approval_auto_decisions)"
                )
            }
        finally:
            conn.close()
        self.assertIn("id", columns)
        self.assertEqual(columns["id"], 1)

    def test_head_schema_rows_survive_the_expired_state_migration(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "approvals.db"
        conn = sqlite3.connect(path)
        conn.executescript(HEAD_APPROVAL_SCHEMA)
        conn.executemany(
            "INSERT INTO approval_requests"
            " (short_id, kind, content_id, state, message_id, package_hash, targets,"
            " created_at, decided_at, decided_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "abcdefgh",
                    "package",
                    "vn-0001",
                    "pending",
                    "55",
                    "sha256:" + "a" * 64,
                    '["telegram-main"]',
                    1.5,
                    None,
                    None,
                ),
                (
                    "ijklmnop",
                    "script",
                    "vn-0002",
                    "approved",
                    "56",
                    None,
                    None,
                    2.5,
                    3.5,
                    111,
                ),
                (
                    "qrstuvwx",
                    "package",
                    "vn-0003",
                    "rejected",
                    None,
                    "sha256:" + "b" * 64,
                    '["telegram-main", "telegram-channel"]',
                    4.5,
                    5.5,
                    111,
                ),
            ],
        )
        conn.execute(
            "INSERT INTO approval_meta (key, value) VALUES ('update_offset', '9')"
        )
        conn.commit()
        conn.close()
        expected = read_request_rows(path)

        store = ApprovalStore(str(path))
        self.addCleanup(store.close)

        self.assertEqual(read_request_rows(path), expected)
        self.assertEqual(store.get_request("ijklmnop").state, "approved")
        self.assertIsNone(store.get_request("qrstuvwx").message_id)
        self.assertEqual(store.offset(), 9)

        store.close()
        reopened = ApprovalStore(str(path))
        self.addCleanup(reopened.close)

        self.assertEqual(read_request_rows(path), expected)

        conn = sqlite3.connect(path)
        try:
            conn.execute(
                "UPDATE approval_requests SET state = 'expired'"
                " WHERE short_id = 'abcdefgh'"
            )
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(reopened.get_request("abcdefgh").state, "expired")

    def test_failed_migration_rolls_back_in_one_transaction(self):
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
            INSERT INTO approval_requests
                (short_id, kind, content_id, state, created_at)
                VALUES ('abcdefgh', 'package', 'vn-0001', 'archived', 1.0);
            """
        )
        conn.commit()
        conn.close()

        with self.assertRaises(sqlite3.DatabaseError):
            ApprovalStore(str(path))

        conn = sqlite3.connect(path)
        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertNotIn("approval_requests_old", tables)
            columns = [
                row[1]
                for row in conn.execute("PRAGMA table_info(approval_requests)")
            ]
            self.assertNotIn("package_hash", columns)
            rows = conn.execute(
                "SELECT short_id, state FROM approval_requests"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [("abcdefgh", "archived")])

    def test_old_database_gets_package_hash_and_targets_columns(self):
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
        self.assertIsNone(request.targets)
        self.assertIsNone(request.expire_reason)
        self.assertEqual(store.jobs_for("abcdefgh"), ())
        store.record_job(
            short_id="abcdefgh",
            content_id="vn-0001",
            account="telegram-main",
            approved_hash="sha256:" + "a" * 64,
            run_at=1.0,
            created_at=1.0,
        )
        self.assertEqual(len(store.jobs_for("abcdefgh")), 1)

    def test_recorded_jobs_are_per_request_and_keep_the_latest_identity(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = ApprovalStore(str(pathlib.Path(tmp.name) / "approvals.db"))
        self.addCleanup(store.close)
        first_hash = "sha256:" + "a" * 64
        second_hash = "sha256:" + "b" * 64

        self.assertEqual(store.jobs_for("abcdefgh"), ())
        store.record_job(
            short_id="abcdefgh",
            content_id="vn-0001",
            account="telegram-main",
            approved_hash=first_hash,
            run_at=10.0,
            created_at=10.0,
        )
        store.record_job(
            short_id="abcdefgh",
            content_id="vn-0001",
            account="telegram-channel",
            approved_hash=first_hash,
            run_at=10.0,
            created_at=10.0,
        )
        store.record_job(
            short_id="abcdefgh",
            content_id="vn-0001",
            account="telegram-main",
            approved_hash=second_hash,
            run_at=20.0,
            created_at=20.0,
        )

        self.assertEqual(
            store.jobs_for("abcdefgh"),
            (
                RequestJob(
                    content_id="vn-0001",
                    account="telegram-channel",
                    approved_hash=first_hash,
                    run_at=10.0,
                ),
                RequestJob(
                    content_id="vn-0001",
                    account="telegram-main",
                    approved_hash=second_hash,
                    run_at=20.0,
                ),
            ),
        )
        self.assertEqual(store.jobs_for("ijklmnop"), ())

    def test_new_request_round_trips_targets(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = ApprovalStore(str(pathlib.Path(tmp.name) / "approvals.db"))
        self.addCleanup(store.close)

        request = store.create_request(
            short_id="abcdefgh",
            kind="package",
            content_id="vn-0001",
            created_at=1.0,
            package_hash="sha256:" + "a" * 64,
            targets=("telegram-main", "telegram-channel"),
        )

        self.assertEqual(request.targets, ("telegram-main", "telegram-channel"))

    def test_old_database_gets_the_video_message_column(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "approvals.db"
        conn = sqlite3.connect(path)
        conn.executescript(HEAD_APPROVAL_SCHEMA)
        conn.execute(
            "INSERT INTO approval_requests"
            " (short_id, kind, content_id, state, message_id, package_hash, targets,"
            " created_at)"
            " VALUES ('abcdefgh', 'package', 'vn-0001', 'pending', '55', ?, ?, 1.5)",
            ("sha256:" + "a" * 64, '["telegram-main"]'),
        )
        conn.commit()
        conn.close()

        store = ApprovalStore(str(path))
        self.addCleanup(store.close)

        request = store.get_request("abcdefgh")
        self.assertIsNotNone(request)
        self.assertIsNone(request.video_message_id)
        self.assertEqual(request.message_id, "55")
        store.set_video_message_id("abcdefgh", "77")
        self.assertEqual(store.get_request("abcdefgh").video_message_id, "77")

        conn = sqlite3.connect(path)
        try:
            columns = [
                row[1]
                for row in conn.execute("PRAGMA table_info(approval_requests)")
            ]
            self.assertIn("video_message_id", columns)
            state_sql = conn.execute(
                "SELECT sql FROM sqlite_master"
                " WHERE type = 'table' AND name = 'approval_requests'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertIn("expired", state_sql)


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
                "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db,facebook-page=/tmp/fb.db",
            }
        )

        self.assertIsNotNone(settings)
        self.assertEqual(settings.chat_id, CHAT_ID)
        self.assertEqual(settings.message_thread_id, 42)
        self.assertEqual(settings.owner_id, 111)
        self.assertEqual(settings.state_db, "/tmp/approvals.db")
        self.assertEqual(
            settings.target_queues,
            {"telegram-main": "/tmp/tg.db", "facebook-page": "/tmp/fb.db"},
        )
        self.assertEqual(
            settings.video_upload_timeout_seconds,
            approvals.DEFAULT_VIDEO_UPLOAD_TIMEOUT_SECONDS,
        )
        self.assertIs(settings.delegation_enabled, False)

    def test_delegation_switch_is_optional_and_off_by_default(self):
        base = {
            "APPROVAL_ENABLED": "1",
            "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
            "APPROVAL_TELEGRAM_THREAD_ID": "42",
            "TELEGRAM_OWNER_ID": "111",
            "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db",
        }

        self.assertIs(approval_settings_from_env(base).delegation_enabled, False)
        for value in ("1", "true", "YES", "on"):
            with self.subTest(value=value):
                settings = approval_settings_from_env(
                    {**base, "APPROVAL_DELEGATION_ENABLED": value}
                )
                self.assertIs(settings.delegation_enabled, True)

    def test_approver_ids_env_is_optional_and_owner_is_always_included(self):
        base = {
            "APPROVAL_ENABLED": "1",
            "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
            "APPROVAL_TELEGRAM_THREAD_ID": "42",
            "TELEGRAM_OWNER_ID": "111",
            "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db",
        }

        for value in (None, "", "   "):
            env = dict(base)
            if value is not None:
                env["APPROVAL_APPROVER_IDS"] = value
            with self.subTest(value=value):
                settings = approval_settings_from_env(env)
                self.assertEqual(settings.approver_ids, frozenset({111}))
                self.assertEqual(settings.approvers, frozenset({111}))

        settings = approval_settings_from_env(
            {**base, "APPROVAL_APPROVER_IDS": " 222, 333 ,222 "}
        )
        self.assertEqual(settings.approver_ids, frozenset({111, 222, 333}))
        self.assertEqual(settings.approvers, frozenset({111, 222, 333}))

    def test_invalid_approver_ids_fail_closed(self):
        base = {
            "APPROVAL_ENABLED": "1",
            "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
            "APPROVAL_TELEGRAM_THREAD_ID": "42",
            "TELEGRAM_OWNER_ID": "111",
            "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db",
        }

        for value in (
            "abc",
            "*",
            "222,,333",
            "222,",
            ",333",
            "0",
            "-1",
            "1.5",
            "22 2",
            "\u0661\u0662\u0663",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                approval_settings_from_env(
                    {**base, "APPROVAL_APPROVER_IDS": value}
                )

    def test_settings_without_approver_ids_keep_the_owner_as_the_only_approver(self):
        settings = ApprovalSettings(
            chat_id=CHAT_ID,
            message_thread_id=THREAD_ID,
            owner_id=OWNER,
            target_queues={"telegram-main": "/tmp/tg.db"},
        )

        self.assertEqual(settings.approver_ids, frozenset())
        self.assertEqual(settings.approvers, frozenset({OWNER}))

    def test_video_upload_timeout_env_is_optional_and_validated(self):
        base = {
            "APPROVAL_ENABLED": "1",
            "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
            "APPROVAL_TELEGRAM_THREAD_ID": "42",
            "TELEGRAM_OWNER_ID": "111",
            "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db",
        }

        settings = approval_settings_from_env(
            {**base, "APPROVAL_VIDEO_UPLOAD_TIMEOUT_SECONDS": "120.5"}
        )
        self.assertEqual(settings.video_upload_timeout_seconds, 120.5)

        for value in ("0", "-1", "abc", "nan", "inf"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                approval_settings_from_env(
                    {**base, "APPROVAL_VIDEO_UPLOAD_TIMEOUT_SECONDS": value}
                )

    def test_enabled_without_required_values_fails_closed(self):
        base = {
            "APPROVAL_ENABLED": "1",
            "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
            "APPROVAL_TELEGRAM_THREAD_ID": "42",
            "TELEGRAM_OWNER_ID": "111",
            "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db",
        }
        for missing in (
            "APPROVAL_TELEGRAM_CHAT_ID",
            "APPROVAL_TELEGRAM_THREAD_ID",
            "TELEGRAM_OWNER_ID",
            "APPROVAL_TARGET_QUEUES",
        ):
            env = dict(base)
            env.pop(missing)
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                approval_settings_from_env(env)

    def test_malformed_target_queues_fails_closed(self):
        for value in ("no-separator", "telegram-main=/tmp/a.db,telegram-main=/tmp/b.db"):
            env = {
                "APPROVAL_ENABLED": "1",
                "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
                "APPROVAL_TELEGRAM_THREAD_ID": "42",
                "TELEGRAM_OWNER_ID": "111",
                "APPROVAL_TARGET_QUEUES": value,
            }
            with self.subTest(value=value), self.assertRaises(ValueError):
                approval_settings_from_env(env)

    def test_non_numeric_chat_id_fails_closed(self):
        with self.assertRaises(ValueError):
            approval_settings_from_env(
                {
                    "APPROVAL_ENABLED": "1",
                    "APPROVAL_TELEGRAM_CHAT_ID": "@nhom_duyet",
                    "APPROVAL_TELEGRAM_THREAD_ID": "42",
                    "TELEGRAM_OWNER_ID": "111",
                    "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db",
                }
            )

    def test_single_topic_overrides_the_approval_topic(self):
        settings = approval_settings_from_env(
            {
                "APPROVAL_ENABLED": "1",
                "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
                "APPROVAL_TELEGRAM_THREAD_ID": "42",
                "TELEGRAM_SINGLE_TOPIC_CHAT_ID": "-1007777777777",
                "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "77",
                "TELEGRAM_OWNER_ID": "111",
                "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db",
            }
        )

        self.assertEqual(settings.chat_id, "-1007777777777")
        self.assertEqual(settings.message_thread_id, 77)

    def test_single_thread_replaces_the_legacy_thread_only(self):
        settings = approval_settings_from_env(
            {
                "APPROVAL_ENABLED": "1",
                "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
                "APPROVAL_TELEGRAM_THREAD_ID": "42",
                "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "77",
                "TELEGRAM_OWNER_ID": "111",
                "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db",
            }
        )

        self.assertEqual(settings.chat_id, CHAT_ID)
        self.assertEqual(settings.message_thread_id, 77)

    def test_single_topic_makes_the_legacy_topic_variables_optional(self):
        settings = approval_settings_from_env(
            {
                "APPROVAL_ENABLED": "1",
                "TELEGRAM_SINGLE_TOPIC_CHAT_ID": CHAT_ID,
                "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "77",
                "TELEGRAM_OWNER_ID": "111",
                "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db",
            }
        )

        self.assertEqual(settings.chat_id, CHAT_ID)
        self.assertEqual(settings.message_thread_id, 77)

    def test_single_topic_without_any_chat_id_fails_closed(self):
        with self.assertRaises(ValueError):
            approval_settings_from_env(
                {
                    "APPROVAL_ENABLED": "1",
                    "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "77",
                    "TELEGRAM_OWNER_ID": "111",
                    "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db",
                }
            )

    def test_malformed_single_topic_fails_closed(self):
        base = {
            "APPROVAL_ENABLED": "1",
            "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
            "APPROVAL_TELEGRAM_THREAD_ID": "42",
            "TELEGRAM_OWNER_ID": "111",
            "APPROVAL_TARGET_QUEUES": "telegram-main=/tmp/tg.db",
        }
        for extra in (
            {"TELEGRAM_SINGLE_TOPIC_CHAT_ID": CHAT_ID},
            {"TELEGRAM_SINGLE_TOPIC_THREAD_ID": "0"},
            {"TELEGRAM_SINGLE_TOPIC_THREAD_ID": "1"},
            {"TELEGRAM_SINGLE_TOPIC_THREAD_ID": "abc"},
            {"TELEGRAM_SINGLE_TOPIC_CHAT_ID": "group", "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "7"},
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                approval_settings_from_env({**base, **extra})

    def test_callback_data_round_trip_and_limit(self):
        value = callback_data(ACTION_APPROVE, "package", "abcdefgh")

        self.assertEqual(parse_callback_data(value), (ACTION_APPROVE, "package", "abcdefgh"))
        self.assertLessEqual(len(value.encode("utf-8")), MAX_CALLBACK_BYTES)
        self.assertIsNone(parse_callback_data("approve:script:"))  # thiếu mã ngắn
        self.assertIsNone(parse_callback_data("x" * 65))
        with self.assertRaises(ValueError):
            callback_data("publish", "package", "abcdefgh")


class MissingReplyTargetTest(unittest.TestCase):
    def test_only_400_not_found_errors_are_retried(self):
        for message, expected in (
            (
                "sendMessage: HTTP 400 - Bad Request: message to be replied not found",
                True,
            ),
            (
                "sendMessage: HTTP 400 - Bad Request: message thread not found",
                True,
            ),
            (
                "sendMessage: HTTP 400 - Bad Request:"
                " MESSAGE TO BE REPLIED NOT FOUND",
                True,
            ),
            (
                "sendMessage: HTTP 400 - Bad Request: message to reply not found",
                True,
            ),
            ("sendMessage: HTTP 400 - Bad Request: chat not found", False),
            ("sendMessage: HTTP 400 - Bad Request: not enough rights", False),
            ("sendMessage: HTTP 413 - Request Entity Too Large", False),
            (
                "sendMessage: phản hồi không ok -"
                " Bad Request: message to be replied not found",
                False,
            ),
            ("sendMessage: phản hồi không phải JSON", False),
            ("sendMessage: HTTP 500 - Internal Server Error", False),
        ):
            with self.subTest(message=message):
                self.assertIs(
                    _missing_reply_target(PermanentError(message)), expected
                )


class ScheduleFakePlatform:
    """Nền tảng có hẹn giờ: ghi lại video đã tải lên và lời gọi xóa."""

    def __init__(self):
        self.published = []
        self.cancelled = []
        self.cancel_error = None

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        self.published.append((key, payload))
        return "video-%d" % len(self.published)

    def cancel_scheduled(self, remote_id):
        if self.cancel_error is not None:
            raise self.cancel_error
        self.cancelled.append(remote_id)


class ScheduledPublishTest(unittest.TestCase):
    """T075: duyệt gói thì hẹn giờ YouTube, tin duyệt ghi giờ, hủy trước giờ xóa video."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()
        self.queue_path = str(pathlib.Path(self.tmp.name) / "ops.db")
        self.queue = OpsQueue(self.queue_path)
        self.addCleanup(self.queue.close)
        self.store = ApprovalStore(
            str(pathlib.Path(self.tmp.name) / "approvals.db")
        )
        self.addCleanup(self.store.close)
        self.fake = FakeTelegram()
        self.platform = ScheduleFakePlatform()
        self.queue.attach_platform(self.platform)
        self.forget_at = datetime(2027, 1, 15, 10, 0, tzinfo=SAIGON).timestamp()
        self.now = [self.forget_at]
        self.settings = ApprovalSettings(
            chat_id=CHAT_ID,
            message_thread_id=THREAD_ID,
            owner_id=OWNER,
            target_queues={"youtube-main": self.queue_path},
            state_db=str(pathlib.Path(self.tmp.name) / "approvals.db"),
            delegation_enabled=True,
            approver_ids=frozenset({APPROVER}),
            publish_schedule=approvals.publish_slots.parse_schedule(
                "mon-sun:11:30,19:30"
            ),
        )
        self.service = self.make_service()
        self.addCleanup(self.service.close)

    def make_service(self, settings=None):
        return ApprovalService(
            settings or self.settings,
            self.store,
            {"youtube-main": self.queue},
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
        )

    def slot(self, hour, minute):
        return datetime(2027, 1, 15, hour, minute, tzinfo=SAIGON).timestamp()

    def write_package(self, content_id=CONTENT_ID, targets=("youtube-main",)):
        return write_package(
            self.root,
            content_id=content_id,
            targets=targets,
            qa={"version": 1, "passed": True, "rules": list(QA_RULES_OK)},
            report=json.loads(json.dumps(AUTO_REPORT)),
            disclosure=dict(AUTO_DISCLOSURE),
            brand_guard={"score": 4, "passed": True},
        )

    def publish_due(self, queue=None, platform=None):
        queue = queue or self.queue
        platform = platform or self.platform

        def current_hash(content_id):
            job = queue.get(content_id, "youtube-main")
            return job.approved_hash if job is not None else None

        queue.publish_due(self.now[0], platform, current_hash)

    def texts(self):
        return [body.get("text", "") for body in self.fake.bodies("sendMessage")]

    def grant_delegation(self, text="tự duyệt 1 ngày", message_id=7001):
        self.service._handle_owner_message(
            message_update(
                1, text, message_id=message_id, date=int(self.now[0])
            )["message"],
            self.now[0],
        )

    def test_approval_queues_at_next_slot_and_message_states_it(self):
        self.write_package()
        request = self.service.post_request(CONTENT_ID)

        self.assertTrue(
            any("Lên lúc: 11:30 thứ Sáu 15/01 (giờ VN)" in text for text in self.texts()),
            self.texts(),
        )

        self.press(request, ACTION_APPROVE, update_id=2)

        job = self.queue.get(CONTENT_ID, "youtube-main")
        self.assertEqual(job.publish_at, self.slot(11, 30))
        self.assertIn(
            "Lên lúc 11:30 thứ Sáu 15/01 (giờ VN)", "\n".join(self.texts())
        )

        self.now[0] = self.forget_at + 60
        self.publish_due()

        _, payload = self.platform.published[0]
        self.assertEqual(payload["publish_at"], "2027-01-15T04:30:00Z")
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)

    def test_second_approval_uses_evening_slot(self):
        self.write_package("vn-0001")
        first = self.service.post_request("vn-0001")
        self.press(first, ACTION_APPROVE, update_id=2)

        self.now[0] = self.forget_at + 300
        self.write_package("vn-0002")
        second = self.service.post_request("vn-0002")
        self.press(second, ACTION_APPROVE, update_id=3)

        self.assertEqual(
            self.queue.get("vn-0002", "youtube-main").publish_at,
            self.slot(19, 30),
        )

    def test_unset_schedule_publishes_immediately(self):
        queue = OpsQueue(str(pathlib.Path(self.tmp.name) / "ops-none.db"))
        self.addCleanup(queue.close)
        queue.attach_platform(ScheduleFakePlatform())
        store = ApprovalStore(str(pathlib.Path(self.tmp.name) / "approvals-none.db"))
        self.addCleanup(store.close)
        service = ApprovalService(
            replace(self.settings, publish_schedule=None),
            store,
            {"youtube-main": queue},
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
        )
        self.addCleanup(service.close)
        self.write_package()

        request = service.post_request(CONTENT_ID)
        self.assertFalse(
            any("Lên lúc" in text for text in self.texts()), self.texts()
        )
        self.press(request, ACTION_APPROVE, update_id=2, service=service)
        self.publish_due(queue)

        job = queue.get(CONTENT_ID, "youtube-main")
        self.assertIsNone(job.publish_at)
        _, payload = self.platform.published[0]
        self.assertNotIn("publish_at", payload)

    def test_no_free_slot_keeps_request_pending(self):
        self.write_package()
        # Chiếm hết khung của 7 ngày tới bằng job đã hẹn.
        for day in range(7):
            for hour, minute in ((11, 30), (19, 30)):
                moment = datetime(
                    2027, 1, 15 + day, hour, minute, tzinfo=SAIGON
                ).timestamp()
                self.queue.approve(
                    f"giu-{day}-{hour}-{minute}",
                    "youtube-main",
                    "hash",
                    run_at=0,
                    publish_at=moment,
                )

        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)

        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )
        self.assertIsNone(self.queue.get(CONTENT_ID, "youtube-main"))
        self.assertTrue(
            any("Không còn khung giờ đăng trống" in text for text in self.texts()),
            self.texts(),
        )

    def test_reject_before_publish_deletes_video_and_records_ledger(self):
        self.grant_delegation()
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.assertEqual(self.store.get_request(request.short_id).state, "approved")
        self.publish_due()
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)

        self.now[0] = self.forget_at + 600
        self.press(request, ACTION_REJECT, update_id=3)

        job = self.queue.get(CONTENT_ID, "youtube-main")
        self.assertEqual(job.state, State.CANCELLED)
        self.assertEqual(self.platform.cancelled, ["video-1"])
        (entry,) = self.queue.scheduled_cancellations()
        self.assertEqual(entry.remote_id, "video-1")
        self.assertEqual(entry.reason, "cancel")
        self.assertEqual(entry.publish_at, self.slot(11, 30))
        self.assertEqual(self.store.get_request(request.short_id).state, "rejected")

    def test_cancel_close_to_publish_keeps_video(self):
        self.grant_delegation()
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.publish_due()

        # Sát giờ đăng: không xóa video nữa, báo là đã đăng/đang gửi.
        self.now[0] = self.slot(11, 30) - 5
        self.press(request, ACTION_REJECT, update_id=3)

        self.assertEqual(self.platform.cancelled, [])
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)
        self.assertEqual(self.queue.scheduled_cancellations(), [])
        self.assertTrue(
            any("đã hẹn giờ" in text for text in self.texts()), self.texts()
        )

    def test_remote_delete_failure_keeps_video_on_youtube(self):
        self.grant_delegation()
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.publish_due()
        self.platform.cancel_error = PermanentError("không có quyền xóa")

        self.now[0] = self.forget_at + 600
        self.press(request, ACTION_REJECT, update_id=3)

        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)
        self.assertEqual(self.queue.scheduled_cancellations(), [])

    def test_delegation_withdrawal_deletes_scheduled_video(self):
        # Tự duyệt ngay khi gửi yêu cầu, rồi Giám đốc thu hồi trước giờ đăng.
        self.grant_delegation()
        self.assertIsNotNone(self.store.active_delegation(self.now[0]))
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )
        self.publish_due()
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)

        self.now[0] = self.forget_at + 600
        self.service._handle_owner_message(
            message_update(
                2, "dừng tự duyệt", message_id=7002, date=int(self.now[0])
            )["message"],
            self.now[0],
        )

        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.CANCELLED)
        self.assertEqual(self.platform.cancelled, ["video-1"])
        (entry,) = self.queue.scheduled_cancellations()
        self.assertEqual(entry.reason, "cancel")
        self.assertEqual(
            self.store.get_request(request.short_id).state, "expired"
        )

    def test_invalid_schedule_fails_closed(self):
        env = {
            "APPROVAL_ENABLED": "1",
            "APPROVAL_TELEGRAM_CHAT_ID": CHAT_ID,
            "APPROVAL_TELEGRAM_THREAD_ID": str(THREAD_ID),
            "TELEGRAM_OWNER_ID": str(OWNER),
            "APPROVAL_TARGET_QUEUES": "youtube-main=/tmp/youtube.db",
            "PUBLISH_SLOTS_VN": "mon-sun:25:00",
        }
        with self.assertRaises(ValueError):
            approval_settings_from_env(env)

    def test_manual_approval_keeps_an_owner_cancel_button(self):
        self.write_package()
        request = self.service.post_request(CONTENT_ID)

        self.press(request, ACTION_APPROVE, update_id=2)

        buttons = [button for row in self.last_edit_keyboard() for button in row]
        self.assertEqual(
            [button["callback_data"] for button in buttons],
            [self.callback_for(request, ACTION_CANCEL)],
        )
        self.assertEqual(buttons[0]["text"], approvals.CANCEL_BUTTON_TEXT)
        self.assertEqual(
            self.store.get_request(request.short_id).cancel_button_until,
            self.slot(11, 30),
        )

    def test_owner_cancel_button_deletes_the_scheduled_video(self):
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.publish_due()
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)
        self.now[0] = self.forget_at + 600

        self.press(request, ACTION_CANCEL, update_id=3)

        self.assertEqual(self.platform.cancelled, ["video-1"])
        self.assertEqual(
            self.queue.get(CONTENT_ID, "youtube-main").state, State.CANCELLED
        )
        (entry,) = self.queue.scheduled_cancellations()
        self.assertEqual(entry.reason, "cancel")
        fresh = self.store.get_request(request.short_id)
        self.assertEqual(fresh.state, "approved")
        self.assertIsNone(fresh.cancel_button_until)
        self.assertIn("Đã hủy hẹn giờ", fresh.status_text or "")
        self.assertEqual(self.last_edit_keyboard(), [])
        self.assertTrue(
            any("Đã hủy hẹn giờ" in text for text in self.texts()), self.texts()
        )

    def test_owner_cancel_button_also_cancels_a_queued_job(self):
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        # Chưa tải lên: nút vẫn hủy được, không cần gọi YouTube.
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.QUEUED)

        self.press(request, ACTION_CANCEL, update_id=3)

        self.assertEqual(self.platform.cancelled, [])
        self.assertEqual(
            self.queue.get(CONTENT_ID, "youtube-main").state, State.CANCELLED
        )
        self.assertEqual(self.queue.scheduled_cancellations(), [])
        self.assertIsNone(
            self.store.get_request(request.short_id).cancel_button_until
        )

    def test_only_the_owner_can_use_the_cancel_button(self):
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.publish_due()

        self.press(request, ACTION_CANCEL, update_id=3, from_id=APPROVER)

        self.assertEqual(self.platform.cancelled, [])
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)
        self.assertTrue(
            any("Chỉ Giám đốc" in str(answer.get("text")) for answer in self.fake.answers),
            self.fake.answers,
        )

    def test_cancel_button_is_removed_after_publish_time(self):
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.assertIsNotNone(
            self.store.get_request(request.short_id).cancel_button_until
        )

        self.now[0] = self.slot(11, 30) + 1
        self.service.tick(self.now[0])

        self.assertIsNone(
            self.store.get_request(request.short_id).cancel_button_until
        )
        markup = self.fake.bodies("editMessageReplyMarkup")
        self.assertTrue(markup)
        self.assertEqual(markup[-1]["reply_markup"]["inline_keyboard"], [])

    def test_no_cancel_button_without_schedule(self):
        queue = OpsQueue(str(pathlib.Path(self.tmp.name) / "ops-noschedule.db"))
        self.addCleanup(queue.close)
        queue.attach_platform(ScheduleFakePlatform())
        store = ApprovalStore(
            str(pathlib.Path(self.tmp.name) / "approvals-noschedule.db")
        )
        self.addCleanup(store.close)
        service = ApprovalService(
            replace(self.settings, publish_schedule=None),
            store,
            {"youtube-main": queue},
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
        )
        self.addCleanup(service.close)
        self.write_package()
        request = service.post_request(CONTENT_ID)

        self.press(request, ACTION_APPROVE, update_id=2, service=service)

        buttons = [button for row in self.last_edit_keyboard() for button in row]
        self.assertEqual(buttons, [])
        self.assertIsNone(store.get_request(request.short_id).cancel_button_until)

    def test_auto_approved_notice_keeps_the_cancel_button(self):
        self.grant_delegation()
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.assertEqual(
            self.store.get_request(request.short_id).state, "approved"
        )

        buttons = [button for row in self.last_edit_keyboard() for button in row]
        self.assertEqual(
            [button["callback_data"] for button in buttons],
            [self.callback_for(request, ACTION_CANCEL)],
        )

    def test_delegation_expiry_does_not_delete_the_scheduled_video(self):
        self.grant_delegation("tự duyệt 1 giờ", message_id=7100)
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.publish_due()
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)

        # Quá hạn ủy quyền nhưng video còn hẹn 11:30: video vẫn phải lên.
        self.now[0] = self.forget_at + 3601
        self.service.tick(self.now[0])

        self.assertEqual(self.platform.cancelled, [])
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)
        self.assertEqual(self.queue.scheduled_cancellations(), [])

    def test_revoke_after_publish_notice_still_deletes_the_video(self):
        self.grant_delegation()
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.publish_due()
        self.now[0] = self.forget_at + 60
        # Báo link đóng yêu cầu (settled_at) trước khi Giám đốc thu hồi.
        self.service.report_published(self.now[0])
        self.assertIsNotNone(
            self.store.get_request(request.short_id).settled_at
        )

        self.now[0] = self.forget_at + 600
        self.service._handle_owner_message(
            message_update(
                2, "dừng tự duyệt", message_id=7101, date=int(self.now[0])
            )["message"],
            self.now[0],
        )

        self.assertEqual(self.platform.cancelled, ["video-1"])
        self.assertEqual(
            self.queue.get(CONTENT_ID, "youtube-main").state, State.CANCELLED
        )
        (entry,) = self.queue.scheduled_cancellations()
        self.assertEqual(entry.remote_id, "video-1")

    def test_delete_failure_says_the_video_still_goes_live(self):
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.publish_due()
        self.platform.cancel_error = PermanentError("HTTP 403 insufficient scope")

        self.now[0] = self.forget_at + 600
        self.press(request, ACTION_CANCEL, update_id=3)

        reply = "\n".join(self.texts())
        self.assertIn("Không xóa được video đã hẹn", reply)
        self.assertIn("force-ssl", reply)
        self.assertIn("11:30 thứ Sáu 15/01 (giờ VN)", reply)
        self.assertNotIn("không thể từ chối nữa", reply)
        # Nút còn lại để Giám đốc thử lại sau khi cấp scope.
        self.assertIsNotNone(
            self.store.get_request(request.short_id).cancel_button_until
        )
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)

    def test_no_network_call_happens_under_the_delegation_lock(self):
        service = self.service
        started_under_lock = []

        class LockCheckingPlatform(ScheduleFakePlatform):
            def cancel_scheduled(self, remote_id):
                started_under_lock.append(
                    service._delegation_lock._is_owned()
                )
                super().cancel_scheduled(remote_id)

        platform = LockCheckingPlatform()
        self.platform = platform
        self.queue.attach_platform(platform)
        self.write_package()
        request = service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.publish_due()

        self.now[0] = self.forget_at + 600
        self.press(request, ACTION_CANCEL, update_id=3)

        self.assertEqual(started_under_lock, [False])
        self.assertEqual(platform.cancelled, ["video-1"])

    def test_reject_text_is_unchanged_without_a_schedule(self):
        queue = OpsQueue(str(pathlib.Path(self.tmp.name) / "ops-text.db"))
        self.addCleanup(queue.close)
        platform = ScheduleFakePlatform()
        queue.attach_platform(platform)
        store = ApprovalStore(
            str(pathlib.Path(self.tmp.name) / "approvals-text.db")
        )
        self.addCleanup(store.close)
        service = ApprovalService(
            replace(self.settings, publish_schedule=None),
            store,
            {"youtube-main": queue},
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
        )
        self.addCleanup(service.close)
        service._handle_owner_message(
            message_update(
                1, "tự duyệt 1 ngày", message_id=7200, date=int(self.now[0])
            )["message"],
            self.now[0],
        )
        self.write_package()
        request = service.post_request(CONTENT_ID)
        queue.approve(CONTENT_ID, "youtube-main", request.package_hash, run_at=0)
        queue.publish_due(self.now[0], platform, lambda cid: request.package_hash)

        self.press(request, ACTION_REJECT, update_id=2, service=service)

        self.assertTrue(
            any(
                text
                == f"Yêu cầu {CONTENT_ID} đã được đăng hoặc đang gửi;"
                " không thể từ chối nữa."
                for text in self.texts()
            ),
            self.texts(),
        )

    def test_recent_immediate_publish_counts_toward_the_gap(self):
        # Một video đăng ngay (không publish_at) vừa lên 1 phút trước: khung 11:30
        # chỉ cách 1,5 giờ nên phải nhảy sang 19:30.
        self.queue.approve(
            "vn-0000", "youtube-main", "hash-cu", run_at=0
        )
        with mock.patch(
            "ops_queue.time.time", return_value=self.forget_at
        ):
            self.queue.approve("vn-0000", "youtube-main", "hash-cu", run_at=0)
            self.queue.publish_due(
                self.forget_at, self.platform, lambda cid: "hash-cu"
            )
        self.assertEqual(
            self.queue.get("vn-0000", "youtube-main").state, State.SENT
        )

        self.now[0] = self.forget_at + 60
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)

        self.assertEqual(
            self.queue.get(CONTENT_ID, "youtube-main").publish_at,
            self.slot(19, 30),
        )

    def test_cancel_status_edit_runs_outside_the_delegation_lock(self):
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.publish_due()
        seen = []
        original = self.service._edit_status

        def spy(*args, **kwargs):
            seen.append(self.service._delegation_lock._is_owned())
            return original(*args, **kwargs)

        self.service._edit_status = spy
        self.addCleanup(setattr, self.service, "_edit_status", original)
        self.now[0] = self.forget_at + 600

        self.press(request, ACTION_CANCEL, update_id=3)

        self.assertTrue(seen, "không sửa tin nhắn nào")
        self.assertEqual(seen, [False] * len(seen))

    def test_cancel_replay_is_safe(self):
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.publish_due()
        self.now[0] = self.forget_at + 600
        self.press(request, ACTION_CANCEL, update_id=3)

        self.press(request, ACTION_CANCEL, update_id=4)

        self.assertEqual(self.platform.cancelled, ["video-1"])
        self.assertEqual(len(self.queue.scheduled_cancellations()), 1)
        self.assertTrue(
            any(
                "Không còn video nào đang hẹn giờ" in text
                for text in self.texts()
            ),
            self.texts(),
        )

    def test_cancel_on_a_pending_request_is_refused(self):
        self.write_package()
        request = self.service.post_request(CONTENT_ID)

        self.press(request, ACTION_CANCEL, update_id=2)

        self.assertEqual(self.platform.cancelled, [])
        self.assertEqual(
            self.store.get_request(request.short_id).state, "pending"
        )
        self.assertTrue(
            any(
                "không còn hẹn giờ để hủy" in str(answer.get("text"))
                for answer in self.fake.answers
            ),
            self.fake.answers,
        )

    def test_cancel_on_a_non_scheduled_request_does_nothing(self):
        queue = OpsQueue(str(pathlib.Path(self.tmp.name) / "ops-no-sched.db"))
        self.addCleanup(queue.close)
        platform = ScheduleFakePlatform()
        queue.attach_platform(platform)
        store = ApprovalStore(
            str(pathlib.Path(self.tmp.name) / "approvals-no-sched.db")
        )
        self.addCleanup(store.close)
        service = ApprovalService(
            replace(self.settings, publish_schedule=None),
            store,
            {"youtube-main": queue},
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
        )
        self.addCleanup(service.close)
        self.write_package()
        request = service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2, service=service)
        self.assertEqual(
            queue.get(CONTENT_ID, "youtube-main").state, State.QUEUED
        )

        self.press(request, ACTION_CANCEL, update_id=3, service=service)

        # Job đăng ngay không có publish_at: nút 🛑 không được hủy nó.
        self.assertEqual(
            queue.get(CONTENT_ID, "youtube-main").state, State.QUEUED
        )
        self.assertEqual(platform.cancelled, [])
        self.assertTrue(
            any(
                "Không còn video nào đang hẹn giờ" in text
                for text in self.texts()
            ),
            self.texts(),
        )

    def test_cancel_from_another_chat_is_refused(self):
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.publish_due()

        self.fake.updates.append(
            callback_update(
                3,
                callback_data(ACTION_CANCEL, request.kind, request.short_id),
                message_id=int(request.message_id or 7),
                chat_id="-1009999999999",
            )
        )
        self.service.tick(self.now[0])

        self.assertEqual(self.platform.cancelled, [])
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)
        self.assertTrue(
            any(
                "không có quyền" in str(answer.get("text"))
                for answer in self.fake.answers
            ),
            self.fake.answers,
        )

    def test_cancel_never_touches_an_unscheduled_target(self):
        # Gói có hai đích: YouTube hẹn giờ + Telegram đăng ngay. 🛑 chỉ hủy phần hẹn giờ.
        telegram_path = str(pathlib.Path(self.tmp.name) / "telegram.db")
        telegram_queue = OpsQueue(telegram_path)
        self.addCleanup(telegram_queue.close)
        # Nền tảng chữ: không có cancel_scheduled, nên không được hẹn giờ.
        telegram_queue.attach_platform(FakePlatform())
        settings = replace(
            self.settings,
            target_queues={
                "youtube-main": self.queue_path,
                "telegram-channel": telegram_path,
            },
        )
        service = ApprovalService(
            settings,
            self.store,
            {"youtube-main": self.queue, "telegram-channel": telegram_queue},
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
        )
        self.addCleanup(service.close)
        self.write_package(targets=("youtube-main", "telegram-channel"))
        request = service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2, service=service)
        youtube = self.queue.get(CONTENT_ID, "youtube-main")
        telegram = telegram_queue.get(CONTENT_ID, "telegram-channel")
        self.assertEqual(youtube.state, State.QUEUED)
        self.assertIsNotNone(youtube.publish_at)
        self.assertEqual(telegram.state, State.QUEUED)
        self.assertIsNone(telegram.publish_at)

        self.now[0] = self.forget_at + 600
        self.press(request, ACTION_CANCEL, update_id=3, service=service)

        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.CANCELLED)
        self.assertEqual(
            telegram_queue.get(CONTENT_ID, "telegram-channel").state,
            State.QUEUED,
        )
        self.assertEqual(telegram_queue.scheduled_cancellations(), [])

    def test_cancel_reports_a_mixed_result(self):
        second_path = str(pathlib.Path(self.tmp.name) / "youtube-second.db")
        second_queue = OpsQueue(second_path)
        self.addCleanup(second_queue.close)
        second_platform = ScheduleFakePlatform()
        second_queue.attach_platform(second_platform)
        settings = replace(
            self.settings,
            target_queues={
                "youtube-main": self.queue_path,
                "youtube-second": second_path,
            },
        )
        service = ApprovalService(
            settings,
            self.store,
            {"youtube-main": self.queue, "youtube-second": second_queue},
            bot_token=TOKEN,
            transport=self.fake,
            packages_root=str(self.root),
            clock=lambda: self.now[0],
        )
        self.addCleanup(service.close)
        self.write_package(targets=("youtube-main", "youtube-second"))
        request = service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2, service=service)
        self.queue.publish_due(
            self.now[0], self.platform, lambda cid: request.package_hash
        )
        second_queue.publish_due(
            self.now[0], second_platform, lambda cid: request.package_hash
        )
        # Đích thứ hai sát giờ (2 phút): không hủy được, còn đích đầu vẫn hủy được.
        conn = sqlite3.connect(second_path)
        try:
            conn.execute(
                "UPDATE jobs SET publish_at = ? WHERE content_id = ?",
                (self.now[0] + 120, CONTENT_ID),
            )
            conn.commit()
        finally:
            conn.close()

        self.now[0] = self.forget_at + 600
        self.press(request, ACTION_CANCEL, update_id=3, service=service)

        self.assertEqual(self.platform.cancelled, ["video-1"])
        self.assertEqual(
            self.queue.get(CONTENT_ID, "youtube-main").state, State.CANCELLED
        )
        self.assertEqual(
            second_queue.get(CONTENT_ID, "youtube-second").state, State.SENT
        )
        fresh = self.store.get_request(request.short_id)
        self.assertIn("Đã hủy hẹn giờ", fresh.status_text or "")
        self.assertIn("(một phần)", fresh.status_text or "")
        reply = "\n".join(self.texts())
        self.assertIn("Đã hủy hẹn giờ của", reply)
        self.assertIn("Đã đăng hoặc đã sát giờ nên không hủy", reply)

    def test_delegation_expiry_leaves_a_queued_scheduled_job_alone(self):
        self.grant_delegation("tự duyệt 1 giờ", message_id=7300)
        self.write_package()
        request = self.service.post_request(CONTENT_ID)
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.QUEUED)
        records: list[logging.LogRecord] = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(record)

        handler = Capture()
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)

        # Hết hạn trước khi tải lên: job đã hẹn giờ vẫn phải lên, không bị hủy.
        self.now[0] = self.forget_at + 3601
        self.service.tick(self.now[0])
        self.assertFalse(
            any("Giữ tự duyệt" in record.getMessage() for record in records),
            [record.getMessage() for record in records],
        )

        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.QUEUED)
        self.assertEqual(self.platform.cancelled, [])
        self.assertEqual(self.queue.scheduled_cancellations(), [])

        # Lượt đăng kế tiếp tải lên và báo link; yêu cầu tự đóng, nhịp sau không quét.
        self.publish_due()
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)
        self.service.report_published(self.now[0])
        self.assertIsNotNone(
            self.store.get_request(request.short_id).settled_at
        )
        self.now[0] += 10
        self.service.tick(self.now[0])
        self.assertEqual(self.platform.cancelled, [])
        self.assertEqual(self.queue.get(CONTENT_ID, "youtube-main").state, State.SENT)
        self.assertFalse(
            any("Giữ tự duyệt" in record.getMessage() for record in records),
            [record.getMessage() for record in records],
        )

    def press(self, request, action, *, update_id, service=None, from_id=OWNER):
        self.fake.updates.append(
            callback_update(
                update_id,
                callback_data(action, request.kind, request.short_id),
                message_id=int(request.message_id or 7),
                from_id=from_id,
            )
        )
        (service or self.service).tick(self.now[0])

    def last_edit_keyboard(self):
        bodies = [
            body
            for body in self.fake.bodies("editMessageText")
            if "reply_markup" in body
        ]
        self.assertTrue(bodies, "chưa có lần sửa tin nào")
        return bodies[-1]["reply_markup"]["inline_keyboard"]

    def callback_for(self, request, action):
        return callback_data(action, request.kind, request.short_id)


if __name__ == "__main__":
    unittest.main()

class XScheduleTest(ScheduledPublishTest):
    def setUp(self):
        super().setUp()
        self.x_path = str(pathlib.Path(self.tmp.name) / 'x.db')
        self.x_queue = OpsQueue(self.x_path)
        self.addCleanup(self.x_queue.close)
        self.settings = replace(self.settings, target_queues={'youtube-main': self.queue_path, 'x': self.x_path})
        self.service = ApprovalService(self.settings, self.store, {'youtube-main': self.queue, 'x': self.x_queue}, bot_token=TOKEN, transport=self.fake, packages_root=str(self.root), clock=lambda: self.now[0])
        self.addCleanup(self.service.close)

    def test_x_shares_slot_and_occupies_it(self):
        self.write_package(targets=('youtube-main', 'x'))
        request = self.service.post_request(CONTENT_ID)
        self.assertIn('X: link đăng lúc 11:30', '\n'.join(self.texts()))
        self.press(request, ACTION_APPROVE, update_id=2)
        self.assertEqual(self.x_queue.get(CONTENT_ID, 'x').run_at, self.slot(11, 30))
        self.assertEqual(self.queue.get(CONTENT_ID, 'youtube-main').publish_at, self.slot(11, 30))
        self.assertEqual(self.service._next_publish_slot(self.now[0]), self.slot(19, 30))

    def test_disabled_x_does_not_reserve_or_promise_a_slot(self):
        self.service._settings = replace(self.settings, x_intent_target='')
        self.write_package(targets=('x',))
        request = self.service.post_request(CONTENT_ID)
        self.assertNotIn('X: link đăng lúc', '\n'.join(self.texts()))
        self.press(request, ACTION_APPROVE, update_id=2)
        self.assertEqual(self.x_queue.get(CONTENT_ID, 'x').run_at, self.now[0])
        self.assertEqual(self.service._next_publish_slot(self.now[0]), self.slot(11, 30))
        self.assertNotIn('🛑', str(self.last_edit_keyboard()))

    def test_x_status_shows_scheduled_time(self):
        self.write_package(targets=('x',))
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.assertIn('X: link đăng lúc 11:30', '\n'.join(self.texts()))
        self.assertIn('X: link đăng lúc 11:30', self.store.get_request(request.short_id).status_text)

    def test_recovery_skips_unreadable_other_queue(self):
        with mock.patch.object(self.queue, 'get', side_effect=sqlite3.OperationalError('unavailable')):
            with self.assertLogs('approvals', level='WARNING') as logs:
                job = self.service._approve_with_schedule(
                    self.x_queue, CONTENT_ID, 'x', 'same-hash', self.now[0]
                )
        self.assertEqual(job.run_at, self.slot(11, 30))
        self.assertIn('youtube-main', '\n'.join(logs.output))

    def test_x_only_waits_and_cancel_stops_it(self):
        self.write_package(targets=('x',))
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.assertEqual(self.x_queue.get(CONTENT_ID, 'x').run_at, self.slot(11, 30))
        self.press(request, ACTION_CANCEL, update_id=3)
        self.assertEqual(self.x_queue.get(CONTENT_ID, 'x').state, State.CANCELLED)
        self.assertIn('link X', self.store.get_request(request.short_id).status_text)
        self.assertTrue(any('link x' in text.lower() for text in self.texts()))
        self.assertIsNone(self.store.get_request(request.short_id).cancel_button_until)
        self.x_queue.publish_due(self.slot(11, 30), FakePlatform(), lambda _: 'hash')
        self.assertEqual(self.x_queue.get(CONTENT_ID, 'x').state, State.CANCELLED)

    def test_x_without_schedule_is_immediate(self):
        self.service._schedule = None
        self.write_package(targets=('x',))
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.assertEqual(self.x_queue.get(CONTENT_ID, 'x').run_at, self.now[0])

    def test_x_no_free_slot_remains_pending(self):
        self.write_package(targets=('x',))
        for day in range(7):
            for hour, minute in ((11, 30), (19, 30)):
                moment = datetime(2027, 1, 15 + day, hour, minute, tzinfo=SAIGON).timestamp()
                self.x_queue.approve(f'giu-{day}-{hour}', 'x', 'hash', moment)
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.assertEqual(self.store.get_request(request.short_id).state, 'pending')
        self.assertIsNone(self.x_queue.get(CONTENT_ID, 'x'))

    def test_both_targets_use_slot_chosen_at_approval_not_preview(self):
        self.write_package(targets=('youtube-main', 'x'))
        request = self.service.post_request(CONTENT_ID)
        self.assertIn('X: link đăng lúc 11:30', '\n'.join(self.texts()))
        self.x_queue.approve('vn-9999', 'x', 'hash', self.slot(11, 30))
        self.press(request, ACTION_APPROVE, update_id=2)
        self.assertEqual(self.x_queue.get(CONTENT_ID, 'x').run_at, self.slot(19, 30))
        self.assertEqual(self.queue.get(CONTENT_ID, 'youtube-main').publish_at, self.slot(19, 30))

    def test_cancel_just_before_slot_stops_queued_x(self):
        self.write_package(targets=('x',))
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        self.now[0] = self.slot(11, 30) - 1
        self.press(request, ACTION_CANCEL, update_id=3)
        platform = FakePlatform()
        self.x_queue.publish_due(self.slot(11, 30), platform, lambda _: request.package_hash)
        self.assertEqual(self.x_queue.get(CONTENT_ID, 'x').state, State.CANCELLED)
        self.assertEqual(platform.published, [])

    def test_cancel_cannot_stop_x_already_sending(self):
        self.write_package(targets=('x',))
        request = self.service.post_request(CONTENT_ID)
        self.press(request, ACTION_APPROVE, update_id=2)
        conn = sqlite3.connect(self.x_path)
        try:
            conn.execute("UPDATE jobs SET state = 'sending' WHERE content_id = ?", (CONTENT_ID,))
            conn.commit()
        finally:
            conn.close()
        self.now[0] = self.slot(11, 30) - 1
        self.press(request, ACTION_CANCEL, update_id=3)
        self.assertEqual(self.x_queue.get(CONTENT_ID, 'x').state, State.SENDING)

    def test_recovery_uses_existing_youtube_slot(self):
        self.queue.approve(CONTENT_ID, 'youtube-main', 'same-hash', self.now[0], publish_at=self.slot(11, 30))
        job = self.service._approve_with_schedule(self.x_queue, CONTENT_ID, 'x', 'same-hash', self.now[0])
        self.assertEqual(job.run_at, self.slot(11, 30))

    def test_delegated_x_uses_slot_and_withdrawal_cancels(self):
        self.grant_delegation()
        self.write_package(targets=('x',))
        request = self.service.post_request(CONTENT_ID)
        self.assertEqual(self.store.get_request(request.short_id).state, 'approved')
        self.assertEqual(self.x_queue.get(CONTENT_ID, 'x').run_at, self.slot(11, 30))
        self.press(request, ACTION_REJECT, update_id=3)
        self.assertEqual(self.x_queue.get(CONTENT_ID, 'x').state, State.CANCELLED)

    def test_youtube_recovery_does_not_reuse_another_youtube_slot(self):
        second = OpsQueue(str(pathlib.Path(self.tmp.name) / 'youtube2.db'))
        self.addCleanup(second.close)
        second.attach_platform(ScheduleFakePlatform())
        self.service._queues['youtube-second'] = second
        self.queue.approve(CONTENT_ID, 'youtube-main', 'same-hash', self.now[0], publish_at=self.slot(11, 30))
        job = self.service._approve_with_schedule(second, CONTENT_ID, 'youtube-second', 'same-hash', self.now[0])
        self.assertEqual(job.publish_at, self.slot(19, 30))
