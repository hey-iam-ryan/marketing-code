"""Kiểm thử client Facebook Page (T015).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Mọi thứ chạy cục bộ với transport giả; không có mạng và không có token thật.
"""
import json
import pathlib
import sys
import unittest
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from facebook_page import MAX_TEXT_LENGTH, FacebookPage  # noqa: E402
from ops_queue import OpsQueue, PermanentError, State, TransientError  # noqa: E402

TOKEN = "EAAG-fake-page-token-for-test"
PAGE_ID = "111222333"
ACCOUNT = "facebook-main"
TEXT = "Xin chào Page thử nghiệm"


class FakeTransport:
    """Transport giả: ghi lại lời gọi và trả phản hồi định trước."""

    def __init__(self, response=None, error=None):
        self.calls = []
        self.response = response if response is not None else (200, {"id": "111222333_42"})
        self.error = error

    def __call__(self, method, url, headers, data, timeout):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "body": None if data is None else json.loads(data.decode("utf-8")),
                "raw": data,
                "timeout": timeout,
            }
        )
        if self.error is not None:
            raise self.error
        status, payload = self.response
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        return status, body


def make_page(transport, *, text=TEXT, lookup=None, **kwargs):
    return FacebookPage(
        TOKEN,
        PAGE_ID,
        lambda content_id: text,
        transport=transport,
        lookup=lookup,
        **kwargs,
    )


class PublishTest(unittest.TestCase):
    def test_sends_exact_approved_text(self):
        transport = FakeTransport()
        page = make_page(transport, text="Dòng 1\nDòng 2 & <b> \"trích\"")

        remote_id = page.publish(f"{ACCOUNT}::content-1", {"content_id": "content-1"})

        self.assertEqual(remote_id, "111222333_42")
        self.assertEqual(len(transport.calls), 1)
        call = transport.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertTrue(call["url"].endswith(f"/{PAGE_ID}/feed"))
        self.assertIn("/v24.0/", call["url"])
        self.assertEqual(call["body"], {"message": "Dòng 1\nDòng 2 & <b> \"trích\""})
        self.assertEqual(call["headers"]["Authorization"], f"Bearer {TOKEN}")
        self.assertEqual(call["headers"]["Content-Type"], "application/json")

    def test_token_is_not_in_url_or_body(self):
        transport = FakeTransport()
        page = make_page(transport)

        page.publish("k", {"content_id": "content-1"})

        call = transport.calls[0]
        self.assertNotIn(TOKEN, call["url"])
        self.assertNotIn(TOKEN, call["raw"].decode("utf-8"))

    def test_unicode_body_is_not_escaped(self):
        transport = FakeTransport()
        page = make_page(transport, text="Bài tiếng Việt có dấu — và emoji 🚀")

        page.publish("k", {"content_id": "content-1"})

        raw = transport.calls[0]["raw"].decode("utf-8")
        self.assertIn("Bài tiếng Việt có dấu — và emoji 🚀", raw)

    def test_loads_content_by_content_id(self):
        seen = []
        transport = FakeTransport()
        page = FacebookPage(
            TOKEN,
            PAGE_ID,
            lambda content_id: seen.append(content_id) or "nội dung",
            transport=transport,
        )

        page.publish("k", {"content_id": "content-9"})

        self.assertEqual(seen, ["content-9"])

    def test_missing_content_id_is_permanent_and_does_not_send(self):
        transport = FakeTransport()

        with self.assertRaises(PermanentError):
            make_page(transport).publish("k", {})

        self.assertEqual(transport.calls, [])

    def test_empty_text_is_permanent_and_does_not_send(self):
        transport = FakeTransport()

        with self.assertRaises(PermanentError):
            make_page(transport, text="   \n").publish("k", {"content_id": "c"})

        self.assertEqual(transport.calls, [])

    def test_non_string_text_is_permanent(self):
        transport = FakeTransport()
        page = FacebookPage(TOKEN, PAGE_ID, lambda content_id: None, transport=transport)

        with self.assertRaises(PermanentError):
            page.publish("k", {"content_id": "c"})

        self.assertEqual(transport.calls, [])

    def test_missing_content_in_store_is_permanent(self):
        transport = FakeTransport()

        def load_text(content_id):
            raise KeyError(content_id)

        page = FacebookPage(TOKEN, PAGE_ID, load_text, transport=transport)

        with self.assertRaises(PermanentError):
            page.publish("k", {"content_id": "content-404"})

        self.assertEqual(transport.calls, [])

    def test_text_over_facebook_limit_is_blocked_before_network(self):
        transport = FakeTransport()

        with self.assertRaises(PermanentError):
            make_page(transport, text="x" * (MAX_TEXT_LENGTH + 1)).publish("k", {"content_id": "c"})

        self.assertEqual(transport.calls, [])

    def test_exact_facebook_limit_is_allowed(self):
        transport = FakeTransport()

        remote_id = make_page(transport, text="x" * MAX_TEXT_LENGTH).publish("k", {"content_id": "c"})

        self.assertEqual(remote_id, "111222333_42")


