"""Test renderer: lệnh dạng danh sách (không shell), timeout, lỗi và mux lời kể."""
import os
import pathlib
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401

from renderer import (
    HyperFramesRenderer,
    RenderError,
    RenderFailed,
    RenderTimeout,
    minimal_environment,
)

BASE_ENV = {"PATH", "HOME", "LANG"}
ALLOWLISTED_ENV = {
    "HYPERFRAMES_CACHE_DIR": "/opt/video-factory/browser-cache",
    "HYPERFRAMES_CONFIG_DIR": "/home/vf/.config/hyperframes",
    "HYPERFRAMES_NO_TELEMETRY": "1",
    "HYPERFRAMES_NO_UPDATE_CHECK": "1",
    "TZ": "Asia/Ho_Chi_Minh",
    "LC_ALL": "C.UTF-8",
    "TMPDIR": "/tmp/vf",
    "FONTCONFIG_PATH": "/opt/video-factory/fonts",
    "FONTCONFIG_FILE": "/opt/video-factory/fonts/fonts.conf",
    "XDG_CONFIG_HOME": "/home/vf/.config",
    "XDG_CACHE_HOME": "/home/vf/.cache",
}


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
        self.assertTrue(BASE_ENV <= set(call["env"]))
        self.assertTrue(self.out.is_file())

    @unittest.skipUnless(os.name == "posix", "chỉ chạy trên POSIX (uid/gid, quyền nhóm, tín hiệu); CI Linux vẫn chạy")
    def test_subprocess_gets_no_secret_environment(self):
        runner = Runner()
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "secret"}, clear=True):
            HyperFramesRenderer(runner=runner).render(self.composition, self.out)
        env = runner.calls[0]["env"]
        self.assertNotIn("OPENROUTER_API_KEY", env)
        self.assertTrue(BASE_ENV <= set(env))

    @unittest.skipUnless(os.name == "posix", "chỉ chạy trên POSIX (uid/gid, quyền nhóm, tín hiệu); CI Linux vẫn chạy")
    def test_runner_receives_allowlisted_environment(self):
        runner = Runner()
        audio = self.dir / "narration.wav"
        audio.write_bytes(b"WAV")
        with mock.patch.dict(
            os.environ,
            {**ALLOWLISTED_ENV, "OPENROUTER_API_KEY": "secret"},
            clear=True,
        ):
            HyperFramesRenderer(runner=runner).render(self.composition, self.out, audio=audio)
        self.assertEqual(len(runner.calls), 2)
        for call in runner.calls:
            self.assertEqual(
                call["env"]["HYPERFRAMES_CACHE_DIR"],
                ALLOWLISTED_ENV["HYPERFRAMES_CACHE_DIR"],
            )
            self.assertEqual(call["env"]["HYPERFRAMES_NO_TELEMETRY"], "1")
            self.assertEqual(call["env"]["TZ"], ALLOWLISTED_ENV["TZ"])
            self.assertNotIn("OPENROUTER_API_KEY", call["env"])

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


@unittest.skipUnless(os.name == "posix", "chỉ chạy trên POSIX (uid/gid, quyền nhóm, tín hiệu); CI Linux vẫn chạy")
class MinimalEnvironmentTest(unittest.TestCase):
    def test_allowlisted_hyperframes_and_locale_variables_are_passed(self):
        with mock.patch.dict(os.environ, ALLOWLISTED_ENV, clear=True):
            env = minimal_environment()
        self.assertTrue(BASE_ENV <= set(env))
        for name, value in ALLOWLISTED_ENV.items():
            self.assertEqual(env[name], value)

    def test_secret_like_names_are_dropped_even_if_allowlisted(self):
        blocked = {
            "HYPERFRAMES_API_TOKEN": "token",
            "HYPERFRAMES_AUTH_MODE": "basic",
            "HYPERFRAMES_APIKEY": "key",
            "HYPERFRAMES_apiKey": "camel-key",
            "HYPERFRAMES_PASSWORD": "password",
            "HYPERFRAMES_SECRET": "secret",
            "HYPERFRAMES_CREDENTIAL": "credential",
        }
        with mock.patch.dict(
            os.environ,
            {**blocked, "HYPERFRAMES_CACHE_DIR": "/cache", "TZ": "UTC"},
            clear=True,
        ):
            env = minimal_environment()
        for name in blocked:
            self.assertNotIn(name, env)
        self.assertEqual(env["HYPERFRAMES_CACHE_DIR"], "/cache")
        self.assertEqual(env["TZ"], "UTC")

    def test_unrelated_and_empty_variables_are_dropped(self):
        with mock.patch.dict(
            os.environ,
            {
                "DATABASE_URL": "postgres://example",
                "XDG_DATA_HOME": "/data",
                "VIDEO_FACTORY_KIT": "/kit",
                "HYPERFRAMES_CACHE_DIR": "",
            },
            clear=True,
        ):
            env = minimal_environment()
        for name in ("DATABASE_URL", "XDG_DATA_HOME", "VIDEO_FACTORY_KIT", "HYPERFRAMES_CACHE_DIR"):
            self.assertNotIn(name, env)
        self.assertEqual(env["PATH"], "/usr/local/bin:/usr/bin:/bin")
        self.assertEqual(env["LANG"], "C.UTF-8")


if __name__ == "__main__":
    unittest.main()
