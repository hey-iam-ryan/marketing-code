"""Kiểm thử client đăng YouTube (T014).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Mọi thứ chạy cục bộ với transport giả; không có mạng và không có token thật.
"""
import json
import pathlib
import sys
import tempfile
import traceback
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from ops_queue import OpsQueue, PermanentError, State, TransientError  # noqa: E402
from youtube_channel import (  # noqa: E402
    KEY_MARKER_CLOSE,
    MAX_DESCRIPTION_LENGTH,
    MAX_TAG_LENGTH,
    MAX_TAGS_TOTAL_LENGTH,
    Video,
    YoutubeChannel,
    key_marker,
)

TOKEN = "fake-oauth-token-for-test"
UPLOAD_LOCATION = "https://upload.example.test/session?id=abc123"
VIDEO_ID = "vid-1"
VIDEO_BYTES = b"fake-mp4-bytes-for-test"

SEARCH_EMPTY = (200, {"items": []})
VIDEO_DETAIL_EMPTY = (200, {"items": []})


def default_handler(method, url, headers, body):
    """Transport giả mô phỏng YouTube API: phiên tải lên, tìm bài, tải video."""
    if method == "POST" and "/upload/youtube/v3/videos" in url:
        return 200, {"Location": UPLOAD_LOCATION}, b""
    if method == "PUT":
        return 200, {}, json.dumps({"id": VIDEO_ID}).encode("utf-8")
    if "/youtube/v3/search" in url:
        return 200, {}, json.dumps(SEARCH_EMPTY[1]).encode("utf-8")
    if "/youtube/v3/videos" in url:
        return 200, {}, json.dumps(VIDEO_DETAIL_EMPTY[1]).encode("utf-8")
    raise AssertionError(f"lời gọi không mong đợi: {method} {url}")


class FakeApi:
    """Transport giả: ghi lại lời gọi rồi chuyển cho handler định trước."""

    def __init__(self, handler=default_handler):
        self.calls = []
        self.handler = handler

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "body": body,
                "timeout": timeout,
            }
        )
        return self.handler(method, url, headers, body)

    def by_method(self, method):
        return [call for call in self.calls if call["method"] == method]


def response(status, payload=None, *, raw=None, headers=None):
    """Dựng handler trả một phản hồi cố định."""
    if raw is None:
        raw = b"" if payload is None else json.dumps(payload).encode("utf-8")

    def handler(method, url, request_headers, body):
        return status, dict(headers or {}), raw

    return handler


def error_handler(status, payload):
    return response(status, payload, headers={})


def api_error(status, message, reason, *, google_status=None):
    error = {"message": message, "errors": [{"reason": reason}]}
    if google_status is not None:
        error["status"] = google_status
    return {"error": error}


def traceback_text(exc):
    """Toàn bộ traceback (kể cả ngoại lệ bị nối) dưới dạng chuỗi."""
    return "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))


class YoutubeChannelTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.video_path = pathlib.Path(self.tmpdir.name, "video.mp4")
        self.video_path.write_bytes(VIDEO_BYTES)

    def video(self, **overrides):
        values = {
            "file_path": str(self.video_path),
            "title": "Tiêu đề đã duyệt",
            "description": "Mô tả đã duyệt",
            "tags": ("kiem-tien", "biet-them"),
        }
        values.update(overrides)
        return Video(**values)

    def channel(self, api, *, video=None, **kwargs):
        content = video if video is not None else self.video()
        return YoutubeChannel(
            TOKEN,
            lambda content_id: content,
            transport=api,
            **kwargs,
        )


class PublishAtTest(YoutubeChannelTestCase):
    """T075: giờ đăng theo lịch vào ``status.publishAt``, luôn riêng tư."""

    SLOT = "2026-11-19T12:30:00Z"

    def metadata(self, api):
        return json.loads(api.calls[0]["body"].decode("utf-8"))

    def test_publish_at_goes_into_status_as_utc(self):
        api = FakeApi()
        self.channel(api).publish(
            "youtube-main::content-1",
            {"content_id": "content-1", "publish_at": self.SLOT},
        )

        status = self.metadata(api)["status"]
        self.assertEqual(status["publishAt"], self.SLOT)
        self.assertEqual(status["privacyStatus"], "private")

    def test_publish_at_forces_private_even_when_config_allows_public(self):
        api = FakeApi()
        channel = self.channel(api, privacy_status="public", allow_public=True)

        channel.publish("k", {"content_id": "c", "publish_at": self.SLOT})

        self.assertEqual(self.metadata(api)["status"]["privacyStatus"], "private")

    def test_without_publish_at_status_has_no_publish_at(self):
        api = FakeApi()
        self.channel(api).publish("k", {"content_id": "c"})

        status = self.metadata(api)["status"]
        self.assertNotIn("publishAt", status)
        self.assertEqual(status["privacyStatus"], "private")

    def test_invalid_publish_at_is_blocked_before_network(self):
        for value in (
            "2026-11-19T12:30:00+07:00",
            "2026-11-19 12:30:00",
            "2026-11-19T12:30:00",
            "19/11/2026 19:30",
            "2026-13-40T12:30:00Z",
            1795093200,
        ):
            with self.subTest(value=value):
                api = FakeApi()
                with self.assertRaises(PermanentError):
                    self.channel(api).publish(
                        "k", {"content_id": "c", "publish_at": value}
                    )
                self.assertEqual(api.calls, [])


