"""Test worker với nhạc nền và hiệu ứng: trộn, dự phòng khi thiếu thư viện, report.

Mixer được inject nên test không cần ffmpeg; thư viện âm thanh dựng trong tempdir.
"""
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from tests import support

import audio
import protocol
import scene_gate
import static_check  # noqa: F401  (import để worker nạp được module)
import worker as worker_module


class FakeMixer:
    name = "fake-mixer"

    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[dict[str, object]] = []
        self.fail = fail

    def mix(self, voice, plan, out, total_s) -> None:  # noqa: ANN001
        self.calls.append(
            {"voice": str(voice), "out": str(out), "plan": plan, "total_s": total_s}
        )
        if self.fail:
            raise audio.AudioError("fake mixer lỗi có chủ đích")
        pathlib.Path(out).write_bytes(b"RIFF-FAKE")


def write_wav(path: pathlib.Path) -> pathlib.Path:
    return support.write_silent_wav(path)


def make_audio_library(root: pathlib.Path) -> pathlib.Path:
    entries = [
        {"file": "music/calm.mp3", "kind": "music", "mood": ["calm"], "tags": ["story"],
         "source": "https://example.org/music", "license": "Pixabay License"},
    ]
    for role in ("whoosh", "pop", "hit"):
        entries.append(
            {"file": f"sfx/{role}.wav", "kind": "sfx", "tags": [role],
             "source": "https://example.org/sfx", "license": "CC0"}
        )
    root.mkdir(parents=True, exist_ok=True)
    for item in entries:
        write_wav(root / item["file"])
    (root / audio.MANIFEST_NAME).write_text(
        json.dumps({"version": 1, "files": entries}), encoding="utf-8"
    )
    return root


def load_scene_script():
    return scene_gate.load_scene_script()


def run_worker(root, directory, *, mixer=None, env=None):
    tts = support.RecordingTTS(support.script_doc(), directory / "tts")
    renderer = support.FakeRenderer()
    instance = worker_module.RenderWorker(
        root,
        tts=tts,
        renderer=renderer,
        scene_script=load_scene_script(),
        audio=mixer if mixer is not None else FakeMixer(),
        now=lambda: "2026-11-11T00:00:00+00:00",
    )
    environment = {"VIDEO_FACTORY_AUDIO_LIBRARY": ""}
    environment.update(env or {})
    with mock.patch.dict(os.environ, environment):
        outcome = instance.run_once()
    return instance, renderer, outcome


class WorkerAudioTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_renderer_receives_the_mixed_track_and_report_lists_licenses(self):
        directory = support.make_package(self.root)
        library = make_audio_library(pathlib.Path(self.tmp.name) / "audio")
        mixer = FakeMixer()
        _, renderer, outcome = run_worker(
            self.root, directory, mixer=mixer,
            env={"VIDEO_FACTORY_AUDIO_LIBRARY": str(library)},
        )

        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(len(mixer.calls), 1)
        call = mixer.calls[0]
        self.assertEqual(pathlib.Path(call["voice"]).name, "narration.wav")
        self.assertEqual(pathlib.Path(call["out"]).name, "narration-mix.wav")
        self.assertEqual(len(renderer.calls), 1)
        self.assertEqual(pathlib.Path(renderer.calls[0]["audio"]).name, "narration-mix.wav")

        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertTrue(report["audio"]["mixed"])
        self.assertEqual(report["audio"]["status"], "ready")
        self.assertEqual(report["audio"]["music"]["source"], "https://example.org/music")
        self.assertEqual(report["audio"]["music"]["license"], "Pixabay License")
        self.assertEqual(len(report["audio"]["sfx"]), 3)
        for item in report["audio"]["sfx"]:
            self.assertEqual(item["license"], "CC0")
            self.assertIn("scene_id", item)
        self.assertEqual(report["audio"]["target_lufs"], audio.TARGET_LUFS)

    def test_missing_library_renders_as_before_with_a_warning(self):
        directory = support.make_package(self.root)
        mixer = FakeMixer()
        _, renderer, outcome = run_worker(
            self.root, directory, mixer=mixer,
            env={"VIDEO_FACTORY_AUDIO_LIBRARY": str(pathlib.Path(self.tmp.name) / "missing")},
        )

        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(mixer.calls, [])
        self.assertEqual(pathlib.Path(renderer.calls[0]["audio"]).name, "narration.wav")
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertFalse(report["audio"]["mixed"])
        self.assertEqual(report["audio"]["status"], "missing")
        self.assertTrue(report["audio"]["warnings"])

    def test_disabled_library_keeps_the_voice_track_untouched(self):
        directory = support.make_package(self.root)
        mixer = FakeMixer()
        _, renderer, outcome = run_worker(self.root, directory, mixer=mixer)

        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(mixer.calls, [])
        self.assertEqual(pathlib.Path(renderer.calls[0]["audio"]).name, "narration.wav")
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertFalse(report["audio"]["mixed"])
        self.assertEqual(report["audio"]["status"], "disabled")

    def test_mix_failure_falls_back_to_voice_and_still_finishes(self):
        directory = support.make_package(self.root)
        library = make_audio_library(pathlib.Path(self.tmp.name) / "audio")
        _, renderer, outcome = run_worker(
            self.root, directory, mixer=FakeMixer(fail=True),
            env={"VIDEO_FACTORY_AUDIO_LIBRARY": str(library)},
        )

        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(pathlib.Path(renderer.calls[0]["audio"]).name, "narration.wav")
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertFalse(report["audio"]["mixed"])
        self.assertEqual(report["audio"]["status"], "mix_failed")
        self.assertTrue(report["audio"]["warnings"])

    def test_empty_library_renders_as_before(self):
        directory = support.make_package(self.root)
        library = pathlib.Path(self.tmp.name) / "audio"
        library.mkdir()
        (library / audio.MANIFEST_NAME).write_text(
            json.dumps({"version": 1, "files": []}), encoding="utf-8"
        )
        mixer = FakeMixer()
        _, renderer, outcome = run_worker(
            self.root, directory, mixer=mixer,
            env={"VIDEO_FACTORY_AUDIO_LIBRARY": str(library)},
        )

        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(mixer.calls, [])
        self.assertEqual(pathlib.Path(renderer.calls[0]["audio"]).name, "narration.wav")
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertFalse(report["audio"]["mixed"])
        self.assertEqual(report["audio"]["status"], "empty")


if __name__ == "__main__":
    unittest.main()
