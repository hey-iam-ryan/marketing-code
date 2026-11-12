"""Test TTS giả/stdlib, ghép WAV và adapter VieNeu báo lỗi rõ ràng."""
import pathlib
import tempfile
import unittest
import wave

from tests import support  # noqa: F401  (thêm services/video-factory vào sys.path)

from tts import SilentTTS, TTSError, TTSUnavailableError, VieNeuTTS, concat_wavs, wav_duration


class SilentTTSTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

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

    def test_vieneu_stub_raises_clear_error(self):
        with self.assertRaises(TTSUnavailableError) as raised:
            VieNeuTTS().tts("Xin chào", "vieneu")
        message = str(raised.exception)
        self.assertIn("VieNeu", message)
        self.assertIn("T008", message)
        self.assertIn("T028", message)


if __name__ == "__main__":
    unittest.main()
