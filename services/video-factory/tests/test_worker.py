"""Test worker file protocol: happy path, checker, cổng, restart, symlink, retry."""
import hashlib
import io
import json
import os
import pathlib
import shutil
import stat
import tempfile
import unittest
from unittest import mock

from tests import support

from tts import TTSUnavailableError, VieNeuTTS

import audio_mixer
import protocol
import scene_gate
import static_check
import worker as worker_module


def load_scene_script():
    return scene_gate.load_scene_script()


IMAGE_ART = b'<svg xmlns="http://www.w3.org/2000/svg"><title>peep</title></svg>'


def image_like_kit(destination):
    """Kit giống image build: có ảnh tải lúc build và runner đã nhúng dữ liệu Lottie."""
    kit = pathlib.Path(destination)
    shutil.copytree(support.VIDEO_FACTORY / "kit", kit)
    artwork = kit / "characters" / "peep-37.svg"
    artwork.parent.mkdir(parents=True, exist_ok=True)
    artwork.write_bytes(IMAGE_ART)
    runner = kit / "lottie-runner.js"
    runner.write_bytes(
        worker_module.KIT_EMBEDDED_PREFIX
        + b'{"kit/animations/mood-sparkle.json": {}};\n'
        + runner.read_bytes()
    )
    manifest = json.loads((kit / "asset-manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["assets"]:
        if entry["path"] == "kit/characters/peep-37.svg":
            entry["source_sha256"] = hashlib.sha256(IMAGE_ART).hexdigest()
    (kit / "asset-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return kit


def composition_with_kit_assets(directory):
    composition = (directory / protocol.COMPOSITION_NAME).read_text(encoding="utf-8")
    composition = composition.replace(
        "</head>",
        '<script src="kit/lottie-runner.js"></script>\n</head>',
        1,
    )
    composition = composition.replace(
        "</section>",
        '<img src="kit/characters/peep-37.svg" alt="Người kể chuyện" />'
        '<div data-lottie-src="kit/animations/mood-sparkle.json"></div>\n</section>',
        1,
    )
    (directory / protocol.COMPOSITION_NAME).write_text(composition, encoding="utf-8")


SECONDARY_KIT_REFERENCES = {
    "srcset": '<img srcset="kit/characters/peep-37.svg 1x" alt="Người kể chuyện" />',
    "poster": '<video poster="kit/characters/peep-37.svg"></video>',
    "style-url": '<div style="background: url(kit/characters/peep-37.svg)"></div>',
    "style-image-set": (
        '<div style="background: image-set(\'kit/characters/peep-37.svg\' 1x)"></div>'
    ),
    "style-block-url": (
        '<style>.scene { background-image: url("kit/characters/peep-37.svg"); }</style>'
    ),
}


def composition_with_secondary_kit_reference(directory, fragment):
    composition = (directory / protocol.COMPOSITION_NAME).read_text(encoding="utf-8")
    composition = composition.replace("</section>", fragment + "\n</section>", 1)
    (directory / protocol.COMPOSITION_NAME).write_text(composition, encoding="utf-8")


def run_worker(root, directory, *, renderer=None, script=None, audio_library_dir=None):
    tts = support.RecordingTTS(script or support.script_doc(), directory / "tts")
    instance = worker_module.RenderWorker(
        root,
        tts=tts,
        renderer=renderer or support.FakeRenderer(),
        scene_script=load_scene_script(),
        audio_library_dir=audio_library_dir,
        now=lambda: "2026-11-11T00:00:00+00:00",
    )
    return instance, instance.run_once()


class MixingRenderer(support.FakeRenderer):
    """Write a placeholder MP4 but report the result of a real, successful mix."""

    def render(
        self, composition, out, *, audio=None, audio_plan=None, duration_s=None
    ):  # noqa: ANN001
        super().render(
            composition, out, audio=audio, audio_plan=audio_plan, duration_s=duration_s
        )
        from renderer import AudioRenderResult

        included = tuple(audio_plan.effects[:1]) if audio_plan else ()
        return AudioRenderResult(
            audio_mixed=True,
            warnings=("dropped an unusable sound effect at scene s3",),
            included_effects=included,
            loudness=audio_mixer.Loudness(
                integrated_lufs=-14.02, true_peak_dbtp=-2.4, mode="two-pass"
            ),
        )


class HappyPathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_renders_video_captions_and_report(self):
        directory = support.make_package(self.root)
        renderer = support.FakeRenderer()
        _, outcome = run_worker(self.root, directory, renderer=renderer)

        self.assertIsNotNone(outcome)
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.reason, "done")
        self.assertFalse((directory / protocol.FAILED_NAME).exists())
        self.assertTrue((directory / protocol.DONE_NAME).is_file())
        self.assertTrue((directory / protocol.VIDEO_NAME).read_bytes().startswith(b"FAKE-MP4"))
        self.assertTrue((directory / protocol.CAPTIONS_NAME).read_text(encoding="utf-8").startswith("1\n"))
        self.assertFalse((directory / protocol.INPROGRESS_NAME).exists())
        self.assertFalse(any(directory.glob(".render-work-*")))

        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(report["content_id"], support.CONTENT_ID)
        self.assertEqual(report["status"], "done")
        self.assertEqual(report["motion"]["requests"], 1)
        self.assertEqual(report["repairs"], 0)
        self.assertEqual(report["preset_scenes"], [])
        self.assertEqual(report["kit_assets"], [])
        self.assertEqual(report["fair_use_scenes"], ["s2"])
        self.assertEqual(report["assets"][0]["license"], "fair-use-claim")
        self.assertAlmostEqual(report["third_party"]["ratio"], round(5 / 13, 4))
        self.assertEqual(report["third_party"]["limit"], 0.5)
        self.assertIn("assets/s2-news.jpg", report["local_assets"])
        self.assertGreater(report["durations"]["max_drift_s"], -1)
        self.assertLessEqual(report["durations"]["max_drift_s"], 0.2)
        self.assertTrue(report["static_check"]["passed"])
        self.assertEqual(report["gate"]["warnings"][0]["code"], "BG-FAIR-USE")
        self.assertFalse(report["audio"]["mixed"])
        self.assertEqual(report["audio"]["files"], [])
        self.assertTrue(report["audio"]["warnings"])
        self.assertIsNone(report["audio"]["loudness"])
        # Hợp đồng với T034 (package QA): các khóa report cấp gói.
        self.assertEqual(report["video"], {"file": "video.mp4"})
        self.assertEqual(report["subtitles"]["file"], "captions.srt")
        self.assertTrue(report["ai_disclosure"]["synthetic_voice"])
        self.assertFalse(report["ai_disclosure"]["synthetic_images"])
        for scene in report["scenes"]:
            self.assertIn("id", scene)
            self.assertIn("duration_s", scene)
        for asset in report["assets"]:
            self.assertIn("source", asset)
            self.assertIn("license", asset)
            self.assertIn("scene_id", asset)

        timing = json.loads((directory / protocol.TIMING_NAME).read_text(encoding="utf-8"))
        self.assertEqual(timing["total_s"], 13.0)

        done = json.loads((directory / protocol.DONE_NAME).read_text(encoding="utf-8"))
        self.assertEqual(done["status"], "done")
        self.assertIn(protocol.VIDEO_NAME, done["files"])
        self.assertTrue(done["files"][protocol.VIDEO_NAME].startswith("sha256:"))
        self.assertEqual(len(renderer.calls), 1)
        self.assertTrue(pathlib.Path(renderer.calls[0]["audio"]).name == "narration.wav")
        self.assertTrue(renderer.calls[0]["audio_plan"].warnings)

    def write_audio_library(self) -> pathlib.Path:
        library = pathlib.Path(self.tmp.name) / "audio"
        (library / "music").mkdir(parents=True)
        (library / "sfx").mkdir()
        support.write_tiny_wav(library / "music" / "tense.wav")
        support.write_tiny_wav(library / "sfx" / "whoosh.wav")
        (library / "manifest.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "music": [
                        {
                            "file": "music/tense.wav",
                            "mood": "tense",
                            "source": "https://audio.example/tense",
                            "license": "CC-BY-4.0",
                            "license_name": "CC BY 4.0",
                            "title": "Ten",
                            "attribution": "An Artist",
                        }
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
            ),
            encoding="utf-8",
        )
        return library

    def test_audio_mood_and_licensed_files_are_reported_additively(self):
        script = support.script_doc()
        script["video"]["mood"] = "tense"
        directory = support.make_package(
            self.root,
            script=script,
            html=support.composition(list(support.planned_durations(script).items())),
        )
        library = self.write_audio_library()

        renderer = support.FakeRenderer()
        _, outcome = run_worker(
            self.root, directory, renderer=renderer, script=script, audio_library_dir=library
        )

        self.assertTrue(outcome.ok, outcome.as_dict())
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        # The fake renderer never mixes, so the report must not claim audio files were used.
        self.assertFalse(report["audio"]["mixed"])
        self.assertEqual(report["audio"]["mood"], "tense")
        self.assertEqual(report["audio"]["files"], [])

    def test_unexpected_audio_library_error_warns_and_renders_without_audio(self):
        directory = support.make_package(self.root)
        renderer = support.FakeRenderer()
        with mock.patch.object(
            worker_module.audio_mixer,
            "select_audio",
            side_effect=ValueError("bad manifest"),
        ):
            _, outcome = run_worker(self.root, directory, renderer=renderer)

        self.assertTrue(outcome.ok, outcome.as_dict())
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertFalse(report["audio"]["mixed"])
        self.assertEqual(report["audio"]["files"], [])
        self.assertTrue(
            any(
                "audio library could not be read" in warning and "ValueError" in warning
                for warning in report["audio"]["warnings"]
            )
        )
        plan = renderer.calls[0]["audio_plan"]
        self.assertFalse(plan.has_audio)
        self.assertTrue(plan.warnings)

    def test_report_lists_only_audio_files_included_in_the_mix(self):
        script = support.script_doc()
        script["video"]["mood"] = "tense"
        directory = support.make_package(
            self.root,
            script=script,
            html=support.composition(list(support.planned_durations(script).items())),
        )
        library = self.write_audio_library()

        renderer = MixingRenderer()
        _, outcome = run_worker(
            self.root, directory, renderer=renderer, script=script, audio_library_dir=library
        )

        self.assertTrue(outcome.ok, outcome.as_dict())
        planned = renderer.calls[0]["audio_plan"]
        self.assertEqual(planned.mood, "tense")
        self.assertEqual([effect.scene_id for effect in planned.effects], ["s2", "s3"])

        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertTrue(report["audio"]["mixed"])
        self.assertEqual(
            [
                (item["kind"], item["file"], item["source"], item["license"])
                for item in report["audio"]["files"]
            ],
            [
                ("music", "music/tense.wav", "https://audio.example/tense", "CC-BY-4.0"),
                ("whoosh", "sfx/whoosh.wav", "https://audio.example/whoosh", "CC0-1.0"),
            ],
        )
        self.assertEqual(report["audio"]["files"][0]["title"], "Ten")
        self.assertEqual(report["audio"]["files"][0]["attribution"], "An Artist")
        self.assertEqual(report["audio"]["files"][0]["license_name"], "CC BY 4.0")
        # Only the effect the renderer included is reported; the dropped one is not.
        self.assertEqual(report["audio"]["files"][1]["scene_id"], "s2")
        self.assertEqual(
            report["audio"]["loudness"],
            {
                "target_lufs": -14.0,
                "target_true_peak_dbtp": -1.5,
                "integrated_lufs": -14.02,
                "true_peak_dbtp": -2.4,
                "mode": "two-pass",
            },
        )
        self.assertIn(
            "dropped an unusable sound effect at scene s3",
            report["audio"]["warnings"],
        )

    def test_report_records_provenance_for_used_character_and_lottie_assets(self):
        directory = support.make_package(self.root)
        kit = image_like_kit(self.root.parent / "kit-image")
        composition_with_kit_assets(directory)

        with mock.patch.dict(os.environ, {"VIDEO_FACTORY_KIT": str(kit)}):
            _, outcome = run_worker(self.root, directory)

        self.assertTrue(outcome.ok, outcome.as_dict())
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        assets = {item["path"]: item for item in report["kit_assets"]}
        self.assertEqual(
            set(assets),
            {
                "kit/animations/mood-sparkle.json",
                "kit/characters/peep-37.svg",
                "kit/lottie-runner.js",
            },
        )
        self.assertEqual(assets["kit/characters/peep-37.svg"]["license"], "CC0 1.0 Universal")
        self.assertEqual(assets["kit/lottie-runner.js"]["license"], "Project-authored")
        for item in assets.values():
            self.assertTrue(item["source"])
            self.assertTrue(item["source_url"])
            self.assertTrue(item["version"])
            self.assertRegex(item["source_sha256"], r"^[0-9a-f]{64}$")
            self.assertRegex(item["shipped_sha256"], r"^[0-9a-f]{64}$")
        manifest = {
            item["path"]: item
            for item in json.loads(
                (kit / "asset-manifest.json").read_text(encoding="utf-8")
            )["assets"]
        }
        for path, item in assets.items():
            with self.subTest(path=path):
                self.assertEqual(item["source_sha256"], manifest[path]["source_sha256"])
        for path in ("kit/animations/mood-sparkle.json", "kit/characters/peep-37.svg"):
            with self.subTest(path=path):
                self.assertEqual(
                    assets[path]["source_sha256"], assets[path]["shipped_sha256"]
                )
        self.assertNotEqual(
            assets["kit/lottie-runner.js"]["source_sha256"],
            assets["kit/lottie-runner.js"]["shipped_sha256"],
        )

    def test_secondary_kit_references_are_tracked_with_their_manifest_hash(self):
        for index, (name, fragment) in enumerate(SECONDARY_KIT_REFERENCES.items()):
            with self.subTest(reference=name):
                directory = support.make_package(self.root, content_id=f"vn-{1000 + index}")
                kit = image_like_kit(self.root.parent / f"kit-{name}")
                composition_with_secondary_kit_reference(directory, fragment)

                with mock.patch.dict(os.environ, {"VIDEO_FACTORY_KIT": str(kit)}):
                    _, outcome = run_worker(self.root, directory)

                self.assertTrue(outcome.ok, outcome.as_dict())
                report = json.loads(
                    (directory / protocol.REPORT_NAME).read_text(encoding="utf-8")
                )
                assets = {item["path"]: item for item in report["kit_assets"]}
                self.assertEqual(set(assets), {"kit/characters/peep-37.svg"})
                self.assertEqual(
                    assets["kit/characters/peep-37.svg"]["source_sha256"],
                    hashlib.sha256(IMAGE_ART).hexdigest(),
                )

    def test_tampered_secondary_kit_reference_fails_before_tts_and_render(self):
        for index, (name, fragment) in enumerate(SECONDARY_KIT_REFERENCES.items()):
            with self.subTest(reference=name):
                directory = support.make_package(self.root, content_id=f"vn-{2000 + index}")
                kit = image_like_kit(self.root.parent / f"kit-bad-{name}")
                (kit / "characters" / "peep-37.svg").write_bytes(IMAGE_ART + b"tampered")
                composition_with_secondary_kit_reference(directory, fragment)
                renderer = support.FakeRenderer()

                with mock.patch.dict(os.environ, {"VIDEO_FACTORY_KIT": str(kit)}):
                    instance, outcome = run_worker(self.root, directory, renderer=renderer)

                self.assertFalse(outcome.ok)
                self.assertEqual(outcome.reason, "bad_request")
                self.assertEqual(instance.tts.calls, [])
                self.assertEqual(renderer.calls, [])

    def test_missing_kit_asset_fails_before_tts_and_render(self):
        directory = support.make_package(self.root)
        kit = image_like_kit(self.root.parent / "kit-missing")
        (kit / "characters" / "peep-37.svg").unlink()
        composition_with_kit_assets(directory)
        renderer = support.FakeRenderer()

        with mock.patch.dict(os.environ, {"VIDEO_FACTORY_KIT": str(kit)}):
            instance, outcome = run_worker(self.root, directory, renderer=renderer)

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "bad_request")
        self.assertEqual(instance.tts.calls, [])
        self.assertEqual(renderer.calls, [])

    def test_kit_asset_hash_mismatch_fails_before_tts_and_render(self):
        directory = support.make_package(self.root)
        kit = image_like_kit(self.root.parent / "kit-mismatch")
        (kit / "characters" / "peep-37.svg").write_bytes(IMAGE_ART + b"tampered")
        composition_with_kit_assets(directory)
        renderer = support.FakeRenderer()

        with mock.patch.dict(os.environ, {"VIDEO_FACTORY_KIT": str(kit)}):
            instance, outcome = run_worker(self.root, directory, renderer=renderer)

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "bad_request")
        self.assertEqual(instance.tts.calls, [])
        self.assertEqual(renderer.calls, [])

    def test_removes_per_sentence_tts_wavs_after_render(self):
        directory = support.make_package(self.root)
        _, outcome = run_worker(self.root, directory)

        self.assertTrue(outcome.ok, outcome.as_dict())
        tts_dir = directory / "tts"
        self.assertTrue(tts_dir.is_dir())
        self.assertEqual(list(tts_dir.glob("*.wav")), [])

    def test_report_scene_durations_use_rendered_tts_lengths(self):
        script = support.script_doc()
        tts_script = json.loads(json.dumps(script))
        tts_script["scenes"][0]["duration_s"] = 4.1
        html = support.composition([("s1", 4.1), ("s2", 5.0), ("s3", 4.0)])
        directory = support.make_package(self.root, script=script, html=html)
        instance = worker_module.RenderWorker(
            self.root,
            tts=support.RecordingTTS(tts_script, directory / "tts"),
            renderer=support.FakeRenderer(),
            scene_script=load_scene_script(),
        )
        outcome = instance.run_once()

        self.assertTrue(outcome.ok, outcome.as_dict())
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        first = next(scene for scene in report["scenes"] if scene["id"] == "s1")
        self.assertAlmostEqual(first["duration_s"], 4.1, places=3)
        self.assertAlmostEqual(first["planned_s"], 4.0, places=3)
        self.assertAlmostEqual(first["drift_s"], 0.1, places=3)
        self.assertAlmostEqual(report["durations"]["total_s"], 13.1, places=3)

    def test_ai_visual_sets_synthetic_images(self):
        script = support.script_doc()
        script["video"]["ai_disclosure"]["synthetic_images"] = True
        script["scenes"][2]["visual"] = {
            "type": "ai_image",
            "description": "Ảnh AI minh họa",
            "asset": {"source": "https://example.org/ai", "license": "licensed"},
        }
        durations = support.planned_durations(script)
        directory = support.make_package(
            self.root, script=script, html=support.composition(list(durations.items()))
        )
        _, outcome = run_worker(self.root, directory, script=script)
        self.assertTrue(outcome.ok)
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertTrue(report["ai_disclosure"]["synthetic_images"])
        self.assertTrue(report["ai_disclosure"]["synthetic_voice"])

    def test_done_request_is_not_rendered_twice(self):
        directory = support.make_package(self.root)
        run_worker(self.root, directory)
        renderer = support.FakeRenderer()
        second = worker_module.RenderWorker(
            self.root,
            tts=support.RecordingTTS(support.script_doc(), directory / "tts2"),
            renderer=renderer,
            scene_script=load_scene_script(),
        )
        self.assertIsNone(second.run_once())
        self.assertEqual(renderer.calls, [])

    def test_preset_and_repair_counts_are_reported(self):
        directory = support.make_package(
            self.root,
            request={
                "repairs": 2,
                "preset_scenes": ["s2"],
                "motion": {
                    "model": "fake/model:free",
                    "requests": 3,
                    "tokens": 500,
                    "template_scenes": ["s1"],
                    "custom_scenes": [],
                    "beat_scenes": ["s1"],
                },
            },
        )
        _, outcome = run_worker(self.root, directory)
        self.assertTrue(outcome.ok)
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(report["repairs"], 2)
        self.assertEqual(report["preset_scenes"], ["s2"])
        self.assertEqual(report["motion"]["requests"], 3)
        self.assertEqual(report["motion"]["template_scenes"], ["s1"])
        self.assertEqual(report["motion"]["custom_scenes"], [])
        self.assertEqual(report["motion"]["beat_scenes"], ["s1"])

    def test_the_director_block_is_copied_to_the_report(self):
        """T070 slice 2: report.json cho thấy Đạo diễn đã đổi beat của bản dựng này."""
        directory = support.make_package(
            self.root,
            request={
                "director": {
                    "model": "deepseek-v4.1-flash",
                    "prompt_version": "render-director-v2",
                    "requests": 3,
                    "scenes_reviewed": 2,
                    "scenes_changed": 1,
                    "issues": [
                        {
                            "scene_id": "s1",
                            "labels": ["hien_som"],
                            "sequence_ok": False,
                        }
                    ],
                }
            },
        )
        _, outcome = run_worker(self.root, directory)
        self.assertTrue(outcome.ok)
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(report["director"]["model"], "deepseek-v4.1-flash")
        self.assertEqual(report["director"]["prompt_version"], "render-director-v2")
        self.assertEqual(report["director"]["requests"], 3)
        self.assertEqual(report["director"]["scenes_reviewed"], 2)
        self.assertEqual(report["director"]["scenes_changed"], 1)
        self.assertEqual(report["director"]["issues"][0]["labels"], ["hien_som"])

    def test_a_render_without_director_has_an_empty_director_block(self):
        directory = support.make_package(self.root)
        _, outcome = run_worker(self.root, directory)
        self.assertTrue(outcome.ok)
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(
            report["director"],
            {
                "model": None,
                "prompt_version": None,
                "requests": 0,
                "scenes_reviewed": 0,
                "scenes_changed": 0,
                "issues": [],
            },
        )


class FailureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_static_check_failure_blocks_renderer(self):
        script = support.script_doc()
        html = support.presets.build_shell(
            support.scene_section("s1", 4, 0)
            + support.scene_section("s2", 5, 4, "<script>fetch('/x')</script>")
            + support.scene_section("s3", 4, 9),
            13,
        )
        directory = support.make_package(self.root, script=script, html=html)
        renderer = support.FakeRenderer()
        _, outcome = run_worker(self.root, directory, renderer=renderer)

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "static_check")
        self.assertEqual(outcome.failing_scenes, ("s2",))
        self.assertEqual(renderer.calls, [])
        self.assertFalse((directory / protocol.VIDEO_NAME).exists())
        failed = json.loads((directory / protocol.FAILED_NAME).read_text(encoding="utf-8"))
        self.assertEqual(failed["reason"], "static_check")
        self.assertEqual(failed["failing_scenes"], ["s2"])

    def test_pre_render_gate_stops_clip_over_five_seconds(self):
        script = support.script_doc()
        script["scenes"][1]["visual"] = {
            "type": "news_clip",
            "description": "Clip quá dài",
            "asset": {"source": "https://example.org/clip", "license": "licensed"},
        }
        script["scenes"][1]["duration_s"] = 6
        durations = support.planned_durations(script)
        html = support.composition(list(durations.items()))
        directory = support.make_package(self.root, script=script, html=html)
        renderer = support.FakeRenderer()
        tts = support.RecordingTTS(script, directory / "tts")
        instance = worker_module.RenderWorker(
            self.root, tts=tts, renderer=renderer, scene_script=load_scene_script()
        )
        outcome = instance.run_once()

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "script_gate")
        self.assertIn("s2", outcome.failing_scenes)
        self.assertEqual(tts.calls, [])
        self.assertEqual(renderer.calls, [])
        failed = json.loads((directory / protocol.FAILED_NAME).read_text(encoding="utf-8"))
        self.assertEqual(failed["reason"], "script_gate")

    def test_pre_render_gate_stops_third_party_over_threshold(self):
        script = support.script_doc()
        script["scenes"][0]["duration_s"] = 1
        script["scenes"][2]["visual"] = {
            "type": "stock",
            "description": "Stock thứ hai",
            "asset": {"source": "https://example.org/stock", "license": "licensed"},
        }
        durations = support.planned_durations(script)
        html = support.composition(list(durations.items()))
        directory = support.make_package(self.root, script=script, html=html)
        renderer = support.FakeRenderer()
        instance = worker_module.RenderWorker(
            self.root,
            tts=support.RecordingTTS(script, directory / "tts"),
            renderer=renderer,
            scene_script=load_scene_script(),
        )
        outcome = instance.run_once()
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "script_gate")
        self.assertEqual(outcome.failing_scenes, ("s2", "s3"))
        self.assertEqual(renderer.calls, [])

    def test_symlinked_composition_is_refused(self):
        directory = support.make_package(self.root)
        outside = pathlib.Path(self.tmp.name) / "outside.html"
        outside.write_text("<html></html>", encoding="utf-8")
        (directory / protocol.COMPOSITION_NAME).unlink()
        os.symlink(outside, directory / protocol.COMPOSITION_NAME)
        renderer = support.FakeRenderer()
        _, outcome = run_worker(self.root, directory, renderer=renderer)
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "bad_request")
        self.assertFalse((directory / protocol.DONE_NAME).exists())
        self.assertEqual(renderer.calls, [])

    def test_symlinked_package_is_ignored(self):
        outside = pathlib.Path(self.tmp.name) / "outside-package"
        outside.mkdir()
        (outside / protocol.REQUEST_NAME).write_text("{}", encoding="utf-8")
        os.symlink(outside, self.root / support.CONTENT_ID)
        self.assertEqual(protocol.list_request_packages(self.root), [])


class RestartAndRetryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_restart_mid_render_rerenders_and_ignores_partial_files(self):
        directory = support.make_package(self.root)
        protocol.acquire_inprogress(directory)
        (directory / protocol.VIDEO_NAME).write_bytes(b"PARTIAL-OLD")
        (directory / protocol.CAPTIONS_NAME).write_text("partial", encoding="utf-8")

        _, outcome = run_worker(self.root, directory)
        self.assertTrue(outcome.ok)
        self.assertTrue(outcome.resumed)
        self.assertTrue((directory / protocol.VIDEO_NAME).read_bytes().startswith(b"FAKE-MP4"))
        self.assertTrue((directory / protocol.CAPTIONS_NAME).read_text(encoding="utf-8").startswith("1\n"))
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertTrue(report["resumed"])
        self.assertFalse((directory / protocol.INPROGRESS_NAME).exists())

    def test_failed_render_can_be_retried_after_new_request(self):
        directory = support.make_package(self.root)
        _, first = run_worker(self.root, directory, renderer=support.FakeRenderer(fail=True))
        self.assertFalse(first.ok)
        self.assertEqual(first.reason, "render_error")
        self.assertFalse((directory / protocol.VIDEO_NAME).exists())
        self.assertFalse((directory / protocol.DONE_NAME).exists())

        # Ops ghi yêu cầu mới sau khi thấy render.failed (mtime mới hơn).
        request = json.loads((directory / protocol.REQUEST_NAME).read_text(encoding="utf-8"))
        protocol.atomic_write_json(directory / protocol.REQUEST_NAME, request)
        _, second = run_worker(self.root, directory, renderer=support.FakeRenderer())
        self.assertTrue(second.ok)
        self.assertTrue((directory / protocol.DONE_NAME).is_file())
        self.assertFalse((directory / protocol.FAILED_NAME).exists())


