"""Test TTS giả/stdlib, ghép WAV và adapter VieNeu với SDK giả (không model/mạng)."""
import os
import pathlib
import sys
import tempfile
import types
import unittest
import wave
from unittest import mock

from tests import support  # noqa: F401  (thêm services/video-factory vào sys.path)

import tts as tts_module
from tts import (
    SilentTTS,
    TTSError,
    TTSUnavailableError,
    VieNeuTTS,
    concat_wavs,
    wav_duration,
)

SAMPLE_RATE = 24_000
FAKE_WAV_SECONDS = 0.25


def write_wav(path: pathlib.Path, seconds: float = FAKE_WAV_SECONDS) -> pathlib.Path:
    frames = max(1, int(round(seconds * SAMPLE_RATE)))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(b"\x00\x00" * frames)
    return path


def fake_vieneu_module(
    *,
    accept_threads: bool = True,
    threads_error: str | None = None,
    load_error: Exception | None = None,
    infer_error: Exception | None = None,
    write_file: bool = True,
) -> tuple[types.ModuleType, list[dict[str, object]], list[dict[str, object]]]:
    """SDK ``vieneu`` giả: ghi danh sách lần gọi, không tải model, không mạng."""
    calls: list[dict[str, object]] = []
    infer_calls: list[dict[str, object]] = []

    if accept_threads:
        class FakeVieneu:
            def __init__(self, backend=None, threads=None) -> None:  # noqa: ANN001
                calls.append({"backend": backend, "threads": threads})
                if load_error is not None:
                    raise load_error
                if threads_error is not None and threads is not None:
                    raise TypeError(threads_error)
    else:
        class FakeVieneu:  # type: ignore[no-redef]
            def __init__(self, backend=None) -> None:  # noqa: ANN001
                calls.append({"backend": backend, "threads": None})
                if load_error is not None:
                    raise load_error

    def infer(self, text, voice=None):  # noqa: ANN001 - giả lập SDK
        infer_calls.append({"text": text, "voice": voice})
        if infer_error is not None:
            raise infer_error
        return b"fake-audio"

    def save(self, audio, path) -> None:  # noqa: ANN001 - giả lập SDK
        if write_file:
            write_wav(pathlib.Path(path))

    FakeVieneu.infer = infer  # type: ignore[method-assign]
    FakeVieneu.save = save  # type: ignore[method-assign]
    module = types.ModuleType("vieneu")
    module.Vieneu = FakeVieneu
    return module, calls, infer_calls


class SilentTTSTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_wav_duration_error_uses_basename_only(self):
        path = self.dir / "sub" / "khong-doc-duoc.wav"
        with mock.patch.object(
            tts_module, "_wave_params", return_value=(1, 2, SAMPLE_RATE)
        ), mock.patch.object(tts_module.wave, "open", side_effect=OSError("boom")):
            with self.assertRaises(TTSError) as raised:
                wav_duration(path)
        message = str(raised.exception)
        self.assertIn(path.name, message)
        self.assertNotIn(str(path), message)

    def test_writes_silent_wav_with_expected_duration(self):
        engine = SilentTTS(self.dir, seconds_per_char=0.1, min_seconds=0.2)
        result = engine.tts("Xin chào", "giong-thu")
        self.assertTrue(result.path.is_file())
        self.assertAlmostEqual(result.duration, 0.8, places=3)
        self.assertAlmostEqual(wav_duration(result.path), result.duration, places=3)
        with wave.open(str(result.path), "rb") as handle:
            self.assertEqual(handle.getnchannels(), 1)
            self.assertEqual(handle.getsampwidth(), 2)
            self.assertGreater(handle.getnframes(), 0)

    def test_unique_paths_and_rejects_empty_text(self):
        engine = SilentTTS(self.dir)
        first = engine.tts("Một", "v")
        second = engine.tts("Một", "v")
        self.assertNotEqual(first.path, second.path)
        with self.assertRaises(TTSError):
            engine.tts("   ", "v")

    def test_concat_sums_duration(self):
        engine = SilentTTS(self.dir)
        first = engine.tts("Một", "v")
        second = engine.tts("Hai hai", "v")
        out = self.dir / "all.wav"
        total = concat_wavs([first.path, second.path], out)
        self.assertAlmostEqual(total, first.duration + second.duration, places=3)
        self.assertAlmostEqual(wav_duration(out), total, places=3)

    def test_concat_rejects_mismatched_formats(self):
        engine = SilentTTS(self.dir, sample_rate=24_000)
        other = SilentTTS(self.dir / "other", sample_rate=16_000)
        first = engine.tts("Một", "v")
        second = other.tts("Hai", "v")
        with self.assertRaises(TTSError):
            concat_wavs([first.path, second.path], self.dir / "out.wav")


