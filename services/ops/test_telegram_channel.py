"""Kiểm thử client Telegram Channel (T016).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Mọi thứ chạy cục bộ với transport giả; không có mạng và không có token thật.
"""
import json
import pathlib
import sys
import unittest
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from ops_queue import OpsQueue, PermanentError, State, TransientError  # noqa: E402
from telegram_channel import (  # noqa: E402
    MAX_TEXT_LENGTH,
    TelegramChannel,
    TelegramSender,
)

TOKEN = "123456:fake-token-for-test"
CHAT_ID = "@kenh_thu_nghiem"


class FakeTransport:
    """Transport giả: ghi lại lời gọi và trả phản hồi định trước."""

    def __init__(self, response=None, error=None):
        self.calls = []
        self.response = response if response is not None else (
            200,
            {"ok": True, "result": {"message_id": 42}},
        )
        self.error = error

    def __call__(self, url, data, timeout):
        self.calls.append({"url": url, "body": json.loads(data.decode("utf-8")), "timeout": timeout})
        if self.error is not None:
            raise self.error
        status, payload = self.response
        return status, json.dumps(payload).encode("utf-8")


def make_channel(transport, *, text="Xin chào kênh thử nghiệm", lookup=None):
    return TelegramChannel(
        TOKEN,
        CHAT_ID,
        lambda content_id: text,
        transport=transport,
        lookup=lookup,
    )


class PublishTest(unittest.TestCase):
    def test_sends_exact_approved_text(self):
        transport = FakeTransport()
        channel = make_channel(transport, text="Dòng 1\nDòng 2 & <b>")

        remote_id = channel.publish("telegram-main::content-1", {"content_id": "content-1"})

        self.assertEqual(remote_id, "42")
        self.assertEqual(len(transport.calls), 1)
        call = transport.calls[0]
        self.assertTrue(call["url"].endswith("/bot" + TOKEN + "/sendMessage"))
        self.assertEqual(call["body"]["chat_id"], CHAT_ID)
        self.assertEqual(call["body"]["text"], "Dòng 1\nDòng 2 & <b>")
        self.assertTrue(call["body"]["disable_web_page_preview"])

    def test_loads_content_by_content_id(self):
        seen = []
        transport = FakeTransport()
        channel = TelegramChannel(
            TOKEN,
            CHAT_ID,
            lambda content_id: seen.append(content_id) or "nội dung",
            transport=transport,
        )

        channel.publish("k", {"content_id": "content-9"})

        self.assertEqual(seen, ["content-9"])

    def test_missing_content_id_is_permanent_and_does_not_send(self):
        transport = FakeTransport()
        channel = make_channel(transport)

        with self.assertRaises(PermanentError):
            channel.publish("k", {})

        self.assertEqual(transport.calls, [])

    def test_empty_text_is_permanent_and_does_not_send(self):
        transport = FakeTransport()
        channel = make_channel(transport, text="   \n")

        with self.assertRaises(PermanentError):
            channel.publish("k", {"content_id": "c"})

        self.assertEqual(transport.calls, [])

    def test_non_string_text_is_permanent(self):
        transport = FakeTransport()
        channel = TelegramChannel(TOKEN, CHAT_ID, lambda content_id: None, transport=transport)

        with self.assertRaises(PermanentError):
            channel.publish("k", {"content_id": "c"})

        self.assertEqual(transport.calls, [])

    def test_text_over_telegram_limit_is_blocked_before_network(self):
        transport = FakeTransport()
        channel = make_channel(transport, text="x" * (MAX_TEXT_LENGTH + 1))

        with self.assertRaises(PermanentError):
            channel.publish("k", {"content_id": "c"})

        self.assertEqual(transport.calls, [])

    def test_exact_telegram_limit_is_allowed(self):
        transport = FakeTransport()
        channel = make_channel(transport, text="x" * MAX_TEXT_LENGTH)

        self.assertEqual(channel.publish("k", {"content_id": "c"}), "42")

    def test_limit_counts_utf16_code_units_for_emoji(self):
        transport = FakeTransport()
        allowed = "🚀" * (MAX_TEXT_LENGTH // 2)
        channel = make_channel(transport, text=allowed)

        self.assertEqual(channel.publish("k", {"content_id": "c"}), "42")

        blocked = make_channel(transport, text=allowed + "🚀")
        with self.assertRaises(PermanentError):
            blocked.publish("k", {"content_id": "c"})


class ErrorClassificationTest(unittest.TestCase):
    def test_429_is_transient_and_reports_retry_after(self):
        transport = FakeTransport(
            response=(429, {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 7}})
        )
        channel = make_channel(transport)

        with self.assertRaises(TransientError) as ctx:
            channel.publish("k", {"content_id": "c"})

        self.assertIn("7s", str(ctx.exception))
        self.assertEqual(ctx.exception.retry_after, 7.0)

    def test_server_error_is_transient(self):
        transport = FakeTransport(response=(502, {"ok": False, "description": "Bad Gateway"}))
        channel = make_channel(transport)

        with self.assertRaises(TransientError):
            channel.publish("k", {"content_id": "c"})

    def test_client_error_is_permanent(self):
        transport = FakeTransport(response=(400, {"ok": False, "description": "chat not found"}))
        channel = make_channel(transport)

        with self.assertRaises(PermanentError) as ctx:
            channel.publish("k", {"content_id": "c"})

        self.assertIn("chat not found", str(ctx.exception))

    def test_ok_false_with_200_is_permanent(self):
        transport = FakeTransport(response=(200, {"ok": False, "description": "nope"}))
        channel = make_channel(transport)

        with self.assertRaises(PermanentError):
            channel.publish("k", {"content_id": "c"})

    def test_ok_without_message_id_is_permanent(self):
        transport = FakeTransport(response=(200, {"ok": True, "result": {}}))
        channel = make_channel(transport)

        with self.assertRaises(PermanentError):
            channel.publish("k", {"content_id": "c"})

    def test_network_error_is_transient(self):
        transport = FakeTransport(error=urllib.error.URLError("timed out"))
        channel = make_channel(transport)

        with self.assertRaises(TransientError):
            channel.publish("k", {"content_id": "c"})

    def test_invalid_json_response_is_permanent(self):
        def transport(url, data, timeout):
            return 200, b"<html>not json</html>"

        channel = make_channel(transport)

        with self.assertRaises(PermanentError):
            channel.publish("k", {"content_id": "c"})


