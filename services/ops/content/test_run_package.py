"""Test CLI caption + QA + đóng gói: state, symlink, quota và manifest (T034)."""
import contextlib
import io
import json
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import package  # noqa: E402
import yaml  # noqa: E402
from content import frame_review  # noqa: E402
from content.llm import ModelError, QuotaExhausted  # noqa: E402
from content.package_qa import TARGET_HEIGHT, TARGET_WIDTH, VideoFacts  # noqa: E402
from content.run_package import (  # noqa: E402
    ENV_FRAME_REVIEW_ENABLED,
    EXIT_CONFIG,
    EXIT_OK,
    EXIT_QA_FAILED,
    EXIT_QUOTA,
    EXIT_STATE,
    REVIEW_STATUS_SKIPPED,
    frame_review_on,
    main,
)
from video_reviews import VideoReviewStore  # noqa: E402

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


def report_doc(audio=None):
    data = {
        "video": {"file": "video.mp4"},
        "subtitles": {"file": "captions.srt"},
        "scenes": [{"id": "s1", "duration_s": 5.0}, {"id": "s2", "duration_s": 5.0}],
        "assets": [],
        "ai_disclosure": dict(DISCLOSURE),
    }
    if audio is not None:
        data["audio"] = audio
    return data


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


def frame_review_json(score=4, issues=()):
    return json.dumps(
        {
            "scene_id": "s1",
            "frame_ts": 0.0,
            "score": score,
            "issues": list(issues),
            "suggestion": "Sửa nhẹ khung hình",
        },
        ensure_ascii=False,
    )


class FakeFrameClient:
    """Client vision giả; ghi lại mọi lời gọi và số request đã dùng."""

    def __init__(self, *replies, model="fake-vision"):
        self.model = model
        self._replies = list(replies) or [frame_review_json()]
        self.calls = 0
        self.requests_used = 0
        self.messages = []

    def reply(self, messages, **kwargs):
        self.calls += 1
        self.requests_used += 1
        self.messages.append(messages)
        item = self._replies[min(self.calls - 1, len(self._replies) - 1)]
        if isinstance(item, BaseException):
            raise item
        return item


class FakeFrameRunner:
    """ffmpeg giả: ghi một khung JPEG nhỏ vào đường dẫn đích (tham số cuối)."""

    def __init__(self):
        self.calls = 0

    def __call__(self, args, **kwargs):
        self.calls += 1
        pathlib.Path(args[-1]).write_bytes(b"\xff\xd8\xff\xe0fake-frame\xff\xd9")
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")


class PackageFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.client = FakeClient(caption_json())
        self.probe = fake_probe()

    def tearDown(self):
        self.tmp.cleanup()

    def make_package(self, state="script_approved", *, content_id=CONTENT_ID, report_data=None):
        directory = self.root / content_id
        directory.mkdir(parents=True)
        (directory / "script.yaml").write_text(
            yaml.safe_dump(script_doc(), allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (directory / "report.json").write_text(
            json.dumps(report_data or report_doc(), ensure_ascii=False), encoding="utf-8"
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

    def run_cli(self, *, extra=(), env=None, review_client=None, review_runner=None):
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
            review_client=review_client,
            review_runner=review_runner,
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

    def test_audio_credit_is_appended_to_youtube_and_telegram(self):
        entry = {
            "kind": "music",
            "file": "music/calm.ogg",
            "source": "https://commons.wikimedia.org/wiki/File:Calm",
            "license": "CC BY 4.0",
            "title": "Calm",
            "attribution": "An Artist",
        }
        effect = {
            "kind": "whoosh",
            "file": "effects/whoosh.ogg",
            "source": "https://commons.wikimedia.org/wiki/File:Whoosh",
            "license": "CC0-1.0",
            "title": "Whoosh",
            "attribution": "An Artist",
        }
        self.make_package(report_data=report_doc({"files": [entry, effect]}))

        code, _out, err = self.run_cli()

        self.assertEqual(code, EXIT_OK, err)
        directory = self.root / CONTENT_ID
        youtube = (directory / "captions" / "youtube.txt").read_text(encoding="utf-8")
        telegram = (directory / "captions" / "telegram.txt").read_text(encoding="utf-8")
        self.assertIn(
            "Music: Calm by An Artist (CC BY 4.0) "
            "https://commons.wikimedia.org/wiki/File:Calm",
            youtube,
        )
        self.assertIn(
            "Music: Calm by An Artist (CC BY 4.0) "
            "https://commons.wikimedia.org/wiki/File:Calm",
            telegram,
        )
        self.assertNotIn("Whoosh", youtube)
        self.assertNotIn("Whoosh", telegram)
        self.assertEqual(package.read_manifest(self.root, CONTENT_ID)["state"], "packaged")

    def test_oversized_credit_block_fails_qa_without_crashing(self):
        audio_files = [
            {
                "kind": "music",
                "file": f"music/track-{index}.ogg",
                "source": "https://commons.wikimedia.org/wiki/File:"
                + f"Track_{index}",
                "license": "CC BY 4.0",
                "title": f"Track {index} " + "t" * 70,
                "attribution": f"Artist {index} " + "a" * 70,
            }
            for index in range(30)
        ]
        self.make_package(report_data=report_doc({"files": audio_files}))

        code, out, err = self.run_cli()

        self.assertEqual(code, EXIT_QA_FAILED)
        self.assertIn("QA-AUDIO-CREDIT", out + err)
        self.assertEqual(
            package.read_manifest(self.root, CONTENT_ID)["state"], "script_approved"
        )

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

    def test_director_artifacts_are_not_declared_or_hashed(self):
        with_director_root = pathlib.Path(self.tmp.name) / "packages-c"
        self.root = with_director_root
        directory = self.make_package()
        for name in (
            "scene_plan.json",
            "director.json",
            "composition.pre-director.html",
            "scene_plan.pre-director.json",
            "render.request.pre-director",
        ):
            (directory / name).write_text("{}", encoding="utf-8")

        code, _out, err = self.run_cli()
        self.assertEqual(code, EXIT_OK, err)
        with_director = package.read_manifest(with_director_root, CONTENT_ID)
        for name in with_director["files"]:
            self.assertNotIn("pre-director", name)
            self.assertNotIn(name, {"scene_plan.json", "director.json"})
        self.assertEqual(
            with_director["package_hash"],
            package.package_hash_from_disk(
                with_director_root, CONTENT_ID, with_director["files"]
            ),
        )

        clean_root = pathlib.Path(self.tmp.name) / "packages-d"
        self.root = clean_root
        self.make_package()
        code, _out, err = self.run_cli()
        self.assertEqual(code, EXIT_OK, err)
        clean = package.read_manifest(clean_root, CONTENT_ID)

        self.assertEqual(with_director["files"], clean["files"])
        self.assertEqual(with_director["package_hash"], clean["package_hash"])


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


class StateReadingFrameClient(FakeFrameClient):
    """Client vision đọc trạng thái gói trên đĩa **tại lúc gọi** model."""

    def __init__(self, read_state, *replies):
        super().__init__(*replies)
        self.read_state = read_state
        self.states = []

    def reply(self, messages, **kwargs):
        self.states.append(self.read_state())
        return super().reply(messages, **kwargs)


class FrameReviewIntegrationTest(PackageFixture):
    """T063: review frame chạy SAU khi gói packaged, chỉ tư vấn, không đổi gói."""

    def review_env(self, **overrides):
        env = {
            "FRAME_REVIEW_ENABLED": "true",
            "VIDEO_REVIEW_STATE_DB": str(self.db_path()),
        }
        env.update(overrides)
        return env

    def db_path(self):
        return pathlib.Path(self.tmp.name) / "video-reviews.db"

    def db_review(self):
        """Một hàng ``video_reviews`` (mới nhất) trong DB review."""
        with contextlib.closing(sqlite3.connect(self.db_path())) as conn:
            return conn.execute(
                "SELECT status, skip_reason, frames_reviewed, frames_skipped"
                " FROM video_reviews ORDER BY id DESC LIMIT 1"
            ).fetchone()

    def db_frames(self):
        with contextlib.closing(sqlite3.connect(self.db_path())) as conn:
            return conn.execute(
                "SELECT scene_id, status, reason FROM video_frame_reviews ORDER BY id"
            ).fetchall()

    def test_disabled_runs_no_review_and_keeps_manifest_unchanged(self):
        self.make_package()
        client = FakeFrameClient()
        code, out, err = self.run_cli(
            env={"VIDEO_REVIEW_STATE_DB": str(self.db_path())},
            review_client=client,
            review_runner=FakeFrameRunner(),
        )
        self.assertEqual(code, EXIT_OK, err)
        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertNotIn("frame_review", manifest)
        self.assertEqual(client.calls, 0)
        self.assertNotIn("frame_review", out)
        self.assertFalse(self.db_path().exists())

    def test_qa_failure_skips_review(self):
        self.make_package()
        self.probe = fake_probe(duration=61.0)
        client = FakeFrameClient()
        code, out, err = self.run_cli(
            env=self.review_env(), review_client=client, review_runner=FakeFrameRunner()
        )
        self.assertEqual(code, EXIT_QA_FAILED, err)
        self.assertEqual(client.calls, 0)
        self.assertFalse(self.db_path().exists())

    def test_module_constants_and_switch_match_frame_review(self):
        self.assertEqual(ENV_FRAME_REVIEW_ENABLED, frame_review.ENV_ENABLED)
        self.assertEqual(REVIEW_STATUS_SKIPPED, frame_review.STATUS_SKIPPED)
        for value in ("", "0", "false", "no", "off", None):
            env = {} if value is None else {ENV_FRAME_REVIEW_ENABLED: value}
            self.assertFalse(frame_review_on(env), value)
            self.assertEqual(frame_review_on(env), frame_review.frame_review_enabled(env))
        for value in ("1", "true", "YES", " on "):
            env = {ENV_FRAME_REVIEW_ENABLED: value}
            self.assertTrue(frame_review_on(env), value)
            self.assertEqual(frame_review_on(env), frame_review.frame_review_enabled(env))

    def test_disabled_packaging_does_not_import_the_review_modules(self):
        # Thiếu hẳn hai module review vẫn phải đóng gói được khi công tắc tắt.
        self.make_package()
        broken = {"content.frame_review": None, "video_reviews": None}
        with mock.patch.dict(sys.modules, broken):
            code, _out, err = self.run_cli(env={}, review_runner=FakeFrameRunner())
        self.assertEqual(code, EXIT_OK, err)
        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertEqual(manifest["state"], "packaged")
        self.assertNotIn("frame_review", manifest)

    def test_enabled_with_a_broken_import_still_packages(self):
        self.make_package()
        broken = {"content.frame_review": None, "video_reviews": None}
        with mock.patch.dict(sys.modules, broken):
            code, out, err = self.run_cli(
                extra=("--json",), env=self.review_env(), review_runner=FakeFrameRunner()
            )
        self.assertEqual(code, EXIT_OK, err)
        payload = json.loads(out)
        self.assertEqual(payload["state"], "packaged")
        self.assertEqual(payload["frame_review"]["status"], "review_skipped")
        self.assertEqual(payload["frame_review"]["reason"], "import")
        self.assertFalse(payload["frame_review"]["saved"])
        self.assertEqual(package.read_manifest(self.root, CONTENT_ID)["state"], "packaged")

    def test_review_runs_only_after_the_package_is_packaged(self):
        self.make_package()
        client = StateReadingFrameClient(
            lambda: package.read_manifest(self.root, CONTENT_ID)["state"]
        )
        code, _out, err = self.run_cli(
            env=self.review_env(), review_client=client, review_runner=FakeFrameRunner()
        )
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(client.states, ["packaged"] * 6)

    def test_llm_down_still_packages_with_review_skipped(self):
        self.make_package()
        client = FakeFrameClient(ModelError("lỗi mạng khi gọi OpenCode Go"))
        code, out, err = self.run_cli(
            extra=("--json",),
            env=self.review_env(),
            review_client=client,
            review_runner=FakeFrameRunner(),
        )
        self.assertEqual(code, EXIT_OK, err)
        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertEqual(manifest["state"], "packaged")
        self.assertNotIn("frame_review", manifest)
        section = json.loads(out)["frame_review"]
        self.assertEqual(section["status"], "review_skipped")
        self.assertEqual(section["frames_reviewed"], 0)
        self.assertEqual(section["frames_skipped"], 6)
        self.assertIsNone(section["avg_score"])
        self.assertTrue(section["saved"])
        self.assertEqual(
            self.db_review(), ("review_skipped", None, 0, 6)
        )
        # Không dừng cả lượt: cả 6 frame đều được thử và mang lý do riêng.
        self.assertEqual(client.calls, 6)
        self.assertEqual(
            [(row[1], row[2]) for row in self.db_frames()],
            [("unreviewed", "model_error")] * 6,
        )

    def test_quota_stops_the_run_and_records_the_skip_reason(self):
        self.make_package()
        client = FakeFrameClient(QuotaExhausted("hết hạn mức"))
        code, out, err = self.run_cli(
            extra=("--json",),
            env=self.review_env(),
            review_client=client,
            review_runner=FakeFrameRunner(),
        )
        self.assertEqual(code, EXIT_OK, err)
        section = json.loads(out)["frame_review"]
        self.assertEqual(section["status"], "review_skipped")
        self.assertEqual(section["reason"], "quota")
        self.assertEqual(self.db_review(), ("review_skipped", "quota", 0, 6))
        # Frame đầu tiên mang lý do quota; không frame nào khác được thử.
        self.assertEqual(self.db_frames(), [("s1", "unreviewed", "quota")])
        self.assertEqual(client.calls, 1)

    def test_review_is_summarised_in_json_but_not_in_the_manifest(self):
        self.make_package()
        client = FakeFrameClient(frame_review_json(score=2, issues=("text_overflow",)))
        runner = FakeFrameRunner()
        code, out, err = self.run_cli(
            extra=("--json",),
            env=self.review_env(),
            review_client=client,
            review_runner=runner,
        )
        self.assertEqual(code, EXIT_OK, err)
        payload = json.loads(out)
        section = payload["frame_review"]
        self.assertEqual(section["status"], "reviewed")
        self.assertEqual(section["model"], "fake-vision")
        self.assertEqual(section["frames_reviewed"], 6)
        self.assertEqual(section["frames_skipped"], 0)
        self.assertEqual(section["scenes_total"], 2)
        self.assertEqual(section["scenes_covered"], 2)
        self.assertEqual(section["avg_score"], 2.0)
        self.assertEqual(len(section["low_score_scenes"]), 2)
        self.assertTrue(section["saved"])
        self.assertEqual(payload["requests"]["frame-review"], 6)
        self.assertEqual(runner.calls, 6)
        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertNotIn("frame_review", manifest)
        self.assertEqual(
            manifest["package_hash"],
            package.package_hash_from_disk(self.root, CONTENT_ID, manifest["files"]),
        )
        self.assertEqual(self.db_review(), ("reviewed", None, 6, 0))
        store = VideoReviewStore(str(self.db_path()))
        try:
            stats = store.recent_issue_stats("youtube", 7, 5)
        finally:
            store.close()
        self.assertEqual(
            [(item["label"], item["count"]) for item in stats["issues"]],
            [("text_overflow", 6)],
        )
        self.assertEqual(stats["frames"], 6)

    def test_store_failure_shows_saved_false_and_still_packages(self):
        self.make_package()
        blocked = pathlib.Path(self.tmp.name) / "blocked"
        blocked.write_text("không phải thư mục", encoding="utf-8")
        client = FakeFrameClient(frame_review_json(score=5))
        code, out, err = self.run_cli(
            env=self.review_env(
                VIDEO_REVIEW_STATE_DB=str(blocked / "video-reviews.db")
            ),
            review_client=client,
            review_runner=FakeFrameRunner(),
        )
        self.assertEqual(code, EXIT_OK, err)
        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertEqual(manifest["state"], "packaged")
        self.assertNotIn("frame_review", manifest)
        self.assertIn("saved: false", out)
        self.assertIn("saved: false", err)
        self.assertEqual(client.calls, 6)

    def test_text_output_reports_frame_and_scene_coverage(self):
        self.make_package()
        client = FakeFrameClient(frame_review_json(score=4))
        code, out, err = self.run_cli(
            env=self.review_env(), review_client=client, review_runner=FakeFrameRunner()
        )
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Review frame: 6/6 frame, 2/2 cảnh", out)
        self.assertIn("saved: true", out)

    def test_a_review_crash_still_packages_and_reports_skipped(self):
        self.make_package()
        with mock.patch(
            "content.frame_review.review_video", side_effect=RuntimeError("boom")
        ):
            code, out, err = self.run_cli(
                extra=("--json",),
                env=self.review_env(),
                review_runner=FakeFrameRunner(),
            )
        self.assertEqual(code, EXIT_OK, err)
        payload = json.loads(out)
        self.assertEqual(payload["state"], "packaged")
        self.assertEqual(payload["frame_review"]["status"], "review_skipped")
        self.assertEqual(payload["frame_review"]["reason"], "internal")
        self.assertFalse(payload["frame_review"]["saved"])
        self.assertIn("saved: false", err)
        self.assertEqual(package.read_manifest(self.root, CONTENT_ID)["state"], "packaged")

    def test_stored_prompt_version_is_the_module_constant(self):
        self.make_package()
        code, _out, err = self.run_cli(
            env=self.review_env(),
            review_client=FakeFrameClient(),
            review_runner=FakeFrameRunner(),
        )
        self.assertEqual(code, EXIT_OK, err)
        with contextlib.closing(sqlite3.connect(self.db_path())) as conn:
            stored = conn.execute("SELECT prompt_version FROM video_reviews").fetchone()[0]
        self.assertEqual(stored, frame_review.PROMPT_VERSION)

    def test_channel_is_stored_from_content_id(self):
        self.make_package()
        code, _out, err = self.run_cli(
            env=self.review_env(),
            review_client=FakeFrameClient(),
            review_runner=FakeFrameRunner(),
        )
        self.assertEqual(code, EXIT_OK, err)
        with contextlib.closing(sqlite3.connect(self.db_path())) as conn:
            row = conn.execute(
                "SELECT content_id, channel FROM video_reviews"
            ).fetchone()
        self.assertEqual(row, (CONTENT_ID, CONTENT_ID.partition("-")[0]))


if __name__ == "__main__":
    unittest.main()
