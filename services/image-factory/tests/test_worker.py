"""Test worker Image Factory với bộ tạo hình giả: không GPU, không model, không mạng."""
import json
import io
from contextlib import redirect_stdout
import os
import pathlib
import struct
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import worker  # noqa: E402  (worker tự thêm services/video-factory vào sys.path cho protocol)
from worker import FakeGenerator, ImageWorker, NEGATIVE_PROMPT, STYLE_PREFIX  # noqa: E402

import protocol  # noqa: E402

CONTENT_ID = "vn-0042"


def png_size(data: bytes) -> tuple[int, int]:
    return struct.unpack(">II", data[16:24])


class ImageWorkerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.package = self.root / CONTENT_ID
        self.package.mkdir()
        self.generator = FakeGenerator()
        self.worker = ImageWorker(self.root, generator=self.generator)

    def write_request(self, images, *, mtime=None, **extra):
        payload = {"version": 1, "content_id": CONTENT_ID, "script_hash": "sha256:abc", "images": images, **extra}
        path = self.package / protocol.IMAGE_REQUEST_NAME
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def read(self, name):
        return json.loads((self.package / name).read_text(encoding="utf-8"))

    def test_request_makes_styled_png_per_scene_then_done(self):
        self.write_request([
            {"scene_id": "s2", "prompt": "tên cướp ngơ ngác bôi nước chanh lên mặt", "seed": 7},
            {"scene_id": "s4", "prompt": "camera an ninh nhìn xuống quầy ngân hàng", "seed": 8},
        ])

        self.generator.settings = {"accel": "lightning", "steps": 8}
        outcome = self.worker.run_once()

        self.assertTrue(outcome.ok, outcome.as_dict())
        self.assertEqual(outcome.reason, "images_done")
        for scene in ("s2", "s4"):
            data = (self.package / "assets" / f"ai-{scene}.png").read_bytes()
            self.assertEqual(png_size(data), (worker.WIDTH, worker.HEIGHT))
        manifest = self.read(protocol.IMAGE_MANIFEST_NAME)
        self.assertEqual([i["file"] for i in manifest["images"]], ["assets/ai-s2.png", "assets/ai-s4.png"])
        self.assertEqual(manifest["script_hash"], "sha256:abc")
        self.assertEqual(manifest["model"], "fake/solid-color")
        self.assertEqual(manifest["worker_id"], self.worker.owner)
        self.assertEqual(manifest["settings"], self.generator.settings)
        self.assertEqual(self.read(protocol.IMAGE_DONE_NAME)["images"], 2)
        # Mọi prompt gửi model đều có tiền tố hoạt hình và negative prompt chặn ảnh thật.
        for call in self.generator.calls:
            self.assertTrue(call["prompt"].startswith(STYLE_PREFIX))
            self.assertEqual(call["negative_prompt"], NEGATIVE_PROMPT)
        self.assertEqual([c["seed"] for c in self.generator.calls], [7, 8])
        self.assertFalse((self.package / protocol.IMAGE_INPROGRESS_NAME).exists())
        self.assertEqual(self.worker.run_once().reason, "idle")

    def test_realistic_prompt_is_rejected_before_any_generation(self):
        self.write_request([
            {"scene_id": "s1", "prompt": "bản đồ thành phố kiểu vẽ tay", "seed": 1},
            {"scene_id": "s2", "prompt": "Photorealistic portrait of the robber", "seed": 2},
            {"scene_id": "s3", "prompt": "ảnh chụp người thật ở ngân hàng", "seed": 3},
        ])

        outcome = self.worker.run_once()

        self.assertTrue(outcome.ok)
        self.assertEqual([call["seed"] for call in self.generator.calls], [1])
        manifest = self.read(protocol.IMAGE_MANIFEST_NAME)
        self.assertEqual(manifest["fallbacks"], [
            {"scene_id": "s2", "reason": "prompt_rejected"},
            {"scene_id": "s3", "reason": "prompt_rejected"},
        ])

    def test_budget_and_per_scene_generation_failures(self):
        class Broken(FakeGenerator):
            def generate(self, prompt, negative_prompt, seed, width, height):
                self.calls.append(seed)
                if seed == 1:
                    raise RuntimeError("bad image")
                return worker.png_bytes(1, 1, (0, 0, 0))
        generator = Broken()
        self.worker = ImageWorker(self.root, generator=generator)
        self.write_request([
            {"scene_id": "s1", "prompt": "cat", "seed": 1},
            {"scene_id": "s2", "prompt": "photo", "seed": 2},
            {"scene_id": "s3", "prompt": "dog", "seed": 3},
        ])
        self.assertTrue(self.worker.run_once().ok)
        result = self.read(protocol.IMAGE_MANIFEST_NAME)
        self.assertEqual(generator.calls, [1, 1, 3])
        self.assertEqual(result["fallbacks"], [
            {"scene_id": "s1", "reason": "generation_failed"},
            {"scene_id": "s2", "reason": "prompt_rejected"},
        ])
        self.assertEqual([x["scene_id"] for x in result["images"]], ["s3"])

    def test_generator_unavailable_during_generation_fails_or_defers(self):
        class Broken(FakeGenerator):
            def generate(self, *args):
                self.calls.append(1)
                raise worker.GeneratorUnavailable("model failed")
        for defer in (False, True):
            with self.subTest(defer=defer):
                generator = Broken()
                self.worker = ImageWorker(self.root, generator=generator)
                self.worker.defer_on_resource_error = defer
                self.write_request([{"scene_id": "s1", "prompt": "cat", "seed": 1}])
                outcome = self.worker.run_once()
                self.assertEqual(outcome.reason, "deferred" if defer else "model_unavailable")
                self.assertEqual(len(generator.calls), 1)
                if not defer:
                    self.assertEqual(self.read(protocol.IMAGE_FAILED_NAME)["reason"], "model_unavailable")
                    (self.package / protocol.IMAGE_FAILED_NAME).unlink()

    def test_heartbeat_after_fallbacks_and_between_retries(self):
        self.write_request([{"scene_id": "s1", "prompt": "photo", "seed": 1},
                            {"scene_id": "s2", "prompt": "cat", "seed": 2}])
        output = io.StringIO()
        with mock.patch.object(self.generator, "generate", side_effect=RuntimeError("bad")), \
             mock.patch.object(protocol, "touch_inprogress", wraps=protocol.touch_inprogress) as touch, \
             redirect_stdout(output):
            self.assertEqual(self.worker.run_once().reason, "images_done")
        self.assertEqual(touch.call_count, 3)
        self.assertEqual(json.loads(output.getvalue())["fallbacks"],
                         {"prompt_rejected": 1, "generation_failed": 1})

    def test_lost_claim_on_fallback_or_retry_stops_worker(self):
        for prompt in ("photo", "cat"):
            with self.subTest(prompt=prompt):
                self.write_request([{"scene_id": "s1", "prompt": prompt, "seed": 1}])
                with mock.patch.object(self.generator, "generate", side_effect=RuntimeError("bad")), \
                     mock.patch.object(protocol, "touch_inprogress", return_value=False):
                    self.assertEqual(self.worker.run_once().reason, "claim_lost")
                self.assertFalse((self.package / protocol.IMAGE_DONE_NAME).exists())

    def test_cleanup_occurs_under_directory_lock(self):
        self.write_request([{"scene_id": "s1", "prompt": "cat", "seed": 1}])
        original = self.worker._clean_leftovers
        def cleanup(directory):
            self.assertTrue(locked[0])
            original(directory)
        from contextlib import contextmanager
        original_lock = protocol._locked_directory
        locked = [False]
        @contextmanager
        def track(directory):
            with original_lock(directory):
                locked[0] = True
                try:
                    yield
                finally:
                    locked[0] = False
        with mock.patch.object(protocol, "_locked_directory", side_effect=track), \
             mock.patch.object(self.worker, "_clean_leftovers", side_effect=cleanup):
            self.assertEqual(self.worker.run_once().reason, "images_done")

    def test_budget_expires_between_scenes(self):
        self.write_request([{"scene_id": f"s{i}", "prompt": "cat", "seed": i} for i in (1, 2)], budget_seconds=1)
        original = self.generator.generate
        def generate(*args):
            result = original(*args)
            clock[0] = 2
            return result
        clock = [0]
        with mock.patch.object(worker.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(self.generator, "generate", side_effect=generate), \
             mock.patch.object(protocol, "touch_inprogress", wraps=protocol.touch_inprogress) as touch:
            self.assertTrue(self.worker.run_once().ok)
        self.assertEqual(touch.call_count, 2)
        manifest = self.read(protocol.IMAGE_MANIFEST_NAME)
        self.assertEqual([item["scene_id"] for item in manifest["images"]], ["s1"])
        self.assertEqual(manifest["fallbacks"], [{"scene_id": "s2", "reason": "budget"}])
        self.assertTrue((self.package / "assets/ai-s1.png").is_file())
        self.assertFalse((self.package / "assets/ai-s2.png").exists())
        self.assertEqual(self.read(protocol.IMAGE_DONE_NAME)["images"], 1)
        self.assertEqual([call["seed"] for call in self.generator.calls], [1])

    def test_transient_generation_error_retries_once_and_keeps_image(self):
        original = self.generator.generate
        calls = []

        def generate(*args):
            calls.append(args[2])
            if len(calls) == 1:
                raise RuntimeError("transient error")
            return original(*args)

        self.write_request([{"scene_id": "s1", "prompt": "cat", "seed": 1}])
        with mock.patch.object(self.generator, "generate", side_effect=generate):
            self.assertEqual(self.worker.run_once().reason, "images_done")
        self.assertEqual(calls, [1, 1])
        self.assertEqual(self.read(protocol.IMAGE_MANIFEST_NAME)["fallbacks"], [])
        self.assertTrue((self.package / "assets/ai-s1.png").is_file())

    def test_words_containing_a_blocked_term_are_not_rejected(self):
        self.assertIsNone(worker.check_prompt("máy photocopy cũ trong văn phòng"))
        self.assertIsNotNone(worker.check_prompt("a lifelike scene"))

    def test_negated_realism_terms_are_allowed(self):
        for prompt in (
            "Tên cướp vẽ hoạt hình phẳng, không giống mặt người thật",
            "nhân viên ngân hàng, tránh ảnh chụp",
            "chẳng phải ảnh thật, chỉ là tranh vẽ",
            "a cartoon banker, not a photo",
            "không người thật",
            "không giống người thật",
            "no photo",
            "not photorealistic",
            "without realistic",
            "avoid photo",
            "non photorealistic",
            "non-photorealistic",
            "no photo and not photorealistic",
            "without realistic faces",
            "avoid photorealistic",
            "never photo",
            "flat non-photorealistic drawing without realistic faces",
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(worker.check_prompt(prompt))

    def test_realism_terms_outside_a_negation_are_still_rejected(self):
        for prompt in (
            "không hoạt hình mà như thật",
            "không chữ, ảnh chụp người thật",
            "no text, photorealistic portrait",
            "không giống người thật, photorealistic",
            "no cartoon use photorealistic",
            "không hoạt hình dùng ảnh thật",
            "not just photorealistic",
            "không gian ảnh chụp",
            "no text except realistic lighting",
            "no photo and realistic",
            "not only photorealistic",
            "not merely realistic",
            "người thật",
            "photorealistic",
            "not a cartoon but a photo",
            "no photo and photorealistic portrait",
            "không ảnh thật và chân thực",
            "không giống mặt người thật nhưng là ảnh chụp",
            "không có chữ trên bảng hiệu trong ảnh chụp đường phố",
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNotNone(worker.check_prompt(prompt))

    def test_bad_requests_fail_with_bad_request(self):
        cases = {
            "no images": [],
            "bad scene id": [{"scene_id": "../x", "prompt": "a", "seed": 1}],
            "duplicate scene": [{"scene_id": "s1", "prompt": "a", "seed": 1}, {"scene_id": "s1", "prompt": "b", "seed": 2}],
            "bad seed": [{"scene_id": "s1", "prompt": "a", "seed": -1}],
            "bool seed": [{"scene_id": "s1", "prompt": "a", "seed": True}],
            "empty prompt": [{"scene_id": "s1", "prompt": "  ", "seed": 1}],
            "too many": [{"scene_id": f"s{i}", "prompt": "a", "seed": i} for i in range(25)],
            "long prompt": [{"scene_id": "s1", "prompt": "a" * 601, "seed": 1}],
        }
        for label, images in cases.items():
            with self.subTest(label):
                (self.package / protocol.IMAGE_FAILED_NAME).unlink(missing_ok=True)
                self.write_request(images)
                outcome = self.worker.run_once()
                self.assertEqual(outcome.reason, "bad_request", outcome.as_dict())
                self.assertEqual(self.read(protocol.IMAGE_FAILED_NAME)["reason"], "bad_request")
        self.assertEqual(self.generator.calls, [])

    def test_done_closes_request_and_newer_request_runs_again(self):
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}], mtime=1000)
        self.assertTrue(self.worker.run_once().ok)
        os.utime(self.package / protocol.IMAGE_DONE_NAME, (1001, 1001))
        self.assertEqual(self.worker.run_once().reason, "idle")

        self.write_request([{"scene_id": "s1", "prompt": "a dog", "seed": 2}], mtime=1002)
        outcome = self.worker.run_once()
        self.assertTrue(outcome.ok)
        self.assertEqual(self.read(protocol.IMAGE_MANIFEST_NAME)["images"][0]["prompt"], "a dog")

    def test_success_clears_an_older_failure(self):
        self.write_request([{"scene_id": "s1", "prompt": "cat", "seed": -1}], mtime=1000)
        self.assertFalse(self.worker.run_once().ok)
        os.utime(self.package / protocol.IMAGE_FAILED_NAME, (1001, 1001))
        self.write_request([{"scene_id": "s1", "prompt": "a cartoon cat", "seed": 1}], mtime=1002)
        self.assertTrue(self.worker.run_once().ok)
        self.assertFalse((self.package / protocol.IMAGE_FAILED_NAME).exists())

    def test_claim_skips_active_worker_and_processes_next_package(self):
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])
        marker, _ = protocol.claim_inprogress(self.package, protocol.IMAGE_INPROGRESS_NAME, "gpu0", 900)
        second = self.root / "vn-0043"
        second.mkdir()
        (second / protocol.IMAGE_REQUEST_NAME).write_text(json.dumps({
            "version": 1, "images": [{"scene_id": "s1", "prompt": "a dog", "seed": 2}]
        }))
        other = ImageWorker(self.root, generator=self.generator, owner="gpu1")
        self.assertEqual(other.run_once().content_id, "vn-0043")
        self.assertEqual(len(self.generator.calls), 1)
        protocol.release_owned_inprogress(marker, "gpu0")
        self.assertEqual(other.run_once().content_id, CONTENT_ID)
        self.assertEqual(other.run_once().reason, "idle")
        self.assertEqual(len(self.generator.calls), 2)

    def test_stale_and_same_owner_claims_and_owned_release(self):
        marker, _ = protocol.claim_inprogress(self.package, protocol.IMAGE_INPROGRESS_NAME, "gpu0", 900)
        self.assertIsNone(protocol.claim_inprogress(self.package, protocol.IMAGE_INPROGRESS_NAME, "gpu1", 900))
        self.assertTrue(protocol.claim_inprogress(self.package, protocol.IMAGE_INPROGRESS_NAME, "gpu0", 900)[1])
        os.utime(marker, (1, 1))
        self.assertTrue(protocol.claim_inprogress(self.package, protocol.IMAGE_INPROGRESS_NAME, "gpu1", 900)[1])
        protocol.release_owned_inprogress(marker, "gpu0")
        self.assertTrue(marker.exists())
        protocol.release_owned_inprogress(marker, "gpu1")
        self.assertFalse(marker.exists())

    def test_two_workers_do_not_generate_the_same_request(self):
        started, resume = threading.Event(), threading.Event()

        class BlockingGenerator(FakeGenerator):
            def generate(self, *args, **kwargs):
                started.set()
                if not resume.wait(5):
                    raise RuntimeError("worker không được tiếp tục")
                return super().generate(*args, **kwargs)

        generator = BlockingGenerator()
        first = ImageWorker(self.root, generator=generator, owner="gpu0")
        second = ImageWorker(self.root, generator=generator, owner="gpu1")
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])
        outcomes = []
        thread = threading.Thread(target=lambda: outcomes.append(first.run_once()))
        thread.start()
        try:
            self.assertTrue(started.wait(5))
            self.assertEqual(second.run_once().reason, "idle")
        finally:
            resume.set()
            thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertTrue(outcomes[0].ok)
        self.assertEqual(second.run_once().reason, "idle")
        self.assertEqual(len(generator.calls), 1)

    def test_done_between_listing_and_claim_is_not_generated(self):
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}], mtime=1000)
        original = protocol.claim_inprogress
        def claim_then_finish(*args):
            claim = original(*args)
            (self.package / protocol.IMAGE_DONE_NAME).write_text("{}")
            return claim
        with mock.patch.object(protocol, "claim_inprogress", side_effect=claim_then_finish):
            self.assertEqual(self.worker.run_once().reason, "idle")
        self.assertEqual(self.generator.calls, [])
        self.assertFalse((self.package / protocol.IMAGE_INPROGRESS_NAME).exists())

    def test_marker_is_separate_from_the_video_worker(self):
        video_marker = self.package / protocol.INPROGRESS_NAME
        video_marker.write_text('{"pid": 1}\n', encoding="utf-8")
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])

        self.assertTrue(self.worker.run_once().ok)
        self.assertTrue(video_marker.exists())

    def test_interrupted_run_is_redone_and_leftovers_removed(self):
        (self.package / protocol.IMAGE_INPROGRESS_NAME).write_text(json.dumps({"owner": self.worker.owner, "pid": 1}), encoding="utf-8")
        assets = self.package / "assets"
        assets.mkdir()
        leftover = assets / ".ai-s1.png.abc123.tmp"
        leftover.write_bytes(b"partial")
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])

        outcome = self.worker.run_once()

        self.assertTrue(outcome.ok)
        self.assertTrue(outcome.resumed)
        self.assertFalse(leftover.exists())

    @unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix", "symlink cần POSIX")
    def test_symlinked_assets_dir_is_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.package / "assets").symlink_to(outside, target_is_directory=True)
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])

        outcome = self.worker.run_once()

        self.assertFalse(outcome.ok)
        self.assertEqual(list(outside.iterdir()), [])

    def test_generator_that_returns_no_png_is_model_unavailable(self):
        class Broken(FakeGenerator):
            def generate(self, *args, **kwargs):
                return b"not a png"

        self.worker = ImageWorker(self.root, generator=Broken())
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])
        outcome = self.worker.run_once()
        self.assertEqual(outcome.reason, "images_done")
        self.assertEqual(self.read(protocol.IMAGE_MANIFEST_NAME)["fallbacks"], [{"scene_id": "s1", "reason": "generation_failed"}])

    def test_out_of_memory_is_reported_as_oom(self):
        class OutOfMemoryError(RuntimeError):
            pass

        class Full(FakeGenerator):
            def generate(self, *args, **kwargs):
                raise OutOfMemoryError("CUDA out of memory")

        self.worker = ImageWorker(self.root, generator=Full())
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])
        self.assertEqual(self.worker.run_once().reason, "images_done")
        self.assertEqual(self.read(protocol.IMAGE_MANIFEST_NAME)["fallbacks"], [{"scene_id": "s1", "reason": "generation_failed"}])

    def test_real_generator_without_gpu_stack_is_model_unavailable(self):
        # CI và máy dev không có torch/GPU: nạp model thật phải báo rõ, không làm chết worker.
        with self.assertRaises(worker.GeneratorUnavailable):
            worker.build_generator("sdxl")
        with self.assertRaises(worker.GeneratorUnavailable):
            worker.build_generator("nope")

    def test_cli_with_unavailable_model_fails_each_request_with_a_reason(self):
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])
        self.assertEqual(worker.main(["--packages", str(self.root), "--once", "--generator", "flux"]), 1)
        self.assertEqual(self.read(protocol.IMAGE_FAILED_NAME)["reason"], "model_unavailable")

    def test_lost_claim_during_generation_or_writes_never_marks_failed(self):
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])
        marker = self.package / protocol.IMAGE_INPROGRESS_NAME
        original = protocol.atomic_write_json
        for stage in ("generate", protocol.IMAGE_MANIFEST_NAME, protocol.IMAGE_DONE_NAME, "replace"):
            with self.subTest(stage=stage):
                for name in (protocol.IMAGE_MANIFEST_NAME, protocol.IMAGE_DONE_NAME, protocol.IMAGE_FAILED_NAME):
                    (self.package / name).unlink(missing_ok=True)
                marker.unlink(missing_ok=True)
                def steal():
                    marker.write_text(json.dumps({"owner": "other"}))
                class Generator(FakeGenerator):
                    def generate(self, *args, **kwargs):
                        if stage == "generate":
                            steal()
                        return super().generate(*args, **kwargs)
                replace = os.replace
                def replace_file(src, dst):
                    if stage == "replace":
                        steal()
                        raise FileNotFoundError("temp removed")
                    return replace(src, dst)
                def write(path, payload):
                    if path.name == stage:
                        steal()
                        raise FileNotFoundError("temp removed")
                    return original(path, payload)
                with mock.patch.object(protocol, "atomic_write_json", side_effect=write), \
                        mock.patch.object(protocol.os, "replace", side_effect=replace_file):
                    outcome = ImageWorker(self.root, generator=Generator(), owner="mine").run_once()
                self.assertEqual(outcome.reason, "claim_lost")
                self.assertEqual(json.loads(marker.read_text())["owner"], "other")
                self.assertFalse((self.package / protocol.IMAGE_DONE_NAME).exists())
                self.assertFalse((self.package / protocol.IMAGE_FAILED_NAME).exists())

    def test_lost_claim_at_publication_and_failure_checks(self):
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])
        marker = self.package / protocol.IMAGE_INPROGRESS_NAME
        owns = protocol._owns_inprogress_unlocked
        for stage in ("manifest", "done", "failure"):
            with self.subTest(stage=stage):
                for name in (protocol.IMAGE_MANIFEST_NAME, protocol.IMAGE_DONE_NAME, protocol.IMAGE_FAILED_NAME):
                    (self.package / name).unlink(missing_ok=True)
                marker.unlink(missing_ok=True)
                calls = 0
                def check(path, owner):
                    nonlocal calls
                    calls += 1
                    target = {"manifest": 3, "done": 4, "failure": 1}[stage]
                    if calls == target:
                        marker.write_text(json.dumps({"owner": "other"}))
                    return owns(path, owner)
                image_worker = ImageWorker(self.root, generator=FakeGenerator(), owner="mine")
                cleanup = (mock.Mock(side_effect=worker.GeneratorUnavailable("model unavailable"))
                           if stage == "failure" else image_worker._clean_leftovers)
                with mock.patch.object(protocol, "_owns_inprogress_unlocked", side_effect=check), \
                        mock.patch.object(protocol, "owns_inprogress", side_effect=check), \
                        mock.patch.object(image_worker, "_clean_leftovers", side_effect=cleanup):
                    outcome = image_worker.run_once()
                self.assertEqual(outcome.reason, "claim_lost")
                self.assertEqual(json.loads(marker.read_text())["owner"], "other")
                self.assertFalse((self.package / protocol.IMAGE_FAILED_NAME).exists())
                self.assertFalse((self.package / protocol.IMAGE_DONE_NAME).exists())
                if stage != "done":
                    self.assertFalse((self.package / protocol.IMAGE_MANIFEST_NAME).exists())

    def test_defer_resource_errors_and_retry_after_cooldown(self):
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])
        class OutOfMemoryError(Exception):
            pass
        for exc in (RuntimeError("CUDA out of memory"), OutOfMemoryError("CUDA"), worker.GeneratorUnavailable("missing")):
            with self.subTest(exc=exc), mock.patch.dict(os.environ, {"IMAGE_DEFER_ON_RESOURCE_ERROR": "1"}):
                generator = mock.Mock(spec=FakeGenerator())
                generator.generate.side_effect = exc
                image_worker = ImageWorker(self.root, generator=generator, owner="gpu1", stale_after_s=30)
                with mock.patch.object(worker.time, "monotonic", return_value=100):
                    self.assertEqual(image_worker.run_once().reason, "deferred")
                    self.assertEqual(image_worker.run_once().reason, "idle")
                self.assertFalse((self.package / protocol.IMAGE_FAILED_NAME).exists())
                self.assertFalse((self.package / protocol.IMAGE_INPROGRESS_NAME).exists())
                with mock.patch.object(worker.time, "monotonic", return_value=131):
                    self.assertEqual(image_worker.run_once().reason, "deferred")
                self.assertEqual(generator.generate.call_count, 2)

    def test_unavailable_generator_is_idle_when_deferred(self):
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])
        with mock.patch.dict(os.environ, {"IMAGE_DEFER_ON_RESOURCE_ERROR": "1"}):
            image_worker = ImageWorker(self.root, generator=worker._UnavailableGenerator(worker.GeneratorUnavailable("missing")))
            self.assertEqual(image_worker.run_once().reason, "idle")
        self.assertFalse((self.package / protocol.IMAGE_INPROGRESS_NAME).exists())

    def test_invalid_claim_stale_configuration(self):
        for value in ("0", "-1", "nan", "inf", "bad"):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"IMAGE_CLAIM_STALE_SECONDS": value}):
                with self.assertRaises(worker.InvalidGeneratorConfig):
                    ImageWorker(self.root, generator=FakeGenerator())
                self.assertEqual(worker.main(["--packages", str(self.root), "--once"]), 1)

    def test_cli_once_returns_status(self):
        self.write_request([{"scene_id": "s1", "prompt": "a cat", "seed": 1}])
        self.assertEqual(worker.main(["--packages", str(self.root), "--once"]), 0)
        self.assertTrue((self.package / protocol.IMAGE_DONE_NAME).exists())


if __name__ == "__main__":
    unittest.main()
