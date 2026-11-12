"""Test worker file protocol: happy path, checker, cổng, restart, symlink, retry."""
import json
import os
import pathlib
import tempfile
import unittest

from tests import support

import protocol
import scene_gate
import worker as worker_module


def load_scene_script():
    return scene_gate.load_scene_script()


def run_worker(root, directory, *, renderer=None, script=None):
    tts = support.RecordingTTS(script or support.script_doc(), directory / "tts")
    instance = worker_module.RenderWorker(
        root,
        tts=tts,
        renderer=renderer or support.FakeRenderer(),
        scene_script=load_scene_script(),
        now=lambda: "2026-11-11T00:00:00+00:00",
    )
    return instance, instance.run_once()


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
        self.assertEqual(report["fair_use_scenes"], ["s2"])
        self.assertEqual(report["assets"][0]["license"], "fair-use-claim")
        self.assertAlmostEqual(report["third_party"]["ratio"], round(5 / 13, 4))
        self.assertEqual(report["third_party"]["limit"], 0.5)
        self.assertIn("assets/s2-news.jpg", report["local_assets"])
        self.assertGreater(report["durations"]["max_drift_s"], -1)
        self.assertLessEqual(report["durations"]["max_drift_s"], 0.2)
        self.assertTrue(report["static_check"]["passed"])
        self.assertEqual(report["gate"]["warnings"][0]["code"], "BG-FAIR-USE")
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
            request={"repairs": 2, "preset_scenes": ["s2"], "motion": {"model": "fake/model:free", "requests": 3, "tokens": 500}},
        )
        _, outcome = run_worker(self.root, directory)
        self.assertTrue(outcome.ok)
        report = json.loads((directory / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(report["repairs"], 2)
        self.assertEqual(report["preset_scenes"], ["s2"])
        self.assertEqual(report["motion"]["requests"], 3)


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


if __name__ == "__main__":
    unittest.main()
