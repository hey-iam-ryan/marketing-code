"""Kiểm thử client số liệu YouTube: 403/thiếu scope, lỗi tạm thời, CTR, token."""
import json
import pathlib
import sys
import unittest
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from analyst.metrics import (  # noqa: E402
    ENV_ACCESS_TOKEN,
    ENV_CLIENT_ID,
    ENV_CLIENT_SECRET,
    ENV_REFRESH_TOKEN,
    MetricsAuthError,
    MetricsQuotaExhausted,
    MetricsRateLimited,
    MetricsTransient,
    STATUS_OK,
    STATUS_PENDING,
    STATUS_UNAVAILABLE,
    YoutubeMetricsClient,
    access_token_for_run,
)

TOKEN = "ya29.secret-token-value"
PUBLISHED = 1_800_000_000.0
CAPTURED = PUBLISHED + 86_400.0


class FakeTransport:
    """Transport giả: trả phản hồi theo đường dẫn và metric; ghi lại request."""

    def __init__(self, responses=None, default=None):
        self.responses = responses or {}
        self.default = default
        self.requests = []

    def __call__(self, method, url, headers, body, timeout):
        self.requests.append((method, url, dict(headers), body, timeout))
        parsed = urllib.parse.urlparse(url)
        query = urllib.parse.parse_qs(parsed.query)
        if parsed.path == "/token":
            return self.responses.get("token", (200, {}, b"{}"))
        metrics = query.get("metrics", [""])[0]
        if parsed.path.startswith("/youtube/v3/videos"):
            key = "videos"
        elif parsed.path.startswith("/youtube/v3/channels"):
            key = "channels"
        elif parsed.path.startswith("/v2/reports"):
            if "videoThumbnailImpressionsClickRate" in metrics:
                key = "ctr"
            elif "estimatedRevenue" in metrics:
                key = "revenue"
            else:
                key = "analytics"
        else:
            raise AssertionError(f"không có phản hồi cho {parsed.path}")
        response = self.responses.get(key, self.default)
        if response is None:
            raise AssertionError(f"thiếu phản hồi cho {key}")
        if callable(response):
            return response(method, url, headers, body, timeout)
        return response


def ok(body):
    return 200, {}, json.dumps(body).encode("utf-8")


def error(status, reason=None, message="error"):
    entry = {"message": message}
    if reason:
        entry["errors"] = [{"reason": reason}]
    return status, {}, json.dumps({"error": entry}).encode("utf-8")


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
CTR_BODY = {
    "columnHeaders": [{"name": "videoThumbnailImpressionsClickRate"}],
    "rows": [[4.2]],
}
REVENUE_BODY = {
    "columnHeaders": [{"name": "estimatedRevenue"}],
    "rows": [[1.25]],
}


def responses(**overrides):
    base = {
        "videos": ok(VIDEO_BODY),
        "analytics": ok(ANALYTICS_BODY),
        "ctr": ok(CTR_BODY),
        "revenue": ok(REVENUE_BODY),
        "channels": ok({"items": [{"statistics": {"subscriberCount": "321"}}]}),
    }
    base.update(overrides)
    return base


