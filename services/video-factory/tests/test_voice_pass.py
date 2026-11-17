"""Test lượt giọng: lưu giọng đo thật, lượt dựng dùng lại giọng đã lưu, chặn giọng cũ/quá dài."""
import json
import os
import pathlib
import tempfile
import types
import unittest

from tests import support

import protocol
import scene_gate
import worker as worker_module

NOW = "2026-11-14T00:00:00+00:00"


class NoTTS:
    """TTS không được phép chạy: lượt dựng phải dùng giọng đã lưu."""

    name = "must-not-run"

    def tts(self, text, voice):  # noqa: ANN001
        raise AssertionError(f"lượt dựng không được tạo giọng mới: {text!r}")


def voice_script(**durations: float) -> dict:
    """Bản kịch bản mà TTS giả đọc theo: thời lượng giọng thật của từng cảnh."""
    script = json.loads(json.dumps(support.script_doc()))
    for scene in script["scenes"]:
        if scene["id"] in durations:
            scene["duration_s"] = durations[scene["id"]]
    return script


def write_voice_request(directory: pathlib.Path, voice: str = "test-voice") -> None:
    path = protocol.atomic_write_json(
        directory / protocol.VOICE_REQUEST_NAME,
        {"version": protocol.REQUEST_VERSION, "content_id": directory.name, "script": protocol.SCRIPT_NAME, "voice": voice},
    )
    # Yêu cầu mới phải mới hơn voice.done cũ (cùng quy tắc mtime với yêu cầu dựng); test chạy
    # nhanh có thể ghi cả hai trong cùng một tick đồng hồ.
    done = directory / protocol.VOICE_DONE_NAME
    if done.exists():
        later = done.stat().st_mtime + 1
        os.utime(path, (later, later))


def write_render_request(directory: pathlib.Path, durations: dict, voice: str = "test-voice") -> None:
    (directory / protocol.COMPOSITION_NAME).write_text(
        support.composition(list(durations.items())), encoding="utf-8"
    )
    protocol.atomic_write_json(
        directory / protocol.REQUEST_NAME,
        {
            "version": protocol.REQUEST_VERSION,
            "content_id": directory.name,
            "composition": protocol.COMPOSITION_NAME,
            "script": protocol.SCRIPT_NAME,
            "voice": voice,
            "scene_durations": durations,
        },
    )


class VoicePassTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()
        self.directory = support.make_package(self.root)
        # Gói bắt đầu ở lượt giọng: chưa có yêu cầu dựng.
        (self.directory / protocol.REQUEST_NAME).unlink()

    def tearDown(self):
        self.tmp.cleanup()

    def worker(self, tts, renderer=None):
        return worker_module.RenderWorker(
            self.root,
            tts=tts,
            renderer=renderer or support.FakeRenderer(),
            scene_script=scene_gate.load_scene_script(),
            now=lambda: NOW,
        )

    def run_voice_pass(self, script: dict) -> worker_module.RenderOutcome:
        write_voice_request(self.directory)
        tts = support.RecordingTTS(script, self.directory / "tts")
        return self.worker(tts).run_once()

    def manifest(self) -> dict:
        return json.loads((self.directory / protocol.VOICE_MANIFEST_NAME).read_text(encoding="utf-8"))

    def test_voice_pass_saves_measured_voice_without_rendering(self):
        renderer = support.FakeRenderer()
        write_voice_request(self.directory)
        tts = support.RecordingTTS(voice_script(s1=6.0), self.directory / "tts")
        outcome = self.worker(tts, renderer).run_once()

        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(outcome.reason, "voice_done")
        self.assertEqual(renderer.calls, [])
        manifest = self.manifest()
        self.assertAlmostEqual(manifest["scene_durations"]["s1"], 6.0, places=3)
        self.assertAlmostEqual(manifest["scene_durations"]["s2"], 5.0, places=3)
        self.assertEqual(manifest["voice"], "test-voice")
        self.assertEqual(
            manifest["script_hash"], worker_module._digest(self.directory / protocol.SCRIPT_NAME)
        )
        for item in manifest["sentences"]:
            self.assertTrue((self.directory / protocol.VOICE_DIR_NAME / item["file"]).is_file())
        self.assertTrue((self.directory / protocol.VOICE_DONE_NAME).is_file())
        self.assertFalse((self.directory / protocol.VOICE_FAILED_NAME).exists())
        self.assertFalse(protocol.voice_request_is_pending(self.directory))

    def test_render_reuses_saved_voice_without_tts(self):
        self.assertTrue(self.run_voice_pass(voice_script(s1=6.0)).ok)
        write_render_request(self.directory, self.manifest()["scene_durations"])
        renderer = support.FakeRenderer()

        outcome = self.worker(NoTTS(), renderer).run_once()

        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(len(renderer.calls), 1)
        report = json.loads((self.directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        first = next(scene for scene in report["scenes"] if scene["id"] == "s1")
        self.assertAlmostEqual(first["duration_s"], 6.0, places=3)
        self.assertAlmostEqual(first["drift_s"], 2.0, places=3)
        # Giọng đã lưu vẫn còn sau khi dựng.
        for item in self.manifest()["sentences"]:
            self.assertTrue((self.directory / protocol.VOICE_DIR_NAME / item["file"]).is_file())

    def test_changed_script_makes_saved_voice_stale(self):
        self.assertTrue(self.run_voice_pass(voice_script()).ok)
        durations = self.manifest()["scene_durations"]
        script_path = self.directory / protocol.SCRIPT_NAME
        script_path.write_text(script_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        write_render_request(self.directory, durations)
        renderer = support.FakeRenderer()

        outcome = self.worker(NoTTS(), renderer).run_once()

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "voice_stale")
        self.assertEqual(renderer.calls, [])
        failed = json.loads((self.directory / protocol.FAILED_NAME).read_text(encoding="utf-8"))
        self.assertEqual(failed["reason"], "voice_stale")

    def test_other_voice_makes_saved_voice_stale(self):
        self.assertTrue(self.run_voice_pass(voice_script()).ok)
        write_render_request(self.directory, self.manifest()["scene_durations"], voice="other-voice")

        outcome = self.worker(NoTTS()).run_once()

        self.assertEqual(outcome.reason, "voice_stale")

    def test_missing_voice_file_is_stale(self):
        self.assertTrue(self.run_voice_pass(voice_script()).ok)
        first = self.manifest()["sentences"][0]["file"]
        (self.directory / protocol.VOICE_DIR_NAME / first).unlink()
        write_render_request(self.directory, self.manifest()["scene_durations"])

        outcome = self.worker(NoTTS()).run_once()

        self.assertEqual(outcome.reason, "voice_stale")

    def test_voice_under_three_minute_limit_passes_voice_pass(self):
        outcome = self.run_voice_pass(voice_script(s1=80.0, s2=60.0, s3=30.0))

        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(outcome.reason, "voice_done")
        self.assertAlmostEqual(
            sum(self.manifest()["scene_durations"].values()), 170.0, places=3
        )

    def test_voice_over_format_limit_fails_voice_pass(self):
        # Kế hoạch 13 giây qua cổng, nhưng giọng thật 181 giây vượt giới hạn short 180 giây.
        outcome = self.run_voice_pass(voice_script(s1=80.0, s2=61.0, s3=40.0))

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "too_long")
        failed = json.loads((self.directory / protocol.VOICE_FAILED_NAME).read_text(encoding="utf-8"))
        self.assertEqual(failed["reason"], "too_long")
        self.assertAlmostEqual(failed["total_s"], 181.0, places=3)
        self.assertAlmostEqual(failed["limit_s"], 180.0, places=3)
        self.assertFalse((self.directory / protocol.VOICE_MANIFEST_NAME).exists())
        self.assertFalse((self.directory / protocol.VOICE_DIR_NAME).exists())

    def test_missing_length_limit_fails_closed(self):
        real = scene_gate.load_scene_script()
        attrs = {
            name: getattr(real, name)
            for name in dir(real)
            if not name.startswith("__")
        }
        attrs.pop("max_total_seconds", None)
        write_voice_request(self.directory)
        tts = support.RecordingTTS(voice_script(), self.directory / "tts")
        worker = worker_module.RenderWorker(
            self.root,
            tts=tts,
            renderer=support.FakeRenderer(),
            scene_script=types.SimpleNamespace(**attrs),
            now=lambda: NOW,
        )

        outcome = worker.run_once()

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "worker_error")
        failed = json.loads(
            (self.directory / protocol.VOICE_FAILED_NAME).read_text(encoding="utf-8")
        )
        self.assertEqual(failed["reason"], "worker_error")
        self.assertIn(
            "max_total_seconds", json.dumps(failed["errors"], ensure_ascii=False)
        )

    def test_new_voice_pass_replaces_old_voice(self):
        self.assertTrue(self.run_voice_pass(voice_script(s1=6.0)).ok)
        self.assertTrue(self.run_voice_pass(voice_script(s1=5.0)).ok)

        self.assertAlmostEqual(self.manifest()["scene_durations"]["s1"], 5.0, places=3)
        files = sorted(path.name for path in (self.directory / protocol.VOICE_DIR_NAME).iterdir())
        self.assertEqual(files, sorted(item["file"] for item in self.manifest()["sentences"]))

    def test_voice_request_runs_before_render_request(self):
        write_render_request(self.directory, support.planned_durations(support.script_doc()))
        write_voice_request(self.directory)
        tts = support.RecordingTTS(voice_script(), self.directory / "tts")

        outcome = self.worker(tts).run_once()

        self.assertEqual(outcome.reason, "voice_done")
        self.assertTrue(protocol.request_is_pending(self.directory))


if __name__ == "__main__":
    unittest.main()
