"""Test luồng giọng trước giữa Ops và worker: giọng → motion (hoặc preset) → dựng.

Bước dựng thật của Dispatcher (``VideoFactoryRenderStep``) và worker thật của Video Factory
chạy chung một kho gói; chỉ TTS, renderer và model ``motion`` là giả. Không mạng, không key.
"""
import hashlib
import json
import os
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

import protocol  # noqa: E402
from content.llm import QuotaExhausted  # noqa: E402
from dispatcher import DispatcherStore, VideoFactoryRenderStep  # noqa: E402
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


def motion_plan() -> str:
    """Kế hoạch cảnh hợp lệ cho kịch bản mẫu (mọi cảnh dùng template có sẵn)."""
    return json.dumps(
        {
            "scenes": [
                {
                    "id": "s1",
                    "template": "kinetic-quote",
                    "variant": "left",
                    "slots": {"lines": ["Mở đầu câu chuyện."]},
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
                    "template": "transition",
                    "variant": "cta",
                    "slots": {"headline": "Theo dõi kênh nhé"},
                },
            ]
        },
        ensure_ascii=False,
    )


class FakeMotionClient:
    """Model ``motion`` giả: trả kế hoạch cảnh khớp đúng thời lượng giọng được gửi."""

    model = "fake/motion-flow:free"

    def __init__(self, durations, *, error: Exception | None = None):
        self.durations = dict(durations)
        self.error = error
        self.requests_used = 0

    def reply(self, messages, *, max_tokens=1000, temperature=0.0, response_format=None):  # noqa: ANN001
        self.requests_used += 1
        if self.error is not None:
            raise self.error
        return motion_plan()


