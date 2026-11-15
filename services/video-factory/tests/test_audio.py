"""Test thư viện âm thanh, chọn nhạc/hiệu ứng và lệnh trộn ffmpeg.

Không cần mạng, không cần ffmpeg cho phần lớn test: lệnh trộn được kiểm bằng
danh sách tham số. Test trộn thật chỉ chạy khi máy có ffmpeg.
"""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest
import wave
from unittest import mock

from tests import support  # noqa: F401

import audio
import timing

CONTENT_ID = "vn-0001"


write_silent_wav = support.write_silent_wav


def manifest(entries, *, version: int = 1) -> dict:
    return {"version": version, "files": list(entries)}


def entry(name, kind, *, moods=(), tags=(), source="https://example.org/audio", license="CC0"):
    return {
        "file": name,
        "kind": kind,
        "mood": list(moods),
        "tags": list(tags),
        "source": source,
        "license": license,
    }


def make_library(root: pathlib.Path, entries, *, create=True) -> pathlib.Path:
    root.mkdir(parents=True, exist_ok=True)
    for item in entries:
        if create:
            write_silent_wav(root / item["file"])
    (root / audio.MANIFEST_NAME).write_text(
        json.dumps(manifest(entries)), encoding="utf-8"
    )
    return root


def script(moods=None, tags=None) -> dict:
    doc = support.script_doc()
    if moods is not None:
        doc["video"]["mood"] = moods
    if tags is not None:
        doc["video"]["tags"] = tags
    return doc