class VieNeuTTSTest(unittest.TestCase):
    def setUp(self):
        # Adapter đặt biến HF_* khi nạp SDK; snapshot/khôi phục để test không rò rỉ.
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.model_dir = self.root / "models"
        self.model_dir.mkdir()
        self.workdir = self.root / "work"

    def tearDown(self):
        self.tmp.cleanup()
        self._env.stop()

    def engine(self, **kwargs) -> VieNeuTTS:
        kwargs.setdefault("model_dir", self.model_dir)
        return VieNeuTTS(self.workdir, **kwargs)

    def test_loads_sdk_lazily_only_on_first_tts(self):
        module, calls, _ = fake_vieneu_module()
        with mock.patch.dict(sys.modules, {"vieneu": module}):
            engine = self.engine()
            self.assertEqual(calls, [])
            engine.tts("Xin chào", "vieneu-default")
        self.assertEqual(len(calls), 1)

    def test_writes_wav_into_workdir_and_measures_the_file(self):
        module, calls, infer_calls = fake_vieneu_module()
        with mock.patch.dict(sys.modules, {"vieneu": module}):
            engine = self.engine()
            result = engine.tts("Xin chào", "vieneu-default")
        self.assertTrue(result.path.is_file())
        self.assertEqual(result.path.parent, self.workdir)
        self.assertAlmostEqual(result.duration, FAKE_WAV_SECONDS, places=3)
        self.assertAlmostEqual(wav_duration(result.path), result.duration, places=3)
        self.assertEqual(calls[0]["backend"], "onnx")
        self.assertEqual(calls[0]["threads"], 2)
        self.assertIsNone(infer_calls[0]["voice"])
        self.assertTrue(engine.threads_passed)

    def test_reuses_backend_and_writes_unique_wavs(self):
        module, calls, infer_calls = fake_vieneu_module()
        with mock.patch.dict(sys.modules, {"vieneu": module}):
            engine = self.engine()
            first = engine.tts("Câu một.", "vieneu-default")
            second = engine.tts("Câu hai.", "vieneu-default")
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(infer_calls), 2)
        self.assertNotEqual(first.path, second.path)
        self.assertTrue(first.path.is_file())
        self.assertTrue(second.path.is_file())
        self.assertEqual(first.path.parent, second.path.parent)

    def test_missing_model_dir_names_the_setting(self):
        engine = VieNeuTTS(self.workdir, model_dir=self.root / "khong-co")
        with self.assertLogs("tts", level="ERROR") as logs:
            with self.assertRaises(TTSUnavailableError) as raised:
                engine.tts("Xin chào", "vieneu-default")
        self.assertIn("VIENEU_MODEL_DIR", str(raised.exception))
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn(str(self.root), logs.records[0].getMessage())

    def test_unset_model_dir_names_the_setting(self):
        with mock.patch.dict(os.environ, {"VIENEU_MODEL_DIR": ""}, clear=False):
            engine = VieNeuTTS(self.workdir)
            with self.assertRaises(TTSUnavailableError) as raised:
                engine.tts("Xin chào", "vieneu-default")
        self.assertIn("VIENEU_MODEL_DIR", str(raised.exception))

    def test_missing_package_names_vieneu(self):
        with mock.patch.dict(sys.modules, {"vieneu": None}):
            with self.assertLogs("tts", level="ERROR") as logs:
                with self.assertRaises(TTSUnavailableError) as raised:
                    self.engine().tts("Xin chào", "vieneu-default")
        self.assertIn("vieneu", str(raised.exception))
        self.assertEqual(len(logs.records), 1)
        self.assertIn("vieneu", logs.records[0].getMessage())

    def test_model_dir_env_is_used_when_no_argument(self):
        module, _, _ = fake_vieneu_module()
        with mock.patch.dict(
            os.environ, {"VIENEU_MODEL_DIR": str(self.model_dir)}, clear=False
        ):
            with mock.patch.dict(sys.modules, {"vieneu": module}):
                result = VieNeuTTS(self.workdir).tts("Xin chào", "vieneu-default")
        self.assertTrue(result.path.is_file())

    def test_sets_huggingface_offline_environment(self):
        module, _, _ = fake_vieneu_module()
        with mock.patch.dict(
            os.environ, {"HF_HOME": "/truoc-do", "HF_HUB_OFFLINE": "0"}, clear=False
        ):
            with mock.patch.dict(sys.modules, {"vieneu": module}):
                self.engine().tts("Xin chào", "vieneu-default")
            self.assertEqual(os.environ["HF_HUB_OFFLINE"], "1")
            self.assertEqual(os.environ["HF_HOME"], str(self.model_dir))
            self.assertEqual(os.environ["HF_HUB_CACHE"], str(self.model_dir / "hub"))
            self.assertEqual(
                os.environ["HUGGINGFACE_HUB_CACHE"], str(self.model_dir / "hub")
            )

    def test_threads_setting_default_and_env(self):
        module, calls, _ = fake_vieneu_module()
        with mock.patch.dict(os.environ, {"VIENEU_THREADS": "3"}, clear=False):
            with mock.patch.dict(sys.modules, {"vieneu": module}):
                self.engine().tts("Xin chào", "vieneu-default")
        self.assertEqual(calls[0]["threads"], 3)

        module, calls, _ = fake_vieneu_module()
        with mock.patch.dict(os.environ, {"VIENEU_THREADS": "khong-phai-so"}, clear=False):
            with mock.patch.dict(sys.modules, {"vieneu": module}):
                self.engine().tts("Xin chào", "vieneu-default")
        self.assertEqual(calls[0]["threads"], 2)

        module, calls, _ = fake_vieneu_module()
        with mock.patch.dict(os.environ, {"VIENEU_THREADS": "3"}, clear=False):
            with mock.patch.dict(sys.modules, {"vieneu": module}):
                self.engine(threads=5).tts("Xin chào", "vieneu-default")
        self.assertEqual(calls[0]["threads"], 5)

    def test_threads_are_omitted_when_sdk_does_not_accept_them(self):
        module, calls, _ = fake_vieneu_module(accept_threads=False)
        with mock.patch.dict(sys.modules, {"vieneu": module}):
            with self.assertLogs("tts", level="WARNING") as logs:
                engine = self.engine(threads=3)
                engine.tts("Xin chào", "vieneu-default")
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0]["threads"])
        self.assertFalse(engine.threads_passed)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("không được áp dụng", logs.records[0].getMessage())

    def test_retries_without_threads_if_sdk_rejects_the_kwarg(self):
        module, calls, _ = fake_vieneu_module(
            threads_error="unexpected keyword argument 'threads'"
        )
        with mock.patch.dict(sys.modules, {"vieneu": module}):
            with self.assertLogs("tts", level="WARNING") as logs:
                engine = self.engine(threads=3)
                engine.tts("Xin chào", "vieneu-default")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["threads"], 3)
        self.assertIsNone(calls[1]["threads"])
        self.assertFalse(engine.threads_passed)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("không được áp dụng", logs.records[0].getMessage())

    def test_unrelated_type_error_is_not_retried_and_is_tts_error(self):
        module, calls, _ = fake_vieneu_module(
            threads_error="unexpected keyword argument 'backend'"
        )
        with mock.patch.dict(sys.modules, {"vieneu": module}):
            with self.assertLogs("tts", level="ERROR") as logs:
                with self.assertRaises(TTSError) as raised:
                    self.engine(threads=3).tts("Xin chào", "vieneu-default")
        self.assertNotIsInstance(raised.exception, TTSUnavailableError)
        self.assertIn("log worker", str(raised.exception))
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("TypeError", logs.records[0].getMessage())

    def test_voice_preset_is_passed_through(self):
        module, _, infer_calls = fake_vieneu_module()
        with mock.patch.dict(sys.modules, {"vieneu": module}):
            self.engine().tts("Xin chào", "Minh Quân Pro")
        self.assertEqual(infer_calls[0]["voice"], "Minh Quân Pro")

    def test_constructor_voice_is_fallback_for_default_voice(self):
        module, _, infer_calls = fake_vieneu_module()
        with mock.patch.dict(sys.modules, {"vieneu": module}):
            self.engine(voice="Giọng mặc định").tts("Xin chào", "vieneu-default")
        self.assertEqual(infer_calls[0]["voice"], "Giọng mặc định")

    def test_sdk_load_error_is_unavailable_and_logs_sanitized(self):
        module, _, _ = fake_vieneu_module(
            load_error=RuntimeError(
                "không mở được /opt/video-factory/models/vieneu/model.onnx"
            )
        )
        with mock.patch.dict(sys.modules, {"vieneu": module}):
            with self.assertLogs("tts", level="ERROR") as logs:
                with self.assertRaises(TTSUnavailableError) as raised:
                    self.engine().tts("Xin chào", "vieneu-default")
        message = str(raised.exception)
        self.assertIn("VIENEU_MODEL_DIR", message)
        self.assertIn("log worker", message)
        self.assertNotIn("/opt/video-factory", message)
        self.assertNotIn("model.onnx", message)
        self.assertEqual(len(logs.records), 1)
        log_text = logs.records[0].getMessage()
        self.assertIn("RuntimeError", log_text)
        self.assertIn("model.onnx", log_text)
        self.assertNotIn("/opt/video-factory", log_text)

    def test_sdk_error_becomes_a_short_tts_error_without_outside_paths(self):
        module, _, _ = fake_vieneu_module(
            infer_error=RuntimeError(
                "không đọc được /opt/video-factory/models/vieneu/model.onnx\nchi tiết"
            )
        )
        with mock.patch.dict(sys.modules, {"vieneu": module}):
            with self.assertLogs("tts", level="ERROR") as logs:
                with self.assertRaises(TTSError) as raised:
                    self.engine().tts("Xin chào", "vieneu-default")
        message = str(raised.exception)
        self.assertNotIsInstance(raised.exception, TTSUnavailableError)
        self.assertIn("RuntimeError", message)
        self.assertIn("log worker", message)
        self.assertNotIn("/opt/video-factory", message)
        self.assertNotIn("model.onnx", message)
        self.assertEqual(len(logs.records), 1)
        log_text = logs.records[0].getMessage()
        self.assertIn("RuntimeError", log_text)
        self.assertIn("model.onnx", log_text)
        self.assertNotIn("/opt/video-factory", log_text)
        self.assertNotIn("\n", log_text)

    def test_missing_output_file_becomes_tts_error(self):
        module, _, _ = fake_vieneu_module(write_file=False)
        with mock.patch.dict(sys.modules, {"vieneu": module}):
            with self.assertRaises(TTSError) as raised:
                self.engine().tts("Xin chào", "vieneu-default")
        self.assertIsInstance(raised.exception, TTSError)
        self.assertNotIsInstance(raised.exception, TTSUnavailableError)

    def test_build_tts_uses_the_worker_workdir(self):
        import worker

        engine = worker.build_tts("vieneu", self.workdir)
        self.assertIsInstance(engine, VieNeuTTS)
        self.assertEqual(engine.output_dir, self.workdir)


if __name__ == "__main__":
    unittest.main()
