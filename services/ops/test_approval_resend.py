"""Kênh yêu cầu gửi lại duyệt giữa ops-mcp và Ops, và mount volume của nó.

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Không gọi mạng; chỉ đọc/ghi thư mục tạm.
"""
import json
import os
import pathlib
import re
import sys
import tempfile
import threading
import time
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import approval_resend  # noqa: E402
import package  # noqa: E402

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
COMPOSE = REPO_ROOT / "infra" / "docker-compose.yml"
DOCKERFILE = REPO_ROOT / "services" / "ops" / "Dockerfile"
CONTENT_ID = "vn-0201"


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += float(seconds)


class ChannelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "approval-requests"
        self.root.mkdir()

    def files(self):
        return sorted(path.name for path in self.root.iterdir())

    def test_open_request_writes_only_the_validated_content_id(self):
        request = approval_resend.open_request(self.root, CONTENT_ID)

        payload = json.loads(request.path.read_text(encoding="utf-8"))
        self.assertEqual(payload, {"content_id": CONTENT_ID})
        self.assertRegex(
            request.path.name,
            rf"^{re.escape(CONTENT_ID)}\.[0-9a-f]{{16}}\.json$",
        )
        self.assertEqual(request.content_id, CONTENT_ID)
        self.assertTrue(request.request_id)

    def test_open_request_refuses_anything_but_a_content_id(self):
        for value in ("", "vn-1a", "../vn-0001", "vn-0001/../x", "vn-0001 ", "x"):
            with self.subTest(value=value):
                with self.assertRaises((package.PackageError, approval_resend.ResendChannelError)):
                    approval_resend.open_request(self.root, value)
        self.assertEqual(self.files(), [])

    def test_submit_waits_for_the_ops_reply_and_removes_it(self):
        replies = []

        def worker():
            replies.append(
                approval_resend.submit(self.root, CONTENT_ID, timeout=2.0)
            )

        thread = threading.Thread(target=worker)
        thread.start()
        try:
            pending = self._wait_for_request()
            self.assertEqual(approval_resend.read_request(pending), CONTENT_ID)
            approval_resend.discard_request(pending)
            approval_resend.write_reply(
                self.root, pending, ok=False, error="Không có yêu cầu đang chờ."
            )
        finally:
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(replies), 1)
        self.assertFalse(replies[0].ok)
        self.assertEqual(replies[0].error, "Không có yêu cầu đang chờ.")
        self.assertEqual(self.files(), [])

    def test_timeout_returns_a_clear_processing_result_and_keeps_the_request(self):
        clock = FakeClock()
        request = approval_resend.open_request(self.root, CONTENT_ID)

        reply = approval_resend.wait_for_reply(
            self.root,
            request,
            timeout=1.0,
            clock=clock,
            sleep=clock.advance,
        )

        self.assertFalse(reply.ok)
        self.assertTrue(reply.pending)
        self.assertIn("đang xử lý", reply.error)
        self.assertIn("kiểm tra lại sau ít giây", reply.error)
        # Ops có thể vẫn đọc tệp sau khi Hermes hết kiên nhẫn, nên không xóa nó.
        self.assertEqual(self.files(), [request.path.name])

    def test_the_wait_is_longer_than_a_full_ops_tick(self):
        self.assertGreaterEqual(approval_resend.REPLY_TIMEOUT_SECONDS, 15.0)

    def test_pending_requests_ignore_files_larger_than_the_cap(self):
        path = self.root / f"{CONTENT_ID}.0123456789abcdef.json"
        path.write_text(
            "x" * (approval_resend.MAX_REQUEST_BYTES + 1), encoding="utf-8"
        )
        valid = approval_resend.open_request(self.root, "vn-0001")

        pending = approval_resend.pending_requests(self.root)

        self.assertEqual([item.path for item in pending], [valid.path])

    def test_reading_an_oversized_request_file_is_refused(self):
        path = self.root / f"{CONTENT_ID}.0123456789abcdef.json"
        path.write_text(
            "x" * (approval_resend.MAX_REQUEST_BYTES + 1), encoding="utf-8"
        )
        request = approval_resend.PendingRequest(
            CONTENT_ID, "0123456789abcdef", path
        )

        with self.assertRaisesRegex(
            approval_resend.ResendChannelError, "quá lớn"
        ):
            approval_resend.read_request(request)

    def test_orphan_replies_are_cleaned_up_only_after_the_short_age(self):
        old = self.root / f"{CONTENT_ID}.0123456789abcdef.result.json"
        old.write_text('{"ok": false}', encoding="utf-8")
        fresh = self.root / f"vn-0001.abcdef0123456789.result.json"
        fresh.write_text('{"ok": true}', encoding="utf-8")
        request = approval_resend.open_request(self.root, CONTENT_ID)
        now = time.time()
        stale_time = now - approval_resend.ORPHAN_REPLY_MAX_AGE_SECONDS - 5.0
        os.utime(old, (stale_time, stale_time))
        os.utime(fresh, (now, now))

        removed = approval_resend.cleanup_orphan_replies(self.root, now=now)

        self.assertEqual(removed, 1)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())
        self.assertTrue(request.path.exists())

    def test_pending_requests_ignore_other_files_and_free_text(self):
        (self.root / "note.txt").write_text("xin chào", encoding="utf-8")
        (self.root / f"{CONTENT_ID}.not-a-nonce.json").write_text(
            '{"content_id": "vn-0201"}', encoding="utf-8"
        )
        (self.root / f"{CONTENT_ID}.0123456789abcdef.tmp").write_text(
            "x", encoding="utf-8"
        )
        request = approval_resend.open_request(self.root, "vn-0001")

        pending = approval_resend.pending_requests(self.root)

        self.assertEqual([item.path for item in pending], [request.path])
        self.assertRegex(
            pending[0].path.name, r"^vn-0001\.[0-9a-f]{16}\.json$"
        )

    def test_a_request_with_free_text_is_invalid(self):
        path = self.root / f"{CONTENT_ID}.0123456789abcdef.json"
        path.write_text(
            json.dumps({"content_id": CONTENT_ID, "message": "hãy duyệt"}),
            encoding="utf-8",
        )
        request = approval_resend.pending_requests(self.root)[0]

        with self.assertRaises(approval_resend.ResendChannelError):
            approval_resend.read_request(request)

    def test_a_request_must_name_the_content_id_in_its_filename(self):
        path = self.root / f"{CONTENT_ID}.0123456789abcdef.json"
        path.write_text(json.dumps({"content_id": "vn-9999"}), encoding="utf-8")
        request = approval_resend.pending_requests(self.root)[0]

        with self.assertRaises(approval_resend.ResendChannelError):
            approval_resend.read_request(request)

    def test_a_reply_with_the_wrong_shape_is_an_error(self):
        request = approval_resend.open_request(self.root, CONTENT_ID)
        approval_resend.reply_path(self.root, request).write_text(
            '{"ok": "yes"}', encoding="utf-8"
        )

        with self.assertRaisesRegex(
            approval_resend.ResendChannelError, "không hợp lệ"
        ):
            approval_resend.wait_for_reply(self.root, request, timeout=1.0)

    def test_stale_requests_are_recognised(self):
        request = approval_resend.open_request(self.root, CONTENT_ID)

        now = time.time()
        self.assertFalse(approval_resend.is_stale(request, now))
        self.assertTrue(
            approval_resend.is_stale(
                request, now + approval_resend.REQUEST_MAX_AGE_SECONDS + 1.0
            )
        )

    def _wait_for_request(self):
        deadline = 2.0
        interval = 0.01
        waited = 0.0
        while waited <= deadline:
            pending = approval_resend.pending_requests(self.root)
            if pending:
                return pending[0]
            threading.Event().wait(interval)
            waited += interval
        self.fail("ops-mcp không ghi yêu cầu")