class VideoMetricsTest(unittest.TestCase):
    def client(self, **overrides):
        transport = FakeTransport(responses(**overrides))
        return YoutubeMetricsClient(TOKEN, transport=transport), transport

    def test_reads_statistics_analytics_and_ctr(self):
        client, transport = self.client()

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertEqual(metrics.title, "Một chuyện lạ")
        self.assertEqual(metrics.views, 1234)
        self.assertEqual(metrics.likes, 56)
        self.assertEqual(metrics.comments, 7)
        self.assertEqual(metrics.minutes_watched, 88.5)
        self.assertEqual(metrics.average_view_duration, 90.0)
        self.assertEqual(metrics.average_view_percentage, 42.5)
        self.assertEqual(metrics.subscribers_gained, 3)
        self.assertEqual(metrics.ctr, 4.2)
        self.assertEqual(metrics.statistics_status, STATUS_OK)
        self.assertEqual(metrics.analytics_status, STATUS_OK)
        self.assertEqual(metrics.ctr_status, STATUS_OK)
        self.assertIsNone(metrics.revenue)
        self.assertEqual(metrics.revenue_status, STATUS_UNAVAILABLE)
        for _, url, headers, _, _ in transport.requests:
            self.assertIn(f"Bearer {TOKEN}", headers["Authorization"])
            self.assertNotIn(TOKEN, url)
        analytics_url = [
            url for _, url, _, _, _ in transport.requests if "/v2/reports" in url
        ][0]
        query = urllib.parse.parse_qs(urllib.parse.urlparse(analytics_url).query)
        self.assertEqual(query["filters"], ["video==vid-1"])
        self.assertEqual(query["endDate"], ["2027-01-16"])

    def test_videos_list_does_not_send_max_results_with_id(self):
        client, transport = self.client()
        client.fetch_video("vid-1", PUBLISHED, CAPTURED)
        videos_url = [
            url for _, url, _, _, _ in transport.requests if "/youtube/v3/videos" in url
        ][0]
        query = urllib.parse.parse_qs(urllib.parse.urlparse(videos_url).query)
        self.assertNotIn("maxResults", query)

    def test_missing_scope_marks_only_that_group_unavailable(self):
        forbidden = error(403, "insufficientPermissions")
        client, _ = self.client(
            analytics=forbidden, ctr=forbidden
        )

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertEqual(metrics.statistics_status, STATUS_OK)
        self.assertEqual(metrics.analytics_status, STATUS_UNAVAILABLE)
        self.assertEqual(metrics.ctr_status, STATUS_UNAVAILABLE)
        self.assertEqual(metrics.views, 1234)
        self.assertIsNone(metrics.average_view_percentage)

    def test_statistics_403_forbidden_is_unavailable_not_a_crash(self):
        forbidden = error(403, "forbidden")
        client, _ = self.client(
            videos=forbidden, analytics=forbidden, ctr=forbidden
        )

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertEqual(metrics.statistics_status, STATUS_UNAVAILABLE)
        self.assertEqual(metrics.analytics_status, STATUS_UNAVAILABLE)
        self.assertIsNone(metrics.views)

    def test_403_forbidden_records_sanitized_reason(self):
        client, _ = self.client(videos=error(403, "forbidden"))

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertEqual(metrics.statistics_status, STATUS_UNAVAILABLE)
        self.assertEqual(
            metrics.statistics_reason, "statistics: HTTP 403 forbidden"
        )
        self.assertIsNone(metrics.analytics_reason)

    def test_403_insufficient_permissions_records_reason(self):
        client, _ = self.client(
            analytics=error(403, "insufficientPermissions"),
            ctr=error(403, "insufficientPermissions"),
        )

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertEqual(metrics.analytics_status, STATUS_UNAVAILABLE)
        self.assertEqual(
            metrics.analytics_reason,
            "analytics: HTTP 403 insufficientPermissions",
        )
        self.assertIsNone(metrics.statistics_reason)

    def test_404_records_video_not_found_reason(self):
        client, _ = self.client(videos=error(404, "videoNotFound"))

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertEqual(metrics.statistics_status, STATUS_UNAVAILABLE)
        self.assertEqual(
            metrics.statistics_reason,
            "statistics: HTTP 404 videoNotFound",
        )

    def test_video_missing_from_200_records_not_in_response(self):
        client, _ = self.client(videos=ok({"items": []}))

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertEqual(metrics.statistics_status, STATUS_UNAVAILABLE)
        self.assertEqual(
            metrics.statistics_reason, "statistics: not in response"
        )

    def test_ok_statuses_have_no_reason(self):
        client, _ = self.client()

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertIsNone(metrics.statistics_reason)
        self.assertIsNone(metrics.analytics_reason)

    def test_reasons_never_contain_token(self):
        body = {
            "error": {
                "message": f"failed with Bearer {TOKEN}",
                "errors": [{"reason": "forbidden"}],
            }
        }
        client, _ = self.client(videos=(403, {}, json.dumps(body).encode("utf-8")))

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        reason = metrics.statistics_reason
        self.assertIsNotNone(reason)
        self.assertNotIn(TOKEN, reason)
        self.assertNotIn("Bearer", reason)

    def test_token_echoed_in_api_reason_is_not_stored(self):
        long_token = "ya29." + "a1B2c3D4" * 10
        body = {"error": {"errors": [{"reason": long_token}]}}
        client, _ = self.client(videos=(404, {}, json.dumps(body).encode("utf-8")))

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        reason = metrics.statistics_reason or ""
        self.assertNotIn(long_token[:20], reason)
        self.assertIn("HTTP 404", reason)

    def test_reason_strips_control_characters(self):
        body = {
            "error": {
                "message": "gone",
                "errors": [{"reason": "videoNotFound\t\n"}],
            }
        }
        client, _ = self.client(videos=(404, {}, json.dumps(body).encode("utf-8")))

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        reason = metrics.statistics_reason
        self.assertEqual(reason, "statistics: HTTP 404 videoNotFound")
        self.assertNotIn("\n", reason)
        self.assertNotIn("\t", reason)

    def test_long_api_reason_is_dropped_not_truncated(self):
        # Mã lý do API là chuỗi ngắn; chuỗi dài bị bỏ hẳn để không lưu nửa token.
        client, _ = self.client(videos=error(400, "f" * 500))

        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

        self.assertEqual(metrics.statistics_status, STATUS_UNAVAILABLE)
        self.assertEqual(metrics.statistics_reason, "statistics: HTTP 400")

    def test_unknown_403_is_transient_not_unavailable(self):
        client, _ = self.client(videos=error(403))
        with self.assertRaises(MetricsTransient):
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)

    def test_unknown_403_names_its_api_codes(self):
        body = {"error": {"code": 403, "status": "PERMISSION_DENIED",
                          "errors": [{"reason": "channelClosed"}],
                          "message": "Bearer ya29.secret"}}
        client, _ = self.client(analytics=(403, {}, json.dumps(body).encode("utf-8")))
        with self.assertRaises(MetricsTransient) as caught:
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)
        self.assertIn("(PERMISSION_DENIED, channelClosed)", str(caught.exception))
        self.assertNotIn("secret", str(caught.exception))

    def test_new_style_scope_error_in_details_is_unavailable_and_views_are_kept(self):
        for code in ("ACCESS_TOKEN_SCOPE_INSUFFICIENT", "SERVICE_DISABLED"):
            with self.subTest(code=code):
                body = {"error": {"code": 403, "status": "PERMISSION_DENIED",
                                  "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo",
                                               "reason": code}]}}
                raw = (403, {}, json.dumps(body).encode("utf-8"))
                client, _ = self.client(analytics=raw, ctr=raw)

                metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)

                self.assertEqual(metrics.statistics_status, "ok")
                self.assertIsNotNone(metrics.views)
                self.assertEqual(metrics.analytics_status, STATUS_UNAVAILABLE)
                self.assertEqual(metrics.analytics_reason, f"analytics: HTTP 403 {code}")

    def test_403_quota_is_quota_error(self):
        client, _ = self.client(
            videos=error(403, "quotaExceeded"),
        )
        with self.assertRaises(MetricsQuotaExhausted):
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)

    def test_user_rate_limit_403_is_quota_error(self):
        client, _ = self.client(
            videos=error(403, "userRateLimitExceeded"),
        )
        with self.assertRaises(MetricsQuotaExhausted):
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)

    def test_401_is_auth_error(self):
        client, _ = self.client(videos=error(401, "authError"))
        with self.assertRaises(MetricsAuthError):
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)

    def test_server_error_is_transient(self):
        client, _ = self.client(videos=error(500, "backendError"))
        with self.assertRaises(MetricsTransient) as caught:
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_rate_limit_is_rate_limited(self):
        client, _ = self.client(videos=error(429))
        with self.assertRaises(MetricsRateLimited):
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)

    def test_network_exception_does_not_leak_token(self):
        def boom(*_args):
            raise RuntimeError(f"failed with Bearer {TOKEN}")

        client = YoutubeMetricsClient(TOKEN, transport=FakeTransport({"videos": boom}))
        with self.assertRaises(MetricsTransient) as caught:
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_invalid_json_is_transient(self):
        client = YoutubeMetricsClient(
            TOKEN, transport=FakeTransport({"videos": (200, {}, b"not json")})
        )
        with self.assertRaises(MetricsTransient):
            client.fetch_video("vid-1", PUBLISHED, CAPTURED)

    def test_empty_analytics_rows_are_pending_not_ok(self):
        empty = ok({"columnHeaders": [], "rows": []})
        client, _ = self.client(analytics=empty, ctr=empty)
        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)
        self.assertEqual(metrics.analytics_status, STATUS_PENDING)
        self.assertEqual(metrics.ctr_status, STATUS_UNAVAILABLE)
        self.assertIsNone(metrics.average_view_duration)

    def test_ctr_403_does_not_affect_core_analytics(self):
        client, _ = self.client(ctr=error(403, "forbidden"))
        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)
        self.assertEqual(metrics.analytics_status, STATUS_OK)
        self.assertEqual(metrics.ctr_status, STATUS_UNAVAILABLE)
        self.assertEqual(metrics.average_view_percentage, 42.5)

    def test_revenue_only_when_enabled(self):
        transport = FakeTransport(responses())
        client = YoutubeMetricsClient(TOKEN, transport=transport, revenue_enabled=True)
        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)
        self.assertEqual(metrics.revenue, 1.25)
        self.assertEqual(metrics.revenue_status, STATUS_OK)
        urls = [url for _, url, _, _, _ in transport.requests if "/v2/reports" in url]
        self.assertTrue(any("estimatedRevenue" in url for url in urls))

    def test_revenue_403_is_unavailable(self):
        transport = FakeTransport(responses(revenue=error(403, "forbidden")))
        client = YoutubeMetricsClient(TOKEN, transport=transport, revenue_enabled=True)
        metrics = client.fetch_video("vid-1", PUBLISHED, CAPTURED)
        self.assertEqual(metrics.revenue_status, STATUS_UNAVAILABLE)
        self.assertIsNone(metrics.revenue)

    def test_repr_and_str_never_contain_token(self):
        client, _ = self.client()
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
            responses(
                analytics=ok(
                    {
                        "columnHeaders": [{"name": "estimatedMinutesWatched"}],
                        "rows": [[120.0]],
                    }
                )
            )
        )
        client = YoutubeMetricsClient(TOKEN, transport=transport)

        metrics = client.fetch_channel(CAPTURED)

        self.assertEqual(metrics.subscribers, 321)
        self.assertEqual(metrics.watch_minutes, 120.0)
        self.assertTrue(metrics.usable)

    def test_channel_403_forbidden_is_unavailable(self):
        transport = FakeTransport(
            responses(
                channels=error(403, "forbidden"),
                analytics=error(403, "forbidden"),
            )
        )
        metrics = YoutubeMetricsClient(TOKEN, transport=transport).fetch_channel(
            CAPTURED
        )
        self.assertEqual(metrics.statistics_status, STATUS_UNAVAILABLE)
        self.assertEqual(metrics.analytics_status, STATUS_UNAVAILABLE)
        self.assertFalse(metrics.usable)

    def test_channel_empty_analytics_is_pending(self):
        transport = FakeTransport(
            responses(analytics=ok({"columnHeaders": [], "rows": []}))
        )
        metrics = YoutubeMetricsClient(TOKEN, transport=transport).fetch_channel(
            CAPTURED
        )
        self.assertEqual(metrics.analytics_status, STATUS_PENDING)
        self.assertIsNone(metrics.watch_minutes)


