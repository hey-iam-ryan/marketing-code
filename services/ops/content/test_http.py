"""Test ``content.http``: lỗi HTTP, JSON hỏng và giới hạn thân phản hồi (không mạng)."""
import json
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content import http as http_module  # noqa: E402
from content.http import (  # noqa: E402
    HttpError,
    NoRedirectHandler,
    fetch_bytes,
    fetch_json,
    fetch_text,
    wikimedia_throttled,
)
from content.test_support import FakeTransport  # noqa: E402


class DripClock:
    """Đồng hồ giả chỉ chạy khi thân phản hồi giả được đọc."""

    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value

    def advance(self, step: float) -> None:
        self.value += step


class SlowDripTransport:
    """Transport giả: đọc thân theo từng byte như phản hồi nhỏ giọt của máy chủ chậm."""

    def __init__(
        self, total: int = 10, step: float = 1.0, clock: DripClock | None = None
    ) -> None:
        self.total = total
        self.step = step
        self.clock = clock
        self.reads = 0
        self.remaining_bytes = total

    def read(self, size: int) -> bytes:
        if self.remaining_bytes <= 0:
            return b""
        self.reads += 1
        if self.clock is not None:
            self.clock.advance(self.step)
        self.remaining_bytes -= 1
        return b"x"

    def __call__(self, method, url, headers, data, timeout, max_bytes):  # noqa: ANN001
        deadline = http_module._DEADLINE.get()
        return 200, http_module._read_body(url, self, max_bytes, deadline)


class DripResponse:
    """Phản hồi giả của opener: mỗi lần đọc trả một byte và làm đồng hồ chạy."""

    status = 200

    def __init__(self, clock: DripClock, chunks: int = 10) -> None:
        self.clock = clock
        self.chunks = chunks
        self.reads = 0

    def read(self, size: int) -> bytes:
        if self.chunks <= 0:
            return b""
        self.chunks -= 1
        self.reads += 1
        self.clock.advance(1.0)
        return b"x"

    def __enter__(self) -> "DripResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


class DeadlineTest(unittest.TestCase):
    def test_urllib_transport_stops_reading_at_deadline(self):
        clock = DripClock()
        response = DripResponse(clock)
        opener = mock.Mock()
        opener.open.return_value = response
        with mock.patch.object(http_module, "_OPENER", opener), mock.patch.object(
            http_module, "_clock", clock
        ):
            with self.assertRaises(HttpError) as ctx:
                fetch_bytes(
                    http_module._urllib_transport,
                    "GET",
                    "https://example.org/a",
                    timeout=10.0,
                    deadline=3.0,
                )
        self.assertIn("hết thời gian", str(ctx.exception))
        self.assertLess(response.reads, 10)

    def test_slow_drip_transport_aborts_at_deadline(self):
        clock = DripClock()
        transport = SlowDripTransport(total=10, step=1.0, clock=clock)
        with mock.patch.object(http_module, "_clock", clock):
            with self.assertRaises(HttpError) as ctx:
                fetch_bytes(
                    transport, "GET", "https://example.org/a", timeout=10.0, deadline=3.0
                )
        self.assertIn("hết thời gian", str(ctx.exception))
        self.assertLess(transport.reads, transport.total)
        self.assertIsNone(http_module._DEADLINE.get())

    def test_slow_drip_without_deadline_reads_whole_body(self):
        transport = SlowDripTransport(total=3)
        self.assertEqual(fetch_bytes(transport, "GET", "https://example.org/a"), b"xxx")
        self.assertEqual(transport.reads, 3)

    def test_deadline_must_be_positive_seconds(self):
        for value in (0, -1, True, "3"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    fetch_bytes(
                        FakeTransport(), "GET", "https://example.org/a", deadline=value
                    )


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


class GdeltThrottleTest(unittest.TestCase):
    def test_pacing_retry_and_other_hosts(self):
        from content.http import gdelt_throttled
        now = [0.0]
        sleeps = []
        sent = []
        def sleep(value):
            sleeps.append(value)
            now[0] += value
        def transport(method, url, headers, data, timeout, max_bytes):
            sent.append((url, now[0]))
            return 200, b'{}'
        wrapped = gdelt_throttled(transport, sleep=sleep, clock=lambda: now[0])
        args = ("GET", "https://api.gdeltproject.org/a", {}, None, 1, 100)
        wrapped(*args)
        wrapped("GET", "https://example.org/a", {}, None, 1, 100)
        wrapped(*args)
        self.assertEqual(sleeps, [5.5])
        self.assertEqual(sent[-1][1] - sent[0][1], 5.5)
        responses = iter(((200, b"limit"), (200, b'{}')))
        sleeps.clear()
        wrapped = gdelt_throttled(lambda *args: next(responses), sleep=sleep, clock=lambda: now[0], retry_delay=2)
        self.assertEqual(wrapped(*args), (200, b'{}'))
        self.assertEqual(sleeps, [2, 3.5])

    def test_retries_once_after_429(self):
        from content.http import gdelt_throttled
        args = ("GET", "https://api.gdeltproject.org/a", {}, None, 1, 100)
        for statuses, expected in (((429, 200), (200, b'{}')), ((429, 429, 200), (429, b"limit"))):
            with self.subTest(statuses=statuses):
                responses = iter((status, b'{}' if status == 200 else b"limit") for status in statuses)
                sleeps = []
                wrapped = gdelt_throttled(lambda *args: next(responses), sleep=sleeps.append,
                                          clock=lambda: 0.0, retry_delay=10, min_interval=0)
                self.assertEqual(wrapped(*args), expected)
                self.assertEqual(sleeps, [10])
        responses = iter(((500, b"err"), (200, b'{}')))
        wrapped = gdelt_throttled(lambda *args: next(responses), sleep=lambda _: None, clock=lambda: 0.0)
        self.assertEqual(wrapped(*args), (500, b"err"))


if __name__ == "__main__":
    unittest.main()