class LyingTTS(support.RecordingTTS):
    """TTS ghi WAV đúng nhưng tự báo duration sai; worker phải đo WAV thật."""

    def tts(self, text, voice):
        from tts import TTSResult

        result = super().tts(text, voice)
        return TTSResult(path=result.path, duration=999.0)


class InterruptingRenderer(support.FakeRenderer):
    def render(
        self, composition, out, *, audio=None, audio_plan=None, duration_s=None
    ):  # noqa: ANN001
        raise KeyboardInterrupt


class SwappingRenderer:
    name = "swapping"

    def __init__(self, package_composition):
        self.package_composition = package_composition
        self.calls = []

    def render(
        self, composition, out, *, audio=None, audio_plan=None, duration_s=None
    ):  # noqa: ANN001
        self.package_composition.write_text("TAMPERED-AFTER-CHECK", encoding="utf-8")
        copied = pathlib.Path(composition)
        body = copied.read_text(encoding="utf-8-sig")
        self.calls.append(
            {
                "composition": str(copied),
                "name": copied.name,
                "body": body,
                "bytes": copied.read_bytes(),
                "asset": (copied.parent / "assets" / "s2-news.jpg").is_file(),
                "kit": (copied.parent / "kit" / "styles.css").is_file(),
                "fonts": (copied.parent / "fonts" / "BeVietnamPro-Regular.ttf").is_file(),
            }
        )
        pathlib.Path(out).write_bytes(b"MP4")
        from renderer import AudioRenderResult

        return AudioRenderResult()


class MeasuredDurationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_worker_measures_the_wav_instead_of_trusting_reported_duration(self):
        directory = support.make_package(self.root)
        instance = worker_module.RenderWorker(
            self.root,
            tts=LyingTTS(support.script_doc(), directory / "tts"),
            renderer=support.FakeRenderer(),
            scene_script=load_scene_script(),
        )
        outcome = instance.run_once()
        self.assertTrue(outcome.ok, outcome.as_dict())
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertAlmostEqual(report["durations"]["total_s"], 13.0, places=3)
        first = next(scene for scene in report["scenes"] if scene["id"] == "s1")
        self.assertAlmostEqual(first["duration_s"], 4.0, places=3)

    def test_composition_out_of_sync_with_voice_stops_before_render(self):
        # Giọng cảnh s1 dài 4,5 giây nhưng composition vẫn theo kế hoạch 4 giây: hình lệch
        # tiếng 0,5 giây nên dừng ở kiểm tra tĩnh, không gọi renderer.
        script = support.script_doc()
        tts_script = json.loads(json.dumps(script))
        tts_script["scenes"][0]["duration_s"] = 4.5
        directory = support.make_package(self.root, script=script)
        renderer = support.FakeRenderer()
        instance = worker_module.RenderWorker(
            self.root,
            tts=support.RecordingTTS(tts_script, directory / "tts"),
            renderer=renderer,
            scene_script=load_scene_script(),
        )
        outcome = instance.run_once()

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "static_check")
        self.assertIn("s1", outcome.failing_scenes)
        self.assertEqual(renderer.calls, [])
        self.assertFalse((directory / protocol.VIDEO_NAME).exists())
        failed = json.loads((directory / protocol.FAILED_NAME).read_text(encoding="utf-8"))
        self.assertEqual(failed["reason"], "static_check")
        self.assertIn("s1", failed["failing_scenes"])

    def test_voice_longer_than_plan_still_renders_when_composition_matches(self):
        # Kế hoạch s1 là 4 giây, giọng thật 7 giây; composition viết theo giọng thì vẫn dựng
        # và report ghi lệch kế hoạch.
        script = support.script_doc()
        tts_script = json.loads(json.dumps(script))
        tts_script["scenes"][0]["duration_s"] = 7.0
        voice_durations = support.planned_durations(tts_script)
        directory = support.make_package(
            self.root,
            script=script,
            html=support.composition(list(voice_durations.items())),
        )
        renderer = support.FakeRenderer()
        instance = worker_module.RenderWorker(
            self.root,
            tts=support.RecordingTTS(tts_script, directory / "tts"),
            renderer=renderer,
            scene_script=load_scene_script(),
        )
        outcome = instance.run_once()

        self.assertTrue(outcome.ok, outcome.as_dict())
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        first = next(scene for scene in report["scenes"] if scene["id"] == "s1")
        self.assertAlmostEqual(first["planned_s"], 4.0, places=3)
        self.assertAlmostEqual(first["duration_s"], 7.0, places=3)
        self.assertAlmostEqual(first["drift_s"], 3.0, places=3)


class PassiveSafetyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_marker_that_is_a_directory_fails_that_package_without_killing_the_loop(self):
        directory = support.make_package(self.root)
        (directory / protocol.INPROGRESS_NAME).mkdir()
        _, outcome = run_worker(self.root, directory)
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "bad_request")
        failed = json.loads((directory / protocol.FAILED_NAME).read_text(encoding="utf-8"))
        self.assertEqual(failed["reason"], "bad_request")

        (directory / protocol.INPROGRESS_NAME).rmdir()
        request = json.loads((directory / protocol.REQUEST_NAME).read_text(encoding="utf-8"))
        protocol.atomic_write_json(directory / protocol.REQUEST_NAME, request)
        # A retry is pending only when its request is newer than the failure marker.
        newer = (directory / protocol.FAILED_NAME).stat().st_mtime_ns + 1_000_000_000
        os.utime(directory / protocol.REQUEST_NAME, ns=(newer, newer))
        _, second = run_worker(self.root, directory)
        self.assertTrue(second.ok)

    def test_run_forever_does_not_die_on_a_failing_package(self):
        class FlakyWorker(worker_module.RenderWorker):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.calls = 0

            def run_once(self):
                self.calls += 1
                if self.calls == 1:
                    raise OSError("boom")
                raise KeyboardInterrupt

        worker = FlakyWorker(
            self.root,
            tts=support.RecordingTTS(support.script_doc(), pathlib.Path(self.tmp.name) / "tts"),
            renderer=support.FakeRenderer(),
            scene_script=load_scene_script(),
        )
        with mock.patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(worker.run_forever(poll_seconds=0.001), 0)
        self.assertEqual(worker.calls, 2)

    def test_interrupt_keeps_marker_and_next_run_resumes(self):
        directory = support.make_package(self.root)
        instance = worker_module.RenderWorker(
            self.root,
            tts=support.RecordingTTS(support.script_doc(), directory / "tts"),
            renderer=InterruptingRenderer(),
            scene_script=load_scene_script(),
        )
        with self.assertRaises(KeyboardInterrupt):
            instance.run_once()
        self.assertTrue((directory / protocol.INPROGRESS_NAME).exists())
        self.assertFalse((directory / protocol.DONE_NAME).exists())

        _, outcome = run_worker(self.root, directory)
        self.assertTrue(outcome.ok)
        self.assertTrue(outcome.resumed)
        self.assertFalse((directory / protocol.INPROGRESS_NAME).exists())

    def test_leftover_temporary_files_are_cleaned_on_next_run(self):
        directory = support.make_package(self.root)
        leftovers = [
            directory / ".render-work-old" / "file",
            directory / ".render-video-old" / "file",
            directory / ".video.mp4.abc.tmp",
            directory / ".captions.srt.abc.tmp",
        ]
        for path in leftovers:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("old", encoding="utf-8")
        keep = directory / "notes.tmp"
        keep.write_text("keep", encoding="utf-8")

        _, outcome = run_worker(self.root, directory)
        self.assertTrue(outcome.ok)
        for path in leftovers:
            self.assertFalse(path.exists(), path)
        self.assertTrue(keep.is_file())

    def test_cleanup_keeps_ops_temporary_files(self):
        directory = support.make_package(self.root)
        foreign = directory / ".manifest.abc.tmp"
        foreign.write_text("ops", encoding="utf-8")
        own = directory / ".report.json.abc.tmp"
        own.write_text("vf", encoding="utf-8")

        _, outcome = run_worker(self.root, directory)

        self.assertTrue(outcome.ok)
        self.assertTrue(foreign.is_file())
        self.assertFalse(own.exists())

    @unittest.skipUnless(os.name == "posix", "chỉ chạy trên POSIX (uid/gid, quyền nhóm, tín hiệu); CI Linux vẫn chạy")
    def test_cleanup_keeps_temporary_files_not_owned_by_worker(self):
        directory = support.make_package(self.root)
        foreign = directory / ".report.json.abc.tmp"
        foreign.write_text("ops", encoding="utf-8")
        instance = worker_module.RenderWorker(
            self.root,
            tts=support.RecordingTTS(support.script_doc(), directory / "tts"),
            renderer=support.FakeRenderer(),
            scene_script=load_scene_script(),
        )

        with mock.patch.object(
                worker_module.os, "geteuid", return_value=os.geteuid() + 1):
            instance._clean_leftovers(directory)

        self.assertTrue(foreign.is_file())

    def test_newer_request_is_not_hidden_by_old_done(self):
        directory = support.make_package(self.root)
        run_worker(self.root, directory)
        done = directory / protocol.DONE_NAME
        old = done.stat().st_mtime - 30
        os.utime(done, (old, old))

        request = json.loads((directory / protocol.REQUEST_NAME).read_text(encoding="utf-8"))
        request["repairs"] = 1
        protocol.atomic_write_json(directory / protocol.REQUEST_NAME, request)
        renderer = support.FakeRenderer()
        _, outcome = run_worker(self.root, directory, renderer=renderer)
        self.assertTrue(outcome.ok)
        self.assertEqual(len(renderer.calls), 1)
        self.assertEqual(
            json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))["repairs"],
            1,
        )

    def test_composition_is_validated_and_rendered_from_a_private_copy(self):
        directory = support.make_package(self.root)
        original = (directory / protocol.COMPOSITION_NAME).read_text(encoding="utf-8")
        renderer = SwappingRenderer(directory / protocol.COMPOSITION_NAME)
        instance = worker_module.RenderWorker(
            self.root,
            tts=support.RecordingTTS(support.script_doc(), directory / "tts"),
            renderer=renderer,
            scene_script=load_scene_script(),
        )
        outcome = instance.run_once()

        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(len(renderer.calls), 1)
        call = renderer.calls[0]
        self.assertNotEqual(call["composition"], str(directory / protocol.COMPOSITION_NAME))
        self.assertIn(".render-work-", call["composition"])
        self.assertEqual(call["name"], "index.html")
        self.assertNotIn("TAMPERED", call["body"])
        self.assertIn(original.strip().splitlines()[-1], call["body"])
        self.assertTrue(call["asset"])
        self.assertTrue(call["kit"])
        self.assertEqual(
            (directory / protocol.COMPOSITION_NAME).read_text(encoding="utf-8"),
            "TAMPERED-AFTER-CHECK",
        )

    def test_render_copy_is_index_html_with_kit_fonts_and_relative_urls(self):
        durations = support.planned_durations(support.script_doc())
        legacy = support.composition(list(durations.items()))
        legacy = legacy.replace("kit/styles.css", "/opt/video-factory/kit/styles.css")
        legacy = legacy.replace("kit/animations.css", "/opt/video-factory/kit/animations.css")
        legacy = legacy.replace(
            "</head>",
            '  <style>@font-face { font-family: "Video Factory Sans"; '
            'src: url("/opt/video-factory/fonts/BeVietnamPro-Regular.ttf"); }</style>\n</head>',
        )
        directory = support.make_package(self.root, html=legacy)
        fonts = pathlib.Path(self.tmp.name) / "brand-fonts"
        fonts.mkdir()
        (fonts / "BeVietnamPro-Regular.ttf").write_bytes(b"TTF")
        renderer = SwappingRenderer(directory / protocol.COMPOSITION_NAME)

        with mock.patch.dict(os.environ, {"VIDEO_FACTORY_FONTS": str(fonts)}):
            _, outcome = run_worker(self.root, directory, renderer=renderer)

        self.assertTrue(outcome.ok, outcome.as_dict())
        call = renderer.calls[0]
        self.assertEqual(call["name"], "index.html")
        self.assertTrue(call["kit"])
        self.assertTrue(call["fonts"])
        self.assertIn('href="kit/styles.css"', call["body"])
        self.assertIn('href="kit/animations.css"', call["body"])
        self.assertIn('src: url("fonts/BeVietnamPro-Regular.ttf")', call["body"])
        self.assertNotIn("/opt/video-factory", call["body"])
        # Checker chạy trên đúng chuỗi byte được renderer dựng.
        self.assertEqual(static_check.check_html(call["body"], list(durations.items())), [])
        # Composition gốc vẫn là dữ liệu của Ops (đường dẫn tuyệt đối) — chỉ bản copy đổi.
        self.assertIn("/opt/video-factory/kit/styles.css", legacy)

    def test_render_copy_skips_fonts_when_override_and_image_fonts_are_missing(self):
        directory = support.make_package(self.root)
        renderer = SwappingRenderer(directory / protocol.COMPOSITION_NAME)
        with mock.patch.dict(os.environ, {"VIDEO_FACTORY_FONTS": str(self.root / "nope")}):
            with mock.patch.object(
                worker_module, "DEFAULT_FONTS_DIR", self.root / "no-image-fonts"
            ):
                with self.assertLogs(level="WARNING") as captured:
                    _, outcome = run_worker(self.root, directory, renderer=renderer)
        self.assertTrue(outcome.ok, outcome.as_dict())
        font_warnings = [line for line in captured.output if "Font thương hiệu" in line]
        self.assertEqual(len(font_warnings), 1)
        self.assertTrue(any("audio library manifest unavailable" in line for line in captured.output))
        self.assertNotIn(str(self.root / "nope"), font_warnings[0])
        self.assertFalse(renderer.calls[0]["fonts"])

    def test_render_copy_falls_back_to_image_fonts_when_the_override_is_missing(self):
        directory = support.make_package(self.root)
        renderer = SwappingRenderer(directory / protocol.COMPOSITION_NAME)
        image_fonts = pathlib.Path(self.tmp.name) / "image-fonts"
        image_fonts.mkdir()
        (image_fonts / "BeVietnamPro-Regular.ttf").write_bytes(b"TTF")
        with mock.patch.dict(
            os.environ, {"VIDEO_FACTORY_FONTS": str(self.root / "operator-fonts")}
        ):
            with mock.patch.object(worker_module, "DEFAULT_FONTS_DIR", image_fonts):
                with self.assertLogs(level="WARNING"):
                    _, outcome = run_worker(self.root, directory, renderer=renderer)
        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertTrue(renderer.calls[0]["fonts"])

    def test_missing_synthetic_voice_is_gated_before_tts_and_renderer(self):
        script = support.script_doc()
        script["video"]["ai_disclosure"]["synthetic_voice"] = False
        directory = support.make_package(self.root, script=script)
        renderer = support.FakeRenderer()
        tts = support.RecordingTTS(script, directory / "tts")
        instance = worker_module.RenderWorker(
            self.root, tts=tts, renderer=renderer, scene_script=load_scene_script()
        )
        outcome = instance.run_once()

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "script_gate")
        self.assertEqual(tts.calls, [])
        self.assertEqual(renderer.calls, [])
        failed = json.loads((directory / protocol.FAILED_NAME).read_text(encoding="utf-8"))
        self.assertEqual(failed["reason"], "script_gate")
        self.assertIn("BG-AI-DISCLOSURE", [item["code"] for item in failed["errors"]])

    def test_empty_ai_label_is_gated_before_tts_and_renderer(self):
        script = support.script_doc()
        script["video"]["ai_disclosure"]["label"] = "   "
        directory = support.make_package(self.root, script=script)
        renderer = support.FakeRenderer()
        tts = support.RecordingTTS(script, directory / "tts")
        instance = worker_module.RenderWorker(
            self.root, tts=tts, renderer=renderer, scene_script=load_scene_script()
        )
        outcome = instance.run_once()

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "script_gate")
        self.assertEqual(tts.calls, [])
        self.assertEqual(renderer.calls, [])

    def test_packages_root_is_resolved_to_an_absolute_path(self):
        root = worker_module.resolve_packages_root("packages")
        self.assertTrue(root.is_absolute())


