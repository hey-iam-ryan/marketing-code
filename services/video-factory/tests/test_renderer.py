"""Test renderer: lệnh dạng danh sách (không shell), thư mục dựng + index.html, TMPDIR
trên volume gói, render lock tắt, timeout, lỗi, loudness và mux lời kể."""
import json
import os
import pathlib
import re
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401

import audio_mixer
import renderer as renderer_module
from renderer import (
    RENDER_ENTRY_NAME,
    HyperFramesRenderer,
    RenderError,
    RenderFailed,
    RenderTimeout,
    minimal_environment,
    render_environment,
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


def loudnorm_stderr(command):
    """Giả lập JSON loudnorm của ffmpeg để test không cần binary thật."""
    if "-af" not in command:
        return None
    audio_filter = command[command.index("-af") + 1]
    if not audio_filter.startswith("loudnorm="):
        return None
    target = re.search(r"(?:^|:)I=(-?[0-9.]+)", audio_filter)
    peak = re.search(r"(?:^|:)TP=(-?[0-9.]+)", audio_filter)
    payload = {
        "input_i": "-19.00",
        "input_tp": "-4.00",
        "input_lra": "4.00",
        "input_thresh": "-29.00",
        "output_i": target.group(1) if target else "-14.00",
        "output_tp": f"{float(peak.group(1)) - 0.5:.2f}" if peak else "-2.00",
        "output_lra": "4.00",
        "output_thresh": "-24.00",
        "normalization_type": "linear" if "measured_I=" in audio_filter else "dynamic",
        "target_offset": "0.00",
    }
    return json.dumps(payload).encode()


class Runner:
    def __init__(self, *, code=0, stderr=b"", create=True):
        self.code = code
        self.stderr = stderr
        self.create = create
        self.calls = []

    def __call__(self, command, **kwargs):
        call = {"command": list(command), **kwargs}
        env = dict(call.get("env") or {})
        tmpdir = env.get("TMPDIR")
        call["tmpdir_exists"] = bool(tmpdir) and pathlib.Path(tmpdir).is_dir()
        self.calls.append(call)
        loudnorm = loudnorm_stderr(command) if self.code == 0 else None
        if self.create:
            output = pathlib.Path(
                command[command.index("-o") + 1] if "-o" in command else command[-1]
            )
            if str(output) != "-":
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(b"WAV" if loudnorm else b"MP4")
        return SimpleNamespace(
            returncode=self.code,
            stdout=b"",
            stderr=loudnorm if loudnorm is not None else self.stderr,
        )


class HyperFramesRendererTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.project = self.dir / "work"
        self.project.mkdir()
        self.composition = self.project / RENDER_ENTRY_NAME
        self.composition.write_text("<html></html>", encoding="utf-8")
        self.out = self.dir / "video.mp4"

    def tearDown(self):
        self.tmp.cleanup()

    def test_uses_project_directory_without_shell(self):
        runner = Runner()
        renderer = HyperFramesRenderer(runner=runner)
        renderer.render(self.composition, self.out)
        call = runner.calls[0]
        self.assertIsInstance(call["command"], list)
        self.assertEqual(call["command"][:3], ["hyperframes", "render", str(self.project)])
        self.assertTrue((pathlib.Path(call["command"][2]) / RENDER_ENTRY_NAME).is_file())
        self.assertNotIn("-c", call["command"])
        self.assertEqual(call["command"].index("-o"), 3)
        self.assertTrue(call["command"][-1].endswith("silent.mp4"))
        self.assertNotIn("shell", call)
        self.assertGreater(call["timeout"], 0)
        self.assertGreater(call["timeout"], 2699.0)
        self.assertLessEqual(call["timeout"], 2700.0)
        self.assertEqual(call["cwd"], str(self.project))
        self.assertEqual(call["stdin"], subprocess.DEVNULL)
        self.assertTrue(BASE_ENV <= set(call["env"]))
        self.assertTrue(self.out.is_file())

    def test_render_lock_is_disabled_for_hyperframes(self):
        runner = Runner()
        HyperFramesRenderer(runner=runner).render(self.composition, self.out)
        self.assertEqual(runner.calls[0]["env"]["HYPERFRAMES_RENDER_LOCK"], "off")

    def test_tmpdir_is_created_inside_the_project_and_removed(self):
        runner = Runner()
        HyperFramesRenderer(runner=runner).render(self.composition, self.out)
        call = runner.calls[0]
        tmpdir = pathlib.Path(call["env"]["TMPDIR"])
        self.assertNotEqual(tmpdir, pathlib.Path("/tmp"))
        self.assertEqual(tmpdir.parent, self.project)
        self.assertTrue(call["tmpdir_exists"])
        self.assertFalse(tmpdir.exists())

    def test_tmpdir_is_removed_when_render_fails(self):
        runner = Runner(code=2, stderr=b"boom")
        renderer = HyperFramesRenderer(runner=runner)
        with self.assertRaises(RenderFailed):
            renderer.render(self.composition, self.out)
        tmpdir = pathlib.Path(runner.calls[0]["env"]["TMPDIR"])
        self.assertFalse(tmpdir.exists())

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
        self.assertEqual(len(runner.calls), 4)
        render_call = runner.calls[0]
        mux_call = runner.calls[-1]
        for call in runner.calls:
            self.assertNotIn("OPENROUTER_API_KEY", call["env"])
        self.assertEqual(
            render_call["env"]["HYPERFRAMES_CACHE_DIR"],
            ALLOWLISTED_ENV["HYPERFRAMES_CACHE_DIR"],
        )
        self.assertEqual(render_call["env"]["HYPERFRAMES_NO_TELEMETRY"], "1")
        self.assertEqual(render_call["env"]["TZ"], ALLOWLISTED_ENV["TZ"])
        # TMPDIR của container (/tmp tmpfs 1 GB) không được lọt vào hyperframes.
        self.assertEqual(
            pathlib.Path(render_call["env"]["TMPDIR"]).parent, self.project
        )
        self.assertEqual(render_call["env"]["HYPERFRAMES_RENDER_LOCK"], "off")
        # ffmpeg chỉ ghép; không cần lock và giữ TMPDIR của container.
        self.assertEqual(mux_call["env"]["TMPDIR"], ALLOWLISTED_ENV["TMPDIR"])
        self.assertNotEqual(mux_call["env"].get("HYPERFRAMES_RENDER_LOCK"), "off")

    def test_muxes_narration_with_ffmpeg_after_render(self):
        runner = Runner()
        audio = self.dir / "narration.wav"
        audio.write_bytes(b"WAV")
        renderer = HyperFramesRenderer(runner=runner)
        result = renderer.render(self.composition, self.out, audio=audio)
        self.assertEqual(len(runner.calls), 4)
        mux = runner.calls[-1]["command"]
        self.assertEqual(mux[0], "ffmpeg")
        self.assertIn("-shortest", mux)
        self.assertIn("-c:v", mux)
        # Voice-only cũng qua loudnorm trước khi mux để đồng bộ độ lớn với bản có nhạc.
        self.assertTrue(any("normalised.wav" in argument for argument in mux))
        self.assertEqual(result.loudness.mode, "two-pass")
        # Đích là file tạm .tmp nên ffmpeg phải được chỉ rõ container.
        self.assertEqual(mux[-3:], ["-f", "mp4", str(self.out)])
        self.assertTrue(self.out.is_file())

    def test_mixes_ducked_music_and_scene_effects_before_mux(self):
        runner = Runner()
        narration = self.dir / "narration.wav"
        support.write_tiny_wav(narration)
        music = audio_mixer.AudioAsset(
            self.dir / "music.wav", "music.wav", "https://audio.example/music", "CC0-1.0", "tense"
        )
        effect_asset = audio_mixer.AudioAsset(
            self.dir / "whoosh.wav", "whoosh.wav", "https://audio.example/whoosh", "CC0-1.0", "whoosh"
        )
        support.write_tiny_wav(music.path)
        support.write_tiny_wav(effect_asset.path)
        plan = audio_mixer.AudioPlan(
            mood="tense",
            music=music,
            effects=(audio_mixer.ScheduledEffect(effect_asset, 4.0, "s2"),),
        )

        result = HyperFramesRenderer(runner=runner).render(
            self.composition,
            self.out,
            audio=narration,
            audio_plan=plan,
            duration_s=13.0,
        )

        self.assertTrue(result.audio_mixed)
        self.assertEqual(len(runner.calls), 5)
        mix_command = next(
            call["command"] for call in runner.calls if "-filter_complex" in call["command"]
        )
        self.assertIn("sidechaincompress", mix_command[mix_command.index("-filter_complex") + 1])
        self.assertIn("adelay=delays=4000", mix_command[mix_command.index("-filter_complex") + 1])
        mux_command = runner.calls[-1]["command"]
        self.assertTrue(any("normalised.wav" in argument for argument in mux_command))
        self.assertIsNotNone(result.loudness)
        self.assertAlmostEqual(result.loudness.integrated_lufs, -14.0, delta=0.01)

    def test_drops_an_unusable_effect_but_keeps_music_mix(self):
        runner = Runner()
        narration = support.write_tiny_wav(self.dir / "narration.wav")
        music_path = support.write_tiny_wav(self.dir / "music.wav")
        good_effect_path = support.write_tiny_wav(self.dir / "good-whoosh.wav")
        music = audio_mixer.AudioAsset(
            music_path, "music.wav", "https://audio.example/music", "CC0-1.0", "tense"
        )
        good_effect = audio_mixer.ScheduledEffect(
            audio_mixer.AudioAsset(
                good_effect_path,
                "good-whoosh.wav",
                "https://audio.example/good-sfx",
                "CC0-1.0",
                "whoosh",
            ),
            3.0,
            "s2",
        )
        missing_effect = audio_mixer.ScheduledEffect(
            audio_mixer.AudioAsset(
                self.dir / "missing.wav", "missing.wav", "https://audio.example/sfx", "CC0-1.0", "whoosh"
            ),
            4.0,
            "s2",
        )
        late_effect = audio_mixer.ScheduledEffect(
            audio_mixer.AudioAsset(
                good_effect_path,
                "late-whoosh.wav",
                "https://audio.example/late-sfx",
                "CC0-1.0",
                "whoosh",
            ),
            13.0,
            "s3",
        )
        result = HyperFramesRenderer(runner=runner).render(
            self.composition,
            self.out,
            audio=narration,
            audio_plan=audio_mixer.AudioPlan(
                mood="tense", music=music, effects=(good_effect, missing_effect, late_effect)
            ),
            duration_s=13.0,
        )

        self.assertTrue(result.audio_mixed)
        self.assertEqual(result.included_effects, (good_effect,))
        self.assertTrue(any("dropped an unusable sound effect" in warning for warning in result.warnings))
        mix_command = next(
            call["command"] for call in runner.calls if "-filter_complex" in call["command"]
        )
        self.assertIn(str(music_path), mix_command)
        self.assertIn(str(good_effect_path), mix_command)
        self.assertNotIn(str(missing_effect.asset.path), mix_command)
        self.assertEqual(mix_command.count(str(good_effect_path)), 1)

    def _quiet_narration(self) -> pathlib.Path:
        # REVIEW's quietest measured row: -30.5 dBFS RMS ducked only 0.08 dB.
        return support.write_tone_wav(
            self.dir / "quiet-narration.wav",
            frequency=440,
            amplitude=0.042,
            duration_s=0.5,
            sample_rate=24_000,
        )

    def test_warns_when_narration_is_too_quiet_for_reliable_ducking(self):
        runner = Runner()
        narration = self._quiet_narration()
        music_path = support.write_tiny_wav(self.dir / "music.wav")
        music = audio_mixer.AudioAsset(
            music_path, "music.wav", "https://audio.example/music", "CC0-1.0", "tense"
        )
        result = HyperFramesRenderer(runner=runner).render(
            self.composition,
            self.out,
            audio=narration,
            audio_plan=audio_mixer.AudioPlan(mood="tense", music=music),
            duration_s=13.0,
        )

        self.assertTrue(
            any("below the reviewed ducking threshold" in warning for warning in result.warnings)
        )

    def test_loud_narration_does_not_warn_about_ducking(self):
        runner = Runner()
        narration = support.write_tone_wav(
            self.dir / "loud-narration.wav",
            frequency=440,
            amplitude=0.2,
            duration_s=0.5,
            sample_rate=24_000,
        )
        music_path = support.write_tiny_wav(self.dir / "music.wav")
        music = audio_mixer.AudioAsset(
            music_path, "music.wav", "https://audio.example/music", "CC0-1.0", "tense"
        )
        result = HyperFramesRenderer(runner=runner).render(
            self.composition,
            self.out,
            audio=narration,
            audio_plan=audio_mixer.AudioPlan(mood="tense", music=music),
            duration_s=13.0,
        )

        self.assertTrue(result.audio_mixed)
        self.assertEqual(result.warnings, ())

    def test_mix_timeout_falls_back_to_narration(self):
        class MixTimeoutRunner(Runner):
            def __call__(self, command, **kwargs):
                if "-filter_complex" in command:
                    self.calls.append({"command": list(command), **kwargs})
                    raise subprocess.TimeoutExpired(cmd=command, timeout=kwargs["timeout"])
                return super().__call__(command, **kwargs)

        runner = MixTimeoutRunner()
        narration = support.write_tiny_wav(self.dir / "narration.wav")
        music_path = support.write_tiny_wav(self.dir / "music.wav")
        music = audio_mixer.AudioAsset(
            music_path, "music.wav", "https://audio.example/music", "CC0-1.0", "tense"
        )
        plan = audio_mixer.AudioPlan(mood="tense", music=music)

        result = HyperFramesRenderer(runner=runner).render(
            self.composition,
            self.out,
            audio=narration,
            audio_plan=plan,
            duration_s=13.0,
        )

        self.assertFalse(result.audio_mixed)
        self.assertTrue(
            any("timed out" in warning and "narration only" in warning for warning in result.warnings)
        )
        self.assertEqual(len(runner.calls), 5)
        self.assertTrue(
            any("normalised.wav" in argument for argument in runner.calls[-1]["command"])
        )
        self.assertTrue(self.out.is_file())

    def test_audio_planning_error_falls_back_to_narration(self):
        runner = Runner()
        narration = support.write_tiny_wav(self.dir / "narration.wav")
        music_path = support.write_tiny_wav(self.dir / "music.wav")
        music = audio_mixer.AudioAsset(
            music_path, "music.wav", "https://audio.example/music", "CC0-1.0", "tense"
        )
        plan = audio_mixer.AudioPlan(mood="tense", music=music)

        with mock.patch.object(
            renderer_module, "_usable_audio_plan", side_effect=TypeError("bad plan")
        ):
            result = HyperFramesRenderer(runner=runner).render(
                self.composition,
                self.out,
                audio=narration,
                audio_plan=plan,
                duration_s=13.0,
            )

        self.assertFalse(result.audio_mixed)
        self.assertTrue(
            any("narration only" in warning for warning in result.warnings)
        )
        self.assertTrue(
            any("normalised.wav" in argument for argument in runner.calls[-1]["command"])
        )
        self.assertTrue(self.out.is_file())

    def test_audio_mix_failure_falls_back_to_narration(self):
        calls = []

        def runner(command, **kwargs):
            calls.append({"command": list(command), **kwargs})
            if "-filter_complex" in command:
                return SimpleNamespace(returncode=1, stdout=b"", stderr=b"bad audio")
            output = pathlib.Path(command[command.index("-o") + 1] if "-o" in command else command[-1])
            if str(output) != "-":
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(b"MP4")
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        narration = self.dir / "narration.wav"
        support.write_tiny_wav(narration)
        music = audio_mixer.AudioAsset(
            self.dir / "music.wav", "music.wav", "https://audio.example/music", "CC0-1.0", "tense"
        )
        support.write_tiny_wav(music.path)
        plan = audio_mixer.AudioPlan(mood="tense", music=music)

        result = HyperFramesRenderer(runner=runner).render(
            self.composition,
            self.out,
            audio=narration,
            audio_plan=plan,
            duration_s=13.0,
        )

        self.assertFalse(result.audio_mixed)
        self.assertTrue(result.warnings)
        self.assertIn(str(narration), calls[-1]["command"])
        self.assertTrue(self.out.is_file())

    def test_normalisation_failure_falls_back_to_narration(self):
        class NormaliseFailRunner(Runner):
            def __call__(self, command, **kwargs):
                if "-af" in command and command[-1] != "-":
                    audio_filter = command[command.index("-af") + 1]
                    if audio_filter.startswith("loudnorm="):
                        self.calls.append({"command": list(command), **kwargs})
                        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"bad norm")
                return super().__call__(command, **kwargs)

        runner = NormaliseFailRunner()
        narration = support.write_tiny_wav(self.dir / "narration.wav")
        music_path = support.write_tiny_wav(self.dir / "music.wav")
        music = audio_mixer.AudioAsset(
            music_path, "music.wav", "https://audio.example/music", "CC0-1.0", "tense"
        )
        plan = audio_mixer.AudioPlan(mood="tense", music=music)

        result = HyperFramesRenderer(runner=runner).render(
            self.composition,
            self.out,
            audio=narration,
            audio_plan=plan,
            duration_s=13.0,
        )

        self.assertFalse(result.audio_mixed)
        self.assertIsNone(result.loudness)
        self.assertTrue(
            any("normalis" in warning for warning in result.warnings)
        )
        self.assertIn(str(narration), runner.calls[-1]["command"])
        self.assertTrue(self.out.is_file())

    def test_render_stages_share_one_2700_second_deadline(self):
        runner = Runner()
        narration = support.write_tiny_wav(self.dir / "narration.wav")
        music_path = support.write_tiny_wav(self.dir / "music.wav")
        music = audio_mixer.AudioAsset(
            music_path, "music.wav", "https://audio.example/music", "CC0-1.0", "tense"
        )
        plan = audio_mixer.AudioPlan(mood="tense", music=music)
        clock = iter((0.0, 0.0, 500.0, 800.0, 850.0, 860.0))

        with mock.patch.object(renderer_module.time, "monotonic", side_effect=lambda: next(clock)):
            HyperFramesRenderer(runner=runner).render(
                self.composition,
                self.out,
                audio=narration,
                audio_plan=plan,
                duration_s=13.0,
            )

        self.assertEqual(
            [call["timeout"] for call in runner.calls],
            [2700.0, 2200.0, 1900.0, 1850.0, 1840.0],
        )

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

    def test_nonzero_exit_keeps_error_lines_hidden_by_trace_tail(self):
        stderr = (b"Error: cannot decode clip scene-3.mp4\n"
                  + b"[INFO] [Render:trace] {\"phase\":\"x\"}\n" * 200)
        runner = Runner(code=1, stderr=stderr)
        with self.assertRaises(RenderFailed) as raised:
            HyperFramesRenderer(runner=runner).render(self.composition, self.out)
        self.assertIn("cannot decode clip scene-3.mp4", str(raised.exception))

    def test_missing_output_is_error(self):
        runner = Runner(create=False)
        with self.assertRaises(RenderFailed):
            HyperFramesRenderer(runner=runner).render(self.composition, self.out)

    def test_missing_composition_is_error(self):
        with self.assertRaises(RenderError):
            HyperFramesRenderer(runner=Runner()).render(self.dir / "missing.html", self.out)

    def test_renders_only_index_html_from_the_project_directory(self):
        other = self.project / "composition.html"
        other.write_text("<html></html>", encoding="utf-8")
        runner = Runner()
        with self.assertRaises(RenderError):
            HyperFramesRenderer(runner=runner).render(other, self.out)
        self.assertEqual(runner.calls, [])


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

    def test_render_environment_overrides_tmpdir_and_disables_the_lock(self):
        with mock.patch.dict(
            os.environ,
            {"TMPDIR": "/tmp", "HYPERFRAMES_RENDER_LOCK": "on", "TZ": "UTC"},
            clear=True,
        ):
            env = render_environment("/packages/vn-0001/.render-work-x/hf-tmp")
        self.assertEqual(env["TMPDIR"], "/packages/vn-0001/.render-work-x/hf-tmp")
        self.assertEqual(env["HYPERFRAMES_RENDER_LOCK"], "off")
        self.assertEqual(env["TZ"], "UTC")


if __name__ == "__main__":
    unittest.main()