class RepairingMotionClient(FakeMotionClient):
    """Mỗi lượt motion tốn 3 request (1 lần viết + 2 lần sửa) dù trả kế hoạch đúng."""

    def reply(self, messages, *, max_tokens=1000, temperature=0.0, response_format=None):  # noqa: ANN001
        self.requests_used += 3
        return motion_plan()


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

    def mark_failed(self, reason: str, *, after: int, name: str = protocol.FAILED_NAME) -> int:
        """Ghi marker lỗi mới hơn yêu cầu hiện tại (cùng quy tắc mtime của protocol)."""
        path = self.package / name
        path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "content_id": self.content_id,
                    "status": "failed",
                    "reason": reason,
                }
            ),
            encoding="utf-8",
        )
        ns = int(after) + 1_000
        os.utime(path, ns=(ns, ns))
        return ns

    def test_voice_motion_render_flow_uses_the_real_voice_lengths(self):
        voice = voice_script(s1=6.0)
        voice_lengths = support.planned_durations(voice)
        client = FakeMotionClient(voice_lengths)

        tts, renderer = self.run_flow(self.step(motion_client_factory=lambda **_: client), voice)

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

    def test_motion_provider_env_runs_the_step_on_opencode_go(self):
        # Mối nối deploy: MOTION_LLM_PROVIDER trong ops.env đi qua Dispatcher tới ChatClient.
        from content.test_support import FakeTransport, openrouter_envelope

        url = "https://opencode.ai/inference/go/openai/v1/chat/completions"
        transport = FakeTransport().add(url, 200, openrouter_envelope(motion_plan()))
        environ = {
            "MOTION_LLM_PROVIDER": "opencode-go",
            "OPENCODE_API_KEY": "fake-opencode-key",
            "MODEL_MOTION": "deepseek-v4.1-flash",
        }
        voice = voice_script(s1=6.0)

        self.run_flow(self.step(environ=environ, transport=transport), voice)

        request = self.request()
        self.assertEqual(request["motion"]["role"], "motion")
        self.assertEqual(request["motion"]["model"], "deepseek-v4.1-flash")
        self.assertEqual(request["motion"]["requests"], 1)
        self.assertEqual(request["preset_scenes"], [])
        self.assertEqual(len(transport.calls), 1)
        call = transport.calls[0]
        self.assertEqual(call["url"], url)
        self.assertEqual(call["headers"]["Authorization"], "Bearer fake-opencode-key")
        self.assertTrue(call["headers"]["x-opencode-session"])
        self.assertEqual(
            json.loads(call["body"])["response_format"], {"type": "json_object"}
        )

    def test_motion_failure_falls_back_to_presets(self):
        voice = voice_script(s1=6.0)
        client = FakeMotionClient(support.planned_durations(voice), error=QuotaExhausted("hết hạn mức free"))

        self.run_flow(self.step(motion_client_factory=lambda **_: client), voice)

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
        worker, _, renderer = self.worker(voice_script(s1=50.0, s2=40.0, s3=31.0))
        step = self.step(environ={})
        token = step.start(self.content_id, self.digest, NOW)

        self.assertEqual(worker.run_once().reason, "too_long")

        status = step.status(self.content_id, token)
        self.assertEqual(status.state, "failed")
        self.assertIn("too_long", status.detail)
        self.assertFalse((self.package / protocol.REQUEST_NAME).exists())
        self.assertEqual(renderer.calls, [])

    def test_render_error_keeps_the_composition_for_the_retry(self):
        voice = voice_script(s1=6.0)
        client = FakeMotionClient(support.planned_durations(voice))
        step = self.step(motion_client_factory=lambda **_: client)
        worker, tts, _renderer = self.worker(voice)
        token = step.start(self.content_id, self.digest, NOW)
        self.assertEqual(worker.run_once().reason, "voice_done")
        self.assertEqual(step.status(self.content_id, token).state, "pending")

        request_ns = (self.package / protocol.REQUEST_NAME).stat().st_mtime_ns
        expected_voice_digest = "sha256:" + hashlib.sha256(
            (self.package / protocol.VOICE_MANIFEST_NAME).read_bytes()
        ).hexdigest()
        self.assertEqual(self.request()["voice_digest"], expected_voice_digest)
        self.mark_failed("render_error", after=request_ns)
        self.assertEqual(step.status(self.content_id, token).state, "failed")

        again = step.start(self.content_id, self.digest, NOW + 5)

        self.assertEqual(again, token)
        self.assertTrue((self.package / protocol.COMPOSITION_NAME).is_file())
        self.assertTrue((self.package / protocol.REQUEST_NAME).is_file())
        self.assertFalse((self.package / protocol.FAILED_NAME).exists())
        self.assertEqual(client.requests_used, 1)
        self.assertEqual(step.status(self.content_id, token).state, "pending")

        calls_before = len(tts.calls)
        outcome = worker.run_once()
        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(outcome.reason, "done")
        self.assertEqual(len(tts.calls), calls_before)
        self.assertEqual(step.status(self.content_id, token).state, "done")

    def test_static_check_failure_drops_the_composition_and_recomposes(self):
        voice = voice_script(s1=6.0)
        client = FakeMotionClient(support.planned_durations(voice))
        step = self.step(motion_client_factory=lambda **_: client)
        worker, _tts, _renderer = self.worker(voice)
        token = step.start(self.content_id, self.digest, NOW)
        self.assertEqual(worker.run_once().reason, "voice_done")
        self.assertEqual(step.status(self.content_id, token).state, "pending")
        request_ns = (self.package / protocol.REQUEST_NAME).stat().st_mtime_ns
        self.mark_failed("static_check", after=request_ns)
        self.assertEqual(step.status(self.content_id, token).state, "failed")

        step.start(self.content_id, self.digest, NOW + 5)

        self.assertFalse((self.package / protocol.COMPOSITION_NAME).exists())
        self.assertFalse((self.package / protocol.REQUEST_NAME).exists())
        self.assertEqual(step.status(self.content_id, token).state, "pending")
        self.assertEqual(client.requests_used, 2)

    def test_motion_requests_are_capped_per_script_and_voice(self):
        voice = voice_script(s1=6.0)
        client = FakeMotionClient(support.planned_durations(voice))
        step = self.step(motion_client_factory=lambda **_: client)
        worker, _tts, _renderer = self.worker(voice)
        token = step.start(self.content_id, self.digest, NOW)
        self.assertEqual(worker.run_once().reason, "voice_done")

        for _ in range(3):
            self.assertEqual(step.status(self.content_id, token).state, "pending")
            request_ns = (self.package / protocol.REQUEST_NAME).stat().st_mtime_ns
            self.mark_failed("static_check", after=request_ns)
            self.assertEqual(step.status(self.content_id, token).state, "failed")
            step.start(self.content_id, self.digest, NOW + 5)

        self.assertEqual(client.requests_used, 3)

        self.assertEqual(step.status(self.content_id, token).state, "pending")
        request = self.request()
        self.assertEqual(request["motion"]["role"], "preset")
        self.assertIn("motion", request["motion"]["reason"])
        self.assertEqual(client.requests_used, 3)

    def test_motion_attempts_count_every_model_request(self):
        voice = voice_script(s1=6.0)
        client = RepairingMotionClient(support.planned_durations(voice))
        step = self.step(motion_client_factory=lambda **_: client)
        worker, _tts, _renderer = self.worker(voice)
        token = step.start(self.content_id, self.digest, NOW)
        self.assertEqual(worker.run_once().reason, "voice_done")

        self.assertEqual(step.status(self.content_id, token).state, "pending")
        self.assertEqual(client.requests_used, 3)
        request_ns = (self.package / protocol.REQUEST_NAME).stat().st_mtime_ns
        self.mark_failed("static_check", after=request_ns)
        self.assertEqual(step.status(self.content_id, token).state, "failed")
        step.start(self.content_id, self.digest, NOW + 5)

        # Một lượt đã dùng đủ 3 request của cặp (kịch bản, giọng): lần sau dùng preset.
        self.assertEqual(step.status(self.content_id, token).state, "pending")
        self.assertEqual(client.requests_used, 3)
        self.assertEqual(self.request()["motion"]["role"], "preset")

    def test_motion_attempts_persist_across_step_restarts(self):
        store = DispatcherStore(str(pathlib.Path(self.tmp.name) / "dispatcher.db"))
        self.addCleanup(store.close)
        voice = voice_script(s1=6.0)
        client = FakeMotionClient(support.planned_durations(voice))
        step = self.step(motion_client_factory=lambda **_: client, store=store)
        worker, _tts, _renderer = self.worker(voice)
        token = step.start(self.content_id, self.digest, NOW)
        self.assertEqual(worker.run_once().reason, "voice_done")

        for _ in range(3):
            self.assertEqual(step.status(self.content_id, token).state, "pending")
            request_ns = (self.package / protocol.REQUEST_NAME).stat().st_mtime_ns
            self.mark_failed("static_check", after=request_ns)
            self.assertEqual(step.status(self.content_id, token).state, "failed")
            step.start(self.content_id, self.digest, NOW + 5)

        restarted_client = FakeMotionClient(support.planned_durations(voice))
        restarted = self.step(
            motion_client_factory=lambda **_: restarted_client, store=store
        )

        self.assertEqual(restarted.status(self.content_id, token).state, "pending")
        self.assertEqual(self.request()["motion"]["role"], "preset")
        self.assertEqual(restarted_client.requests_used, 0)

    def test_voice_stale_regenerates_the_voice_before_composing_again(self):
        voice = voice_script(s1=6.0)
        client = FakeMotionClient(support.planned_durations(voice))
        step = self.step(motion_client_factory=lambda **_: client)
        worker, _tts, _renderer = self.worker(voice)
        token = step.start(self.content_id, self.digest, NOW)
        self.assertEqual(worker.run_once().reason, "voice_done")
        self.assertEqual(step.status(self.content_id, token).state, "pending")

        voice_request = self.package / protocol.VOICE_REQUEST_NAME
        older = voice_request.stat().st_mtime_ns - 1_000_000
        os.utime(voice_request, ns=(older, older))
        request_ns = (self.package / protocol.REQUEST_NAME).stat().st_mtime_ns
        self.mark_failed("voice_stale", after=request_ns)
        self.assertEqual(step.status(self.content_id, token).state, "failed")

        again = step.start(self.content_id, self.digest, NOW + 5)

        self.assertNotEqual(again, token)
        for name in (
            protocol.VOICE_DONE_NAME,
            protocol.VOICE_MANIFEST_NAME,
            protocol.VOICE_DIR_NAME,
            protocol.REQUEST_NAME,
            protocol.COMPOSITION_NAME,
            protocol.FAILED_NAME,
        ):
            self.assertFalse((self.package / name).exists(), name)
        self.assertEqual(step.status(self.content_id, again).state, "pending")
        self.assertEqual(client.requests_used, 1)

        # Worker chạy lại lượt giọng bằng TTS mới (bản giả dùng hết hàng đợi câu ở lượt đầu).
        fresh_worker, fresh_tts, _renderer = self.worker(voice)
        outcome = fresh_worker.run_once()
        self.assertEqual(outcome.reason, "voice_done")
        self.assertGreater(len(fresh_tts.calls), 0)
        self.assertEqual(step.status(self.content_id, again).state, "pending")
        self.assertEqual(client.requests_used, 2)


if __name__ == "__main__":
    unittest.main()