class MainTest(unittest.TestCase):
    def test_main_sets_group_writable_umask_and_repairs_store(self):
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(worker_module.os, "umask") as umask, \
                    mock.patch.object(worker_module, "ensure_shared_store") as ensure, \
                    mock.patch.object(
                        worker_module.scene_gate, "load_scene_script", return_value=object()
                    ), \
                    mock.patch.object(worker_module.RenderWorker, "run_forever", return_value=0):
                self.assertEqual(
                    worker_module.main(
                        ["--packages", root, "--tts", "fake", "--fake-renderer", "--once"]
                    ),
                    0,
                )

        umask.assert_called_once_with(0o002)
        ensure.assert_called_once_with(pathlib.Path(root).resolve())

    @unittest.skipUnless(os.name == "posix", "chỉ chạy trên POSIX (uid/gid, quyền nhóm, tín hiệu); CI Linux vẫn chạy")
    def test_shared_store_repair_sets_group_rwx_and_setgid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "packages"
            package = root / "vn-0001"
            package.mkdir(parents=True)
            root.chmod(0o700)
            package.chmod(0o700)

            with mock.patch.object(worker_module.grp, "getgrgid", side_effect=KeyError):
                worker_module.ensure_shared_store(root)

            for path in (root, package):
                self.assertEqual(
                    stat.S_IMODE(os.lstat(path).st_mode), 0o2770
                )

    @unittest.skipUnless(os.name == "posix", "chỉ chạy trên POSIX (uid/gid, quyền nhóm, tín hiệu); CI Linux vẫn chạy")
    def test_shared_store_warns_when_root_not_writable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "packages"
            root.mkdir()
            with mock.patch.object(worker_module.grp, "getgrgid", side_effect=KeyError), \
                    mock.patch.object(
                        worker_module.os, "geteuid", return_value=os.geteuid() + 1
                    ), \
                    mock.patch.object(worker_module.os, "access", return_value=False):
                with self.assertLogs(level="WARNING") as logs:
                    worker_module.ensure_shared_store(root)

            self.assertTrue(any("không ghi được" in line for line in logs.output))