class ErrorClassificationTest(unittest.TestCase):
    def test_graph_rate_limit_code_is_transient(self):
        transport = FakeTransport(
            response=(400, {"error": {"message": "Too many calls", "code": 4}})
        )

        with self.assertRaises(TransientError) as ctx:
            make_page(transport).publish("k", {"content_id": "c"})

        self.assertIn("4", str(ctx.exception))

    def test_page_level_rate_limit_code_is_transient(self):
        transport = FakeTransport(
            response=(400, {"error": {"message": "Page request limit", "code": 32}})
        )

        with self.assertRaises(TransientError):
            make_page(transport).publish("k", {"content_id": "c"})

    def test_api_unknown_codes_are_transient(self):
        for code in (1, 2, 17, 341, 613, 80004):
            with self.subTest(code=code):
                transport = FakeTransport(
                    response=(500, {"error": {"message": "temporary", "code": code}})
                )
                with self.assertRaises(TransientError):
                    make_page(transport).publish("k", {"content_id": "c"})

    def test_http_429_without_error_object_is_transient(self):
        transport = FakeTransport(response=(429, b""))

        with self.assertRaises(TransientError):
            make_page(transport).publish("k", {"content_id": "c"})

    def test_http_5xx_without_error_object_is_transient(self):
        for status in (500, 502, 503):
            with self.subTest(status=status):
                transport = FakeTransport(response=(status, b"<html>gateway</html>"))
                with self.assertRaises(TransientError):
                    make_page(transport).publish("k", {"content_id": "c"})

    def test_expired_token_code_190_is_permanent(self):
        transport = FakeTransport(
            response=(
                400,
                {
                    "error": {
                        "message": "Error validating access token: Session has expired",
                        "type": "OAuthException",
                        "code": 190,
                        "error_subcode": 463,
                    }
                },
            )
        )

        with self.assertRaises(PermanentError) as ctx:
            make_page(transport).publish("k", {"content_id": "c"})

        message = str(ctx.exception)
        self.assertIn("190", message)
        self.assertIn("463", message)

    def test_permission_code_200_is_permanent(self):
        transport = FakeTransport(
            response=(403, {"error": {"message": "Permissions error", "code": 200}})
        )

        with self.assertRaises(PermanentError):
            make_page(transport).publish("k", {"content_id": "c"})

    def test_invalid_content_code_100_is_permanent(self):
        transport = FakeTransport(
            response=(400, {"error": {"message": "Invalid parameter", "code": 100}})
        )

        with self.assertRaises(PermanentError):
            make_page(transport).publish("k", {"content_id": "c"})

    def test_unknown_graph_code_is_permanent(self):
        transport = FakeTransport(
            response=(400, {"error": {"message": "Rejected", "code": 368}})
        )

        with self.assertRaises(PermanentError):
            make_page(transport).publish("k", {"content_id": "c"})

    def test_http_4xx_without_error_object_is_permanent(self):
        transport = FakeTransport(response=(400, b"not json"))

        with self.assertRaises(PermanentError):
            make_page(transport).publish("k", {"content_id": "c"})

    def test_network_error_is_transient(self):
        transport = FakeTransport(error=urllib.error.URLError("timed out"))

        with self.assertRaises(TransientError):
            make_page(transport).publish("k", {"content_id": "c"})

    def test_success_without_post_id_is_permanent(self):
        transport = FakeTransport(response=(200, {"ok": True}))

        with self.assertRaises(PermanentError):
            make_page(transport).publish("k", {"content_id": "c"})

    def test_empty_post_id_is_permanent(self):
        transport = FakeTransport(response=(200, {"id": "   "}))

        with self.assertRaises(PermanentError):
            make_page(transport).publish("k", {"content_id": "c"})

    def test_200_with_error_code_is_classified_by_code(self):
        transport = FakeTransport(
            response=(200, {"error": {"message": "rate limited", "code": 613}})
        )

        with self.assertRaises(TransientError):
            make_page(transport).publish("k", {"content_id": "c"})