class DeleteTest(YoutubeChannelTestCase):
    """T075: xóa video đã hẹn khi Giám đốc hủy trước giờ đăng."""

    def delete_handler(self, status, payload=None):
        def handler(method, url, headers, body):
            if method == "DELETE":
                return status, {}, b"" if payload is None else json.dumps(payload).encode()
            raise AssertionError(f"lời gọi không mong đợi: {method} {url}")

        return handler

    def test_delete_calls_youtube_with_video_id(self):
        api = FakeApi(self.delete_handler(204))
        self.channel(api).delete("vid-1")

        self.assertEqual(len(api.calls), 1)
        call = api.calls[0]
        self.assertEqual(call["method"], "DELETE")
        self.assertIn("/youtube/v3/videos?", call["url"])
        self.assertIn("id=vid-1", call["url"])
        self.assertEqual(call["headers"]["Authorization"], "Bearer " + TOKEN)
        # Xóa là lời gọi ngắn: 15 giây, không dùng chung timeout tải lên 120 giây.
        self.assertEqual(call["timeout"], 15.0)

    def test_delete_timeout_can_be_configured(self):
        api = FakeApi(self.delete_handler(204))
        channel = YoutubeChannel(
            TOKEN,
            lambda content_id: self.video(),
            transport=api,
            timeout_seconds=120,
            delete_timeout_seconds=5,
        )
        channel.delete("vid-1")
        self.assertEqual(api.calls[0]["timeout"], 5.0)

    def test_upload_keeps_its_own_timeout(self):
        api = FakeApi()
        channel = YoutubeChannel(
            TOKEN,
            lambda content_id: self.video(),
            transport=api,
            timeout_seconds=90,
            delete_timeout_seconds=5,
        )
        channel.publish("k", {"content_id": "c"})
        self.assertEqual(api.calls[0]["timeout"], 90.0)

    def test_delete_of_missing_video_is_success(self):
        api = FakeApi(self.delete_handler(404, api_error("not found", "videoNotFound", "videoNotFound")))
        self.channel(api).delete("vid-1")

    def test_delete_rejects_empty_id_before_network(self):
        api = FakeApi()
        with self.assertRaises(PermanentError):
            self.channel(api).delete("")
        with self.assertRaises(PermanentError):
            self.channel(api).delete("   ")
        self.assertEqual(api.calls, [])

    def test_delete_transient_errors(self):
        for status, reason in ((500, "backendError"), (429, "rateLimitExceeded"), (403, "quotaExceeded")):
            with self.subTest(status=status):
                api = FakeApi(
                    self.delete_handler(status, api_error("lỗi", reason, reason))
                )
                with self.assertRaises(TransientError):
                    self.channel(api).delete("vid-1")

    def test_delete_permanent_error(self):
        api = FakeApi(
            self.delete_handler(403, api_error("forbidden", "forbidden", "forbidden"))
        )
        with self.assertRaises(PermanentError):
            self.channel(api).delete("vid-1")

    def test_delete_error_does_not_leak_token(self):
        def handler(method, url, headers, body):
            return (
                400,
                {},
                json.dumps(
                    api_error("bad " + headers["Authorization"], "badRequest", "badRequest")
                ).encode(),
            )

        api = FakeApi(handler)
        with self.assertRaises(PermanentError) as caught:
            self.channel(api).delete("vid-1")
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertNotIn(TOKEN, traceback_text(caught.exception))


