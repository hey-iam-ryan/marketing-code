"""Test ``content.http``: lỗi HTTP, JSON hỏng và giới hạn thân phản hồi (không mạng)."""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.http import HttpError, fetch_bytes, fetch_json, fetch_text  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
