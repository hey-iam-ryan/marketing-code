"""Test lượt hình AI giữa Ops, image-factory và Video Factory: giọng + hình → motion → dựng.

Bước dựng thật của Dispatcher, worker thật của Video Factory và worker thật của image-factory
chạy chung một kho gói; chỉ TTS, renderer, model ``motion`` và bộ tạo hình là giả.
"""
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from unittest import mock

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
OPS_DIR = REPO_ROOT / "services" / "ops"
VIDEO_FACTORY = REPO_ROOT / "services" / "video-factory"
for path in (OPS_DIR, VIDEO_FACTORY):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import protocol  # noqa: E402
from dispatcher import VideoFactoryRenderStep, StepError, _image_jobs  # noqa: E402
from scene_gate import load_scene_script  # noqa: E402
from tests import support  # noqa: E402
from worker import RenderWorker, _digest  # noqa: E402

# image-factory cũng có worker.py: nạp dưới tên khác để không đè worker của Video Factory.
_spec = importlib.util.spec_from_file_location(
    "image_factory_worker", REPO_ROOT / "services" / "image-factory" / "worker.py"
)
image_worker = importlib.util.module_from_spec(_spec)
sys.modules["image_factory_worker"] = image_worker
_spec.loader.exec_module(image_worker)

NOW = 1_800_000_000.0
VOICE = "test-voice"
AI_SCENE = "s1"
DESCRIPTION = "tên cướp hoạt hình bôi nước chanh lên mặt"


def ai_script(description: str = DESCRIPTION) -> dict:
    """Kịch bản thử có một cảnh ai_image (s1) và nhãn AI cho hình."""
    script = json.loads(json.dumps(support.script_doc()))
    script["video"]["ai_disclosure"]["synthetic_images"] = True
    script["video"]["ai_disclosure"]["label"] = "Giọng và hình minh họa tạo bằng AI"
    for scene in script["scenes"]:
        if scene["id"] == AI_SCENE:
            scene["visual"] = {
                "type": "ai_image",
                "description": description,
                "asset": {"source": "ai:image-factory", "license": "licensed"},
            }
    return script


class FakeMotionClient:
    model = "fake/motion-image-flow:free"

    def __init__(self, durations):
        self.durations = dict(durations)
        self.requests_used = 0
        self.assets: list[str] = []

    def reply(self, messages, *, max_tokens=1000, temperature=0.0, response_format=None):  # noqa: ANN001
        self.requests_used += 1
        text = json.dumps(messages, ensure_ascii=False)
        self.assets = [name for name in ("assets/ai-s1.png",) if name in text]
        return json.dumps(
            {
                "scenes": [
                    {
                        "id": "s1",
                        "template": "news-image-zoom",
                        "variant": "full",
                        "slots": {
                            "asset": "assets/ai-s1.png",
                            "caption": "Hình minh họa tạo bằng AI.",
                        },
                    },
                    {
                        "id": "s2",
                        "template": "news-image-zoom",
                        "variant": "split",
                        "slots": {
                            "asset": "assets/s2-news.jpg",
                            "caption": "Ảnh tin tức cho thấy sự việc.",
                        },
                    },
                    {
                        "id": "s3",
                        "template": "map",
                        "slots": {"caption": "Bản đồ cho thấy vị trí."},
                    },
                ]
            },
            ensure_ascii=False,
        )


class ImageFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()
        self.package = support.make_package(self.root)
        for name in (protocol.REQUEST_NAME, protocol.COMPOSITION_NAME):
            (self.package / name).unlink()
        self.content_id = self.package.name
        self.use_script(ai_script())
        self.generator = image_worker.FakeGenerator()
        self.images = image_worker.ImageWorker(self.root, generator=self.generator)

    def use_script(self, script: dict) -> None:
        self.script = script
        (self.package / protocol.SCRIPT_NAME).write_text(
            yaml.safe_dump(script, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )
        self.digest = _digest(self.package / protocol.SCRIPT_NAME)

    def video_worker(self):
        tts = support.RecordingTTS(self.script, self.package / "tts")
        renderer = support.FakeRenderer()
        return RenderWorker(self.root, tts=tts, renderer=renderer, scene_script=load_scene_script()), renderer

    def step(self, **kwargs) -> VideoFactoryRenderStep:
        self.client = FakeMotionClient(support.planned_durations(self.script))
        kwargs.setdefault("motion_client_factory", lambda **_: self.client)
        return VideoFactoryRenderStep(self.root, video_factory_dir=VIDEO_FACTORY, voice=VOICE, **kwargs)

    def read(self, name: str) -> dict:
        return json.loads((self.package / name).read_text(encoding="utf-8"))

    def test_voice_and_images_both_finish_before_motion_then_report_lists_the_image(self):
        step = self.step(images_enabled=True)
        video, renderer = self.video_worker()

        token = step.start(self.content_id, self.digest, NOW)

        request = self.read(protocol.IMAGE_REQUEST_NAME)
        self.assertEqual(request["script_hash"], self.digest)
        self.assertEqual([i["scene_id"] for i in request["images"]], [AI_SCENE])
        self.assertEqual(request["images"][0]["prompt"], DESCRIPTION)
        self.assertEqual(video.run_once().reason, "voice_done")
        # Giọng xong nhưng hình chưa: chưa gọi motion, chưa có yêu cầu dựng.
        self.assertEqual(step.status(self.content_id, token).state, "pending")
        self.assertFalse((self.package / protocol.REQUEST_NAME).exists())
        self.assertEqual(self.client.requests_used, 0)

        self.assertEqual(self.images.run_once().reason, "images_done")
        self.assertEqual(step.status(self.content_id, token).state, "pending")
        self.assertIn("assets/ai-s1.png", self.read(protocol.REQUEST_NAME)["assets"])
        self.assertEqual(self.client.assets, ["assets/ai-s1.png"])

        self.assertTrue(video.run_once().ok)
        self.assertEqual(step.status(self.content_id, token).state, "done")
        self.assertEqual(len(renderer.calls), 1)
        report = self.read(protocol.REPORT_NAME)
        self.assertEqual([i["scene_id"] for i in report["ai_images"]], [AI_SCENE])
        self.assertEqual(report["ai_images"][0]["model"], "fake/solid-color")
        self.assertTrue(report["ai_disclosure"]["synthetic_images"])

    def test_generated_image_is_used_when_motion_omits_it(self):
        step = self.step(images_enabled=True)
        video, _ = self.video_worker()
        original_reply = self.client.reply
        def omit_image(*args, **kwargs):
            plan = json.loads(original_reply(*args, **kwargs))
            plan["scenes"][0] = {"id": "s1", "template": "transition", "variant": "cta", "slots": {"headline": "Theo dõi nhé"}}
            return json.dumps(plan, ensure_ascii=False)
        self.client.reply = omit_image
        token = step.start(self.content_id, self.digest, NOW)
        self.assertEqual(video.run_once().reason, "voice_done")
        self.assertEqual(self.images.run_once().reason, "images_done")
        self.assertEqual(step.status(self.content_id, token).state, "pending")
        self.assertIn('src="assets/ai-s1.png"', (self.package / protocol.COMPOSITION_NAME).read_text())
        self.assertEqual(self.read(protocol.REQUEST_NAME)["motion"]["image_overrides"], ["s1"])
        self.assertTrue(video.run_once().ok)
        self.assertEqual(step.status(self.content_id, token).state, "done")

    def test_many_image_jobs_and_invalid_budget(self):
        for count in (8, 12, 24, 25):
            script = ai_script()
            template = script["scenes"][0]
            script["scenes"] = [{**template, "id": f"s{i}"} for i in range(count)]
            self.use_script(script)
            self.assertEqual(len(_image_jobs(self.root, self.content_id, protocol)), min(count, 24))
            if count == 25:
                self.step(images_enabled=True).start(self.content_id, self.digest, NOW)
                request = self.read(protocol.IMAGE_REQUEST_NAME)
                self.assertEqual(len(request["images"]), 24)
                self.assertEqual(protocol.read_image_request(self.root, self.content_id)["images"], request["images"])
                (self.package / protocol.IMAGE_REQUEST_NAME).unlink()
        self.use_script(ai_script())
        for value in ("0", "-1", "bad", "3601", "1.5", ""):
            with self.subTest(value=value):
                self.step(images_enabled=True, environ={"IMAGE_PASS_BUDGET_SECONDS": value}).start(
                    self.content_id, self.digest, NOW
                )
                self.assertEqual(self.read(protocol.IMAGE_REQUEST_NAME)["budget_seconds"], 600)
                (self.package / protocol.IMAGE_REQUEST_NAME).unlink()

    def test_missing_image_is_reported_when_disabled(self):
        step = self.step(images_enabled=False)
        video, _ = self.video_worker()
        token = step.start(self.content_id, self.digest, NOW)
        video.run_once()
        step.status(self.content_id, token)
        self.assertTrue(video.run_once().ok)
        self.assertEqual(self.read(protocol.REPORT_NAME)["ai_image_fallbacks"],
                         [{"scene_id": "s1", "reason": "missing"}])

    def test_timeout_cancels_inflight_worker_without_late_image(self):
        started, resume = threading.Event(), threading.Event()
        class Slow(image_worker.FakeGenerator):
            def generate(self, *args):
                started.set()
                if not resume.wait(10):
                    raise RuntimeError("worker timed out in test")
                return image_worker.png_bytes(1, 1, (0, 0, 0))
        step = self.step(images_enabled=True, environ={"IMAGE_PASS_BUDGET_SECONDS": "1"})
        token = step.start(self.content_id, self.digest, NOW)
        outcome = []
        thread = threading.Thread(target=lambda: outcome.append(image_worker.ImageWorker(self.root, generator=Slow()).run_once()))
        thread.start()
        try:
            self.assertTrue(started.wait(5))
            path = self.package / protocol.IMAGE_REQUEST_NAME
            os.utime(path, (1, 1))
            os.utime(self.package / protocol.IMAGE_INPROGRESS_NAME, (1, 1))
            self.assertEqual(step.status(self.content_id, token).state, "pending")
        finally:
            resume.set()
            thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome[0].reason, "claim_lost")
        self.assertFalse((self.package / "assets/ai-s1.png").exists())
        manifest = self.read(protocol.IMAGE_MANIFEST_NAME)
        self.assertEqual(manifest["images"], [])
        self.assertEqual(manifest["fallbacks"], [{"scene_id": "s1", "reason": "image_timeout"}])
        self.assertEqual(self.read(protocol.IMAGE_DONE_NAME)["images"], 0)

    def test_timeout_generates_fallback_and_video_report(self):
        step = self.step(images_enabled=True, environ={"IMAGE_PASS_BUDGET_SECONDS": "1"})
        video, _ = self.video_worker()
        token = step.start(self.content_id, self.digest, NOW)
        request = self.read(protocol.IMAGE_REQUEST_NAME)
        self.assertEqual(request["budget_seconds"], 1)
        video.run_once()
        path = self.package / protocol.IMAGE_REQUEST_NAME
        os.utime(path, (1, 1))
        stale_image = self.package / "assets/ai-s1.png"
        stale_image.write_bytes(b"old image")
        self.assertEqual(step.status(self.content_id, token).state, "pending")
        self.assertFalse(stale_image.exists())
        self.assertEqual(self.read(protocol.IMAGE_DONE_NAME)["images"], 0)
        self.assertEqual(self.read(protocol.IMAGE_MANIFEST_NAME)["fallbacks"], [{"scene_id": "s1", "reason": "image_timeout"}])
        self.assertTrue(video.run_once().ok)
        report = self.read(protocol.REPORT_NAME)
        self.assertEqual(report["ai_images"], [])
        self.assertEqual(report["ai_image_fallbacks"], [{"scene_id": "s1", "reason": "image_timeout"}])

    def test_timeout_starts_only_after_budget_and_grace_period(self):
        step = self.step(images_enabled=True, environ={"IMAGE_PASS_BUDGET_SECONDS": "1"})
        step.start(self.content_id, self.digest, NOW)
        request = self.package / protocol.IMAGE_REQUEST_NAME
        os.utime(request, (1000, 1000))
        with mock.patch("dispatcher.time.time", return_value=1301):
            self.assertEqual(step._image_state(protocol, self.package, self.digest), ("pending", None))
        with mock.patch("dispatcher.time.time", return_value=1302):
            state, manifest = step._image_state(protocol, self.package, self.digest)
        self.assertEqual(state, "done")
        self.assertEqual(manifest["fallbacks"], [{"scene_id": "s1", "reason": "image_timeout"}])

    def test_timeout_uses_latest_worker_heartbeat(self):
        step = self.step(images_enabled=True, environ={"IMAGE_PASS_BUDGET_SECONDS": "1"})
        step.start(self.content_id, self.digest, NOW)
        os.utime(self.package / protocol.IMAGE_REQUEST_NAME, (1, 1))
        marker = self.package / protocol.IMAGE_INPROGRESS_NAME
        marker.write_text('{}')
        os.utime(marker, (1200, 1200))
        with mock.patch("dispatcher.time.time", return_value=1400):
            self.assertEqual(step._image_state(protocol, self.package, self.digest), ("pending", None))
        os.utime(marker, (1000, 1000))
        with mock.patch("dispatcher.time.time", return_value=1400):
            self.assertEqual(step._image_state(protocol, self.package, self.digest)[0], "done")

    def test_heartbeat_updated_while_waiting_for_timeout_lock_is_preserved(self):
        step = self.step(images_enabled=True, environ={"IMAGE_PASS_BUDGET_SECONDS": "1"})
        step.start(self.content_id, self.digest, NOW)
        os.utime(self.package / protocol.IMAGE_REQUEST_NAME, (1, 1))
        marker = self.package / protocol.IMAGE_INPROGRESS_NAME
        marker.write_text('{}')
        os.utime(marker, (1, 1))
        original_lock = protocol._locked_directory
        @contextmanager
        def heartbeat_before_lock(directory):
            os.utime(marker, (1300, 1300))
            with original_lock(directory):
                yield
        with mock.patch.object(protocol, "_locked_directory", side_effect=heartbeat_before_lock), \
             mock.patch("dispatcher.time.time", return_value=1400):
            self.assertEqual(step._image_state(protocol, self.package, self.digest), ("pending", None))
        self.assertTrue(marker.exists())

    def test_completed_state_is_reread_after_releasing_timeout_lock(self):
        step = self.step(images_enabled=True, environ={"IMAGE_PASS_BUDGET_SECONDS": "1"})
        step.start(self.content_id, self.digest, NOW)
        os.utime(self.package / protocol.IMAGE_REQUEST_NAME, (1, 1))
        original_lock = protocol._locked_directory
        inside = [False]
        @contextmanager
        def no_recursive_lock(directory):
            self.assertFalse(inside[0], "reread attempted while lock is held")
            with original_lock(directory):
                inside[0] = True
                try:
                    yield
                finally:
                    inside[0] = False
        with mock.patch.object(protocol, "_locked_directory", side_effect=no_recursive_lock), \
             mock.patch.object(protocol, "image_request_is_pending", side_effect=[False, True]):
            self.assertEqual(step._image_state(protocol, self.package, self.digest)[0], "done")

    def test_completed_image_while_waiting_for_timeout_lock_is_preserved(self):
        step = self.step(images_enabled=True, environ={"IMAGE_PASS_BUDGET_SECONDS": "1"})
        step.start(self.content_id, self.digest, NOW)
        request = self.package / protocol.IMAGE_REQUEST_NAME
        os.utime(request, (1, 1))
        original_lock = protocol._locked_directory
        called = []

        @contextmanager
        def finish_before_lock(directory):
            called.append(True)
            with mock.patch.object(protocol, "_locked_directory", original_lock):
                self.assertEqual(self.images.run_once().reason, "images_done")
            with original_lock(directory):
                yield

        with mock.patch.object(protocol, "_locked_directory", side_effect=finish_before_lock):
            state, manifest = step._image_state(protocol, self.package, self.digest)
        self.assertEqual(called, [True])
        self.assertEqual(state, "done")
        self.assertEqual([item["scene_id"] for item in manifest["images"]], ["s1"])
        self.assertEqual(manifest["fallbacks"], [])
        self.assertTrue((self.package / "assets/ai-s1.png").exists())
        self.assertEqual(self.read(protocol.IMAGE_DONE_NAME)["images"], 1)

    def test_switch_off_by_default_writes_no_image_request(self):
        step = self.step(environ={})
        video, _ = self.video_worker()

        token = step.start(self.content_id, self.digest, NOW)
        self.assertFalse((self.package / protocol.IMAGE_REQUEST_NAME).exists())
        video.run_once()
        step.status(self.content_id, token)
        self.assertTrue((self.package / protocol.REQUEST_NAME).exists())

    def test_switch_is_read_from_the_environment(self):
        step = self.step(environ={"IMAGE_FACTORY_ENABLED": "true"})
        step.start(self.content_id, self.digest, NOW)
        self.assertTrue((self.package / protocol.IMAGE_REQUEST_NAME).exists())

    def test_script_without_ai_image_writes_no_image_request(self):
        self.use_script(json.loads(json.dumps(support.script_doc())))
        step = self.step(images_enabled=True)
        step.start(self.content_id, self.digest, NOW)
        self.assertFalse((self.package / protocol.IMAGE_REQUEST_NAME).exists())

    def test_all_generation_failures_still_render(self):
        class Broken(image_worker.FakeGenerator):
            def generate(self, *args):
                self.calls.append(1)
                raise RuntimeError("generation error")
        generator = Broken()
        step = self.step(images_enabled=True)
        video, _ = self.video_worker()
        token = step.start(self.content_id, self.digest, NOW)
        self.assertEqual(image_worker.ImageWorker(self.root, generator=generator).run_once().reason, "images_done")
        self.assertEqual(len(generator.calls), 2)
        video.run_once()
        step.status(self.content_id, token)
        self.assertTrue(video.run_once().ok)
        report = self.read(protocol.REPORT_NAME)
        self.assertEqual(report["ai_images"], [])
        self.assertEqual(report["ai_image_fallbacks"], [{"scene_id": "s1", "reason": "generation_failed"}])

    def test_rejected_prompt_falls_back_and_video_renders(self):
        self.use_script(ai_script("Photorealistic photo of the robber"))
        step = self.step(images_enabled=True)
        video, _ = self.video_worker()
        token = step.start(self.content_id, self.digest, NOW)
        self.assertEqual(self.images.run_once().reason, "images_done")
        video.run_once()
        self.assertEqual(step.status(self.content_id, token).state, "pending")
        self.assertTrue(video.run_once().ok)
        self.assertEqual(self.read(protocol.REPORT_NAME)["ai_image_fallbacks"],
                         [{"scene_id": "s1", "reason": "prompt_rejected"}])

    def test_new_digest_drops_old_images_and_reset_removes_them(self):
        step = self.step(images_enabled=True)
        step.start(self.content_id, self.digest, NOW)
        self.images.run_once()
        self.assertTrue((self.package / "assets" / "ai-s1.png").exists())

        self.use_script(ai_script("ngân hàng hoạt hình buổi sáng"))
        step.start(self.content_id, self.digest, NOW + 60)
        self.assertFalse((self.package / "assets" / "ai-s1.png").exists())
        self.assertFalse((self.package / protocol.IMAGE_DONE_NAME).exists())
        self.assertEqual(self.read(protocol.IMAGE_REQUEST_NAME)["script_hash"], self.digest)

        self.images.run_once()
        step.reset(self.content_id)
        for name in (protocol.IMAGE_REQUEST_NAME, protocol.IMAGE_DONE_NAME, protocol.IMAGE_MANIFEST_NAME):
            self.assertFalse((self.package / name).exists(), name)
        self.assertFalse((self.package / "assets" / "ai-s1.png").exists())
        self.assertTrue((self.package / "assets" / "s2-news.jpg").exists())

    def test_seed_is_stable_for_the_same_package_and_scene(self):
        step = self.step(images_enabled=True)
        step.start(self.content_id, self.digest, NOW)
        first = self.read(protocol.IMAGE_REQUEST_NAME)["images"][0]["seed"]
        step.reset(self.content_id)
        step.start(self.content_id, self.digest, NOW + 60)
        self.assertEqual(self.read(protocol.IMAGE_REQUEST_NAME)["images"][0]["seed"], first)


if __name__ == "__main__":
    unittest.main()