class OAuthRefreshTest(unittest.TestCase):
    def env(self, **overrides):
        base = {
            ENV_REFRESH_TOKEN: "refresh-secret",
            ENV_CLIENT_ID: "client-id",
            ENV_CLIENT_SECRET: "client-secret",
        }
        base.update(overrides)
        return base

    def test_refreshes_once_and_never_exposes_secrets(self):
        transport = FakeTransport(
            {
                "token": ok(
                    {"access_token": "new-access-token", "expires_in": 3600}
                )
            }
        )
        token = access_token_for_run(self.env(), transport=transport)

        self.assertTrue(token.refreshed)
        self.assertEqual(token.access_token, "new-access-token")
        self.assertNotIn("new-access-token", repr(token))
        self.assertNotIn("refresh-secret", repr(token))
        self.assertEqual(len(transport.requests), 1)
        method, url, headers, body, _ = transport.requests[0]
        self.assertEqual(method, "POST")
        self.assertTrue(url.endswith("/token"))
        self.assertIn(b"refresh_token=refresh-secret", body)
        self.assertNotIn("refresh-secret", str(headers))

    def test_refresh_failure_is_sanitized(self):
        transport = FakeTransport({"token": error(400, "invalid_grant")})
        with self.assertRaises(MetricsAuthError) as caught:
            access_token_for_run(self.env(), transport=transport)
        message = str(caught.exception)
        self.assertNotIn("refresh-secret", message)
        self.assertNotIn("client-secret", message)
        self.assertIn("HTTP 400", message)

    def test_static_token_falls_back_when_refresh_fails(self):
        transport = FakeTransport({"token": error(400)})
        token = access_token_for_run(
            self.env(**{ENV_ACCESS_TOKEN: "static-token"}),
            transport=transport,
        )
        self.assertEqual(token.access_token, "static-token")
        self.assertFalse(token.refreshed)

    def test_static_token_used_without_refresh_config(self):
        token = access_token_for_run({ENV_ACCESS_TOKEN: "static-token"})
        self.assertEqual(token.access_token, "static-token")
        self.assertFalse(token.refreshed)

    def test_missing_config_names_are_reported_without_values(self):
        with self.assertRaises(MetricsAuthError) as caught:
            access_token_for_run({})
        self.assertIn(ENV_ACCESS_TOKEN, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