class SecretHygieneTest(unittest.TestCase):
    def test_repr_does_not_contain_token(self):
        channel = make_channel(FakeTransport())

        self.assertNotIn(TOKEN, repr(channel))
        self.assertNotIn(TOKEN, str(channel))

    def test_error_message_does_not_contain_token(self):
        transport = FakeTransport(error=urllib.error.URLError(TOKEN))
        channel = make_channel(transport)

        with self.assertRaises(TransientError) as ctx:
            channel.publish("k", {"content_id": "c"})

        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_telegram_description_cannot_leak_token(self):
        transport = FakeTransport(response=(400, {"ok": False, "description": "bad " + TOKEN}))
        channel = make_channel(transport)

        with self.assertRaises(PermanentError) as ctx:
            channel.publish("k", {"content_id": "c"})

        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertIn("<bot-token>", str(ctx.exception))


class SenderTest(unittest.TestCase):
    def make_sender(self, transport, **kwargs):
        return TelegramSender(TOKEN, CHAT_ID, transport=transport, **kwargs)

    def test_sends_text_to_chat(self):
        transport = FakeTransport()
        sender = self.make_sender(transport)

        message_id = sender.send("Báo cáo sáng Ops\nĐã đăng: 1")

        self.assertEqual(message_id, "42")
        call = transport.calls[0]
        self.assertTrue(call["url"].endswith("/bot" + TOKEN + "/sendMessage"))
        self.assertEqual(call["body"]["chat_id"], CHAT_ID)
        self.assertEqual(call["body"]["text"], "Báo cáo sáng Ops\nĐã đăng: 1")
        self.assertTrue(call["body"]["disable_web_page_preview"])
        self.assertNotIn("message_thread_id", call["body"])

    def test_sends_to_topic_when_thread_id_is_set(self):
        transport = FakeTransport()
        sender = self.make_sender(transport, message_thread_id=17)

        sender.send("Báo cáo")

        self.assertEqual(transport.calls[0]["body"]["message_thread_id"], 17)

    def test_limit_counts_utf16_code_units(self):
        transport = FakeTransport()
        sender = self.make_sender(transport)

        self.assertEqual(sender.send("🚀" * (MAX_TEXT_LENGTH // 2)), "42")
        with self.assertRaises(ValueError):
            sender.send("🚀" * (MAX_TEXT_LENGTH // 2 + 1))

    def test_rejects_empty_text_and_text_over_the_limit(self):
        transport = FakeTransport()
        sender = self.make_sender(transport)

        for text in ("", "   \n", "x" * (MAX_TEXT_LENGTH + 1)):
            with self.subTest(length=len(text)):
                with self.assertRaises(ValueError):
                    sender.send(text)
        self.assertEqual(transport.calls, [])

    def test_repr_and_errors_do_not_contain_token(self):
        transport = FakeTransport(error=urllib.error.URLError(TOKEN))
        sender = self.make_sender(transport)

        self.assertNotIn(TOKEN, repr(sender))
        with self.assertRaises(TransientError) as ctx:
            sender.send("Báo cáo")
        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_invalid_thread_id_is_rejected(self):
        for value in (0, -1, True, "17"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    TelegramSender(TOKEN, CHAT_ID, message_thread_id=value)


class FindByKeyTest(unittest.TestCase):
    def test_returns_none_without_lookup(self):
        channel = make_channel(FakeTransport())

        self.assertIsNone(channel.find_by_key("telegram-main::content-1"))

    def test_uses_injected_lookup(self):
        channel = make_channel(FakeTransport(), lookup=lambda key: 123)

        self.assertEqual(channel.find_by_key("k"), "123")


class ConfigurationTest(unittest.TestCase):
    def test_rejects_empty_token_or_chat_id(self):
        for token, chat in (("", CHAT_ID), ("   ", CHAT_ID), (TOKEN, ""), (TOKEN, "  ")):
            with self.subTest(token=token, chat=chat):
                with self.assertRaises(ValueError):
                    TelegramChannel(token, chat, lambda content_id: "x")

    def test_rejects_non_positive_timeout(self):
        with self.assertRaises(ValueError):
            TelegramChannel(TOKEN, CHAT_ID, lambda content_id: "x", timeout_seconds=0)


class QueueIntegrationTest(unittest.TestCase):
    def test_publish_due_records_telegram_message_id(self):
        queue = OpsQueue(":memory:", backoff_base_seconds=0)
        queue.approve("content-1", "telegram-main", "hash-1", run_at=0)
        transport = FakeTransport()
        channel = make_channel(transport, text="Bài đã duyệt")

        jobs = queue.publish_due(1_000.0, channel, lambda content_id: "hash-1")

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].state, State.SENT)
        self.assertEqual(jobs[0].remote_id, "42")
        self.assertEqual(queue.get("content-1", "telegram-main").state, State.SENT)

    def test_hash_mismatch_blocks_send(self):
        queue = OpsQueue(":memory:", backoff_base_seconds=0)
        queue.approve("content-1", "telegram-main", "hash-1", run_at=0)
        transport = FakeTransport()
        channel = make_channel(transport)

        jobs = queue.publish_due(1_000.0, channel, lambda content_id: "hash-2")

        self.assertEqual(jobs[0].state, State.FAILED)
        self.assertEqual(transport.calls, [])


if __name__ == "__main__":
    unittest.main()
