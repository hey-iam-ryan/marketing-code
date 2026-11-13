"""Test bộ POC giọng đọc bằng engine giả: không mạng, không model, không tải gì."""
from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import types
import unittest
import wave
from unittest import mock

from tests import support  # noqa: F401  (thêm services/video-factory vào sys.path)

import voice_poc
from tts import SilentTTS, TTSError, TTSResult, TTSUnavailableError


def write_wav(path: pathlib.Path, seconds: float, rate: int = 24_000) -> pathlib.Path:
    frames = max(1, int(round(seconds * rate)))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * frames)
    return path


class MissingEngine:
    name = "broken"

    def check_available(self) -> None:
        raise TTSUnavailableError("thiếu model VieNeu giả lập")

    def tts(self, text: str, voice: str) -> TTSResult:  # pragma: no cover - không được gọi
        raise AssertionError("không được gọi tts khi engine thiếu")


class LyingEngine:
    """Trả duration sai để chứng minh runner đo WAV thật."""

    name = "lying"

    def __init__(self, out_dir: pathlib.Path) -> None:
        self.out_dir = out_dir
        self.counter = 0

    def tts(self, text: str, voice: str) -> TTSResult:
        self.counter += 1
        path = write_wav(self.out_dir / f"lying-{self.counter}.wav", 1.0)
        return TTSResult(path=path, duration=999.0)


class FakeVieneuNoThreads:
    """Giả lập SDK không có tham số threads."""

    calls: list[dict[str, object]] = []
    infer_calls: list[dict[str, object]] = []

    def __init__(self, backend=None, backbone_repo=None) -> None:
        type(self).calls.append({"backend": backend, "backbone_repo": backbone_repo})

    def infer(self, text, voice=None):  # noqa: ANN001 - giả lập SDK
        type(self).infer_calls.append({"text": text, "voice": voice})
        return b"fake-audio"

    def save(self, audio, path) -> None:  # noqa: ANN001 - giả lập SDK
        write_wav(pathlib.Path(path), 0.1)

    def close(self) -> None:
        pass


class FakeVieneuWithThreads(FakeVieneuNoThreads):
    """Giả lập SDK có tham số threads."""

    def __init__(self, backend=None, backbone_repo=None, threads=None) -> None:
        super().__init__(backend=backend, backbone_repo=backbone_repo)
        type(self).calls[-1]["threads"] = threads


class FakeVieneuNeedsVoice(FakeVieneuNoThreads):
    """Giả lập SDK đòi giọng preset khi không truyền voice."""

    infer_calls: list[dict[str, object]] = []

    def infer(self, text, voice=None):  # noqa: ANN001 - giả lập SDK
        if not voice:
            raise ValueError("preset voice is required; provide a voice")
        return super().infer(text, voice=voice)


class FakeVieneuRejectsThreads(FakeVieneuNoThreads):
    """Giả lập SDK có **kwargs nhưng vẫn từ chối threads."""

    calls: list[dict[str, object]] = []

    def __init__(self, backend=None, backbone_repo=None, **kwargs) -> None:
        if "threads" in kwargs:
            type(self).calls.append({"threads": kwargs["threads"]})
            raise TypeError("unexpected keyword argument 'threads'")
        super().__init__(backend=backend, backbone_repo=backbone_repo)


def vieneu_module(cls):
    module = types.ModuleType("vieneu")
    module.Vieneu = cls
    return module


class WeirdSkipEngine:
    name = "weird"

    def check_available(self) -> None:
        raise voice_poc.EngineSkipped("lý do | có\nxuống dòng")

    def tts(self, text: str, voice: str) -> TTSResult:  # pragma: no cover - không được gọi
        raise AssertionError("không được gọi tts khi engine bị bỏ qua")


class VoicePocTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.out = pathlib.Path(self.tmp.name) / "out"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_sample_text_is_split_like_pipeline(self) -> None:
        sentences = voice_poc.split_sample_sentences()
        self.assertGreaterEqual(len(sentences), 10)
        self.assertEqual(len(sentences), len(voice_poc.SAMPLE_TEXT.splitlines()))
        for sentence in sentences:
            self.assertTrue(sentence.strip())
            self.assertIn(sentence[-1], ".!?…")
            self.assertLessEqual(len(sentence.split()), 16)
        self.assertIn("Chuyện là thế này", voice_poc.SAMPLE_TEXT)
        self.assertIn("Hóa ra", voice_poc.SAMPLE_TEXT)
        self.assertGreaterEqual(voice_poc.estimate_sample_seconds(), 45)
        self.assertLessEqual(voice_poc.estimate_sample_seconds(), 60)

    def test_report_has_required_fields_and_real_durations(self) -> None:
        engine = SilentTTS(self.out / "raw", seconds_per_char=0.05, min_seconds=0.2)
        report = voice_poc.compare_engines(
            [("fake", engine)],
            self.out,
            sample_text="Một câu ngắn. Một câu dài hơn một chút.",
        )

        data = json.loads((self.out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertTrue(data["generated_at"])
        self.assertEqual(data["sample"]["sentences"], ["Một câu ngắn.", "Một câu dài hơn một chút."])
        self.assertIn("cpu_count", data["host"])
        self.assertIn("disk_free_gb", data["host"])
        self.assertEqual(data["engines"][0]["name"], "fake")
        self.assertEqual(data["engines"][0]["status"], "ok")
        self.assertEqual(len(data["engines"][0]["durations_s"]), 2)
        self.assertAlmostEqual(
            data["engines"][0]["audio_s"],
            sum(data["engines"][0]["durations_s"]),
            places=3,
        )
        self.assertGreater(data["engines"][0]["rtf"], 0)
        self.assertGreater(data["engines"][0]["peak_rss_mb"], 0)
        self.assertEqual(
            data["engines"][0]["files"],
            ["fake/sentence-01.wav", "fake/sentence-02.wav", "fake/full.wav"],
        )
        self.assertEqual(data["engines"][0], report["engines"][0])

        first = self.out / "fake" / "sentence-01.wav"
        self.assertTrue(first.is_file())
        self.assertAlmostEqual(
            voice_poc.wav_duration(first),
            data["engines"][0]["durations_s"][0],
            places=3,
        )
        markdown = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("POC giọng đọc", markdown)
        self.assertIn("RTF", markdown)

    def test_runner_measures_wav_instead_of_trusting_engine_duration(self) -> None:
        report = voice_poc.compare_engines(
            [("lying", LyingEngine(self.out / "raw"))],
            self.out,
            sample_text="Chỉ một câu.",
        )
        engine = report["engines"][0]
        self.assertAlmostEqual(engine["durations_s"][0], 1.0, places=3)
        self.assertAlmostEqual(engine["audio_s"], 1.0, places=3)
        self.assertAlmostEqual(engine["duration_mismatch_s"], 998.0, places=3)

    def test_missing_engine_exits_non_zero_with_report(self) -> None:
        factories = {"broken": lambda run_dir, options: MissingEngine()}
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = voice_poc.main(
                ["--engines", "broken", "--out", str(self.out)],
                factories=factories,
            )
        self.assertNotEqual(code, 0)
        output = stdout.getvalue() + stderr.getvalue()
        self.assertIn("thiếu model VieNeu giả lập", output)
        report = json.loads((self.out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["engines"][0]["status"], "failed")
        self.assertTrue(report["engines"][0]["reason"])

    def test_recorded_engine_reads_wavs_in_order(self) -> None:
        recorded = pathlib.Path(self.tmp.name) / "recorded"
        write_wav(recorded / "01.wav", 0.5)
        write_wav(recorded / "02.wav", 0.25)
        engine = voice_poc.RecordedEngine(recorded)
        first = engine.tts("Câu một.", "")
        second = engine.tts("Câu hai.", "")
        self.assertAlmostEqual(first.duration, 0.5, places=3)
        self.assertAlmostEqual(second.duration, 0.25, places=3)
        with self.assertRaises(TTSError):
            engine.tts("Câu ba.", "")

    def test_recorded_without_files_is_skipped_not_fatal(self) -> None:
        recorded = pathlib.Path(self.tmp.name) / "empty"
        recorded.mkdir()
        engine = voice_poc.RecordedEngine(recorded)
        fake = SilentTTS(self.out / "raw")
        report = voice_poc.compare_engines(
            [("fake", fake), ("recorded", engine)],
            self.out,
            sample_text="Một câu.",
        )
        statuses = {item["name"]: item["status"] for item in report["engines"]}
        self.assertEqual(statuses, {"fake": "ok", "recorded": "skipped"})
        skipped = next(item for item in report["engines"] if item["name"] == "recorded")
        self.assertIn("không có file WAV", skipped["reason"])

    def test_kokoro_is_skipped_with_vietnamese_note(self) -> None:
        kokoro = voice_poc.KokoroEngine(self.out / "raw")
        fake = SilentTTS(self.out / "raw-fake")
        report = voice_poc.compare_engines(
            [("fake", fake), ("kokoro", kokoro)],
            self.out,
            sample_text="Một câu.",
        )
        skipped = next(item for item in report["engines"] if item["name"] == "kokoro")
        self.assertEqual(skipped["status"], "skipped")
        self.assertIn("không hỗ trợ tiếng Việt chính thức", skipped["reason"])

    def test_output_inside_repo_is_rejected(self) -> None:
        with self.assertRaises(voice_poc.UnsafeOutputError):
            voice_poc.ensure_outside_repo(support.REPO_ROOT / "services" / "video-factory" / "poc-out")
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = voice_poc.main(
                ["--engines", "fake", "--out", str(support.REPO_ROOT / "poc-out")]
            )
        self.assertEqual(code, 2)
        self.assertIn("trong repo", stdout.getvalue() + stderr.getvalue())

    def test_default_out_dir_is_under_packages_root(self) -> None:
        packages = pathlib.Path(self.tmp.name) / "packages"
        with mock.patch.dict(os.environ, {"PACKAGES_ROOT": str(packages)}):
            out = voice_poc.default_out_dir()
        self.assertEqual(out, packages / "voice-poc")
        self.assertNotIn(support.REPO_ROOT, out.parents)

    def test_vieneu_default_lets_sdk_choose_v3_turbo(self) -> None:
        FakeVieneuNoThreads.calls.clear()
        with mock.patch.dict(sys.modules, {"vieneu": vieneu_module(FakeVieneuNoThreads)}):
            engine = voice_poc.VieNeuEngine(self.out / "raw")
            result = engine.tts("Một câu.", "")
        self.assertEqual(FakeVieneuNoThreads.calls[0]["backend"], "onnx")
        self.assertIsNone(FakeVieneuNoThreads.calls[0]["backbone_repo"])
        self.assertAlmostEqual(result.duration, 0.1, places=3)

    def test_vieneu_passes_model_id_only_when_given(self) -> None:
        FakeVieneuNoThreads.calls.clear()
        with mock.patch.dict(sys.modules, {"vieneu": vieneu_module(FakeVieneuNoThreads)}):
            engine = voice_poc.VieNeuEngine(
                self.out / "raw", model_id="vi-du/model-v3-turbo"
            )
            engine.tts("Một câu.", "")
        self.assertEqual(
            FakeVieneuNoThreads.calls[0]["backbone_repo"], "vi-du/model-v3-turbo"
        )

    def test_vieneu_passes_threads_only_if_sdk_accepts_it(self) -> None:
        FakeVieneuWithThreads.calls.clear()
        with mock.patch.dict(sys.modules, {"vieneu": vieneu_module(FakeVieneuWithThreads)}):
            engine = voice_poc.VieNeuEngine(self.out / "raw", threads=3)
            engine.tts("Một câu.", "")
        self.assertEqual(FakeVieneuWithThreads.calls[0]["threads"], 3)
        self.assertTrue(engine.threads_passed)

        FakeVieneuNoThreads.calls.clear()
        with mock.patch.dict(sys.modules, {"vieneu": vieneu_module(FakeVieneuNoThreads)}):
            engine = voice_poc.VieNeuEngine(self.out / "raw", threads=3)
            engine.tts("Một câu.", "")
        self.assertNotIn("threads", FakeVieneuNoThreads.calls[0])
        self.assertFalse(engine.threads_passed)

    def test_vieneu_retries_without_threads_if_sdk_rejects_kwarg(self) -> None:
        FakeVieneuRejectsThreads.calls.clear()
        with mock.patch.dict(
            sys.modules, {"vieneu": vieneu_module(FakeVieneuRejectsThreads)}
        ):
            engine = voice_poc.VieNeuEngine(self.out / "raw", threads=3)
            engine.tts("Một câu.", "")
        self.assertEqual(len(FakeVieneuRejectsThreads.calls), 2)
        self.assertFalse(engine.threads_passed)

    def test_vieneu_preset_voice_error_tells_operator_to_use_voice(self) -> None:
        with mock.patch.dict(sys.modules, {"vieneu": vieneu_module(FakeVieneuNeedsVoice)}):
            engine = voice_poc.VieNeuEngine(self.out / "raw")
            with self.assertRaises(TTSError) as raised:
                engine.tts("Một câu.", "")
        message = str(raised.exception)
        self.assertIn("--voice", message)
        self.assertIn("giọng preset", message)

    def test_vieneu_passes_given_voice_to_infer(self) -> None:
        FakeVieneuNoThreads.infer_calls.clear()
        with mock.patch.dict(sys.modules, {"vieneu": vieneu_module(FakeVieneuNoThreads)}):
            engine = voice_poc.VieNeuEngine(self.out / "raw")
            engine.tts("Một câu.", "Minh Quân Pro")
        self.assertEqual(FakeVieneuNoThreads.infer_calls[0]["voice"], "Minh Quân Pro")

    def test_recorded_natural_sort_uppercase_and_excludes_outputs(self) -> None:
        recorded = pathlib.Path(self.tmp.name) / "recorded"
        write_wav(recorded / "10.WAV", 0.1)
        write_wav(recorded / "2.wav", 0.2)
        write_wav(recorded / "1.wav", 0.3)
        write_wav(recorded / "sentence-01.wav", 0.4)
        write_wav(recorded / "full.wav", 0.5)
        engine = voice_poc.RecordedEngine(recorded)
        engine.prepare(3)
        names = [engine.tts("x", "").path.name for _ in range(3)]
        self.assertEqual(names, ["1.wav", "2.wav", "10.WAV"])

    def test_recorded_engine_ignores_previous_outputs_in_same_dir(self) -> None:
        recorded = self.out / "recorded"
        write_wav(recorded / "01.wav", 0.5)
        write_wav(recorded / "02.wav", 0.25)
        voice_poc.compare_engines(
            [("recorded", voice_poc.RecordedEngine(recorded))],
            self.out,
            sample_text="Một câu. Hai câu.",
        )
        self.assertTrue((recorded / "sentence-01.wav").is_file())
        self.assertTrue((recorded / "sentence-02.wav").is_file())
        engine = voice_poc.RecordedEngine(recorded)
        engine.prepare(2)
        names = [engine.tts("x", "").path.name for _ in range(2)]
        self.assertEqual(names, ["01.wav", "02.wav"])

    def test_report_markdown_escapes_pipes_and_newlines(self) -> None:
        fake = SilentTTS(self.out / "raw")
        voice_poc.compare_engines(
            [("fake", fake), ("weird", WeirdSkipEngine())],
            self.out,
            sample_text="Một câu.",
        )
        markdown = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("lý do \\| có<br>xuống dòng", markdown)

    def test_cli_fake_end_to_end(self) -> None:
        code = voice_poc.main(["--engines", "fake", "--out", str(self.out)])
        self.assertEqual(code, 0)
        data = json.loads((self.out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data["sample"]["sentences"]), 18)
        self.assertEqual(len(data["engines"][0]["durations_s"]), 18)
        self.assertTrue((self.out / "report.md").is_file())


if __name__ == "__main__":
    unittest.main()
