"""Audio library selection and FFmpeg mix command tests; no media binaries committed."""
from __future__ import annotations

import json
import pathlib
import tempfile
import unittest

from tests import support

import audio_mixer
import timing


class AudioLibraryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "audio"
        self.root.mkdir()
        self.script = support.script_doc()
        self.script["video"]["mood"] = "tense"
        self.timeline = timing.build_timeline(
            self.script["scenes"], support.sentence_durations(self.script)
        )

    def tearDown(self):
        self.tmp.cleanup()

    def write_manifest(self, manifest):
        (self.root / "manifest.json").write_text(
            json.dumps(manifest), encoding="utf-8"
        )

    def test_missing_library_returns_warning_and_no_audio(self):
        plan = audio_mixer.select_audio(self.script, self.timeline, self.root / "missing")

        self.assertIsNone(plan.music)
        self.assertEqual(plan.effects, ())
        self.assertTrue(plan.warnings)
        self.assertFalse(plan.has_audio)

    def test_selects_music_by_script_mood_and_effects_at_scene_starts(self):
        (self.root / "music").mkdir()
        (self.root / "sfx").mkdir()
        support.write_tiny_wav(self.root / "music" / "tense.wav")
        support.write_tiny_wav(self.root / "music" / "default.wav")
        support.write_tiny_wav(self.root / "sfx" / "whoosh.wav")
        self.write_manifest(
            {
                "version": 1,
                "music": [
                    {
                        "file": "music/default.wav",
                        "mood": "default",
                        "source": "https://audio.example/default",
                        "license": "CC0-1.0",
                    },
                    {
                        "file": "music/tense.wav",
                        "mood": "tense",
                        "source": "https://audio.example/tense",
                        "license": "CC-BY-4.0",
                    },
                ],
                "effects": [
                    {
                        "file": "sfx/whoosh.wav",
                        "kind": "whoosh",
                        "source": "https://audio.example/whoosh",
                        "license": "CC0-1.0",
                    }
                ],
            }
        )

        plan = audio_mixer.select_audio(self.script, self.timeline, self.root)

        self.assertEqual(plan.mood, "tense")
        self.assertEqual(plan.music.relative_path, "music/tense.wav")
        self.assertEqual(plan.music.license, "CC-BY-4.0")
        self.assertEqual(
            [(effect.scene_id, effect.start_s) for effect in plan.effects],
            [("s2", 4.0), ("s3", 9.0)],
        )
        report = plan.report(audio_mixed=True)
        self.assertEqual(
            {(item["file"], item["source"], item["license"]) for item in report["files"]},
            {
                (
                    "music/tense.wav",
                    "https://audio.example/tense",
                    "CC-BY-4.0",
                ),
                (
                    "sfx/whoosh.wav",
                    "https://audio.example/whoosh",
                    "CC0-1.0",
                ),
            },
        )
        failed_mix_report = plan.report(
            audio_mixed=False, warnings=("audio mixing failed; rendered with narration only",)
        )
        self.assertEqual(failed_mix_report["files"], [])
        self.assertFalse(failed_mix_report["mixed"])

    def test_rejects_manifest_path_traversal_without_failing_render_plan(self):
        self.write_manifest(
            {
                "version": 1,
                "music": [
                    {
                        "file": "../outside.wav",
                        "mood": "tense",
                        "source": "https://audio.example/track",
                        "license": "CC0-1.0",
                    }
                ],
                "effects": [],
            }
        )

        plan = audio_mixer.select_audio(self.script, self.timeline, self.root)

        self.assertIsNone(plan.music)
        self.assertFalse(plan.has_audio)
        self.assertTrue(any("unsafe" in warning for warning in plan.warnings))


class MixCommandTest(unittest.TestCase):
    def test_builds_ducked_music_and_delayed_effect_filter_graph(self):
        music = audio_mixer.AudioAsset(
            pathlib.Path("/audio/music.wav"),
            "music.wav",
            "https://audio.example/music",
            "CC0-1.0",
            "tense",
        )
        effect_asset = audio_mixer.AudioAsset(
            pathlib.Path("/audio/whoosh.wav"),
            "whoosh.wav",
            "https://audio.example/whoosh",
            "CC0-1.0",
            "whoosh",
        )
        effect = audio_mixer.ScheduledEffect(effect_asset, 4.25, "s2")
        command = audio_mixer.build_mix_command(
            "narration.wav",
            "mixed.wav",
            duration_s=13,
            music=music,
            effects=(effect,),
        )

        self.assertEqual(command[0], "ffmpeg")
        self.assertIn("-stream_loop", command)
        self.assertIn("sidechaincompress", command[command.index("-filter_complex") + 1])
        self.assertIn("adelay=delays=4250", command[command.index("-filter_complex") + 1])
        self.assertIn("alimiter", command[command.index("-filter_complex") + 1])
        self.assertIn("level=disabled", command[command.index("-filter_complex") + 1])
        self.assertEqual(command[-1], "mixed.wav")


if __name__ == "__main__":
    unittest.main()