class SecretHygieneTest(unittest.TestCase):
    def test_repr_does_not_contain_token(self):
        page = make_page(FakeTransport())

        self.assertNotIn(TOKEN, repr(page))
        self.assertNotIn(TOKEN, str(page))
        self.assertIn(PAGE_ID, repr(page))

    def test_network_error_message_does_not_contain_token(self):
        transport = FakeTransport(error=urllib.error.URLError(TOKEN))

        with self.assertRaises(TransientError) as ctx:
            make_page(transport).publish("k", {"content_id": "c"})

        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_graph_error_message_cannot_leak_token(self):
        transport = FakeTransport(
            response=(400, {"error": {"message": f"bad token {TOKEN}", "code": 190}})
        )

        with self.assertRaises(PermanentError) as ctx:
            make_page(transport).publish("k", {"content_id": "c"})

        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertIn("<page-token>", str(ctx.exception))

    def test_find_by_key_error_does_not_contain_token(self):
        transport = FakeTransport(
            response=(400, {"error": {"message": f"bad token {TOKEN}", "code": 190}})
        )
        page = make_page(transport, lookup=None)

        with self.assertRaises(PermanentError) as ctx:
            page.find_by_key(f"{ACCOUNT}::content-1")

        self.assertNotIn(TOKEN, str(ctx.exception))


class FindByKeyTest(unittest.TestCase):
    def test_uses_injected_lookup_first(self):
        transport = FakeTransport()
        page = make_page(transport, lookup=lambda key: 987)

        self.assertEqual(page.find_by_key(f"{ACCOUNT}::content-1"), "987")
        self.assertEqual(transport.calls, [])

    def test_reads_page_feed_and_matches_exact_text(self):
        transport = FakeTransport(
            response=(
                200,
                {
                    "data": [
                        {"id": "111222333_1", "message": "bài khác"},
                        {"id": "111222333_2", "message": TEXT},
                    ]
                },
            )
        )
        page = make_page(transport)

        self.assertEqual(page.find_by_key(f"{ACCOUNT}::content-1"), "111222333_2")
        call = transport.calls[0]
        self.assertEqual(call["method"], "GET")
        self.assertTrue(call["url"].endswith(f"/{PAGE_ID}/feed?fields=id%2Cmessage&limit=25"))
        self.assertIsNone(call["body"])
        self.assertEqual(call["headers"]["Authorization"], f"Bearer {TOKEN}")

    def test_returns_none_when_no_post_matches(self):
        transport = FakeTransport(response=(200, {"data": [{"id": "1", "message": "khác"}]}))

        self.assertIsNone(make_page(transport).find_by_key(f"{ACCOUNT}::content-1"))

    def test_returns_none_when_feed_has_no_data(self):
        transport = FakeTransport(response=(200, {}))

        self.assertIsNone(make_page(transport).find_by_key(f"{ACCOUNT}::content-1"))

    def test_returns_none_for_unparsable_key_without_network(self):
        transport = FakeTransport()

        self.assertIsNone(make_page(transport).find_by_key("không-có-nội-dung"))
        self.assertEqual(transport.calls, [])

    def test_returns_none_when_content_missing(self):
        transport = FakeTransport()

        def load_text(content_id):
            raise KeyError(content_id)

        page = FacebookPage(TOKEN, PAGE_ID, load_text, transport=transport)

        self.assertIsNone(page.find_by_key(f"{ACCOUNT}::content-404"))
        self.assertEqual(transport.calls, [])

    def test_feed_read_network_error_is_transient(self):
        transport = FakeTransport(error=urllib.error.URLError("offline"))

        with self.assertRaises(TransientError):
            make_page(transport).find_by_key(f"{ACCOUNT}::content-1")