def make_timeline(doc=None) -> timing.Timeline:
    payload = doc or support.script_doc()
    return timing.build_timeline(payload["scenes"], support.sentence_durations(payload))


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "audio"

    def tearDown(self):
        self.tmp.cleanup()

    def test_manifest_lists_kind_mood_source_and_license(self):
        make_library(
            self.root,
            [
                entry("music/calm.mp3", "music", moods=["calm"], tags=["story"]),
                entry("sfx/whoosh.wav", "sfx", tags=["whoosh"]),
            ],
        )
        library = audio.load_library(self.root)
        self.assertEqual(library.status, "ready")
        self.assertEqual([item.relative_path for item in library.music], ["music/calm.mp3"])
        self.assertEqual([item.relative_path for item in library.sfx], ["sfx/whoosh.wav"])
        item = library.music[0]
        self.assertEqual(item.moods, ("calm",))
        self.assertEqual(item.tags, ("story",))
        self.assertEqual(item.source, "https://example.org/audio")
        self.assertEqual(item.license, "CC0")

    def test_files_without_a_manifest_entry_are_ignored(self):
        make_library(self.root, [entry("music/calm.mp3", "music")])
        write_silent_wav(self.root / "music" / "not-listed.mp3")
        library = audio.load_library(self.root)
        self.assertEqual([item.relative_path for item in library.music], ["music/calm.mp3"])

    def test_missing_library_is_disabled_not_an_error(self):
        library = audio.load_library(None)
        self.assertEqual(library.status, "disabled")
        self.assertEqual(library.music, ())
        self.assertEqual(library.sfx, ())

    def test_missing_directory_is_reported_as_missing(self):
        library = audio.load_library(pathlib.Path(self.tmp.name) / "nope")
        self.assertEqual(library.status, "missing")
        self.assertTrue(library.warnings)

    def test_empty_manifest_is_reported_as_empty(self):
        self.root.mkdir()
        (self.root / audio.MANIFEST_NAME).write_text('{"version": 1, "files": []}', encoding="utf-8")
        library = audio.load_library(self.root)
        self.assertEqual(library.status, "empty")
        self.assertTrue(library.warnings)

    def test_invalid_manifest_never_raises(self):
        self.root.mkdir()
        (self.root / audio.MANIFEST_NAME).write_text("{not json", encoding="utf-8")
        library = audio.load_library(self.root)
        self.assertEqual(library.status, "missing")
        self.assertTrue(library.warnings)

    def test_entries_missing_source_or_license_are_skipped(self):
        self.root.mkdir()
        for item in (entry("music/a.mp3", "music"), entry("music/b.mp3", "music")):
            write_silent_wav(self.root / item["file"])
        bad_source = entry("music/a.mp3", "music")
        bad_source["source"] = ""
        bad_license = entry("music/b.mp3", "music")
        bad_license["license"] = ""
        (self.root / audio.MANIFEST_NAME).write_text(
            json.dumps(manifest([bad_source, bad_license])), encoding="utf-8"
        )
        library = audio.load_library(self.root)
        self.assertEqual(library.status, "empty")
        # Hai mục lỗi + một cảnh báo tổng "không có file dùng được".
        self.assertEqual(len(library.warnings), 3)

    def test_unknown_kind_is_skipped(self):
        self.root.mkdir()
        write_silent_wav(self.root / "music/a.mp3")
        (self.root / audio.MANIFEST_NAME).write_text(
            json.dumps(manifest([entry("music/a.mp3", "podcast")])), encoding="utf-8"
        )
        library = audio.load_library(self.root)
        self.assertEqual(library.status, "empty")

    def test_escape_path_is_refused(self):
        self.root.mkdir()
        write_silent_wav(pathlib.Path(self.tmp.name) / "outside.mp3")
        (self.root / audio.MANIFEST_NAME).write_text(
            json.dumps(manifest([entry("../outside.mp3", "music")])), encoding="utf-8"
        )
        library = audio.load_library(self.root)
        self.assertEqual(library.status, "empty")
        self.assertTrue(library.warnings)

    def test_absolute_path_is_refused(self):
        outside = write_silent_wav(pathlib.Path(self.tmp.name) / "outside.mp3")
        self.root.mkdir()
        (self.root / audio.MANIFEST_NAME).write_text(
            json.dumps(manifest([entry(str(outside), "music")])), encoding="utf-8"
        )
        library = audio.load_library(self.root)
        self.assertEqual(library.status, "empty")
        self.assertTrue(library.warnings)

    def test_absolute_path_that_resolves_inside_the_library_is_refused(self):
        # pathlib ghép đường dẫn tuyệt đối vào root nên containment check vẫn qua;
        # manifest phải bị từ chối ngay vì report sẽ ghi đường dẫn tuyệt đối.
        self.root.mkdir(parents=True, exist_ok=True)
        inside = write_silent_wav(self.root / "music" / "a.mp3")
        (self.root / audio.MANIFEST_NAME).write_text(
            json.dumps(manifest([entry(str(inside), "music")])), encoding="utf-8"
        )
        library = audio.load_library(self.root)
        self.assertEqual(library.status, "empty")
        self.assertTrue(
            any("tuyệt đối" in warning for warning in library.warnings), library.warnings
        )

    def test_relative_library_root_resolves_to_absolute_paths(self):
        make_library(
            self.root,
            [entry("music/a.mp3", "music"), entry("sfx/pop.wav", "sfx", tags=["pop"])],
        )
        relative = pathlib.Path(os.path.relpath(self.root, pathlib.Path.cwd()))
        self.assertFalse(relative.is_absolute())
        library = audio.load_library(relative)
        self.assertEqual(library.status, "ready")
        for item in (*library.music, *library.sfx):
            self.assertTrue(item.path.is_absolute(), item.path)
            # report giữ đường dẫn tương đối trong manifest.
            self.assertFalse(item.relative_path.startswith("/"))

    @unittest.skipUnless(os.name == "posix", "symlink chỉ có trên POSIX")
    def test_symlinked_file_is_refused(self):
        outside = write_silent_wav(pathlib.Path(self.tmp.name) / "outside.mp3")
        self.root.mkdir()
        (self.root / "music").mkdir()
        (self.root / "music" / "link.mp3").symlink_to(outside)
        (self.root / audio.MANIFEST_NAME).write_text(
            json.dumps(manifest([entry("music/link.mp3", "music")])), encoding="utf-8"
        )
        library = audio.load_library(self.root)
        self.assertEqual(library.status, "empty")
        self.assertTrue(library.warnings)


class SelectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "audio"
        self.doc = support.script_doc()
        self.timeline = make_timeline(self.doc)

    def tearDown(self):
        self.tmp.cleanup()

    def test_music_is_deterministic_for_the_same_content_id(self):
        names = ["music/a.mp3", "music/b.mp3", "music/c.mp3", "music/d.mp3"]
        make_library(self.root, [entry(name, "music", moods=["calm"]) for name in names])
        first = audio.plan_audio(audio.load_library(self.root), self.doc, self.timeline, seed=CONTENT_ID)
        second = audio.plan_audio(audio.load_library(self.root), self.doc, self.timeline, seed=CONTENT_ID)
        self.assertIsNotNone(first.music)
        self.assertEqual(first.music.entry.relative_path, second.music.entry.relative_path)

    def test_choice_does_not_depend_on_manifest_order(self):
        names = ["music/a.mp3", "music/b.mp3", "music/c.mp3", "music/d.mp3", "music/e.mp3"]
        make_library(self.root, [entry(name, "music") for name in names])
        first = audio.plan_audio(audio.load_library(self.root), self.doc, self.timeline, seed=CONTENT_ID)
        other_root = pathlib.Path(self.tmp.name) / "audio-reversed"
        make_library(other_root, [entry(name, "music") for name in reversed(names)])
        second = audio.plan_audio(audio.load_library(other_root), self.doc, self.timeline, seed=CONTENT_ID)
        self.assertEqual(first.music.entry.relative_path, second.music.entry.relative_path)

    def test_music_prefers_a_track_matching_the_script_mood(self):
        entries = [entry(f"music/filler-{index}.mp3", "music", moods=["epic"]) for index in range(6)]
        entries.append(entry("music/calm.mp3", "music", moods=["calm"], tags=["story"]))
        make_library(self.root, entries)
        doc = script(moods=["calm"])
        plan = audio.plan_audio(audio.load_library(self.root), doc, make_timeline(doc), seed=CONTENT_ID)
        self.assertTrue(plan.music.matched)
        self.assertEqual(plan.music.entry.relative_path, "music/calm.mp3")

    def test_loose_tag_matches_the_script_tags(self):
        entries = [entry(f"music/filler-{index}.mp3", "music", moods=["epic"]) for index in range(4)]
        entries.append(entry("music/mystery.mp3", "music", tags=["bi-an"]))
        make_library(self.root, entries)
        doc = script(moods=["trầm"], tags=["Bí-ẩn"])
        plan = audio.plan_audio(audio.load_library(self.root), doc, make_timeline(doc), seed=CONTENT_ID)
        self.assertEqual(plan.music.entry.relative_path, "music/mystery.mp3")

    def test_script_moods_fall_back_to_frame_and_channel(self):
        self.assertEqual(audio.script_moods(self.doc), ("chuyen-la", "vn"))
        doc = script(moods=["Điềm tĩnh"], tags=["Ke chuyen"])
        self.assertEqual(audio.script_moods(doc), ("diem-tinh", "ke-chuyen"))

    def test_no_music_in_library_leaves_the_voice_only(self):
        make_library(self.root, [entry("sfx/whoosh.wav", "sfx", tags=["whoosh"])])
        plan = audio.plan_audio(audio.load_library(self.root), self.doc, self.timeline, seed=CONTENT_ID)
        self.assertIsNone(plan.music)
        self.assertTrue(plan.mixed)

    def test_sfx_sit_on_the_scene_timeline(self):
        make_library(
            self.root,
            [
                entry("music/a.mp3", "music"),
                entry("sfx/whoosh.wav", "sfx", tags=["whoosh"]),
                entry("sfx/pop.wav", "sfx", tags=["pop"]),
                entry("sfx/hit.wav", "sfx", tags=["hit"]),
            ],
        )
        plan = audio.plan_audio(audio.load_library(self.root), self.doc, self.timeline, seed=CONTENT_ID)
        expected_starts = [round(scene.start_s, 3) for scene in self.timeline.scenes]
        self.assertEqual([item.at_s for item in plan.sfx], expected_starts)
        self.assertEqual([item.scene_id for item in plan.sfx], ["s1", "s2", "s3"])
        self.assertEqual([item.role for item in plan.sfx], ["pop", "whoosh", "hit"])
        for item in plan.sfx:
            self.assertEqual(item.entry.kind, "sfx")

    def test_sfx_fall_back_to_any_effect_when_role_is_missing(self):
        make_library(
            self.root,
            [entry("music/a.mp3", "music"), entry("sfx/only.wav", "sfx", tags=["riser"])],
        )
        plan = audio.plan_audio(audio.load_library(self.root), self.doc, self.timeline, seed=CONTENT_ID)
        self.assertEqual(len(plan.sfx), 3)
        self.assertEqual({item.entry.relative_path for item in plan.sfx}, {"sfx/only.wav"})

    def test_missing_library_plan_is_empty_with_a_warning(self):
        library = audio.load_library(pathlib.Path(self.tmp.name) / "missing")
        plan = audio.plan_audio(library, self.doc, self.timeline, seed=CONTENT_ID)
        self.assertFalse(plan.mixed)
        self.assertEqual(plan.status, "missing")
        self.assertTrue(plan.warnings)
        report = audio.audio_report(plan, mixed=False)
        self.assertFalse(report["mixed"])
        self.assertEqual(report["music"], None)
        self.assertEqual(report["sfx"], [])
        self.assertEqual(report["target_lufs"], audio.TARGET_LUFS)

    def test_report_lists_every_used_file_with_source_and_license(self):
        make_library(
            self.root,
            [
                entry("music/a.mp3", "music", source="https://example.org/music", license="Pixabay License"),
                entry("sfx/pop.wav", "sfx", tags=["pop"], source="https://example.org/sfx", license="CC0"),
                entry("sfx/hit.wav", "sfx", tags=["hit"], source="https://example.org/sfx", license="CC0"),
                entry("sfx/whoosh.wav", "sfx", tags=["whoosh"], source="https://example.org/sfx", license="CC0"),
            ],
        )
        plan = audio.plan_audio(audio.load_library(self.root), self.doc, self.timeline, seed=CONTENT_ID)
        report = audio.audio_report(plan, mixed=True)
        self.assertTrue(report["mixed"])
        self.assertEqual(report["music"]["file"], "music/a.mp3")
        self.assertEqual(report["music"]["source"], "https://example.org/music")
        self.assertEqual(report["music"]["license"], "Pixabay License")
        self.assertEqual(len(report["sfx"]), 3)
        for item in report["sfx"]:
            self.assertTrue(item["file"].startswith("sfx/"))
            self.assertEqual(item["source"], "https://example.org/sfx")
            self.assertEqual(item["license"], "CC0")
            self.assertIn("at_s", item)
            self.assertIn("scene_id", item)


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "audio"
        self.doc = support.script_doc()
        self.timeline = make_timeline(self.doc)
        make_library(
            self.root,
            [
                entry("music/a.mp3", "music"),
                entry("sfx/whoosh.wav", "sfx", tags=["whoosh"]),
                entry("sfx/pop.wav", "sfx", tags=["pop"]),
                entry("sfx/hit.wav", "sfx", tags=["hit"]),
            ],
        )
        self.plan = audio.plan_audio(
            audio.load_library(self.root), self.doc, self.timeline, seed=CONTENT_ID
        )
        self.voice = write_silent_wav(pathlib.Path(self.tmp.name) / "narration.wav", 1.0)
        self.out = pathlib.Path(self.tmp.name) / "narration-mix.wav"

    def tearDown(self):
        self.tmp.cleanup()

    def test_mix_command_loops_music_fades_ducks_and_places_sfx(self):
        mixer = audio.FfmpegMixer()
        command = mixer.build_command(self.voice, self.plan, self.out, self.timeline.total_s)
        self.assertEqual(command[0], "ffmpeg")
        self.assertEqual(command[command.index("-stream_loop") + 1], "-1")
        self.assertIn("-filter_complex", command)
        graph = command[command.index("-filter_complex") + 1]
        self.assertIn("afade=t=in:st=0", graph)
        self.assertIn("afade=t=out:st=", graph)
        self.assertIn("sidechaincompress", graph)
        self.assertIn("adelay=delays=4000:all=1", graph)
        self.assertIn("adelay=delays=9000:all=1", graph)
        self.assertIn("amix=inputs=5:duration=first", graph)
        self.assertIn(f"loudnorm=I={audio.TARGET_LUFS:g}:TP={audio.TRUE_PEAK_DBTP:g}", graph)
        self.assertEqual(command[command.index("-map") + 1], "[out]")
        self.assertEqual(command[command.index("-ar") + 1], "48000")
        self.assertEqual(command[command.index("-ac") + 1], "2")
        self.assertEqual(command[command.index("-c:a") + 1], "pcm_s16le")
        self.assertEqual(command[-3:], ["-f", "wav", str(self.out)])
        for pick in self.plan.sfx:
            self.assertIn(str(pick.entry.path), command)

    def test_sfx_only_graph_has_no_music_input_or_sidechain(self):
        library = pathlib.Path(self.tmp.name) / "sfx-only"
        make_library(library, [entry("sfx/whoosh.wav", "sfx", tags=["whoosh"])])
        plan = audio.plan_audio(audio.load_library(library), self.doc, self.timeline, seed=CONTENT_ID)
        self.assertIsNone(plan.music)
        command = audio.FfmpegMixer().build_command(
            self.voice, plan, self.out, self.timeline.total_s
        )
        graph = command[command.index("-filter_complex") + 1]
        self.assertNotIn("sidechaincompress", graph)
        self.assertNotIn("-stream_loop", command)
        self.assertIn("[1:a]", graph)
        self.assertIn("amix=inputs=4:duration=first", graph)

    def test_short_video_fades_stay_inside_the_clip(self):
        graph = audio.build_filter_graph(self.plan, 2.0)
        self.assertIn("afade=t=out:st=", graph)
        self.assertNotIn("afade=t=out:st=-", graph)
        start = float(graph.split("afade=t=out:st=")[1].split(":")[0])
        self.assertGreaterEqual(start, 0.0)

    def test_command_uses_absolute_inputs_for_a_relative_library_root(self):
        relative = pathlib.Path(os.path.relpath(self.root, pathlib.Path.cwd()))
        plan = audio.plan_audio(
            audio.load_library(relative), self.doc, self.timeline, seed=CONTENT_ID
        )
        command = audio.FfmpegMixer().build_command(
            self.voice, plan, self.out, self.timeline.total_s
        )
        self.assertTrue(plan.music.entry.path.is_absolute())
        self.assertIn(str(plan.music.entry.path), command)
        for pick in plan.sfx:
            self.assertTrue(pick.entry.path.is_absolute())
            self.assertIn(str(pick.entry.path), command)

    def test_mixer_runs_ffmpeg_without_a_shell_and_a_timeout(self):
        calls = []

        def runner(command, **kwargs):
            calls.append({"command": list(command), **kwargs})
            pathlib.Path(command[-1]).write_bytes(b"RIFF")
            return subprocess.CompletedProcess(command, 0, b"", b"")

        mixer = audio.FfmpegMixer(runner=runner)
        mixer.mix(self.voice, self.plan, self.out, self.timeline.total_s)
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertNotIn("shell", call)
        self.assertIsInstance(call["command"], list)
        self.assertEqual(call["timeout"], audio.DEFAULT_MIX_TIMEOUT_SECONDS)
        self.assertEqual(call["stdin"], subprocess.DEVNULL)
        self.assertNotIn("OPENROUTER_API_KEY", call["env"])

    def test_mixer_reports_ffmpeg_failure_without_the_full_path(self):
        def runner(command, **kwargs):
            return subprocess.CompletedProcess(command, 1, b"", b"boom in filter")

        with self.assertRaises(audio.AudioError) as raised:
            audio.FfmpegMixer(runner=runner).mix(
                self.voice, self.plan, self.out, self.timeline.total_s
            )
        self.assertIn("boom in filter", str(raised.exception))

    def test_mixer_missing_output_is_an_error(self):
        def runner(command, **kwargs):
            return subprocess.CompletedProcess(command, 0, b"", b"")

        with self.assertRaises(audio.AudioError):
            audio.FfmpegMixer(runner=runner).mix(
                self.voice, self.plan, self.out, self.timeline.total_s
            )


