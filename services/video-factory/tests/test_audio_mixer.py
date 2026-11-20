"""Audio library selection and FFmpeg mix command tests; no media binaries committed."""
from __future__ import annotations

import importlib.util
import json
import math
import os
import pathlib
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
import wave

from tests import support

import audio_mixer
import timing


def tone_amplitude(
    path: pathlib.Path, *, frequency: float, start_s: float, end_s: float
) -> float:
    """Estimate a tone's peak amplitude in a WAV window by sine/cosine projection."""
    with wave.open(str(path), "rb") as handle:
        sample_rate = handle.getframerate()
        channels = handle.getnchannels()
        first = round(start_s * sample_rate)
        count = round((end_s - start_s) * sample_rate)
        handle.setpos(first)
        raw = handle.readframes(count)
    samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)
    left = samples[::channels]
    cosine = sine = 0.0
    for offset, sample in enumerate(left):
        angle = 2 * math.pi * frequency * (first + offset) / sample_rate
        value = sample / 32768.0
        cosine += value * math.cos(angle)
        sine += value * math.sin(angle)
    return 2 * math.hypot(cosine, sine) / max(1, len(left))


def wave_peak(path: pathlib.Path) -> float:
    """Highest absolute sample of a WAV, normalised to 1.0 (clipping guard)."""
    with wave.open(str(path), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)
    return max(abs(sample) for sample in samples) / 32768.0


