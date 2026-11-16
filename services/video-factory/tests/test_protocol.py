"""Test giao thức file: yêu cầu giọng và yêu cầu dựng đang chờ theo mtime, bỏ qua symlink."""
import json
import os
import pathlib
import tempfile
import unittest

from tests import support  # noqa: F401  (đưa services/video-factory vào sys.path)

import protocol  # noqa: E402


def touch(path: pathlib.Path, mtime: float) -> None:
    path.write_text("{}\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))


class VoicePendingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.package = self.root / "vn-0001"
        self.package.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_voice_request_is_pending(self):
        touch(self.package / protocol.VOICE_REQUEST_NAME, 1000)
        self.assertTrue(protocol.voice_request_is_pending(self.package))
        self.assertEqual(protocol.list_voice_packages(self.root), ["vn-0001"])
        self.assertEqual(protocol.list_request_packages(self.root), [])

    def test_done_or_failed_newer_than_request_closes_it(self):
        for marker in (protocol.VOICE_DONE_NAME, protocol.VOICE_FAILED_NAME):
            with self.subTest(marker=marker):
                for name in (protocol.VOICE_DONE_NAME, protocol.VOICE_FAILED_NAME):
                    (self.package / name).unlink(missing_ok=True)
                touch(self.package / protocol.VOICE_REQUEST_NAME, 1000)
                touch(self.package / marker, 1001)
                self.assertFalse(protocol.voice_request_is_pending(self.package))
                self.assertEqual(protocol.list_voice_packages(self.root), [])

    def test_request_newer_than_done_is_pending_again(self):
        touch(self.package / protocol.VOICE_DONE_NAME, 1000)
        touch(self.package / protocol.VOICE_REQUEST_NAME, 1001)
        self.assertTrue(protocol.voice_request_is_pending(self.package))

    def test_voice_and_render_requests_are_independent(self):
        touch(self.package / protocol.VOICE_REQUEST_NAME, 1000)
        touch(self.package / protocol.VOICE_DONE_NAME, 1001)
        touch(self.package / protocol.REQUEST_NAME, 1002)
        self.assertFalse(protocol.voice_request_is_pending(self.package))
        self.assertTrue(protocol.request_is_pending(self.package))

    @unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix", "cần symlink POSIX")
    def test_symlinked_voice_request_is_ignored(self):
        target = self.root / "outside.json"
        touch(target, 1000)
        os.symlink(target, self.package / protocol.VOICE_REQUEST_NAME)
        self.assertFalse(protocol.voice_request_is_pending(self.package))


if __name__ == "__main__":
    unittest.main()


class ImageRequestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.package = self.root / "vn-0001"
        self.package.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, payload):
        (self.package / protocol.IMAGE_REQUEST_NAME).write_text(json.dumps(payload), encoding="utf-8")

    def test_image_request_is_pending_on_its_own_markers(self):
        touch(self.package / protocol.IMAGE_REQUEST_NAME, 1000)
        self.assertEqual(protocol.list_image_packages(self.root), ["vn-0001"])
        self.assertEqual(protocol.list_voice_packages(self.root), [])
        touch(self.package / protocol.IMAGE_DONE_NAME, 1001)
        self.assertEqual(protocol.list_image_packages(self.root), [])

    def test_valid_request_is_normalised(self):
        self.write({"version": 1, "images": [{"scene_id": "s1", "prompt": "  a cat  ", "seed": 3}]})
        request = protocol.read_image_request(self.root, "vn-0001")
        self.assertEqual(request["images"], [{"scene_id": "s1", "prompt": "a cat", "seed": 3}])

    def test_image_count_and_optional_budget(self):
        for count in (8, 12, 24, 25):
            self.write({"version": 1, "budget_seconds": 600, "images": [{"scene_id": f"s{i}", "prompt": "cat", "seed": i} for i in range(count)]})
            with self.subTest(count=count):
                if count == 25:
                    with self.assertRaises(protocol.ProtocolError):
                        protocol.read_image_request(self.root, "vn-0001")
                else:
                    self.assertEqual(len(protocol.read_image_request(self.root, "vn-0001")["images"]), count)
        for budget in (1, 3600):
            self.write({"version": 1, "budget_seconds": budget, "images": [{"scene_id": "s1", "prompt": "cat", "seed": 1}]})
            with self.subTest(budget=budget):
                self.assertEqual(protocol.read_image_request(self.root, "vn-0001")["budget_seconds"], budget)
        for budget in (-1, 0, 3601, True, 1.5, "600", None):
            self.write({"version": 1, "budget_seconds": budget, "images": [{"scene_id": "s1", "prompt": "cat", "seed": 1}]})
            with self.subTest(budget=budget), self.assertRaises(protocol.ProtocolError):
                protocol.read_image_request(self.root, "vn-0001")

    def test_wrong_version_or_content_id_is_refused(self):
        for payload in (
            {"version": 2, "images": [{"scene_id": "s1", "prompt": "a", "seed": 1}]},
            {"version": 1, "content_id": "vn-0002", "images": [{"scene_id": "s1", "prompt": "a", "seed": 1}]},
        ):
            with self.subTest(payload=payload):
                self.write(payload)
                with self.assertRaises(protocol.ProtocolError):
                    protocol.read_image_request(self.root, "vn-0001")

    def test_asset_name_is_derived_from_a_safe_scene_id(self):
        self.assertEqual(protocol.image_asset_name("s1"), "assets/ai-s1.png")
        for bad in ("../s1", "S1", "", "s/1"):
            with self.subTest(bad=bad), self.assertRaises(protocol.ProtocolError):
                protocol.image_asset_name(bad)

    def test_markers_of_different_workers_do_not_collide(self):
        render_marker, _ = protocol.acquire_inprogress(self.package)
        image_marker, resumed = protocol.acquire_inprogress(self.package, protocol.IMAGE_INPROGRESS_NAME)
        self.assertNotEqual(render_marker, image_marker)
        self.assertFalse(resumed)
        self.assertTrue(render_marker.exists())


class ImageClaimSafetyTest(unittest.TestCase):
    def test_unsafe_markers_and_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            marker = root / protocol.IMAGE_INPROGRESS_NAME
            for kind in ("directory", "symlink"):
                with self.subTest(kind=kind):
                    if kind == "directory":
                        marker.mkdir()
                    else:
                        marker.symlink_to(root / "missing")
                    with self.assertRaises(protocol.UnsafePathError):
                        protocol.claim_inprogress(root, marker.name, "a", 10)
                    self.assertFalse(protocol.owns_inprogress(marker, "a"))
                    self.assertFalse(protocol.touch_inprogress(marker, "a"))
                    marker.rmdir() if kind == "directory" else marker.unlink()
            marker.write_text("not json")
            self.assertFalse(protocol.owns_inprogress(marker, "a"))
            self.assertFalse(protocol.touch_inprogress(marker, "a"))
            marker.unlink()
            self.assertFalse(protocol.touch_inprogress(marker, "a"))
            marker, _ = protocol.claim_inprogress(root, marker.name, "a", 10)
            self.assertFalse(protocol.touch_inprogress(marker, "b"))
            self.assertTrue(protocol.touch_inprogress(marker, "a"))
