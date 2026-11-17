"""Test CLI caption + QA + đóng gói: state, symlink, quota và manifest (T034)."""
import io
import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import package  # noqa: E402
import yaml  # noqa: E402
from content.llm import QuotaExhausted  # noqa: E402
from content.package_qa import TARGET_HEIGHT, TARGET_WIDTH, VideoFacts  # noqa: E402
from content.run_package import (  # noqa: E402
    EXIT_CONFIG,
    EXIT_OK,
    EXIT_QA_FAILED,
    EXIT_QUOTA,
    EXIT_STATE,
    main,
)

CONTENT_ID = "vn-0001"
DISCLOSURE = {
    "synthetic_voice": True,
    "synthetic_images": False,
    "label": "Giọng đọc tạo bằng AI",
}


def script_doc():
    return {
        "version": 1,
        "video": {
            "id": CONTENT_ID,
            "title": "Một chuyện có thật",
            "hook": "Hóa ra lại khác.",
            "channel": "vn",
            "format": "short",
            "frame": "giai-thich",
            "unique_value": "Góc nhìn riêng",
            "ai_disclosure": dict(DISCLOSURE),
        },
        "scenes": [
            {
                "id": "s1",
                "duration_s": 5,
                "narration": "Mở đầu",
                "visual": {"type": "text_card", "description": "Thẻ chữ"},
            },
            {
                "id": "s2",
                "duration_s": 5,
                "narration": "Kết",
                "visual": {"type": "timeline_code", "description": "Timeline"},
            },
        ],
    }


def report_doc():
    return {
        "video": {"file": "video.mp4"},
        "subtitles": {"file": "captions.srt"},
        "scenes": [{"id": "s1", "duration_s": 5.0}, {"id": "s2", "duration_s": 5.0}],
        "assets": [],
        "ai_disclosure": dict(DISCLOSURE),
    }


def caption_json(x="Một đoạn ngắn cho X."):
    return json.dumps(
        {
            "youtube": {
                "title": "Tiêu đề ngắn",
                "description": "Mô tả ngắn cho video.",
                "hashtags": ["#bietthem", "#chuyenla"],
            },
            "telegram": {"text": "Một đoạn ngắn cho Telegram."},
            "x": {"text": x},
        },
        ensure_ascii=False,
    )


def srt_body(last_seconds=9):
    return (
        "1\n"
        f"00:00:00,000 --> 00:00:{last_seconds:02d},000\n"
        "Lời phụ đề.\n"
    )


class FakeClient:
    def __init__(self, *responses):
        self._responses = list(responses)
        self.requests_used = 0
        self.calls = 0

    def reply(self, messages, *, max_tokens=2000, temperature=0.0):
        self.calls += 1
        self.requests_used += 1
        item = self._responses[min(self.calls - 1, len(self._responses) - 1)]
        if isinstance(item, BaseException):
            raise item
        return item


def fake_probe(duration=10.0, width=TARGET_WIDTH, height=TARGET_HEIGHT):
    return lambda path: VideoFacts(
        duration_s=duration,
        width=width,
        height=height,
        has_video=True,
        has_audio=True,
    )


class PackageFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.client = FakeClient(caption_json())
        self.probe = fake_probe()

    def tearDown(self):
        self.tmp.cleanup()

    def make_package(self, state="script_approved", *, content_id=CONTENT_ID):
        directory = self.root / content_id
        directory.mkdir(parents=True)
        (directory / "script.yaml").write_text(
            yaml.safe_dump(script_doc(), allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (directory / "report.json").write_text(
            json.dumps(report_doc(), ensure_ascii=False), encoding="utf-8"
        )
        (directory / "video.mp4").write_bytes(b"fake-video-bytes")
        (directory / "captions.srt").write_text(srt_body(), encoding="utf-8")
        files = package.collect_file_hashes(
            self.root,
            content_id,
            ["script.yaml", "report.json", "video.mp4", "captions.srt"],
        )
        manifest = {
            "version": 1,
            "content_id": content_id,
            "channel": content_id.partition("-")[0],
            "format": "short",
            "state": state,
            "files": files,
            "ai_disclosure": dict(DISCLOSURE),
            "brand_guard": {},
            "targets": ["youtube"],
        }
        package.write_manifest(self.root, content_id, manifest)
        return directory

    def run_cli(self, *, extra=(), env=None):
        out, err = io.StringIO(), io.StringIO()
        code = main(
            [
                "--package",
                CONTENT_ID,
                "--root",
                str(self.root),
                *extra,
            ],
            environ=env if env is not None else {},
            out=out,
            err=err,
            client=self.client,
            probe=self.probe,
        )
        return code, out.getvalue(), err.getvalue()


class PromoteTest(PackageFixture):
    def test_writes_captions_and_promotes_to_packaged(self):
        self.make_package()
        code, out, err = self.run_cli()
        self.assertEqual(code, EXIT_OK, err)
        directory = self.root / CONTENT_ID
        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertEqual(manifest["state"], "packaged")
        self.assertEqual(manifest["ai_disclosure"], DISCLOSURE)
        self.assertTrue(manifest["qa"]["passed"])
        for name in ("captions/youtube.txt", "captions/telegram.txt", "captions/x.txt"):
            self.assertIn(name, manifest["files"])
            self.assertTrue((directory / name).is_file())
        self.assertEqual(
            manifest["package_hash"],
            package.package_hash_from_disk(self.root, CONTENT_ID, manifest["files"]),
        )
        self.assertIn("state=packaged", out)
        self.assertEqual(self.client.calls, 1)

    def test_json_output_reports_state_and_hash(self):
        self.make_package()
        code, out, err = self.run_cli(extra=("--json",))
        self.assertEqual(code, EXIT_OK, err)
        payload = json.loads(out)
        self.assertEqual(payload["state"], "packaged")
        self.assertTrue(payload["qa"]["ok"])
        self.assertEqual(payload["requests"]["cheap"], 1)
        self.assertTrue(payload["package_hash"].startswith("sha256:"))

    def test_voice_artifacts_are_not_declared_or_hashed(self):
        with_voice_root = pathlib.Path(self.tmp.name) / "packages-a"
        self.root = with_voice_root
        directory = self.make_package()
        for name in ("voice.request", "voice.done", "voice.failed", "voice.json"):
            (directory / name).write_text("{}", encoding="utf-8")
        (directory / "voice").mkdir()
        (directory / "voice" / "sentence-01.wav").write_bytes(b"RIFF")
        (directory / ".voice-work-123").mkdir()
        (directory / ".voice-work-123" / "sentence-01.wav").write_bytes(b"RIFF")

        code, _out, err = self.run_cli()
        self.assertEqual(code, EXIT_OK, err)
        with_voice = package.read_manifest(with_voice_root, CONTENT_ID)
        for name in with_voice["files"]:
            self.assertFalse(name.startswith(("voice", ".")), name)

        clean_root = pathlib.Path(self.tmp.name) / "packages-b"
        self.root = clean_root
        self.make_package()
        code, _out, err = self.run_cli()
        self.assertEqual(code, EXIT_OK, err)
        clean = package.read_manifest(clean_root, CONTENT_ID)

        self.assertEqual(with_voice["files"], clean["files"])
        self.assertEqual(with_voice["package_hash"], clean["package_hash"])


class StateGuardTest(PackageFixture):
    def test_draft_is_not_promoted(self):
        self.make_package(state="draft")
        code, _, err = self.run_cli()
        self.assertEqual(code, EXIT_STATE, err)
        self.assertEqual(package.read_manifest(self.root, CONTENT_ID)["state"], "draft")
        self.assertFalse((self.root / CONTENT_ID / "captions").exists())
        self.assertEqual(self.client.calls, 0)

    def test_approved_is_not_promoted(self):
        self.make_package(state="approved")
        code, _, err = self.run_cli()
        self.assertEqual(code, EXIT_STATE, err)
        self.assertEqual(package.read_manifest(self.root, CONTENT_ID)["state"], "approved")
        self.assertFalse((self.root / CONTENT_ID / "captions").exists())
        self.assertEqual(self.client.calls, 0)

    def test_packaged_is_not_reprocessed(self):
        self.make_package(state="packaged")
        code, _, err = self.run_cli()
        self.assertEqual(code, EXIT_STATE, err)
        self.assertEqual(self.client.calls, 0)

    def test_missing_manifest_is_config_error(self):
        (self.root / CONTENT_ID).mkdir(parents=True)
        code, _, err = self.run_cli()
        self.assertEqual(code, EXIT_CONFIG, err)

    def test_symlinked_package_dir_is_refused(self):
        outside = pathlib.Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "marker.txt").write_text("giữ nguyên", encoding="utf-8")
        self.root.mkdir()
        (self.root / CONTENT_ID).symlink_to(outside)
        code, _, err = self.run_cli()
        self.assertEqual(code, EXIT_CONFIG, err)
        self.assertEqual((outside / "marker.txt").read_text(encoding="utf-8"), "giữ nguyên")
        self.assertFalse((outside / "captions").exists())


class QaGateTest(PackageFixture):
    def test_qa_failure_keeps_state_and_skips_captions(self):
        self.make_package()
        self.probe = fake_probe(duration=181.0)
        code, out, err = self.run_cli()
        self.assertEqual(code, EXIT_QA_FAILED, err)
        self.assertIn("QA-DURATION", out)
        self.assertEqual(
            package.read_manifest(self.root, CONTENT_ID)["state"], "script_approved"
        )
        self.assertFalse((self.root / CONTENT_ID / "captions").exists())

    def test_quota_exhausted_keeps_state_and_writes_nothing(self):
        self.make_package()
        self.client = FakeClient(QuotaExhausted("hết hạn mức"))
        code, _, err = self.run_cli()
        self.assertEqual(code, EXIT_QUOTA, err)
        self.assertEqual(
            package.read_manifest(self.root, CONTENT_ID)["state"], "script_approved"
        )
        self.assertFalse((self.root / CONTENT_ID / "captions").exists())

    def test_symlinked_caption_file_is_refused(self):
        self.make_package()
        outside = pathlib.Path(self.tmp.name) / "outside-x.txt"
        outside.write_text("giữ nguyên", encoding="utf-8")
        captions_dir = self.root / CONTENT_ID / "captions"
        captions_dir.mkdir()
        (captions_dir / "x.txt").symlink_to(outside)
        code, _, err = self.run_cli()
        self.assertEqual(code, EXIT_CONFIG, err)
        self.assertEqual(outside.read_text(encoding="utf-8"), "giữ nguyên")
        self.assertEqual(
            package.read_manifest(self.root, CONTENT_ID)["state"], "script_approved"
        )


class ConfigTest(PackageFixture):
    def test_missing_model_config_without_injected_client(self):
        self.make_package()
        out, err = io.StringIO(), io.StringIO()
        code = main(
            ["--package", CONTENT_ID, "--root", str(self.root)],
            environ={"OPENROUTER_API_KEY": "test-key"},
            out=out,
            err=err,
            probe=self.probe,
        )
        self.assertEqual(code, EXIT_CONFIG)
        self.assertIn("MODEL_CHEAP", err.getvalue())