class PublishTest(YoutubeChannelTestCase):
    def test_uploads_private_video_and_returns_video_id(self):
        api = FakeApi()

        remote_id = self.channel(api).publish(
            "youtube-main::content-1", {"content_id": "content-1"}
        )

        self.assertEqual(remote_id, VIDEO_ID)
        self.assertEqual(len(api.calls), 2)

        init, upload = api.calls
        self.assertEqual(init["method"], "POST")
        self.assertIn("/upload/youtube/v3/videos?", init["url"])
        self.assertIn("uploadType=resumable", init["url"])
        self.assertIn("part=snippet%2Cstatus", init["url"])
        self.assertIn("notifySubscribers=false", init["url"])
        self.assertEqual(init["headers"]["Authorization"], "Bearer " + TOKEN)
        self.assertEqual(init["headers"]["X-Upload-Content-Type"], "video/mp4")
        self.assertEqual(init["headers"]["X-Upload-Content-Length"], str(len(VIDEO_BYTES)))

        metadata = json.loads(init["body"].decode("utf-8"))
        self.assertEqual(metadata["snippet"]["title"], "Tiêu đề đã duyệt")
        self.assertEqual(metadata["status"]["privacyStatus"], "private")
        self.assertFalse(metadata["status"]["selfDeclaredMadeForKids"])
        self.assertIn("Mô tả đã duyệt", metadata["snippet"]["description"])
        self.assertIn(key_marker("youtube-main::content-1"), metadata["snippet"]["description"])
        self.assertEqual(metadata["snippet"]["tags"], ["kiem-tien", "biet-them"])

        self.assertEqual(upload["method"], "PUT")
        self.assertEqual(upload["url"], UPLOAD_LOCATION)
        self.assertEqual(upload["body"], VIDEO_BYTES)
        self.assertNotIn("Authorization", upload["headers"])

    def test_loads_video_by_content_id(self):
        seen = []

        def load_video(content_id):
            seen.append(content_id)
            return self.video()

        api = FakeApi()
        channel = YoutubeChannel(TOKEN, load_video, transport=api)

        channel.publish("youtube-main::content-9", {"content_id": "content-9"})

        self.assertEqual(seen, ["content-9"])

    def test_unlisted_privacy_is_allowed(self):
        api = FakeApi()
        channel = self.channel(api, privacy_status="unlisted")

        channel.publish("k", {"content_id": "c"})

        metadata = json.loads(api.calls[0]["body"].decode("utf-8"))
        self.assertEqual(metadata["status"]["privacyStatus"], "unlisted")

    def test_public_requires_explicit_opt_in(self):
        with self.assertRaises(ValueError):
            self.channel(FakeApi(), privacy_status="public")

        api = FakeApi()
        channel = self.channel(api, privacy_status="public", allow_public=True)
        channel.publish("k", {"content_id": "c"})

        metadata = json.loads(api.calls[0]["body"].decode("utf-8"))
        self.assertEqual(metadata["status"]["privacyStatus"], "public")

    def test_empty_description_still_carries_key_marker(self):
        api = FakeApi()
        channel = self.channel(api, video=self.video(description=""))

        channel.publish("youtube-main::content-1", {"content_id": "content-1"})

        metadata = json.loads(api.calls[0]["body"].decode("utf-8"))
        self.assertEqual(
            metadata["snippet"]["description"], key_marker("youtube-main::content-1")
        )

    def test_notify_subscribers_is_off_by_default(self):
        api = FakeApi()

        self.channel(api).publish("k", {"content_id": "c"})

        self.assertIn("notifySubscribers=false", api.calls[0]["url"])

    def test_notify_subscribers_can_be_enabled(self):
        api = FakeApi()
        channel = self.channel(api, notify_subscribers=True)

        channel.publish("k", {"content_id": "c"})

        self.assertIn("notifySubscribers=true", api.calls[0]["url"])

    def test_token_surrounding_whitespace_is_stripped(self):
        api = FakeApi()
        channel = YoutubeChannel(
            "  " + TOKEN + "\n", lambda content_id: self.video(), transport=api
        )

        channel.publish("k", {"content_id": "c"})

        self.assertEqual(api.calls[0]["headers"]["Authorization"], "Bearer " + TOKEN)
        self.assertNotIn(TOKEN, repr(channel))


