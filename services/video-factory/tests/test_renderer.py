"""Test renderer: lệnh dạng danh sách (không shell), timeout, lỗi và mux lời kể."""
import os
import pathlib
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401

from renderer import HyperFramesRenderer, RenderError, RenderFailed, RenderTimeout


class Runner:
    def __init__(self, *, code=0, stderr=b"", create=True):
        self.code = code
        self.stderr = stderr
        self.create = create
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append({"command": list(command), **kwargs})
        if self.create:
            output = pathlib.Path(
                command[command.index("-o") + 1] if "-o" in command else command[-1]
            )
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b"MP4")
        return SimpleNamespace(returncode=self.code, stdout=b"", stderr=self.stderr)


class HyperFramesRendererTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.composition = self.dir / "composition.html"
        self.composition.write_text("<html></html>", encoding="utf-8")
        self.out = self.dir / "video.mp4"

    def tearDown(self):
        self.tmp.cleanup()

    def test_uses_argument_list_without_shell(self):
        runner = Runner()
        renderer = HyperFramesRenderer(runner=runner)
        renderer.render(self.composition, self.out)
        call = runner.calls[0]
        self.assertIsInstance(call["command"], list)
        self.assertEqual(
            call["command"],
            ["hyperframes", "render", "-c", str(self.composition), "-o", str(self.out)],
        )
        self.assertNotIn("shell", call)
        self.assertEqual(call["timeout"], 900.0)
        self.assertEqual(call["cwd"], str(self.dir))
        self.assertEqual(call["stdin"], subprocess.DEVNULL)
        self.assertEqual(set(call["env"]), {"PATH", "HOME", "LANG"})
        self.assertTrue(self.out.is_file())

    def test_subprocess_gets_no_secret_environment(self):
        runner = Runner()
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "secret"}, clear=False):
            HyperFramesRenderer(runner=runner).render(self.composition, self.out)
        env = runner.calls[0]["env"]
        self.assertNotIn("OPENROUTER_API_KEY", env)
        self.assertEqual(set(env), {"PATH", "HOME", "LANG"})

    def test_muxes_narration_with_ffmpeg_after_render(self):
        runner = Runner()
        audio = self.dir / "narration.wav"
        audio.write_bytes(b"WAV")
        renderer = HyperFramesRenderer(runner=runner)
        renderer.render(self.composition, self.out, audio=audio)
        self.assertEqual(len(runner.calls), 2)
        mux = runner.calls[1]["command"]
        self.assertEqual(mux[0], "ffmpeg")
        self.assertIn(str(audio), mux)
        self.assertIn("-shortest", mux)
        self.assertTrue(self.out.is_file())

    def test_timeout_is_explicit(self):
        def runner(*args, **kwargs):
            raise subprocess.TimeoutExpired(cmd=args[0], timeout=1)

        with self.assertRaises(RenderTimeout):
            HyperFramesRenderer(timeout=1, runner=runner).render(self.composition, self.out)

    def test_nonzero_exit_reports_stderr_tail(self):
        runner = Runner(code=2, stderr=b"boom in last frame")
        with self.assertRaises(RenderFailed) as raised:
            HyperFramesRenderer(runner=runner).render(self.composition, self.out)
        self.assertIn("boom in last frame", str(raised.exception))

    def test_missing_output_is_error(self):
        runner = Runner(create=False)
        with self.assertRaises(RenderFailed):
            HyperFramesRenderer(runner=runner).render(self.composition, self.out)

    def test_missing_composition_is_error(self):
        with self.assertRaises(RenderError):
            HyperFramesRenderer(runner=Runner()).render(self.dir / "missing.html", self.out)


if __name__ == "__main__":
    unittest.main()
