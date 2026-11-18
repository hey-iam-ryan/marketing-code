import math
import tempfile
import unittest
from pathlib import Path

import compare_video_pipelines as compare


class CompareTests(unittest.TestCase):
    def test_content_id_validation(self):
        for value in ("vn-0201", "a", "a" * 64):
            self.assertEqual(compare.validate_content_id(value), value)
        for value in ("", "../vn-1", "Upper", "-bad", "a" * 65, "a/b"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                compare.validate_content_id(value)

    def test_render_command_uses_isolated_profile_and_package(self):
        command = compare.render_command("vn-0201", "video25d-test")
        self.assertIn("video-2-5d", command)
        self.assertIn("--no-deps", command)
        self.assertIn("/packages/vn-0201", command)
        self.assertIn("/out/vn-0201", command)
        with self.assertRaises(ValueError):
            compare.render_command("../escape", "video25d-test")

    def test_side_by_side_command_maps_original_audio(self):
        command = compare.comparison_command(Path("factory.mp4"), Path("alternative.mp4"), Path("joined.mp4"))
        graph = command[command.index("-filter_complex") + 1]
        self.assertIn("hstack=inputs=2", graph)
        self.assertEqual(graph.count("scale=540:960"), 2)
        self.assertIn("Video Factory", graph)
        self.assertIn("2.5D", graph)
        self.assertIn("0:a:0", command)

    def test_memory_units(self):
        self.assertEqual(compare.parse_memory("1.5GiB / 16GiB"), int(1.5 * 1024 ** 3))
        self.assertEqual(compare.parse_memory("50 MiB / 8 GiB"), 50 * 1024 ** 2)
        with self.assertRaises(ValueError):
            compare.parse_memory("not-a-size")

    def test_factory_time_missing_or_invalid(self):
        for value in (None, {}, {"render_seconds": None}, {"render_seconds": math.inf}, {"render_seconds": True}):
            self.assertIsNone(compare.factory_time(value))
        self.assertEqual(compare.factory_time({"render_seconds": 12.5}), 12.5)

    def test_nonfatal_blender_error_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "render.log"
            path.write_text("Saved frame\n", encoding="utf-8")
            compare.verify_render_log(str(path))
            path.write_text("Error executing Python script from PythonInterpreter\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "logged an error"):
                compare.verify_render_log(str(path))

    def test_markdown_identifies_internal_scope_and_missing_factory_timing(self):
        info = {"width": 1080, "height": 1920, "fps": 30, "duration_s": 2, "size_bytes": 10}
        data = {"video_factory": {**info, "render_seconds": None},
                "video_2_5d": {**info, "engine": "CYCLES_CUDA"},
                "resources": {"render_seconds": 3, "gpu_baseline_mib": 18000,
                              "gpu_peak_mib": 20000, "ram_peak_bytes": 1024}}
        text = compare.markdown(data)
        self.assertIn("chỉ dùng nội bộ", text)
        self.assertIn("không có", text)
        self.assertIn("CYCLES_CUDA", text)


if __name__ == "__main__":
    unittest.main()
