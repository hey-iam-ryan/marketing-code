"""Test bot riêng cho từng nhân viên của người kể chuyện phòng ban (T057)."""
from __future__ import annotations

import json
import logging
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from department_narrator import (  # noqa: E402
    STAFF_BOT_TOKEN_ENVS,
    PersonaSend,
    persona_send_from_env,
)
from runner import build_department_narrator  # noqa: E402
from test_department_narrator import CONTENT, NarratorCase  # noqa: E402

OPS_DIR = Path(__file__).resolve().parent
REPO = OPS_DIR.parents[1]
PUBLISHER_TOKEN = "111:fake-publisher-token"
STAFF_TOKENS = {
    "DEPARTMENT_BOT_TOKEN_COPYWRITER": "222:fake-copywriter-token",
    "DEPARTMENT_BOT_TOKEN_BRAND_GUARD": "333:fake-brand-guard-token",
    "DEPARTMENT_BOT_TOKEN_VIDEO_EDITOR": "444:fake-video-editor-token",
}


class RecordingSender:
    """Sender giả có cùng giao diện ``TelegramSender.send``."""

    def __init__(self, name, *, start=100, error=None):
        self.name = name
        self.calls = []
        self._next = start
        self._error = error

    def send(self, text, *, reply_to_message_id=None):
        self.calls.append({"text": text, "reply_to": reply_to_message_id})
        if self._error is not None:
            raise self._error
        self._next += 1
        return str(self._next)


class RecordingTransport:
    """Transport Bot API giả: ghi (token, method, params); token nằm trong mảnh ``status``."""

    def __init__(self, *, status_by_token=None):
        self.calls = []
        self._next = 500
        self._status = dict(status_by_token or {})

    def __call__(self, url, data, _timeout):
        head, _, method = url.rpartition("/")
        token = head.rpartition("/bot")[2]
        self.calls.append((token, method, json.loads(data.decode("utf-8"))))
        status = self._status.get(token, 200)
        if status != 200:
            return status, json.dumps(
                {"ok": False, "description": "Forbidden: bot is not a member"}
            ).encode("utf-8")
        self._next += 1
        return 200, json.dumps(
            {"ok": True, "result": {"message_id": self._next}}
        ).encode("utf-8")

    def by_token(self, token):
        return [call for call in self.calls if call[0] == token]


