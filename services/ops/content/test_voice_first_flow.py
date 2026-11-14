"""Test luồng giọng trước giữa Ops và worker: giọng → motion (hoặc preset) → dựng.

Bước dựng thật của Dispatcher (``VideoFactoryRenderStep``) và worker thật của Video Factory
chạy chung một kho gói; chỉ TTS, renderer và model ``motion`` là giả. Không mạng, không key.
"""
import json
import pathlib
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
OPS_DIR = REPO_ROOT / "services" / "ops"
VIDEO_FACTORY = REPO_ROOT / "services" / "video-factory"
for path in (OPS_DIR, VIDEO_FACTORY):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import presets  # noqa: E402
import protocol  # noqa: E402
from content.llm import QuotaExhausted  # noqa: E402
from dispatcher import VideoFactoryRenderStep  # noqa: E402
from scene_gate import load_scene_script  # noqa: E402
from tests import support  # noqa: E402
from worker import RenderWorker, _digest  # noqa: E402

NOW = 1_800_000_000.0
VOICE = "test-voice"
ASSETS = ["assets/s2-news.jpg"]


def voice_script(**durations: float) -> dict:
    """Thời lượng giọng thật mà TTS giả đọc ra cho từng cảnh."""
    script = json.loads(json.dumps(support.script_doc()))
    for scene in script["scenes"]:
        if scene["id"] in durations:
            scene["duration_s"] = durations[scene["id"]]
    return script


class FakeMotionClient:
    """Model ``motion`` giả: trả composition khớp đúng thời lượng giọng được gửi."""

    model = "fake/motion-flow:free"

    def __init__(self, durations, *, error: Exception | None = None):
        self.durations = dict(durations)
        self.error = error
        self.requests_used = 0

    def reply(self, messages, *, max_tokens=1000, temperature=0.0):  # noqa: ANN001
        self.requests_used += 1
        if self.error is not None:
            raise self.error
        return presets.build_preset_composition(support.script_doc(), self.durations, ASSETS)


class VoiceFirstFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()
        self.package = support.make_package(self.root)
        # Gói vừa được duyệt kịch bản: chưa có composition hay yêu cầu dựng.
        for name in (protocol.REQUEST_NAME, protocol.COMPOSITION_NAME):
            (self.package / name).unlink()
        self.digest = _digest(self.package / protocol.SCRIPT_NAME)
        self.content_id = self.package.name

    def worker(self, script: dict) -> tuple[RenderWorker, support.RecordingTTS, support.FakeRenderer]:
        tts = support.RecordingTTS(script, self.package / "tts")
        renderer = support.FakeRenderer()
        instance = RenderWorker(
            self.root, tts=tts, renderer=renderer, scene_script=load_scene_script()
        )
        return instance, tts, renderer

    def step(self, **kwargs) -> VideoFactoryRenderStep:
        return VideoFactoryRenderStep(
            self.root, video_factory_dir=VIDEO_FACTORY, voice=VOICE, **kwargs
        )

    def request(self) -> dict:
        return json.loads((self.package / protocol.REQUEST_NAME).read_text(encoding="utf-8"))

    def run_flow(self, step: VideoFactoryRenderStep, voice: dict) -> tuple[support.RecordingTTS, support.FakeRenderer]:
        worker, tts, renderer = self.worker(voice)
        token = step.start(self.content_id, self.digest, NOW)
        self.assertEqual(step.status(self.content_id, token).state, "pending")

        outcome = worker.run_once()
        self.assertEqual(outcome.reason, "voice_done", outcome.as_dict())
        self.assertEqual(renderer.calls, [])

        # Giọng xong: bước dựng viết composition theo giọng thật rồi ghi yêu cầu dựng.
        self.assertEqual(step.status(self.content_id, token).state, "pending")
        self.assertEqual(self.request()["script_hash"], self.digest)

        outcome = worker.run_once()
        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(step.status(self.content_id, token).state, "done")
        return tts, renderer

    def test_voice_motion_render_flow_uses_the_real_voice_lengths(self):
        voice = voice_script(s1=6.0)
        voice_lengths = support.planned_durations(voice)
        client = FakeMotionClient(voice_lengths)

        tts, renderer = self.run_flow(self.step(motion_client_factory=lambda: client), voice)

        request = self.request()
        self.assertEqual(request["motion"]["model"], client.model)
        self.assertEqual(request["preset_scenes"], [])
        self.assertAlmostEqual(request["scene_durations"]["s1"], 6.0, places=3)
        self.assertEqual(client.requests_used, 1)
        # Giọng chỉ được tạo một lần, ở lượt giọng; lượt dựng dùng lại file đã lưu.
        sentences = sum(len(support.timing.split_sentences(s["narration"])) for s in voice["scenes"])
        self.assertEqual(len(tts.calls), sentences)
        self.assertEqual(len(renderer.calls), 1)
        report = json.loads((self.package / protocol.REPORT_NAME).read_text(encoding="utf-8"))
        first = next(scene for scene in report["scenes"] if scene["id"] == "s1")
        self.assertAlmostEqual(first["planned_s"], 4.0, places=3)
        self.assertAlmostEqual(first["duration_s"], 6.0, places=3)

    def test_motion_failure_falls_back_to_presets(self):
        voice = voice_script(s1=6.0)
        client = FakeMotionClient(support.planned_durations(voice), error=QuotaExhausted("hết hạn mức free"))

        self.run_flow(self.step(motion_client_factory=lambda: client), voice)

        request = self.request()
        self.assertEqual(request["motion"]["role"], "preset")
        self.assertIn("QuotaExhausted", request["motion"]["reason"])
        self.assertEqual(request["preset_scenes"], ["s1", "s2", "s3"])

    def test_missing_motion_key_falls_back_to_presets(self):
        # Không truyền factory: bước dựng tự dựng client từ env rỗng → thiếu key → preset.
        voice = voice_script()

        self.run_flow(self.step(environ={}), voice)

        request = self.request()
        self.assertEqual(request["motion"]["role"], "preset")
        self.assertIn("không có client motion", request["motion"]["reason"])

    def test_failed_voice_pass_is_reported_to_the_dispatcher(self):
        worker, _, renderer = self.worker(voice_script(s1=30.0, s2=20.0, s3=15.0))
        step = self.step(environ={})
        token = step.start(self.content_id, self.digest, NOW)

        self.assertEqual(worker.run_once().reason, "too_long")

        status = step.status(self.content_id, token)
        self.assertEqual(status.state, "failed")
        self.assertIn("too_long", status.detail)
        self.assertFalse((self.package / protocol.REQUEST_NAME).exists())
        self.assertEqual(renderer.calls, [])


if __name__ == "__main__":
    unittest.main()