class NarrationLevelTest(unittest.TestCase):
    def test_measures_pcm16_wav_rms_in_dbfs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            loud = support.write_tone_wav(
                root / "loud.wav",
                frequency=440,
                amplitude=0.2,
                duration_s=0.5,
                sample_rate=24_000,
            )
            quiet = support.write_tone_wav(
                root / "quiet.wav",
                frequency=440,
                amplitude=0.042,
                duration_s=0.5,
                sample_rate=24_000,
            )
            silent = support.write_tiny_wav(root / "silent.wav")

            # A continuous sine of amplitude 0.2 has RMS 0.2/sqrt(2) = -16.99 dBFS.
            self.assertAlmostEqual(audio_mixer.narration_rms_dbfs(loud), -16.99, delta=0.5)
            # The REVIEW table's quietest row (-30.5 dBFS) ducked only 0.08 dB.
            self.assertAlmostEqual(audio_mixer.narration_rms_dbfs(quiet), -30.55, delta=0.5)
            self.assertLess(
                audio_mixer.narration_rms_dbfs(quiet), audio_mixer.QUIET_NARRATION_DBFS
            )
            self.assertLess(
                audio_mixer.narration_rms_dbfs(silent), audio_mixer.QUIET_NARRATION_DBFS
            )

    def test_returns_none_when_level_cannot_be_measured(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            garbage = root / "garbage.wav"
            garbage.write_bytes(b"not a wav")

            self.assertIsNone(audio_mixer.narration_rms_dbfs(root / "missing.wav"))
            self.assertIsNone(audio_mixer.narration_rms_dbfs(garbage))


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

    def test_manifest_entry_without_source_or_license_is_ignored(self):
        (self.root / "music").mkdir()
        support.write_tiny_wav(self.root / "music" / "tense.wav")
        self.write_manifest(
            {
                "version": 1,
                "music": [
                    {"file": "music/tense.wav", "mood": "tense"},
                    {
                        "file": "music/tense.wav",
                        "mood": "tense",
                        "source": "https://audio.example/tense",
                        "license": "   ",
                    },
                ],
                "effects": [],
            }
        )

        plan = audio_mixer.select_audio(self.script, self.timeline, self.root)

        self.assertIsNone(plan.music)
        self.assertFalse(plan.has_audio)
        self.assertTrue(
            any("without source or license" in warning for warning in plan.warnings)
        )

    def test_emotion_and_audio_mood_are_not_mood_aliases(self):
        self.script["video"].pop("mood")
        self.script["video"]["emotion"] = "tense"
        self.script["video"]["audio_mood"] = "tense"
        (self.root / "music").mkdir()
        support.write_tiny_wav(self.root / "music" / "tense.wav")
        self.write_manifest(
            {
                "version": 1,
                "music": [
                    {
                        "file": "music/tense.wav",
                        "mood": "tense",
                        "source": "https://audio.example/tense",
                        "license": "CC0-1.0",
                    }
                ],
                "effects": [],
            }
        )

        plan = audio_mixer.select_audio(self.script, self.timeline, self.root)

        # Only video.mood selects a track; the dropped aliases must not leak in.
        self.assertIsNone(plan.mood)
        self.assertIsNone(plan.music)
        self.assertTrue(any("no default music track" in warning for warning in plan.warnings))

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

    def test_report_keeps_title_attribution_and_license_name_for_used_files(self):
        (self.root / "music").mkdir()
        (self.root / "sfx").mkdir()
        support.write_tiny_wav(self.root / "music" / "tense.wav")
        support.write_tiny_wav(self.root / "sfx" / "whoosh.wav")
        self.write_manifest(
            {
                "version": 1,
                "music": [
                    {
                        "file": "music/tense.wav",
                        "mood": "tense",
                        "source": "https://commons.wikimedia.org/wiki/File:Ten.se",
                        "license": "cc-by",
                        "license_name": "CC BY 4.0",
                        "title": "Ten",
                        "attribution": "An Artist",
                    }
                ],
                "effects": [
                    {
                        "file": "sfx/whoosh.wav",
                        "kind": "whoosh",
                        "source": "https://commons.wikimedia.org/wiki/File:Whoosh",
                        "license": "CC0-1.0",
                        "license_name": "CC0",
                        "title": "Whoosh",
                        "attribution": "An Artist",
                    }
                ],
            }
        )

        plan = audio_mixer.select_audio(self.script, self.timeline, self.root)
        report = plan.report(audio_mixed=True)

        self.assertEqual(plan.music.title, "Ten")
        self.assertEqual(plan.music.attribution, "An Artist")
        self.assertEqual(plan.music.license_name, "CC BY 4.0")
        by_kind = {item["kind"]: item for item in report["files"]}
        music, effect = by_kind["music"], by_kind["whoosh"]
        self.assertEqual(
            (music["title"], music["attribution"], music["license_name"]),
            ("Ten", "An Artist", "CC BY 4.0"),
        )
        self.assertEqual(
            (effect["title"], effect["attribution"], effect["license_name"]),
            ("Whoosh", "An Artist", "CC0"),
        )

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

    def test_rejected_non_slug_mood_warns_and_uses_default_track(self):
        self.script["video"]["mood"] = "Hồi hộp"
        track = self.root / "music" / "default.wav"
        support.write_tiny_wav(track)
        self.write_manifest(
            {
                "version": 1,
                "music": [
                    {
                        "file": "music/default.wav",
                        "mood": "default",
                        "source": "https://audio.example/default",
                        "license": "CC0-1.0",
                    }
                ],
                "effects": [],
            }
        )

        plan = audio_mixer.select_audio(self.script, self.timeline, self.root)

        self.assertIsNone(plan.mood)
        self.assertEqual(plan.music.relative_path, "music/default.wav")
        self.assertTrue(any("mood" in warning and "rejected" in warning for warning in plan.warnings))

    def test_no_mood_warning_does_not_claim_mood_was_unmatched(self):
        self.script["video"].pop("mood")
        track = self.root / "music" / "tense.wav"
        support.write_tiny_wav(track)
        self.write_manifest(
            {
                "version": 1,
                "music": [
                    {
                        "file": "music/tense.wav",
                        "mood": "tense",
                        "source": "https://audio.example/tense",
                        "license": "CC0-1.0",
                    }
                ],
                "effects": [],
            }
        )

        plan = audio_mixer.select_audio(self.script, self.timeline, self.root)

        self.assertIsNone(plan.music)
        self.assertTrue(any("no default music track" in warning for warning in plan.warnings))
        self.assertFalse(any("script mood" in warning for warning in plan.warnings))

    def test_unknown_manifest_license_warns_but_keeps_asset(self):
        track = self.root / "music" / "tense.wav"
        support.write_tiny_wav(track)
        self.write_manifest(
            {
                "version": 1,
                "music": [
                    {
                        "file": "music/tense.wav",
                        "mood": "tense",
                        "source": "https://audio.example/tense",
                        "license": "all-rights-reserved",
                    }
                ],
                "effects": [],
            }
        )

        plan = audio_mixer.select_audio(self.script, self.timeline, self.root)

        self.assertTrue(plan.has_audio)
        self.assertTrue(any("unknown audio license" in warning for warning in plan.warnings))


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

        graph = command[command.index("-filter_complex") + 1]

        self.assertEqual(command[0], "ffmpeg")
        self.assertIn("-stream_loop", command)
        self.assertEqual(graph.count("sidechaincompress"), 2)
        self.assertIn("level_sc=4", graph)
        self.assertIn("adelay=delays=4250", graph)
        self.assertIn("alimiter", graph)
        self.assertIn("level=disabled", graph)
        # Narration feeds the music ducking plus one sidechain per effect.
        self.assertIn("asplit=3", graph)
        # A 1.5 s cap and fade keep a long whoosh from running into the scene.
        self.assertIn("atrim=end=1.500", graph)
        self.assertIn("afade=t=out:st=1.250:d=0.250", graph)
        # Music fades out over the last 1.5 s instead of being hard-cut by -t.
        self.assertIn("afade=t=out:st=11.500:d=1.500", graph)
        self.assertEqual(command[-1], "mixed.wav")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required for the mix integration test")
    def test_ffmpeg_mix_duration_ducking_and_effect_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            narration = support.write_tone_wav(
                root / "narration.wav",
                frequency=440,
                amplitude=0.2,
                duration_s=5.0,
                active=(0.8, 2.8),
            )
            music_path = support.write_tone_wav(
                root / "music.wav", frequency=1000, amplitude=0.4, duration_s=1.0
            )
            effect_path = support.write_tone_wav(
                root / "whoosh.wav", frequency=3000, amplitude=0.8, duration_s=0.25
            )
            output = root / "mixed.wav"
            music = audio_mixer.AudioAsset(
                music_path, "music.wav", "https://audio.example/music", "CC0-1.0", "tense"
            )
            effect = audio_mixer.ScheduledEffect(
                audio_mixer.AudioAsset(
                    effect_path, "whoosh.wav", "https://audio.example/whoosh", "CC0-1.0", "whoosh"
                ),
                3.25,
                "s2",
            )
            command = audio_mixer.build_mix_command(
                narration,
                output,
                duration_s=5.0,
                music=music,
                effects=(effect,),
            )
            completed = subprocess.run(
                command, capture_output=True, timeout=30, check=False
            )
            self.assertEqual(completed.returncode, 0, completed.stderr.decode(errors="replace"))

            with wave.open(str(output), "rb") as mixed:
                duration = mixed.getnframes() / mixed.getframerate()
            self.assertAlmostEqual(duration, 5.0, delta=0.02)
            self.assertGreater(
                audio_mixer.narration_rms_dbfs(narration), audio_mixer.QUIET_NARRATION_DBFS
            )

            dry_music = tone_amplitude(output, frequency=1000, start_s=0.2, end_s=0.7)
            ducked_music = tone_amplitude(output, frequency=1000, start_s=1.4, end_s=1.9)
            ducking_db = 20 * math.log10(dry_music / ducked_music)
            # level_sc=1 only reached ~9 dB on the same input, so 12 dB proves the
            # sidechain guard is actually lifting the narration before detection.
            self.assertGreaterEqual(ducking_db, 12.0, f"measured ducking was {ducking_db:.2f} dB")
            narration_amplitude = tone_amplitude(
                output, frequency=440, start_s=1.4, end_s=1.9
            )
            # Mono narration is up-mixed to stereo with a power-preserving matrix,
            # so the per-channel level is the input amplitude / sqrt(2), not the
            # input amplitude. Distortion would change this projection.
            self.assertAlmostEqual(narration_amplitude, 0.2 / math.sqrt(2), delta=0.01)
            self.assertLessEqual(wave_peak(output), 0.951)

            before_effect = tone_amplitude(output, frequency=3000, start_s=2.8, end_s=3.2)
            at_effect = tone_amplitude(output, frequency=3000, start_s=3.35, end_s=3.6)
            self.assertGreater(at_effect, before_effect * 5 + 0.005)


    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required for the SFX masking test")
    def test_ffmpeg_ducks_a_long_effect_under_the_first_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            narration = support.write_tone_wav(
                root / "narration.wav",
                frequency=440,
                amplitude=0.2,
                duration_s=3.0,
                active=(0.0, 1.5),
            )
            effect = audio_mixer.ScheduledEffect(
                audio_mixer.AudioAsset(
                    support.write_tone_wav(
                        root / "whoosh.wav",
                        frequency=3000,
                        amplitude=0.8,
                        duration_s=3.0,
                    ),
                    "whoosh.wav",
                    "https://audio.example/whoosh",
                    "CC0-1.0",
                    "whoosh",
                ),
                1.0,
                "s2",
            )
            output = root / "mixed.wav"
            command = audio_mixer.build_mix_command(
                narration,
                output,
                duration_s=3.0,
                music=None,
                effects=(effect,),
            )
            completed = subprocess.run(command, capture_output=True, timeout=30, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr.decode(errors="replace"))

            # Narration keeps its level in the first 300 ms of the scene; the
            # 3000 Hz whoosh is ducked under it instead of masking the words.
            narration_level = tone_amplitude(output, frequency=440, start_s=1.05, end_s=1.3)
            self.assertAlmostEqual(narration_level, 0.2 / math.sqrt(2), delta=0.01)
            ducked_effect = tone_amplitude(output, frequency=3000, start_s=1.05, end_s=1.3)
            dry_effect = tone_amplitude(output, frequency=3000, start_s=1.6, end_s=1.9)
            self.assertGreater(dry_effect, 0.01)
            self.assertLess(ducked_effect, dry_effect * 0.8)
            # The effect is capped at 1.5 s after its start (2.5 s) and faded out.
            after_effect = tone_amplitude(output, frequency=3000, start_s=2.6, end_s=2.9)
            self.assertLess(after_effect, 0.005)


class LoudnessNormalisationTest(unittest.TestCase):
    def test_builds_two_pass_loudnorm_commands_for_shorts_target(self):
        measure = audio_mixer.build_loudness_measure_command("narration.wav")
        self.assertEqual(measure[0], "ffmpeg")
        measure_filter = measure[measure.index("-af") + 1]
        self.assertTrue(measure_filter.startswith("loudnorm="))
        self.assertIn("I=-14", measure_filter)
        self.assertIn("TP=-1.5", measure_filter)
        self.assertIn("print_format=json", measure_filter)
        self.assertEqual(measure[-1], "-")

        measurement = audio_mixer.LoudnessMeasurement(
            integrated_lufs=-19.0,
            true_peak_dbtp=-4.0,
            lra=4.0,
            threshold_lufs=-29.0,
            offset=-0.4,
        )
        command = audio_mixer.build_loudnorm_command(
            "narration.wav", "normalised.wav", measurement=measurement
        )
        normalise_filter = command[command.index("-af") + 1]
        self.assertIn("measured_I=-19.00", normalise_filter)
        self.assertIn("linear=true", normalise_filter)
        self.assertEqual(command[-1], "normalised.wav")

        single_pass = audio_mixer.build_loudnorm_command(
            "narration.wav", "normalised.wav"
        )
        single_filter = single_pass[single_pass.index("-af") + 1]
        self.assertNotIn("measured_I", single_filter)
        self.assertNotIn("linear=true", single_filter)

    def test_parses_loudnorm_measurement_and_output_blocks(self):
        measured = audio_mixer.parse_loudnorm_measurement(
            b"""[Parsed_loudnorm_0 @ 0x1]
{
\t"input_i" : "-19.10",
\t"input_tp" : "-4.20",
\t"input_lra" : "4.00",
\t"input_thresh" : "-29.10",
\t"output_i" : "-13.80",
\t"output_tp" : "-8.00",
\t"target_offset" : "-0.30"
}
"""
        )
        self.assertIsNotNone(measured)
        self.assertAlmostEqual(measured.integrated_lufs, -19.1)
        self.assertAlmostEqual(measured.true_peak_dbtp, -4.2)
        self.assertAlmostEqual(measured.offset, -0.3)

        loudness = audio_mixer.parse_loudness(
            b"""[Parsed_loudnorm_0 @ 0x1]
{
\t"input_i" : "-19.10",
\t"output_i" : "-14.02",
\t"output_tp" : "-2.30"
}
""",
            mode="two-pass",
        )
        self.assertIsNotNone(loudness)
        self.assertAlmostEqual(loudness.integrated_lufs, -14.02)
        self.assertAlmostEqual(loudness.true_peak_dbtp, -2.3)
        self.assertEqual(loudness.mode, "two-pass")

    def test_silent_input_has_no_linear_measurement(self):
        silent = b"""{
\t"input_i" : "-inf",
\t"input_tp" : "-inf",
\t"input_lra" : "0.00",
\t"input_thresh" : "-70.00",
\t"target_offset" : "inf"
}
"""
        self.assertIsNone(audio_mixer.parse_loudnorm_measurement(silent))
        self.assertIsNone(audio_mixer.parse_loudness(silent, mode="single-pass"))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required for the loudness integration test")
    def test_ffmpeg_two_pass_normalises_the_mix_to_short_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            narration = support.write_tone_wav(
                root / "narration.wav",
                frequency=440,
                amplitude=0.2,
                duration_s=5.0,
            )
            music = audio_mixer.AudioAsset(
                support.write_tone_wav(
                    root / "music.wav", frequency=1000, amplitude=0.4, duration_s=1.0
                ),
                "music.wav",
                "https://audio.example/music",
                "CC0-1.0",
                "tense",
            )
            effect = audio_mixer.ScheduledEffect(
                audio_mixer.AudioAsset(
                    support.write_tone_wav(
                        root / "whoosh.wav",
                        frequency=3000,
                        amplitude=0.8,
                        duration_s=0.25,
                    ),
                    "whoosh.wav",
                    "https://audio.example/whoosh",
                    "CC0-1.0",
                    "whoosh",
                ),
                2.0,
                "s2",
            )
            mixed = root / "mixed.wav"
            mix = subprocess.run(
                audio_mixer.build_mix_command(
                    narration,
                    mixed,
                    duration_s=5.0,
                    music=music,
                    effects=(effect,),
                ),
                capture_output=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(mix.returncode, 0, mix.stderr.decode(errors="replace"))

            measured = subprocess.run(
                audio_mixer.build_loudness_measure_command(mixed),
                capture_output=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(
                measured.returncode, 0, measured.stderr.decode(errors="replace")
            )
            measurement = audio_mixer.parse_loudnorm_measurement(measured.stderr)
            self.assertIsNotNone(measurement, measured.stderr.decode(errors="replace"))

            normalised = root / "normalised.wav"
            started = time.monotonic()
            applied = subprocess.run(
                audio_mixer.build_loudnorm_command(
                    mixed, normalised, measurement=measurement
                ),
                capture_output=True,
                timeout=60,
                check=False,
            )
            elapsed = time.monotonic() - started
            self.assertEqual(
                applied.returncode, 0, applied.stderr.decode(errors="replace")
            )
            loudness = audio_mixer.parse_loudness(applied.stderr, mode="two-pass")
            self.assertIsNotNone(loudness, applied.stderr.decode(errors="replace"))
            self.assertAlmostEqual(loudness.integrated_lufs, -14.0, delta=1.0)
            self.assertLessEqual(loudness.true_peak_dbtp, -1.5)
            self.assertEqual(loudness.mode, "two-pass")
            self.assertLess(elapsed, 10.0)
            with wave.open(str(normalised), "rb") as handle:
                self.assertAlmostEqual(
                    handle.getnframes() / handle.getframerate(), 5.0, delta=0.02
                )
                self.assertEqual(handle.getnchannels(), 2)

            # Measure the file itself instead of trusting the pass that wrote it.
            verified = subprocess.run(
                audio_mixer.build_loudness_measure_command(normalised),
                capture_output=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(
                verified.returncode, 0, verified.stderr.decode(errors="replace")
            )
            verified_measurement = audio_mixer.parse_loudnorm_measurement(
                verified.stderr
            )
            self.assertIsNotNone(
                verified_measurement, verified.stderr.decode(errors="replace")
            )
            self.assertAlmostEqual(
                verified_measurement.integrated_lufs, -14.0, delta=1.0
            )


class AudioLibraryContainmentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.library = self.base / "audio"
        (self.library / "music").mkdir(parents=True)
        self.script = support.script_doc()
        self.script["video"]["mood"] = "tense"
        self.timeline = timing.build_timeline(
            self.script["scenes"], support.sentence_durations(self.script)
        )
        self.outside = self.base / "outside.wav"
        support.write_tiny_wav(self.outside)

    def tearDown(self):
        self.tmp.cleanup()

    def write_manifest(self, file_path):
        (self.library / "manifest.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "music": [
                        {
                            "file": file_path,
                            "mood": "tense",
                            "source": "https://audio.example/tense",
                            "license": "CC0-1.0",
                        }
                    ],
                    "effects": [],
                }
            ),
            encoding="utf-8",
        )

    def assert_rejected(self, plan):
        self.assertIsNone(plan.music)
        self.assertFalse(plan.has_audio)
        self.assertTrue(any("unsafe" in warning for warning in plan.warnings))

    def test_absolute_manifest_path_is_rejected(self):
        self.write_manifest(str(self.outside))

        self.assert_rejected(audio_mixer.select_audio(self.script, self.timeline, self.library))

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink cần POSIX")
    def test_symlinked_file_is_rejected(self):
        link = self.library / "music" / "tense.wav"
        os.symlink(self.outside, link)
        self.write_manifest("music/tense.wav")

        self.assert_rejected(audio_mixer.select_audio(self.script, self.timeline, self.library))

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink cần POSIX")
    def test_symlinked_directory_is_rejected(self):
        real_dir = self.base / "real-music"
        real_dir.mkdir()
        support.write_tiny_wav(real_dir / "tense.wav")
        (self.library / "music").rmdir()
        os.symlink(real_dir, self.library / "music")
        self.write_manifest("music/tense.wav")

        self.assert_rejected(audio_mixer.select_audio(self.script, self.timeline, self.library))

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink cần POSIX")
    def test_symlinked_library_root_is_rejected(self):
        support.write_tiny_wav(self.library / "music" / "tense.wav")
        self.write_manifest("music/tense.wav")
        link = self.base / "audio-link"
        os.symlink(self.library, link)

        plan = audio_mixer.select_audio(self.script, self.timeline, link)

        self.assertIsNone(plan.music)
        self.assertFalse(plan.has_audio)
        self.assertTrue(any("manifest unavailable" in warning for warning in plan.warnings))


class LicenceCatalogueSyncTest(unittest.TestCase):
    def test_audio_catalogue_matches_the_scene_script_catalogue(self):
        path = (
            pathlib.Path(__file__).resolve().parents[3]
            / "scripts"
            / "scene_script.py"
        )
        spec = importlib.util.spec_from_file_location("scene_script_catalogue", path)
        self.assertIsNotNone(spec)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        # Audio không được tự khai là AI để né duyệt giấy phép.
        self.assertEqual(audio_mixer.AUDIO_LICENSES, module.LICENSES - {"ai-generated"})
        self.assertEqual(audio_mixer.AUDIO_LICENSE_ALIASES, module.LICENSE_ALIASES)


if __name__ == "__main__":
    unittest.main()
