"""Kiểm thử client Telegram Channel (T016).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Mọi thứ chạy cục bộ với transport giả; không có mạng và không có token thật.
"""
import json
import pathlib
import sys
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from ops_queue import OpsQueue, PermanentError, State, TransientError  # noqa: E402
from telegram_channel import (  # noqa: E402
    MAX_TEXT_LENGTH,
    TelegramChannel,
    TelegramSender,
    _encode_multipart,
    _urllib_transport,
    truncate_utf16,
    utf16_length,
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


class _FakeResponse:
    status = 200

    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class TransportTest(unittest.TestCase):
    def test_multipart_body_sets_multipart_content_type_with_boundary(self):
        body = _encode_multipart(
            {"chat_id": "-100", "supports_streaming": True},
            {"video": ("video.mp4", b"\x00video-bytes", "video/mp4")},
        )
        boundary = body.split(b"\r\n", 1)[0][2:].decode("ascii")
        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["request"] = request
            captured["timeout"] = timeout
            return _FakeResponse(
                json.dumps({"ok": True, "result": {"message_id": 3}}).encode()
            )

        with mock.patch.object(
            urllib.request, "urlopen", side_effect=fake_urlopen
        ):
            status, raw = _urllib_transport(
                "https://api.telegram.org/bot%s/sendVideo" % TOKEN, body, 12.5
            )

        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw.decode())["result"]["message_id"], 3)
        request = captured["request"]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.data, body)
        self.assertEqual(
            request.get_header("Content-type"),
            f"multipart/form-data; boundary={boundary}",
        )
        self.assertEqual(captured["timeout"], 12.5)

    def test_json_body_keeps_application_json(self):
        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["request"] = request
            return _FakeResponse(b'{"ok": true, "result": {}}')

        with mock.patch.object(
            urllib.request, "urlopen", side_effect=fake_urlopen
        ):
            _urllib_transport(
                "https://api.telegram.org/bot%s/sendMessage" % TOKEN,
                b'{"text": "xin ch\xc3\xa0o"}',
                5.0,
            )

        self.assertEqual(
            captured["request"].get_header("Content-type"), "application/json"
        )


class TruncateUtf16Test(unittest.TestCase):
    def test_does_not_split_a_surrogate_pair(self):
        text = "a😀b"
        self.assertEqual(utf16_length(text), 4)

        self.assertEqual(truncate_utf16(text, 4), text)
        self.assertEqual(truncate_utf16(text, 3), "a…")
        self.assertEqual(truncate_utf16(text, 2), "a…")
        self.assertEqual(truncate_utf16(text, 1), "…")

    def test_emoji_at_the_cut_is_kept_or_dropped_whole(self):
        self.assertEqual(truncate_utf16("😀abc", 5), "😀abc")
        self.assertEqual(truncate_utf16("😀abc", 3), "😀…")
        self.assertEqual(truncate_utf16("😀abc", 2), "…")
        self.assertEqual(truncate_utf16("😀abc", 1), "…")
        self.assertEqual(truncate_utf16("😀abc", 0), "")

    def test_result_never_contains_a_lone_surrogate(self):
        text = "😀a😀b🚀"
        for limit in range(0, 9):
            with self.subTest(limit=limit):
                result = truncate_utf16(text, limit)
                self.assertLessEqual(utf16_length(result), limit)
                result.encode("utf-16-le")

    def test_short_text_is_unchanged(self):
        self.assertEqual(truncate_utf16("xin chào", 9), "xin chào")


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

    def test_reply_to_message_id_is_forwarded_with_safe_fallback(self):
        transport = FakeTransport()
        sender = self.make_sender(transport, message_thread_id=17)

        message_id = sender.send("Bước tiếp theo", reply_to_message_id=101)

        self.assertEqual(message_id, "42")
        body = transport.calls[0]["body"]
        self.assertEqual(body["reply_to_message_id"], 101)
        self.assertTrue(body["allow_sending_without_reply"])
        self.assertEqual(body["message_thread_id"], 17)

    def test_invalid_reply_to_message_id_is_rejected_before_network(self):
        transport = FakeTransport()
        sender = self.make_sender(transport)

        for value in (0, -1, True, "abc", "01"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    sender.send("x", reply_to_message_id=value)
        self.assertEqual(transport.calls, [])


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