class _FailsAfterFirstTTS(support.RecordingTTS):
    name = "fails-after-first"

    def tts(self, text, voice):
        if self.calls:
            raise TTSUnavailableError("giả lập thiếu model")
        return super().tts(text, voice)


class _BadWavTTS:
    name = "bad-wav"

    def __init__(self, directory):
        self.directory = pathlib.Path(directory)

    def tts(self, text, voice):
        from tts import TTSResult

        path = self.directory / "bad.wav"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a wav")
        return TTSResult(path=path, duration=0.0)


class TtsFailureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_tts_failure_removes_wavs_created_before_the_error(self):
        directory = support.make_package(self.root)
        tts = _FailsAfterFirstTTS(support.script_doc(), directory / "tts")
        instance = worker_module.RenderWorker(
            self.root,
            tts=tts,
            renderer=support.FakeRenderer(),
            scene_script=load_scene_script(),
        )
        outcome = instance.run_once()

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "tts_unavailable")
        self.assertEqual(list((directory / "tts").glob("*.wav")), [])
        self.assertFalse((directory / protocol.VIDEO_NAME).exists())

    def test_invalid_wav_is_removed_before_the_worker_fails(self):
        directory = support.make_package(self.root)
        tts_dir = directory / "tts-bad"
        instance = worker_module.RenderWorker(
            self.root,
            tts=_BadWavTTS(tts_dir),
            renderer=support.FakeRenderer(),
            scene_script=load_scene_script(),
        )
        outcome = instance.run_once()

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "tts_error")
        self.assertEqual(list(tts_dir.glob("*.wav")), [])

    def test_vieneu_missing_model_records_tts_unavailable_without_paths(self):
        directory = support.make_package(self.root)
        missing = self.root / "model-khong-co"
        instance = worker_module.RenderWorker(
            self.root,
            tts=VieNeuTTS(directory / "tts", model_dir=missing),
            renderer=support.FakeRenderer(),
            scene_script=load_scene_script(),
        )
        with self.assertLogs("tts", level="ERROR") as logs:
            outcome = instance.run_once()

        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.reason, "tts_unavailable")
        payload = json.loads(
            (directory / protocol.FAILED_NAME).read_text(encoding="utf-8")
        )
        self.assertEqual(payload["reason"], "tts_unavailable")
        self.assertEqual(payload["failing_scenes"], [])
        text = json.dumps(payload, ensure_ascii=False)
        self.assertIn("VIENEU_MODEL_DIR", text)
        self.assertNotIn(str(missing), text)
        self.assertNotIn(str(self.root), text)
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn(str(missing), logs.records[0].getMessage())


if __name__ == "__main__":
    unittest.main()
