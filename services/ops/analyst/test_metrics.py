"""Kiểm thử client số liệu YouTube: 403/thiếu scope, lỗi tạm thời, token không rò rỉ.

Không có mạng: mọi phản hồi do transport giả cung cấp.
"""
import json
import pathlib
import sys
import unittest
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from analyst.metrics import (  # noqa: E402
    MetricsTransient,
    STATUS_OK,
    STATUS_UNAVAILABLE,
    YoutubeMetricsClient,
)

TOKEN = "ya29.secret-token-value"
PUBLISHED = 1_800_000_000.0
CAPTURED = PUBLISHED + 86_400.0


class FakeTransport:
    """Transport giả: trả phản hồi theo đường dẫn, ghi lại request."""

    def __init__(self, responses):
        self.responses = responses
        self.requests = []

    def __call__(self, method, url, headers, body, timeout):
        self.requests.append((method, url, dict(headers), body, timeout))
        path = urllib.parse.urlparse(url).path
        for prefix, response in self.responses.items():
            if path.startswith(prefix):
                if callable(response):
                    return response(method, url, headers, body, timeout)
                return response
        raise AssertionError(f"không có phản hồi cho {path}")


def ok(body):
    return 200, {}, json.dumps(body).encode("utf-8")


def error(status, message="error"):
    return status, {}, json.dumps({"error": {"message": message}}).encode("utf-8")


VIDEO_BODY = {
    "items": [
        {
            "snippet": {"title": "  Một   chuyện\nlạ  "},
            "statistics": {"viewCount": "1234", "likeCount": "56", "commentCount": "7"},
        }
    ]
}
ANALYTICS_BODY = {
    "columnHeaders": [
        {"name": "views"},
        {"name": "estimatedMinutesWatched"},
        {"name": "averageViewDuration"},
        {"name": "averageViewPercentage"},
        {"name": "subscribersGained"},
    ],
    "rows": [[1234, 88.5, 90, 42.5, 3]],
}


class VideoMetricsTest(unittest.TestCase):
    def client(self, responses):
        transport = FakeTransport(responses)
        return YoutubeMetricsClient(TOKEN, transport=transport), transport

    def test_reads_statistics_and_analytics(self):
        client, transport = self.client(
            {
                "/youtube/v3/videos": ok(VIDEO_BODY),
                "/v2/reports": ok(ANALYTICS_BODY),
            }
        )

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertEqual(metrics.title, "Một chuyện lạ")
        self.assertEqual(metrics.views, 1234)
        self.assertEqual(metrics.likes, 56)
        self.assertEqual(metrics.comments, 7)
        self.assertEqual(metrics.minutes_watched, 88.5)
        self.assertEqual(metrics.average_view_duration, 90.0)
        self.assertEqual(metrics.average_view_percentage, 42.5)
        self.assertEqual(metrics.subscribers_gained, 3)
        self.assertEqual(metrics.statistics_status, STATUS_OK)
        self.assertEqual(metrics.analytics_status, STATUS_OK)
        for _, url, headers, _, _ in transport.requests:
            self.assertIn(f"Bearer {TOKEN}", headers["Authorization"])
            self.assertNotIn(TOKEN, url)
        analytics_url = [
            url for _, url, _, _, _ in transport.requests if "/v2/reports" in url
        ][0]
        query = urllib.parse.parse_qs(urllib.parse.urlparse(analytics_url).query)
        self.assertEqual(query["filters"], ["video==vid-1"])
        self.assertEqual(query["endDate"], ["2027-01-16"])

    def test_missing_scope_marks_only_that_group_unavailable(self):
        client, _ = self.client(
            {
                "/youtube/v3/videos": ok(VIDEO_BODY),
                "/v2/reports": error(403, "insufficient scope"),
            }
        )

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertEqual(metrics.statistics_status, STATUS_OK)
        self.assertEqual(metrics.analytics_status, STATUS_UNAVAILABLE)
        self.assertEqual(metrics.views, 1234)
        self.assertIsNone(metrics.average_view_percentage)

    def test_statistics_403_is_unavailable_not_a_crash(self):
        client, _ = self.client(
            {
                "/youtube/v3/videos": error(403, "forbidden"),
                "/v2/reports": error(403, "forbidden"),
            }
        )

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertEqual(metrics.statistics_status, STATUS_UNAVAILABLE)
        self.assertEqual(metrics.analytics_status, STATUS_UNAVAILABLE)
        self.assertIsNone(metrics.views)

    def test_server_error_is_transient(self):
        client, _ = self.client(
            {
                "/youtube/v3/videos": error(500, "backend"),
                "/v2/reports": ok(ANALYTICS_BODY),
            }
        )
        with self.assertRaises(MetricsTransient) as caught:
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_rate_limit_is_transient(self):
        client, _ = self.client(
            {
                "/youtube/v3/videos": error(429, "rate"),
                "/v2/reports": ok(ANALYTICS_BODY),
            }
        )
        with self.assertRaises(MetricsTransient):
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)

    def test_network_exception_does_not_leak_token(self):
        def boom(*_args):
            raise RuntimeError(f"failed with Bearer {TOKEN}")

        transport = FakeTransport({"/youtube/v3/videos": boom})
        client = YoutubeMetricsClient(TOKEN, transport=transport)

        with self.assertRaises(MetricsTransient) as caught:
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_invalid_json_is_transient(self):
        client, _ = self.client(
            {"/youtube/v3/videos": (200, {}, b"not json")}
        )
        with self.assertRaises(MetricsTransient):
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)

    def test_empty_analytics_rows_stay_ok(self):
        client, _ = self.client(
            {
                "/youtube/v3/videos": ok(VIDEO_BODY),
                "/v2/reports": ok(
                    {"columnHeaders": [], "rows": []}
                ),
            }
        )
        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)
        self.assertEqual(metrics.analytics_status, STATUS_OK)
        self.assertIsNone(metrics.average_view_duration)

    def test_repr_and_str_never_contain_token(self):
        client, _ = self.client({})
        self.assertNotIn(TOKEN, repr(client))
        self.assertNotIn(TOKEN, str(client))

    def test_token_is_required(self):
        with self.assertRaises(ValueError):
            YoutubeMetricsClient("")
        with self.assertRaises(ValueError):
            YoutubeMetricsClient("   ")


class ChannelMetricsTest(unittest.TestCase):
    def test_reads_subscribers_and_watch_minutes(self):
        transport = FakeTransport(
            {
                "/youtube/v3/channels": ok(
                    {"items": [{"statistics": {"subscriberCount": "321"}}]}
                ),
                "/v2/reports": ok(
                    {
                        "columnHeaders": [{"name": "estimatedMinutesWatched"}],
                        "rows": [[120.0]],
                    }
                ),
            }
        )
        client = YoutubeMetricsClient(TOKEN, transport=transport)

        metrics = client.fetch_channel(CAPTURED)

        self.assertEqual(metrics.subscribers, 321)
        self.assertEqual(metrics.watch_minutes, 120.0)
        self.assertTrue(metrics.usable)

    def test_channel_403_is_unavailable(self):
        transport = FakeTransport(
            {
                "/youtube/v3/channels": error(403),
                "/v2/reports": error(403),
            }
        )
        metrics = YoutubeMetricsClient(TOKEN, transport=transport).fetch_channel(
            CAPTURED
        )
        self.assertEqual(metrics.statistics_status, STATUS_UNAVAILABLE)
        self.assertEqual(metrics.analytics_status, STATUS_UNAVAILABLE)
        self.assertFalse(metrics.usable)


if __name__ == "__main__":
    unittest.main()
