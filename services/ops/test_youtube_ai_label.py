"""Nhãn nội dung tổng hợp của client YouTube (T034): tùy chọn, mặc định tắt."""
import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

if sys.version_info >= (3, 10):  # youtube_channel.py dùng "bytes | None" ở runtime
    from youtube_channel import Video, YoutubeChannel  # noqa: E402
else:  # pragma: no cover - Python 3.9 chỉ dùng để chạy test khác
    Video = YoutubeChannel = None  # type: ignore[assignment]

TOKEN = "fake-oauth-token-for-label-test"
UPLOAD_LOCATION = "https://upload.example.test/session?id=label"
VIDEO_ID = "vid-label"


def handler(method, url, headers, body):
    if method == "POST" and "/upload/youtube/v3/videos" in url:
        return 200, {"Location": UPLOAD_LOCATION}, b""
    if method == "PUT":
        return 200, {}, json.dumps({"id": VIDEO_ID}).encode("utf-8")
    raise AssertionError(f"lời gọi không mong đợi: {method} {url}")


class FakeApi:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "body": body})
        return handler(method, url, headers, body)


@unittest.skipUnless(
    sys.version_info >= (3, 10), "youtube_channel cần Python >= 3.10 (CI dùng 3.12)"
)
class SyntheticMediaLabelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.video_path = pathlib.Path(self.tmp.name, "video.mp4")
        self.video_path.write_bytes(b"fake-mp4")
        self.video = Video(file_path=str(self.video_path), title="Tiêu đề")

    def publish_metadata(self, *, contains_synthetic_media=None):
        api = FakeApi()
        kwargs = {}
        if contains_synthetic_media is not None:
            kwargs["contains_synthetic_media"] = contains_synthetic_media
        channel = YoutubeChannel(
            TOKEN,
            lambda content_id: self.video,
            transport=api,
            **kwargs,
        )
        channel.publish("youtube-main::content-1", {"content_id": "content-1"})
        return json.loads(api.calls[0]["body"].decode("utf-8"))

    def test_synthetic_voice_sets_true(self):
        metadata = self.publish_metadata(contains_synthetic_media=True)
        self.assertIs(metadata["status"]["containsSyntheticMedia"], True)

    def test_default_omits_the_field(self):
        metadata = self.publish_metadata()
        self.assertNotIn("containsSyntheticMedia", metadata["status"])

    def test_explicit_false_omits_the_field(self):
        metadata = self.publish_metadata(contains_synthetic_media=False)
        self.assertNotIn("containsSyntheticMedia", metadata["status"])

    def test_non_boolean_parameter_is_rejected(self):
        with self.assertRaises(ValueError):
            YoutubeChannel(
                TOKEN,
                lambda content_id: self.video,
                transport=FakeApi(),
                contains_synthetic_media="yes",
            )


if __name__ == "__main__":
    unittest.main()