class ContentValidationTest(YoutubeChannelTestCase):
    def assert_blocked_before_network(self, channel, payload=None):
        api_channel = channel
        with self.assertRaises(PermanentError):
            api_channel.publish("k", payload if payload is not None else {"content_id": "c"})

    def test_missing_content_id_is_permanent(self):
        api = FakeApi()
        self.assert_blocked_before_network(self.channel(api), {})
        self.assertEqual(api.calls, [])

    def test_load_video_result_must_be_video(self):
        api = FakeApi()
        channel = YoutubeChannel(TOKEN, lambda content_id: "not a video", transport=api)

        self.assert_blocked_before_network(channel)
        self.assertEqual(api.calls, [])

    def test_empty_title_is_permanent(self):
        api = FakeApi()
        self.assert_blocked_before_network(self.channel(api, video=self.video(title="   ")))
        self.assertEqual(api.calls, [])

    def test_title_over_youtube_limit_is_permanent(self):
        api = FakeApi()
        self.assert_blocked_before_network(
            self.channel(api, video=self.video(title="x" * 101))
        )
        self.assertEqual(api.calls, [])

    def test_description_over_limit_including_marker_is_permanent(self):
        api = FakeApi()
        description = "x" * (MAX_DESCRIPTION_LENGTH - len(key_marker("k")) + 1)
        self.assert_blocked_before_network(
            self.channel(api, video=self.video(description=description))
        )
        self.assertEqual(api.calls, [])

    def test_empty_video_file_is_permanent(self):
        pathlib.Path(self.video_path).write_bytes(b"")
        api = FakeApi()
        self.assert_blocked_before_network(self.channel(api))
        self.assertEqual(api.calls, [])

    def test_unreadable_video_file_is_permanent_and_hides_path(self):
        missing = pathlib.Path(self.tmpdir.name, "khong-ton-tai.mp4")
        api = FakeApi()
        channel = self.channel(api, video=self.video(file_path=str(missing)))

        with self.assertRaises(PermanentError) as ctx:
            channel.publish("k", {"content_id": "c"})

        self.assertNotIn(str(missing), str(ctx.exception))
        self.assertEqual(api.calls, [])

    def test_upload_over_client_limit_is_permanent(self):
        api = FakeApi()
        channel = self.channel(api, max_upload_bytes=len(VIDEO_BYTES) - 1)

        self.assert_blocked_before_network(channel)
        self.assertEqual(api.calls, [])

    def test_non_string_tag_is_permanent(self):
        api = FakeApi()
        self.assert_blocked_before_network(self.channel(api, video=self.video(tags=(1,))))
        self.assertEqual(api.calls, [])

    def test_tag_over_limit_is_permanent(self):
        api = FakeApi()
        self.assert_blocked_before_network(
            self.channel(api, video=self.video(tags=("x" * (MAX_TAG_LENGTH + 1),)))
        )
        self.assertEqual(api.calls, [])

    def test_total_tag_length_over_limit_is_permanent(self):
        api = FakeApi()
        tags = tuple("x" * 90 for _ in range(6))
        self.assert_blocked_before_network(self.channel(api, video=self.video(tags=tags)))
        self.assertEqual(api.calls, [])

    def test_total_tag_length_counts_the_joining_commas(self):
        # Tổng độ dài từng tag dưới giới hạn, nhưng cộng dấu phẩy nối thì vượt.
        tags = tuple("x" * 83 for _ in range(5)) + ("x" * 81,)
        self.assertLess(sum(len(tag) for tag in tags), MAX_TAGS_TOTAL_LENGTH)
        self.assertGreater(len(",".join(tags)), MAX_TAGS_TOTAL_LENGTH)

        api = FakeApi()
        self.assert_blocked_before_network(self.channel(api, video=self.video(tags=tags)))
        self.assertEqual(api.calls, [])

    def test_total_tag_length_exactly_at_limit_is_allowed(self):
        tags = tuple("x" * 83 for _ in range(5)) + ("x" * 80,)
        self.assertEqual(len(",".join(tags)), MAX_TAGS_TOTAL_LENGTH)

        api = FakeApi()
        channel = self.channel(api, video=self.video(tags=tags))

        channel.publish("k", {"content_id": "c"})

        metadata = json.loads(api.calls[0]["body"].decode("utf-8"))
        self.assertEqual(len(",".join(metadata["snippet"]["tags"])), MAX_TAGS_TOTAL_LENGTH)

    def test_blank_tags_are_dropped(self):
        api = FakeApi()
        channel = self.channel(api, video=self.video(tags=("  ", "giu-lai")))

        channel.publish("k", {"content_id": "c"})

        metadata = json.loads(api.calls[0]["body"].decode("utf-8"))
        self.assertEqual(metadata["snippet"]["tags"], ["giu-lai"])


