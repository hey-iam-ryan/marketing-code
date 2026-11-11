"""Test ``content.http``: lỗi HTTP, JSON hỏng và giới hạn thân phản hồi (không mạng)."""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.http import (  # noqa: E402
    HttpError,
    NoRedirectHandler,
    fetch_bytes,
    fetch_json,
    fetch_text,
)
from content.test_support import FakeTransport  # noqa: E402


class HttpTest(unittest.TestCase):
    def test_returns_body_on_2xx(self):
        transport = FakeTransport().add("https://example.org/a", 200, b"ok")
        self.assertEqual(fetch_bytes(transport, "GET", "https://example.org/a"), b"ok")

    def test_non_2xx_raises_with_status(self):
        transport = FakeTransport().add("https://example.org/a", 503, b"down")
        with self.assertRaises(HttpError) as ctx:
            fetch_bytes(transport, "GET", "https://example.org/a")
        self.assertIn("503", str(ctx.exception))

    def test_network_error_does_not_leak_headers(self):
        transport = FakeTransport()

        def explode(*_args, **_kwargs):
            raise OSError("giả lập mạng hỏng")

        with self.assertRaises(HttpError) as ctx:
            fetch_bytes(explode, "GET", "https://example.org/a?x=1")
        self.assertNotIn("secret", str(ctx.exception))

    def test_json_invalid_is_reported(self):
        transport = FakeTransport().add("https://example.org/a", 200, b"{not json")
        with self.assertRaises(HttpError) as ctx:
            fetch_json(transport, "https://example.org/a")
        self.assertIn("JSON", str(ctx.exception))

    def test_json_and_text(self):
        transport = FakeTransport().add("https://example.org/a", 200, json.dumps({"a": 1}))
        self.assertEqual(fetch_json(transport, "https://example.org/a"), {"a": 1})
        self.assertEqual(fetch_text(transport, "https://example.org/a"), '{"a": 1}')

    def test_body_limit(self):
        transport = FakeTransport().add("https://example.org/a", 200, b"0123456789")
        with self.assertRaises(HttpError):
            fetch_bytes(transport, "GET", "https://example.org/a", max_bytes=5)

    def test_rejects_empty_url(self):
        with self.assertRaises(ValueError):
            fetch_bytes(FakeTransport(), "GET", "")

    def test_redirect_is_not_followed(self):
        transport = FakeTransport().add("https://example.org/a", 302, b"")
        with self.assertRaises(HttpError) as ctx:
            fetch_bytes(
                transport,
                "GET",
                "https://example.org/a",
                headers={"Authorization": "Bearer secret"},
            )
        self.assertIn("302", str(ctx.exception))
        self.assertEqual(len(transport.calls), 1)

    def test_no_redirect_handler_returns_none(self):
        handler = NoRedirectHandler()
        self.assertIsNone(
            handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example/")
        )

    def test_max_bytes_is_passed_to_transport(self):
        transport = FakeTransport().add("https://example.org/a", 200, b"ok")
        fetch_bytes(transport, "GET", "https://example.org/a", max_bytes=12345)
        self.assertEqual(transport.calls[0]["max_bytes"], 12345)
        fetch_bytes(transport, "GET", "https://example.org/a")
        self.assertEqual(transport.calls[1]["max_bytes"], 2 * 1024 * 1024)

    def test_invalid_max_bytes_rejected(self):
        for value in (0, -1, True, "10"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    fetch_bytes(FakeTransport(), "GET", "https://example.org/a", max_bytes=value)


if __name__ == "__main__":
    unittest.main()