@unittest.skipUnless(shutil.which("ffmpeg"), "cần ffmpeg để trộn thật")
class RealMixTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.root = self.dir / "audio"
        make_library(
            self.root,
            [
                entry("music/a.mp3", "music"),
                entry("sfx/whoosh.wav", "sfx", tags=["whoosh"]),
                entry("sfx/pop.wav", "sfx", tags=["pop"]),
                entry("sfx/hit.wav", "sfx", tags=["hit"]),
            ],
            create=False,
        )
        for name, frequency in (
            ("music/a.mp3", 330),
            ("sfx/whoosh.wav", 880),
            ("sfx/pop.wav", 660),
            ("sfx/hit.wav", 220),
        ):
            self._tone(self.root / name, frequency)
        self.voice = self._tone(self.dir / "narration.wav", 440, duration=1.0)
        self.doc = support.script_doc()
        self.timeline = make_timeline(self.doc)
        self.out = self.dir / "narration-mix.wav"

    def tearDown(self):
        self.tmp.cleanup()

    def _tone(self, path: pathlib.Path, frequency: int, *, duration: float = 0.4) -> pathlib.Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "lavfi", "-i", f"sine=frequency={frequency}:duration={duration}",
                "-ar", "44100", "-ac", "2", str(path),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        return path

    def test_mix_produces_a_normalised_wav_of_the_video_length(self):
        plan = audio.plan_audio(
            audio.load_library(self.root), self.doc, self.timeline, seed=CONTENT_ID
        )
        audio.FfmpegMixer().mix(self.voice, plan, self.out, self.timeline.total_s)
        self.assertTrue(self.out.is_file())
        with wave.open(str(self.out), "rb") as handle:
            self.assertEqual(handle.getnchannels(), 2)
            self.assertEqual(handle.getframerate(), 48_000)
            duration = handle.getnframes() / float(handle.getframerate())
        self.assertAlmostEqual(duration, self.timeline.total_s, delta=0.1)

    def test_mix_works_with_a_relative_library_root(self):
        relative = pathlib.Path(os.path.relpath(self.root, pathlib.Path.cwd()))
        plan = audio.plan_audio(
            audio.load_library(relative), self.doc, self.timeline, seed=CONTENT_ID
        )
        # Đích nằm trong thư mục con để cwd của ffmpeg khác cwd lúc nạp thư viện;
        # trước đây path tương đối được resolve theo cwd đó nên trộn lỗi và
        # nhạc/SFX bị bỏ im lặng (status mix_failed).
        out = self.dir / "nested" / "narration-mix.wav"
        audio.FfmpegMixer().mix(self.voice, plan, out, self.timeline.total_s)
        self.assertTrue(out.is_file())
        self.assertGreater(out.stat().st_size, 0)

    def test_music_is_looped_when_shorter_than_the_video(self):
        short = self._tone(self.root / "music" / "short.wav", 300, duration=0.3)
        (self.root / audio.MANIFEST_NAME).write_text(
            json.dumps(manifest([entry("music/short.wav", "music")])), encoding="utf-8"
        )
        plan = audio.plan_audio(
            audio.load_library(self.root), self.doc, self.timeline, seed=CONTENT_ID
        )
        self.assertEqual(plan.music.entry.path, short.resolve())
        audio.FfmpegMixer().mix(self.voice, plan, self.out, self.timeline.total_s)
        with wave.open(str(self.out), "rb") as handle:
            duration = handle.getnframes() / float(handle.getframerate())
        self.assertAlmostEqual(duration, self.timeline.total_s, delta=0.1)


class EnvTest(unittest.TestCase):
    def test_empty_env_disables_the_library(self):
        with mock.patch.dict(os.environ, {"VIDEO_FACTORY_AUDIO_LIBRARY": ""}, clear=True):
            self.assertIsNone(audio.library_root_from_env())

    def test_env_selects_the_library_directory(self):
        with mock.patch.dict(
            os.environ, {"VIDEO_FACTORY_AUDIO_LIBRARY": "/opt/video-factory/audio"}, clear=True
        ):
            self.assertEqual(
                audio.library_root_from_env(), pathlib.Path("/opt/video-factory/audio")
            )


if __name__ == "__main__":
    unittest.main()