class LoadFailureTest(YoutubeChannelTestCase):
    """Ngoại lệ lạ từ load_video / đọc tệp: lỗi hẳn, chỉ nêu tên kiểu."""

    def test_unexpected_load_video_error_is_permanent_and_hides_detail(self):
        def load_video(content_id):
            raise RuntimeError("bi mat " + TOKEN)

        api = FakeApi()
        channel = YoutubeChannel(TOKEN, load_video, transport=api)

        with self.assertRaises(PermanentError) as ctx:
            channel.publish("k", {"content_id": "c"})

        message = str(ctx.exception)
        self.assertIn("RuntimeError", message)
        self.assertNotIn("bi mat", message)
        self.assertNotIn(TOKEN, message)
        self.assertNotIn(TOKEN, traceback_text(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)
        self.assertIsNone(ctx.exception.__context__)
        self.assertEqual(api.calls, [])

    def test_queue_transient_error_from_loader_is_sanitised(self):
        def load_video(content_id):
            raise TransientError("mang loi " + TOKEN)

        channel = YoutubeChannel(TOKEN, load_video, transport=FakeApi())

        with self.assertRaises(TransientError) as ctx:
            channel.publish("k", {"content_id": "c"})

        self.assertIn("mang loi", str(ctx.exception))
        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)

    def test_queue_permanent_error_from_loader_keeps_type(self):
        def load_video(content_id):
            raise PermanentError("nội dung chưa duyệt")

        channel = YoutubeChannel(TOKEN, load_video, transport=FakeApi())

        with self.assertRaises(PermanentError) as ctx:
            channel.publish("k", {"content_id": "c"})

        self.assertIn("nội dung chưa duyệt", str(ctx.exception))

    def test_unexpected_file_read_error_is_permanent_and_hides_detail(self):
        channel = self.channel(FakeApi())

        with mock.patch("builtins.open", side_effect=RuntimeError("doc loi " + TOKEN)):
            with self.assertRaises(PermanentError) as ctx:
                channel.publish("k", {"content_id": "c"})

        self.assertIn("RuntimeError", str(ctx.exception))
        self.assertNotIn("doc loi", str(ctx.exception))
        self.assertNotIn(TOKEN, traceback_text(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)
        self.assertIsNone(ctx.exception.__context__)

    def test_load_video_failure_fails_the_job_instead_of_crashing(self):
        def load_video(content_id):
            raise ValueError("noi dung hong " + TOKEN)

        queue = OpsQueue(":memory:", backoff_base_seconds=0)
        queue.approve("content-1", "youtube-main", "hash-1", run_at=0)
        api = FakeApi()
        channel = YoutubeChannel(TOKEN, load_video, transport=api)

        jobs = queue.publish_due(1_000.0, channel, lambda content_id: "hash-1")

        self.assertEqual(jobs[0].state, State.FAILED)
        self.assertIn("ValueError", jobs[0].last_error or "")
        self.assertNotIn(TOKEN, jobs[0].last_error or "")
        self.assertEqual(api.calls, [])


class TransientErrorTest(YoutubeChannelTestCase):
    def test_server_error_on_init_is_transient(self):
        api = FakeApi(error_handler(503, api_error(503, "Backend Error", "backendError")))

        with self.assertRaises(TransientError):
            self.channel(api).publish("k", {"content_id": "c"})

    def test_429_is_transient(self):
        api = FakeApi(error_handler(429, api_error(429, "Too Many Requests", "rateLimitExceeded")))

        with self.assertRaises(TransientError):
            self.channel(api).publish("k", {"content_id": "c"})

    def test_quota_exceeded_403_is_transient(self):
        api = FakeApi(
            error_handler(
                403, api_error(403, "The request cannot be completed because you have exceeded your quota.", "quotaExceeded")
            )
        )

        with self.assertRaises(TransientError):
            self.channel(api).publish("k", {"content_id": "c"})

    def test_quota_reason_with_google_status_is_transient(self):
        api = FakeApi(
            error_handler(
                403,
                {
                    "error": {
                        "message": "Quota exceeded",
                        "status": "RESOURCE_EXHAUSTED",
                        "errors": [],
                    }
                },
            )
        )

        with self.assertRaises(TransientError):
            self.channel(api).publish("k", {"content_id": "c"})

    def test_incomplete_upload_308_is_transient(self):
        def handler(method, url, headers, body):
            if method == "POST":
                return 200, {"Location": UPLOAD_LOCATION}, b""
            return 308, {"Range": "bytes=0-9"}, b""

        api = FakeApi(handler)

        with self.assertRaises(TransientError):
            self.channel(api).publish("k", {"content_id": "c"})

    def test_request_timeout_408_is_transient(self):
        api = FakeApi(error_handler(408, api_error(408, "Request Timeout", "timeout")))

        with self.assertRaises(TransientError):
            self.channel(api).publish("k", {"content_id": "c"})

    def test_lost_upload_session_404_and_410_are_transient(self):
        for status in (404, 410):
            with self.subTest(status=status):
                def handler(method, url, headers, body, status=status):
                    if method == "POST":
                        return 200, {"Location": UPLOAD_LOCATION}, b""
                    return status, {}, b""

                api = FakeApi(handler)

                with self.assertRaises(TransientError):
                    self.channel(api).publish("k", {"content_id": "c"})

                self.assertEqual(len(api.calls), 2)

    def test_network_error_is_transient(self):
        def handler(method, url, headers, body):
            raise urllib.error.URLError("timed out")

        api = FakeApi(handler)

        with self.assertRaises(TransientError):
            self.channel(api).publish("k", {"content_id": "c"})

    def test_timeout_is_transient(self):
        def handler(method, url, headers, body):
            raise TimeoutError("slow")

        api = FakeApi(handler)

        with self.assertRaises(TransientError):
            self.channel(api).publish("k", {"content_id": "c"})


class PermanentErrorTest(YoutubeChannelTestCase):
    def test_400_invalid_video_is_permanent(self):
        api = FakeApi(error_handler(400, api_error(400, "Invalid video", "invalidVideo")))

        with self.assertRaises(PermanentError) as ctx:
            self.channel(api).publish("k", {"content_id": "c"})

        self.assertIn("Invalid video", str(ctx.exception))

    def test_401_expired_token_is_permanent(self):
        api = FakeApi(error_handler(401, api_error(401, "Invalid Credentials", "authError")))

        with self.assertRaises(PermanentError):
            self.channel(api).publish("k", {"content_id": "c"})

    def test_403_permission_denied_is_permanent(self):
        api = FakeApi(
            error_handler(403, api_error(403, "Forbidden", "forbidden", google_status="PERMISSION_DENIED"))
        )

        with self.assertRaises(PermanentError):
            self.channel(api).publish("k", {"content_id": "c"})

    def test_missing_location_header_is_permanent(self):
        api = FakeApi(response(200, raw=b"", headers={}))

        with self.assertRaises(PermanentError):
            self.channel(api).publish("k", {"content_id": "c"})

    def test_non_https_location_is_permanent(self):
        api = FakeApi(
            response(200, raw=b"", headers={"Location": "http://upload.example.test/x"})
        )

        with self.assertRaises(PermanentError):
            self.channel(api).publish("k", {"content_id": "c"})
        self.assertEqual(len(api.calls), 1)

    def test_missing_video_id_is_permanent(self):
        def handler(method, url, headers, body):
            if method == "POST":
                return 200, {"Location": UPLOAD_LOCATION}, b""
            return 200, {}, json.dumps({"kind": "youtube#video"}).encode("utf-8")

        api = FakeApi(handler)

        with self.assertRaises(PermanentError):
            self.channel(api).publish("k", {"content_id": "c"})

    def test_invalid_json_response_is_permanent(self):
        api = FakeApi(response(200, raw=b"<html>not json</html>"))

        with self.assertRaises(PermanentError):
            self.channel(api).publish("k", {"content_id": "c"})


class FindByKeyTest(YoutubeChannelTestCase):
    def search_and_detail(self, *, search_items, detail_items):
        def handler(method, url, headers, body):
            if "/youtube/v3/search" in url:
                return 200, {}, json.dumps({"items": search_items}).encode("utf-8")
            if "/youtube/v3/videos" in url:
                return 200, {}, json.dumps({"items": detail_items}).encode("utf-8")
            raise AssertionError(f"lời gọi không mong đợi: {method} {url}")

        return FakeApi(handler)

    def test_returns_video_id_when_marker_matches(self):
        key = "youtube-main::content-1"
        api = self.search_and_detail(
            search_items=[{"id": {"videoId": "vid-old"}}],
            detail_items=[
                {
                    "id": "vid-old",
                    "snippet": {"description": "Mô tả\n\n" + key_marker(key)},
                }
            ],
        )

        self.assertEqual(self.channel(api).find_by_key(key), "vid-old")
        self.assertEqual(api.calls[0]["method"], "GET")
        self.assertEqual(api.calls[0]["headers"]["Authorization"], "Bearer " + TOKEN)
        self.assertIn("forMine=true", api.calls[0]["url"])
        self.assertIn("content-1", api.calls[0]["url"])

    def test_ignores_fuzzy_search_hit_without_marker(self):
        api = self.search_and_detail(
            search_items=[{"id": {"videoId": "vid-other"}}],
            detail_items=[{"id": "vid-other", "snippet": {"description": "bài khác"}}],
        )

        self.assertIsNone(self.channel(api).find_by_key("youtube-main::content-1"))

    def test_many_search_hits_without_marker_return_none(self):
        api = self.search_and_detail(
            search_items=[
                {"id": {"videoId": "vid-a"}},
                {"id": {"videoId": "vid-b"}},
                {"id": {"videoId": "vid-c"}},
            ],
            detail_items=[
                {"id": "vid-a", "snippet": {"description": "bài khác một"}},
                {"id": "vid-b", "snippet": {"description": "bài khác hai"}},
                {"id": "vid-c", "snippet": {"description": "bài khác ba"}},
            ],
        )

        self.assertIsNone(self.channel(api).find_by_key("youtube-main::content-1"))

        # Chỉ top-N kết quả tìm kiếm được xét, nhưng phải xét hết cả N kết quả đó.
        detail_url = api.calls[1]["url"]
        for video_id in ("vid-a", "vid-b", "vid-c"):
            self.assertIn(video_id, detail_url)

    def test_marker_on_a_later_search_hit_is_found(self):
        key = "youtube-main::content-1"
        api = self.search_and_detail(
            search_items=[
                {"id": {"videoId": "vid-a"}},
                {"id": {"videoId": "vid-b"}},
                {"id": {"videoId": "vid-c"}},
            ],
            detail_items=[
                {"id": "vid-a", "snippet": {"description": "bài khác một"}},
                {"id": "vid-b", "snippet": {"description": "bài khác hai"}},
                {"id": "vid-c", "snippet": {"description": "đã đăng\n\n" + key_marker(key)}},
            ],
        )

        self.assertEqual(self.channel(api).find_by_key(key), "vid-c")

    def test_missing_video_404_during_lookup_stays_permanent(self):
        api = FakeApi(error_handler(404, api_error(404, "Video not found", "videoNotFound")))

        with self.assertRaises(PermanentError):
            self.channel(api).find_by_key("youtube-main::content-1")

    def test_returns_none_without_search_results(self):
        api = FakeApi(
            lambda method, url, headers, body: (200, {}, json.dumps({"items": []}).encode("utf-8"))
        )

        self.assertIsNone(self.channel(api).find_by_key("youtube-main::content-1"))
        self.assertEqual(len(api.calls), 1)

    def test_search_error_is_classified(self):
        api = FakeApi(error_handler(503, api_error(503, "Backend Error", "backendError")))
        with self.assertRaises(TransientError):
            self.channel(api).find_by_key("k")

        api = FakeApi(error_handler(401, api_error(401, "Invalid Credentials", "authError")))
        with self.assertRaises(PermanentError):
            self.channel(api).find_by_key("k")

    def test_rejects_empty_or_unwritable_key_as_permanent(self):
        channel = self.channel(FakeApi())
        for key in ("", "   ", "has" + KEY_MARKER_CLOSE + "bracket", "line\nbreak"):
            with self.subTest(key=key):
                with self.assertRaises(PermanentError):
                    channel.find_by_key(key)

    def test_rejects_key_with_unsafe_characters(self):
        channel = self.channel(FakeApi())
        unsafe = (
            "has space",
            "open[bracket",
            "slash/key",
            "hash#tag",
            "percent%20",
            " padded ",
            "tab\tkey",
        )
        for key in unsafe:
            with self.subTest(key=key):
                with self.assertRaises(PermanentError):
                    channel.find_by_key(key)

    def test_rejects_key_with_marker_prefix(self):
        channel = self.channel(FakeApi())
        for key in ("ops-key:content-1", "OPS-KEY:content-1"):
            with self.subTest(key=key):
                with self.assertRaises(PermanentError):
                    channel.find_by_key(key)

    def test_accepts_key_with_safe_characters(self):
        key = "youtube-main_1::content.alpha-2"
        api = self.search_and_detail(
            search_items=[{"id": {"videoId": "vid-old"}}],
            detail_items=[
                {"id": "vid-old", "snippet": {"description": key_marker(key)}}
            ],
        )

        self.assertEqual(self.channel(api).find_by_key(key), "vid-old")

    def test_unsafe_key_fails_the_job_before_any_network_call(self):
        queue = OpsQueue(":memory:", backoff_base_seconds=0)
        queue.approve("content 1", "youtube-main", "hash-1", run_at=0)
        api = FakeApi()

        jobs = queue.publish_due(1_000.0, self.channel(api), lambda content_id: "hash-1")

        self.assertEqual(jobs[0].state, State.FAILED)
        self.assertEqual(api.calls, [])

    def test_unwritable_key_fails_the_job_instead_of_crashing(self):
        queue = OpsQueue(":memory:", backoff_base_seconds=0)
        queue.approve("content]1", "youtube-main", "hash-1", run_at=0)
        api = FakeApi()

        jobs = queue.publish_due(
            1_000.0, self.channel(api), lambda content_id: "hash-1"
        )

        self.assertEqual(jobs[0].state, State.FAILED)
        self.assertEqual(api.calls, [])


class SecretHygieneTest(YoutubeChannelTestCase):
    def test_repr_does_not_contain_token(self):
        channel = self.channel(FakeApi())

        self.assertNotIn(TOKEN, repr(channel))
        self.assertNotIn(TOKEN, str(channel))
        self.assertIn("YoutubeChannel", repr(channel))

    def test_network_error_cannot_leak_token(self):
        def handler(method, url, headers, body):
            raise urllib.error.URLError("boom " + TOKEN)

        channel = self.channel(FakeApi(handler))

        with self.assertRaises(TransientError) as ctx:
            channel.publish("k", {"content_id": "c"})

        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_network_error_traceback_has_no_token_and_no_cause(self):
        def handler(method, url, headers, body):
            raise urllib.error.URLError("boom " + TOKEN)

        channel = self.channel(FakeApi(handler))

        with self.assertRaises(TransientError) as ctx:
            channel.publish("k", {"content_id": "c"})

        exc = ctx.exception
        self.assertNotIn(TOKEN, traceback_text(exc))
        self.assertIsNone(exc.__cause__)
        # Không nối ngoại lệ gốc, nên token trong thông điệp gốc không đi theo.
        self.assertIsNone(exc.__context__)

    def test_api_message_cannot_leak_token(self):
        api = FakeApi(error_handler(400, api_error(400, "bad " + TOKEN, "invalidVideo")))
        channel = self.channel(api)

        with self.assertRaises(PermanentError) as ctx:
            channel.publish("k", {"content_id": "c"})

        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertIn("<oauth-token>", str(ctx.exception))

    def test_error_message_does_not_contain_upload_location(self):
        def handler(method, url, headers, body):
            if method == "POST":
                return 200, {"Location": UPLOAD_LOCATION}, b""
            return 500, {}, json.dumps(api_error(500, "Backend Error", "backendError")).encode("utf-8")

        channel = self.channel(FakeApi(handler))

        with self.assertRaises(TransientError) as ctx:
            channel.publish("k", {"content_id": "c"})

        self.assertNotIn("session?id=abc123", str(ctx.exception))


class ConfigurationTest(unittest.TestCase):
    def test_rejects_bad_configuration(self):
        cases = {
            "empty token": {"access_token": "  "},
            "non-callable loader": {"load_video": "nope"},
            "zero timeout": {"timeout_seconds": 0},
            "unknown privacy": {"privacy_status": "secret"},
            "zero upload limit": {"max_upload_bytes": 0},
            "search results out of range": {"search_max_results": 0},
        }
        for name, overrides in cases.items():
            values = {"access_token": TOKEN, "load_video": lambda content_id: None}
            values.update(overrides)
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    YoutubeChannel(transport=FakeApi(), **values)

    def test_rejects_public_without_opt_in(self):
        with self.assertRaises(ValueError) as ctx:
            YoutubeChannel(
                TOKEN,
                lambda content_id: None,
                transport=FakeApi(),
                privacy_status="public",
            )
        self.assertIn("T004", str(ctx.exception))


class QueueIntegrationTest(YoutubeChannelTestCase):
    def test_publish_due_records_youtube_video_id(self):
        queue = OpsQueue(":memory:", backoff_base_seconds=0)
        queue.approve("content-1", "youtube-main", "hash-1", run_at=0)
        api = FakeApi()

        jobs = queue.publish_due(1_000.0, self.channel(api), lambda content_id: "hash-1")

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].state, State.SENT)
        self.assertEqual(jobs[0].remote_id, VIDEO_ID)
        self.assertEqual(queue.get("content-1", "youtube-main").state, State.SENT)

    def test_retry_after_transient_error_does_not_upload_twice(self):
        key = "youtube-main::content-1"
        queue = OpsQueue(":memory:", backoff_base_seconds=0)
        queue.approve("content-1", "youtube-main", "hash-1", run_at=0)
        state = {"init_calls": 0, "put_calls": 0}

        def handler(method, url, headers, body):
            if method == "POST":
                state["init_calls"] += 1
                if state["init_calls"] == 1:
                    # Lần đầu lỗi tạm thời; không chắc Google đã nhận bài hay chưa.
                    return 503, {}, json.dumps(api_error(503, "Backend Error", "backendError")).encode("utf-8")
                return 200, {"Location": UPLOAD_LOCATION}, b""
            if method == "PUT":
                state["put_calls"] += 1
                return 200, {}, json.dumps({"id": VIDEO_ID}).encode("utf-8")
            if "/youtube/v3/search" in url:
                return 200, {}, json.dumps({"items": [{"id": {"videoId": "vid-old"}}]}).encode("utf-8")
            if "/youtube/v3/videos" in url:
                items = [{"id": "vid-old", "snippet": {"description": key_marker(key)}}]
                return 200, {}, json.dumps({"items": items}).encode("utf-8")
            raise AssertionError(f"lời gọi không mong đợi: {method} {url}")

        api = FakeApi(handler)
        channel = self.channel(api)

        first = queue.publish_due(1_000.0, channel, lambda content_id: "hash-1")
        self.assertEqual(first[0].state, State.QUEUED)
        self.assertEqual(first[0].attempts, 1)

        second = queue.publish_due(1_000.0, channel, lambda content_id: "hash-1")

        self.assertEqual(second[0].state, State.SENT)
        self.assertEqual(second[0].remote_id, "vid-old")
        self.assertEqual(state["init_calls"], 1)
        self.assertEqual(state["put_calls"], 0)

    def test_hash_mismatch_blocks_upload(self):
        queue = OpsQueue(":memory:", backoff_base_seconds=0)
        queue.approve("content-1", "youtube-main", "hash-1", run_at=0)
        api = FakeApi()

        jobs = queue.publish_due(1_000.0, self.channel(api), lambda content_id: "hash-2")

        self.assertEqual(jobs[0].state, State.FAILED)
        self.assertEqual(api.calls, [])


if __name__ == "__main__":
    unittest.main()