class PersonaSendTest(unittest.TestCase):
    def setUp(self):
        self.publisher = RecordingSender("publisher")
        self.staff = {
            role: RecordingSender(role, start=200 + index * 100)
            for index, role in enumerate(STAFF_BOT_TOKEN_ENVS)
        }

    def test_each_staff_role_is_sent_by_its_own_bot_without_the_prefix(self):
        send = PersonaSend(self.publisher, self.staff)
        cases = (
            ("✍️ Copywriter: Script ready.", "Copywriter", "Script ready."),
            ("🛡️ Brand Guard: 4/5, passed.", "Brand Guard", "4/5, passed."),
            ("🎬 Video Editor: Done.", "Video Editor", "Done."),
        )
        for text, role, body in cases:
            with self.subTest(role=role):
                message_id = send(text, "77")
                self.assertEqual(self.staff[role].calls[-1], {"text": body, "reply_to": "77"})
                self.assertTrue(message_id)
        self.assertEqual(self.publisher.calls, [])

    def test_other_roles_stay_on_the_publisher_with_the_prefix(self):
        send = PersonaSend(self.publisher, self.staff)
        texts = (
            "Head of Department: New card · vn-0202, assigned to Copywriter.",
            "📦 Packaging: Package is complete.",
            "📌 Publisher: Queued for publishing.",
            "⚠️ Head of Department: ❌ Blocked — x; the Head of Department has been notified.",
        )
        for text in texts:
            send(text, None)
        self.assertEqual([call["text"] for call in self.publisher.calls], list(texts))
        self.assertTrue(all(not sender.calls for sender in self.staff.values()))

    def test_missing_token_falls_back_to_the_publisher_with_the_prefix(self):
        made = []

        def make_sender(token):
            made.append(token)
            return RecordingSender(token)

        send = persona_send_from_env(
            {
                "DEPARTMENT_BOT_TOKEN_COPYWRITER": "222:fake-copywriter-token",
                "DEPARTMENT_BOT_TOKEN_BRAND_GUARD": "   ",
            },
            publisher=self.publisher,
            make_sender=make_sender,
        )
        self.assertEqual(made, ["222:fake-copywriter-token"])
        self.assertEqual(send.staff_roles, ("Copywriter",))
        send("🛡️ Brand Guard: 4/5, passed.", "77")
        send("🎬 Video Editor: Done.", "77")
        self.assertEqual(
            self.publisher.calls,
            [
                {"text": "🛡️ Brand Guard: 4/5, passed.", "reply_to": "77"},
                {"text": "🎬 Video Editor: Done.", "reply_to": "77"},
            ],
        )

    def test_no_tokens_keeps_the_publisher_for_every_message(self):
        send = persona_send_from_env(
            {}, publisher=self.publisher, make_sender=lambda _token: self.fail("unused")
        )
        self.assertEqual(send.staff_roles, ())
        send("✍️ Copywriter: Script ready.", None)
        self.assertEqual(
            self.publisher.calls, [{"text": "✍️ Copywriter: Script ready.", "reply_to": None}]
        )

    def test_failing_staff_bot_falls_back_and_logs_only_role_and_error_class(self):
        transport = RecordingTransport(status_by_token={"222:fake-copywriter-token": 403})
        from telegram_channel import TelegramSender

        def make_sender(token):
            return TelegramSender(
                token, "-1009876543210", message_thread_id=7, transport=transport
            )

        send = persona_send_from_env(
            {"DEPARTMENT_BOT_TOKEN_COPYWRITER": "222:fake-copywriter-token"},
            publisher=make_sender(PUBLISHER_TOKEN),
            make_sender=make_sender,
        )
        text = "✍️ Copywriter: Script ready for secret title."
        with self.assertLogs("department_narrator", level=logging.WARNING) as logs:
            message_id = send(text, "77")
        self.assertTrue(message_id)
        staff_calls = transport.by_token("222:fake-copywriter-token")
        publisher_calls = transport.by_token(PUBLISHER_TOKEN)
        self.assertEqual(len(staff_calls), 1)
        self.assertEqual(len(publisher_calls), 1)
        self.assertEqual(publisher_calls[0][2]["text"], text)
        self.assertEqual(publisher_calls[0][2]["reply_to_message_id"], 77)
        self.assertEqual(publisher_calls[0][2]["message_thread_id"], 7)
        output = "\n".join(logs.output)
        self.assertIn("Copywriter", output)
        self.assertIn("PermanentError", output)
        for leaked in ("fake-copywriter-token", "222:", "-1009876543210", "secret title"):
            self.assertNotIn(leaked, output)

    def test_publisher_failure_after_a_staff_failure_is_raised_for_the_retry(self):
        send = PersonaSend(
            RecordingSender("publisher", error=RuntimeError("down")),
            {"Copywriter": RecordingSender("copywriter", error=RuntimeError("down"))},
        )
        with self.assertLogs("department_narrator", level=logging.WARNING):
            with self.assertRaises(RuntimeError):
                send("✍️ Copywriter: Script ready.", None)

    def test_blank_message_id_from_a_staff_bot_falls_back(self):
        class Blank(RecordingSender):
            def send(self, text, *, reply_to_message_id=None):
                super().send(text, reply_to_message_id=reply_to_message_id)
                return ""

        send = PersonaSend(self.publisher, {"Copywriter": Blank("copywriter")})
        with self.assertLogs("department_narrator", level=logging.WARNING):
            self.assertEqual(send("✍️ Copywriter: Script ready.", None), "101")
        self.assertEqual(self.publisher.calls[0]["text"], "✍️ Copywriter: Script ready.")

    def test_repr_has_no_token(self):
        send = persona_send_from_env(
            STAFF_TOKENS, publisher=self.publisher, make_sender=RecordingSender
        )
        for token in STAFF_TOKENS.values():
            self.assertNotIn(token, repr(send))