class ConfigurationTest(unittest.TestCase):
    def test_rejects_empty_token_page_id_or_version(self):
        for token, page_id, version in (
            ("", PAGE_ID, "v24.0"),
            ("   ", PAGE_ID, "v24.0"),
            (TOKEN, "", "v24.0"),
            (TOKEN, "  ", "v24.0"),
            (TOKEN, PAGE_ID, ""),
        ):
            with self.subTest(token=token, page_id=page_id, version=version):
                with self.assertRaises(ValueError):
                    FacebookPage(token, page_id, lambda content_id: "x", api_version=version)

    def test_rejects_non_positive_timeout(self):
        with self.assertRaises(ValueError):
            FacebookPage(TOKEN, PAGE_ID, lambda content_id: "x", timeout_seconds=0)

    def test_rejects_lookup_limit_out_of_range(self):
        for limit in (0, 101):
            with self.subTest(limit=limit):
                with self.assertRaises(ValueError):
                    FacebookPage(TOKEN, PAGE_ID, lambda content_id: "x", lookup_limit=limit)


class QueueIntegrationTest(unittest.TestCase):
    def test_publish_due_records_facebook_post_id(self):
        queue = OpsQueue(":memory:", backoff_base_seconds=0)
        queue.approve("content-1", ACCOUNT, "hash-1", run_at=0)
        transport = FakeTransport()
        page = make_page(transport, text="Bài đã duyệt")

        jobs = queue.publish_due(1_000.0, page, lambda content_id: "hash-1")

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].state, State.SENT)
        self.assertEqual(jobs[0].remote_id, "111222333_42")
        self.assertEqual(queue.get("content-1", ACCOUNT).state, State.SENT)

    def test_retry_finds_existing_post_and_does_not_publish_again(self):
        queue = OpsQueue(":memory:", backoff_base_seconds=0)
        queue.approve("content-1", ACCOUNT, "hash-1", run_at=0)

        failing = FakeTransport(response=(503, b""))
        queue.publish_due(1_000.0, make_page(failing), lambda content_id: "hash-1")
        self.assertEqual(queue.get("content-1", ACCOUNT).state, State.QUEUED)

        feed = FakeTransport(
            response=(200, {"data": [{"id": "111222333_7", "message": TEXT}]})
        )
        jobs = queue.publish_due(2_000.0, make_page(feed), lambda content_id: "hash-1")

        self.assertEqual(jobs[0].state, State.SENT)
        self.assertEqual(jobs[0].remote_id, "111222333_7")
        self.assertEqual(len(feed.calls), 1)
        self.assertEqual(feed.calls[0]["method"], "GET")

    def test_hash_mismatch_blocks_send(self):
        queue = OpsQueue(":memory:", backoff_base_seconds=0)
        queue.approve("content-1", ACCOUNT, "hash-1", run_at=0)
        transport = FakeTransport()
        page = make_page(transport)

        jobs = queue.publish_due(1_000.0, page, lambda content_id: "hash-2")

        self.assertEqual(jobs[0].state, State.FAILED)
        self.assertEqual(transport.calls, [])


if __name__ == "__main__":
    unittest.main()