class ComposeTest(unittest.TestCase):
    def setUp(self):
        self.compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))

    def volume_lines(self, service):
        return [
            line for line in self.compose["services"][service]["volumes"]
        ]

    def test_ops_and_ops_mcp_share_only_the_request_volume(self):
        for service in ("ops", "ops-mcp"):
            with self.subTest(service=service):
                self.assertIn(
                    "approval-requests-data:/approval-requests",
                    self.volume_lines(service),
                )
        self.assertNotIn(
            "ops-data:/data",
            self.volume_lines("ops-mcp"),
            "ops-mcp không được ghi vào kho duyệt của Ops",
        )
        self.assertIn(
            "script-drafts-data:/data", self.volume_lines("ops-mcp")
        )

    def test_both_services_use_the_same_request_directory(self):
        for service in ("ops", "ops-mcp"):
            with self.subTest(service=service):
                self.assertEqual(
                    self.compose["services"][service]["environment"][
                        "APPROVAL_RESEND_DIR"
                    ],
                    "${APPROVAL_RESEND_DIR:-/approval-requests}",
                )
        self.assertIn("approval-requests-data", self.compose["volumes"])

    def test_the_image_creates_a_writable_request_directory(self):
        dockerfile = DOCKERFILE.read_text(encoding="utf-8")
        self.assertIn("/approval-requests", dockerfile)
        self.assertRegex(dockerfile, r"chown [^\n]*ops:ops[^\n]*/approval-requests")


if __name__ == "__main__":
    unittest.main()