class StaffBotNarratorTest(NarratorCase):
    """Người kể chuyện dựng từ runner với token thật dạng giả và transport ghi lại."""

    def build(self, transport, **env):
        values = {
            "DEPARTMENT_CHAT_ENABLED": "1",
            "DEPARTMENT_CHAT_TELEGRAM_CHAT_ID": "@phong-ban",
            "DEPARTMENT_CHAT_TELEGRAM_THREAD_ID": "7",
            "TELEGRAM_CHANNEL_BOT_TOKEN": PUBLISHER_TOKEN,
            "DEPARTMENT_CHAT_STATE_DB": str(self.state_path),
            "DISPATCHER_STATE_DB": str(self.dispatcher_path),
            "OPS_REPORT_QUEUES": f"ops={self.root / 'ops.db'}",
        }
        values.update(env)
        built = build_department_narrator(
            values,
            transport=transport,
            clock=self.clock,
            packages_root=str(self.packages),
        )
        self.assertIsNotNone(built)
        self.addCleanup(built.close)
        return built.narrator

    def run_lifecycle(self, narrator):
        narrator.tick(self.clock.value)  # gieo mốc
        self.lifecycle()
        narrator.tick(time.time() + 11)

    def test_staff_bots_only_call_send_message_and_thread_under_the_root(self):
        transport = RecordingTransport()
        self.run_lifecycle(self.build(transport, **STAFF_TOKENS))

        self.assertEqual({method for _token, method, _params in transport.calls}, {"sendMessage"})
        root = transport.by_token(PUBLISHER_TOKEN)[0][2]
        self.assertTrue(root["text"].startswith("Head of Department:"))
        self.assertNotIn("reply_to_message_id", root)
        root_id = 501
        for _token, _method, params in transport.calls[1:]:
            self.assertEqual(params["reply_to_message_id"], root_id)
            self.assertEqual(params["chat_id"], "@phong-ban")
            self.assertEqual(params["message_thread_id"], 7)

        expected = {
            "DEPARTMENT_BOT_TOKEN_COPYWRITER": ["Script ready for"],
            "DEPARTMENT_BOT_TOKEN_BRAND_GUARD": ["4/5, passed"],
            "DEPARTMENT_BOT_TOKEN_VIDEO_EDITOR": ["Starting the render", "Done: 54 seconds"],
        }
        for name, fragments in expected.items():
            texts = [params["text"] for _t, _m, params in transport.by_token(STAFF_TOKENS[name])]
            self.assertEqual(len(texts), len(fragments), name)
            for text, fragment in zip(texts, fragments):
                self.assertTrue(text.startswith(fragment), text)
        publisher_texts = [p["text"] for _t, _m, p in transport.by_token(PUBLISHER_TOKEN)]
        self.assertFalse(any("Copywriter:" in text for text in publisher_texts))
        self.assertTrue(any(text.startswith("📦 Packaging:") for text in publisher_texts))
        self.assertTrue(any(text.startswith("📌 Publisher:") for text in publisher_texts))

    def test_without_staff_tokens_every_message_keeps_the_publisher_prefix(self):
        transport = RecordingTransport()
        self.run_lifecycle(self.build(transport))
        tokens = {token for token, _method, _params in transport.calls}
        self.assertEqual(tokens, {PUBLISHER_TOKEN})
        texts = [params["text"] for _t, _m, params in transport.calls]
        self.assertTrue(texts[1].startswith("✍️ Copywriter: Script ready for"))
        self.assertTrue(texts[2].startswith("🛡️ Brand Guard: 4/5, passed"))
        self.assertTrue(texts[3].startswith("🎬 Video Editor: Starting the render"))

    def test_staff_bot_not_in_group_falls_back_without_extra_retries(self):
        transport = RecordingTransport(
            status_by_token={STAFF_TOKENS["DEPARTMENT_BOT_TOKEN_BRAND_GUARD"]: 403}
        )
        with self.assertLogs("department_narrator", level=logging.WARNING):
            self.run_lifecycle(self.build(transport, **STAFF_TOKENS))
        publisher_texts = [p["text"] for _t, _m, p in transport.by_token(PUBLISHER_TOKEN)]
        self.assertEqual(
            sum(text.startswith("🛡️ Brand Guard: 4/5, passed") for text in publisher_texts), 1
        )
        # Mỗi sự kiện được kể đúng một lần: vẫn 8 tin chuỗi (không có hàng đợi sent).
        delivered = [
            p for t, _m, p in transport.calls
            if t != STAFF_TOKENS["DEPARTMENT_BOT_TOKEN_BRAND_GUARD"]
        ]
        self.assertEqual(len(delivered), 8)
        self.assertIn(CONTENT, delivered[0]["text"])


class StaffBotIsolationTest(unittest.TestCase):
    """Bot nhân viên không bao giờ chạm luồng duyệt/đăng; Secret được nối đủ chỗ."""

    def test_only_the_narrator_module_reads_the_staff_bot_names(self):
        readers = []
        for path in sorted(OPS_DIR.rglob("*.py")):
            if path.name.startswith("test_"):
                continue
            if "DEPARTMENT_BOT_TOKEN" in path.read_text(encoding="utf-8"):
                readers.append(path.relative_to(OPS_DIR).as_posix())
        self.assertEqual(readers, ["department_narrator.py"])

    def test_staff_bot_secrets_are_wired_as_optional(self):
        example = (REPO / "infra/secrets/ops.env.example").read_text(encoding="utf-8")
        deploy = (REPO / ".github/workflows/deploy.yml").read_text(encoding="utf-8")
        check = (REPO / "scripts/check-deploy-config.sh").read_text(encoding="utf-8")
        settings = (REPO / "infra/settings.env.example").read_text(encoding="utf-8")
        for name in STAFF_BOT_TOKEN_ENVS.values():
            with self.subTest(name=name):
                # assertTrue thay assertIn để thông báo lỗi không in cả file.
                self.assertTrue(re.search(rf"(?m)^{name}=$", example), "ops.env.example")
                self.assertTrue(
                    f"{name}: ${{{{ secrets.{name} }}}}" in deploy, "deploy.yml"
                )
                self.assertTrue(
                    re.search(rf"(?m)^{name}\|[^|\n]+\|0\|", check),
                    "check-deploy-config.sh",
                )
                self.assertFalse(f"{name}=" in settings, "settings.env.example")


if __name__ == "__main__":
    unittest.main()
