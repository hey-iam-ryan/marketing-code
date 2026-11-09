"""Kiểm thử scripts/ops-publish-trial.py: đăng thử một bài qua Ops bằng một lệnh.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'
Mọi thứ chạy cục bộ với transport giả; không có mạng, không có token thật.
"""
import contextlib
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import time
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent
SCRIPT = SCRIPTS / "ops-publish-trial.py"

sys.path.insert(0, str(REPO_ROOT / "services" / "ops"))

_spec = importlib.util.spec_from_file_location("ops_publish_trial", SCRIPT)
assert _spec is not None and _spec.loader is not None
publish_trial = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = publish_trial
_spec.loader.exec_module(publish_trial)

TOKEN = "fake-oauth-token-for-test"
FB_TOKEN = "fake-page-token-for-test"
PAGE_ID = "1234567890"
TEXT = "Bài thử trên Page thử nghiệm — giữ nguyên Unicode."
TITLE = "Video thử riêng tư"
VIDEO_BYTES = b"fake-mp4-bytes-for-test"
UPLOAD_LOCATION = "https://upload.example.test/session?id=abc123"
VIDEO_ID = "vid-trial-1"
POST_ID = f"{PAGE_ID}_9999"


class ForbiddenTransport:
    """Transport không bao giờ được gọi: dry-run và lỗi đầu vào phải chặn trước."""

    def __init__(self):
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("transport không được gọi ở chế độ này")


class FakeApi:
    """Transport giả ghi lại lời gọi rồi chuyển cho handler định trước."""

    def __init__(self, handler):
        self.calls = []
        self.handler = handler

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "body": body,
            }
        )
        return self.handler(method, url, headers, body)


def youtube_handler(method, url, headers, body):
    """Giả lập YouTube: khởi tạo phiên resumable upload rồi nhận PUT."""
    if method == "POST" and "/upload/youtube/v3/videos" in url:
        return 200, {"Location": UPLOAD_LOCATION}, b""
    if method == "PUT":
        return 200, {}, json.dumps({"id": VIDEO_ID}).encode("utf-8")
    raise AssertionError(f"lời gọi không mong đợi: {method} {url}")


def facebook_handler(method, url, headers, body):
    """Giả lập Graph API: chỉ nhận POST /{page-id}/feed."""
    if method == "POST" and url.endswith("/feed"):
        return 200, json.dumps({"id": POST_ID}).encode("utf-8")
    raise AssertionError(f"lời gọi không mong đợi: {method} {url}")


def youtube_auth_error_handler(method, url, headers, body):
    """401 kèm token trong thông điệp: client phải che token trước khi hàng đợi lưu."""
    payload = {
        "error": {
            "message": f"invalid credentials for {TOKEN}",
            "errors": [{"reason": "authError"}],
        }
    }
    return 401, {}, json.dumps(payload).encode("utf-8")


class DyingPlatform:
    """Nền tảng giả "chết" giữa chừng: job ở lại ``sending`` như khi tiến trình bị tắt."""

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        raise RuntimeError("mô phỏng tiến trình bị tắt khi đang gửi")


class OkPlatform:
    """Nền tảng giả đăng thành công, dùng để đưa job khác về trạng thái cuối."""

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        return "remote-da-gui"


class PublishTrialTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.base = pathlib.Path(self.tmpdir.name)

        self.token_file = self.base / "youtube-token"
        self.token_file.write_text(f"{TOKEN}\n", encoding="utf-8")
        self.token_file.chmod(0o600)

        self.fb_token_file = self.base / "fb-token"
        self.fb_token_file.write_text(f"{FB_TOKEN}\n", encoding="utf-8")
        self.fb_token_file.chmod(0o600)

        self.video = self.base / "video.mp4"
        self.video.write_bytes(VIDEO_BYTES)
        self.db = self.base / "ops.db"

    # ------------------------------------------------------------------ tiện ích

    def run_cli(self, argv, *, transport=None):
        out, err = io.StringIO(), io.StringIO()
        code = publish_trial.main(argv, transport=transport, out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def youtube_argv(self, *extra):
        return [
            "--platform",
            "youtube",
            "--token-file",
            str(self.token_file),
            "--video",
            str(self.video),
            "--title",
            TITLE,
            "--db",
            str(self.db),
            *extra,
        ]

    def facebook_argv(self, *extra):
        return [
            "--platform",
            "facebook",
            "--token-file",
            str(self.fb_token_file),
            "--page-id",
            PAGE_ID,
            "--text",
            TEXT,
            "--db",
            str(self.db),
            *extra,
        ]

    def expected_youtube_hash(self):
        return publish_trial.youtube_content_hash(self.video, TITLE)

    def expected_facebook_hash(self):
        return publish_trial.facebook_content_hash(TEXT)

    # ------------------------------------------------------------------ dry-run

    def test_dry_run_youtube_prints_plan_without_touching_network_or_db(self):
        forbidden = ForbiddenTransport()
        code, out, err = self.run_cli(self.youtube_argv(), transport=forbidden)

        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(forbidden.calls, 0)
        self.assertIn("DRY-RUN", out)
        self.assertIn("riêng tư", out)
        self.assertIn(TITLE, out)
        self.assertIn(self.expected_youtube_hash(), out)
        self.assertIn("--yes", out)
        self.assertFalse(self.db.exists(), "dry-run không được tạo DB hàng đợi")

    def test_dry_run_facebook_prints_hash_and_hides_token(self):
        forbidden = ForbiddenTransport()
        code, out, err = self.run_cli(self.facebook_argv(), transport=forbidden)

        self.assertEqual(code, 0)
        self.assertEqual(forbidden.calls, 0)
        self.assertIn(self.expected_facebook_hash(), out)
        self.assertIn(PAGE_ID, out)
        self.assertNotIn(FB_TOKEN, out + err)
        self.assertFalse(self.db.exists())

    def test_dry_run_with_hash_but_no_yes_stays_dry(self):
        forbidden = ForbiddenTransport()
        code, out, _ = self.run_cli(
            self.youtube_argv("--approved-hash", self.expected_youtube_hash()),
            transport=forbidden,
        )

        self.assertEqual(code, 0)
        self.assertEqual(forbidden.calls, 0)
        self.assertIn("thiếu --yes", out)

    # ------------------------------------------------------------------ chặn đầu vào

    def test_token_file_with_wider_permissions_is_rejected(self):
        self.token_file.chmod(0o644)
        forbidden = ForbiddenTransport()
        code, _, err = self.run_cli(self.youtube_argv(), transport=forbidden)

        self.assertEqual(code, 2)
        self.assertIn("600", err)
        self.assertEqual(forbidden.calls, 0)
        self.assertFalse(self.db.exists())
        self.assertNotIn(TOKEN, err)

    def test_token_file_inside_repo_is_rejected(self):
        forbidden = ForbiddenTransport()
        code, _, err = self.run_cli(
            [
                "--platform",
                "youtube",
                "--token-file",
                str(REPO_ROOT / "AGENTS.md"),
                "--video",
                str(self.video),
                "--title",
                TITLE,
                "--db",
                str(self.db),
            ],
            transport=forbidden,
        )

        self.assertEqual(code, 2)
        self.assertIn("ngoài repo", err)
        self.assertEqual(forbidden.calls, 0)

    def test_db_inside_repo_is_rejected(self):
        code, _, err = self.run_cli(
            self.youtube_argv("--db", str(REPO_ROOT / "ops-trial.db")),
            transport=ForbiddenTransport(),
        )

        self.assertEqual(code, 2)
        self.assertIn("ngoài repo", err)
        self.assertFalse((REPO_ROOT / "ops-trial.db").exists())

    def test_wrong_approved_hash_is_rejected(self):
        forbidden = ForbiddenTransport()
        code, _, err = self.run_cli(
            self.youtube_argv("--yes", "--approved-hash", "0" * 64), transport=forbidden
        )

        self.assertEqual(code, 2)
        self.assertIn("Hash không khớp", err)
        self.assertEqual(forbidden.calls, 0)
        self.assertFalse(self.db.exists(), "hash sai thì không được approve job")

    def test_yes_without_approved_hash_is_rejected(self):
        forbidden = ForbiddenTransport()
        code, _, err = self.run_cli(self.youtube_argv("--yes"), transport=forbidden)

        self.assertEqual(code, 2)
        self.assertIn("--approved-hash", err)
        self.assertEqual(forbidden.calls, 0)
        self.assertFalse(self.db.exists())

    def test_missing_token_file_is_rejected(self):
        code, _, err = self.run_cli(
            self.youtube_argv("--token-file", str(self.base / "khong-co")),
            transport=ForbiddenTransport(),
        )
        self.assertEqual(code, 2)
        self.assertIn("tệp token", err)
        self.assertFalse(self.db.exists())

    def test_missing_video_file_is_rejected(self):
        code, _, err = self.run_cli(
            self.youtube_argv("--video", str(self.base / "khong-co.mp4")),
            transport=ForbiddenTransport(),
        )
        self.assertEqual(code, 2)
        self.assertIn("video", err)
        self.assertFalse(self.db.exists())

    def test_platform_options_are_not_mixed(self):
        code, _, err = self.run_cli(
            self.facebook_argv("--video", str(self.video)),
            transport=ForbiddenTransport(),
        )
        self.assertEqual(code, 2)
        self.assertIn("--platform facebook", err)

    def test_public_flag_does_not_exist(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            publish_trial.main(self.youtube_argv("--public"))
        self.assertEqual(ctx.exception.code, 2)

    def test_default_db_path_is_outside_repo(self):
        default = publish_trial._default_db_path().resolve()
        self.assertNotEqual(default, REPO_ROOT)
        self.assertNotIn(REPO_ROOT, default.parents)

    # ------------------------------------------------------------------ đăng thật

    def test_publish_youtube_private_through_queue(self):
        api = FakeApi(youtube_handler)
        code, out, err = self.run_cli(
            self.youtube_argv("--yes", "--approved-hash", self.expected_youtube_hash()),
            transport=api,
        )

        self.assertEqual(code, 0, msg=err)
        self.assertIn("state=sent", out)
        self.assertIn(VIDEO_ID, out)
        self.assertEqual([call["method"] for call in api.calls], ["POST", "PUT"])

        metadata = json.loads(api.calls[0]["body"].decode("utf-8"))
        self.assertEqual(metadata["status"]["privacyStatus"], "private")
        self.assertEqual(metadata["snippet"]["title"], TITLE)
        self.assertIn("Bearer " + TOKEN, api.calls[0]["headers"]["Authorization"])

        queue = publish_trial.OpsQueue(str(self.db))
        self.addCleanup(queue.close)
        content_hash = self.expected_youtube_hash()
        job = queue.get(f"trial-youtube-{content_hash[:16]}", "youtube-main")
        self.assertIsNotNone(job)
        self.assertEqual(job.state, publish_trial.State.SENT)
        self.assertEqual(job.remote_id, VIDEO_ID)
        self.assertNotIn(TOKEN, out + err)

    def test_publish_facebook_text_through_queue(self):
        api = FakeApi(facebook_handler)
        code, out, err = self.run_cli(
            self.facebook_argv("--yes", "--approved-hash", self.expected_facebook_hash()),
            transport=api,
        )

        self.assertEqual(code, 0, msg=err)
        self.assertIn("state=sent", out)
        self.assertIn(POST_ID, out)
        self.assertEqual(len(api.calls), 1)
        self.assertTrue(api.calls[0]["url"].endswith(f"/{PAGE_ID}/feed"))
        self.assertEqual(json.loads(api.calls[0]["body"].decode("utf-8"))["message"], TEXT)
        self.assertNotIn(FB_TOKEN, api.calls[0]["url"])
        self.assertNotIn(FB_TOKEN, out + err)

    def test_second_run_does_not_publish_again(self):
        first = FakeApi(youtube_handler)
        argv = self.youtube_argv("--yes", "--approved-hash", self.expected_youtube_hash())
        self.assertEqual(self.run_cli(argv, transport=first)[0], 0)
        self.assertEqual(len(first.calls), 2)

        second = ForbiddenTransport()
        code, out, err = self.run_cli(argv, transport=second)
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(second.calls, 0, "job đã 'sent' không được đăng lại")
        self.assertIn("state=sent", out)

    def test_failed_publish_prints_state_and_redacts_token(self):
        api = FakeApi(youtube_auth_error_handler)
        code, out, err = self.run_cli(
            self.youtube_argv("--yes", "--approved-hash", self.expected_youtube_hash()),
            transport=api,
        )

        self.assertEqual(code, 1)
        combined = out + err
        self.assertIn("state=failed", combined)
        self.assertIn("<oauth-token>", combined)
        self.assertNotIn(TOKEN, combined)

    def test_token_is_not_written_to_the_queue_database(self):
        api = FakeApi(facebook_handler)
        self.run_cli(
            self.facebook_argv("--yes", "--approved-hash", self.expected_facebook_hash()),
            transport=api,
        )
        raw = self.db.read_bytes()
        self.assertNotIn(FB_TOKEN.encode("utf-8"), raw)

    # ------------------------------------------------------------------ DB dùng chung

    def our_youtube_content_id(self):
        return f"trial-youtube-{self.expected_youtube_hash()[:16]}"

    def test_another_queued_job_blocks_publish(self):
        queue = publish_trial.OpsQueue(str(self.db))
        queue.approve("noi-dung-khac", "youtube-main", "a" * 64, run_at=time.time())
        queue.close()

        forbidden = ForbiddenTransport()
        code, out, err = self.run_cli(
            self.youtube_argv("--yes", "--approved-hash", self.expected_youtube_hash()),
            transport=forbidden,
        )

        self.assertEqual(code, 2)
        self.assertEqual(forbidden.calls, 0, "từ chối trước khi gọi mạng")
        self.assertIn("noi-dung-khac", err)
        self.assertIn("DB đăng thử riêng", err)
        self.assertNotIn("ĐANG ĐĂNG THẬT", out, "từ chối trước khi in kế hoạch đăng thật")

        queue = publish_trial.OpsQueue(str(self.db))
        self.addCleanup(queue.close)
        other = queue.get("noi-dung-khac", "youtube-main")
        self.assertIsNotNone(other)
        self.assertEqual(other.state, publish_trial.State.QUEUED, "job lạ không bị đụng")
        self.assertIsNone(
            queue.get(self.our_youtube_content_id(), "youtube-main"),
            "lượt chạy bị từ chối không được ghi job của mình",
        )

    def test_another_sending_job_blocks_publish(self):
        foreign_hash = "b" * 64
        queue = publish_trial.OpsQueue(str(self.db))
        queue.approve("noi-dung-dang-gui", "youtube-main", foreign_hash, run_at=0.0)
        # Tiến trình "chết" giữa lúc gửi: job ở lại 'sending' như job mồ côi thật.
        with self.assertRaises(RuntimeError):
            queue.publish_due(time.time(), DyingPlatform(), lambda _cid: foreign_hash)
        queue.close()

        forbidden = ForbiddenTransport()
        code, _, err = self.run_cli(
            self.youtube_argv("--yes", "--approved-hash", self.expected_youtube_hash()),
            transport=forbidden,
        )

        self.assertEqual(code, 2)
        self.assertEqual(forbidden.calls, 0)
        self.assertIn("noi-dung-dang-gui", err)

        queue = publish_trial.OpsQueue(str(self.db))
        self.addCleanup(queue.close)
        job = queue.get("noi-dung-dang-gui", "youtube-main")
        self.assertIsNotNone(job)
        self.assertEqual(job.state, publish_trial.State.SENDING)

    def test_other_jobs_in_terminal_states_allow_publish(self):
        sent_hash = "c" * 64
        failed_hash = "d" * 64
        queue = publish_trial.OpsQueue(str(self.db))
        queue.approve("noi-dung-da-gui", "youtube-main", sent_hash, run_at=0.0)
        queue.publish_due(time.time(), OkPlatform(), lambda _cid: sent_hash)
        queue.approve("noi-dung-loi", "youtube-main", failed_hash, run_at=0.0)
        queue.publish_due(time.time(), OkPlatform(), lambda _cid: None)
        queue.close()

        api = FakeApi(youtube_handler)
        code, out, err = self.run_cli(
            self.youtube_argv("--yes", "--approved-hash", self.expected_youtube_hash()),
            transport=api,
        )

        self.assertEqual(code, 0, msg=err)
        self.assertIn("state=sent", out)
        self.assertEqual([call["method"] for call in api.calls], ["POST", "PUT"])

        queue = publish_trial.OpsQueue(str(self.db))
        self.addCleanup(queue.close)
        sent_job = queue.get("noi-dung-da-gui", "youtube-main")
        self.assertIsNotNone(sent_job)
        self.assertEqual(sent_job.state, publish_trial.State.SENT)
        self.assertEqual(sent_job.remote_id, "remote-da-gui")
        failed_job = queue.get("noi-dung-loi", "youtube-main")
        self.assertIsNotNone(failed_job)
        self.assertEqual(failed_job.state, publish_trial.State.FAILED)
        ours = queue.get(self.our_youtube_content_id(), "youtube-main")
        self.assertIsNotNone(ours)
        self.assertEqual(ours.state, publish_trial.State.SENT)


if __name__ == "__main__":
    unittest.main()
