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
    wikimedia_throttled,
)
from content.test_support import FakeTransport  # noqa: E402


class WikimediaThrottleTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, duration):
        self.sleeps.append(duration)
        self.now += duration

    def wrap(self, transport):
        return wikimedia_throttled(transport, sleep=self.sleep, clock=lambda: self.now)

    def call(self, transport, url):
        return transport("GET", url, {"X-Test": "value"}, None, 7.0, 100)

    def test_paces_only_wikimedia_api_requests(self):
        fake = FakeTransport().add("https://", 200, b"ok")
        wrapped = self.wrap(fake)
        self.call(wrapped, "https://api.wikimedia.org/feed")
        self.now += 2.0
        for url in ("https://openrouter.ai/api", "https://opencode.ai/api", "https://example.com/w/api.php", "https://en.wikipedia.org/wiki/Test", "https://upload.wikimedia.org/image"):
            self.call(wrapped, url)
        self.assertEqual(self.sleeps, [])
        self.call(wrapped, "https://EN.WIKIPEDIA.ORG/w/api.php?x=1")
        self.call(wrapped, "https://commons.wikimedia.org/w/api.php")
        self.assertEqual(self.sleeps, [4.5, 6.5])
        self.assertEqual(fake.calls[-1]["headers"], {"X-Test": "value"})

    def test_retry_and_exhaustion(self):
        for statuses, expected, sleeps in (([429, 200], (200, b"2"), [20.0]), ([429, 429, 429], (429, b"3"), [20.0, 60.0]), ([500], (500, b"1"), [])):
            with self.subTest(statuses=statuses):
                self.now, self.sleeps = 0.0, []
                fake = FakeTransport().add_callable("https://api.wikimedia.org/", lambda call: (statuses[len(fake.calls) - 1], str(len(fake.calls)).encode()))
                result = self.call(self.wrap(fake), "https://api.wikimedia.org/feed")
                self.assertEqual(result, expected)
                self.assertEqual(self.sleeps, sleeps)
                self.assertEqual(len(fake.calls), len(statuses))

    def test_retry_also_obeys_minimum_interval(self):
        responses = iter(((429, b""), (200, b"ok")))
        wrapped = wikimedia_throttled(lambda *args: next(responses), retry_delays=(2.0,), sleep=self.sleep, clock=lambda: self.now)
        self.assertEqual(self.call(wrapped, "https://api.wikimedia.org/feed"), (200, b"ok"))
        self.assertEqual(self.sleeps, [2.0, 4.5])

    def test_exception_propagates_without_retry(self):
        error = OSError("network")
        def fail(*args):
            raise error
        with self.assertRaises(OSError) as caught:
            self.call(self.wrap(fail), "https://api.wikimedia.org/feed")
        self.assertIs(caught.exception, error)
        self.assertEqual(self.sleeps, [])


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
