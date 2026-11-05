"""Kiểm thử scripts/scene_script.py: schema kịch bản theo cảnh và các quy tắc cứng của Brand Guard.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import scene_script  # noqa: E402

EXAMPLE = pathlib.Path(__file__).resolve().parent.parent / "templates" / "scene-script.example.yaml"


def load_example() -> dict:
    return yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))


def codes(findings, level="error") -> list[str]:
    return [f.code for f in findings if f.level == level]


class ValidateTest(unittest.TestCase):
    def test_example_is_valid(self):
        self.assertEqual(scene_script.validate(load_example()), [])

    def test_root_must_be_mapping(self):
        self.assertEqual(codes(scene_script.validate(["x"])), ["SCHEMA"])

    def test_missing_required_fields(self):
        doc = load_example()
        del doc["video"]["hook"]
        del doc["scenes"][0]["narration"]
        found = scene_script.validate(doc)
        self.assertEqual(codes(found), ["SCHEMA", "SCHEMA"])
        self.assertIn("$.video.hook", [f.path for f in found])

    def test_invalid_enums_and_duration(self):
        doc = load_example()
        doc["video"]["frame"] = "khung-la"
        doc["scenes"][0]["duration_s"] = 0
        doc["scenes"][1]["visual"]["type"] = "hologram"
        self.assertEqual(codes(scene_script.validate(doc)), ["SCHEMA", "SCHEMA", "SCHEMA"])

    def test_duplicate_scene_id(self):
        doc = load_example()
        doc["scenes"][1]["id"] = "s1"
        self.assertEqual(codes(scene_script.validate(doc)), ["SCHEMA"])

    def test_boolean_is_not_a_duration(self):
        doc = load_example()
        doc["scenes"][0]["duration_s"] = True
        self.assertIn("SCHEMA", codes(scene_script.validate(doc)))

    def test_missing_unique_value(self):
        doc = load_example()
        doc["video"]["unique_value"] = "  "
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-UNIQUE"])

    def test_on_screen_text_requires_template(self):
        doc = load_example()
        del doc["scenes"][0]["visual"]["text_render"]
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-TEXT-TEMPLATE"])
        doc["scenes"][0]["visual"]["text_render"] = "ai"
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-TEXT-TEMPLATE"])

    def test_asset_requires_source_and_license(self):
        doc = load_example()
        del doc["scenes"][2]["visual"]["asset"]["license"]
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-ASSET"])
        del doc["scenes"][2]["visual"]["asset"]
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-ASSET"])

    def test_claim_requires_source(self):
        doc = load_example()
        del doc["scenes"][1]["claims"][0]["source"]
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-SOURCE"])

    def test_stock_ratio_limit(self):
        doc = load_example()
        for scene in doc["scenes"]:
            scene["duration_s"] = 2  # 5 cảnh x 2 giây = 10 giây; cảnh stock là s3
        self.assertEqual(scene_script.validate(doc), [])  # đúng 20% vẫn đạt
        doc["scenes"][2]["duration_s"] = 2.1  # 2,1 / 10,1 ≈ 20,8%
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-STOCK"])
        doc["scenes"][2]["duration_s"] = 3  # 3 / 11 ≈ 27%
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-STOCK"])

    def test_ai_visual_requires_flag_and_label(self):
        doc = load_example()
        doc["scenes"][2]["visual"] = {
            "type": "ai_image",
            "description": "Ảnh minh họa do AI tạo",
            "asset": {"source": "<tên công cụ>", "license": "<điều khoản>"},
        }
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-AI-FLAG"])
        doc["video"]["ai_disclosure"]["synthetic_images"] = True
        self.assertEqual(scene_script.validate(doc), [])

    def test_ai_voice_requires_label(self):
        doc = load_example()
        doc["video"]["ai_disclosure"]["label"] = ""
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-AI-LABEL"])
        doc["video"]["ai_disclosure"]["synthetic_voice"] = False
        self.assertEqual(scene_script.validate(doc), [])


class HistoryTest(unittest.TestCase):
    def test_third_consecutive_frame_is_blocked(self):
        doc = load_example()
        history = [{"frame": "so-sanh", "hook": "a"}, {"frame": "con-so-cua-tuan", "hook": "b"},
                   {"frame": "con-so-cua-tuan", "hook": "c"}]
        self.assertEqual(codes(scene_script.check_history(doc, history)), ["BG-FRAME"])

    def test_two_in_a_row_is_allowed(self):
        doc = load_example()
        history = [{"frame": "so-sanh", "hook": "a"}, {"frame": "so-sanh", "hook": "b"},
                   {"frame": "con-so-cua-tuan", "hook": "c"}]
        self.assertEqual(scene_script.check_history(doc, history), [])

    def test_duplicate_hook_ignores_case_and_punctuation(self):
        doc = load_example()
        history = [{"frame": "so-sanh", "hook": "CHỈ MƯỜI PHÚT mỗi tối - nhưng sau hai tuần bạn sẽ thấy khác"}]
        self.assertEqual(codes(scene_script.check_history(doc, history)), ["BG-HOOK-DUP"])

    def test_old_hook_outside_window_is_ignored(self):
        doc = load_example()
        history = [{"frame": "so-sanh", "hook": doc["video"]["hook"]}]
        history += [{"frame": "so-sanh", "hook": f"hook khác {i}"} for i in range(scene_script.HISTORY_WINDOW)]
        self.assertEqual(scene_script.check_history(doc, history), [])

    def test_history_must_be_list(self):
        self.assertEqual(codes(scene_script.check_history(load_example(), {"frame": "x"})), ["SCHEMA"])


class CliTest(unittest.TestCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = scene_script.main(list(args))
        return code, out.getvalue()

    def test_example_passes_with_history_warning(self):
        code, out = self.run_cli("check", str(EXAMPLE))
        self.assertEqual(code, 0)
        self.assertIn("BG-HISTORY", out)

    def test_json_report_has_no_score(self):
        code, out = self.run_cli("check", str(EXAMPLE), "--json")
        report = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue(report["passed"])
        self.assertIsNone(report["score"])

    def test_failure_exit_code_and_history_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = pathlib.Path(tmp) / "bad.yaml"
            doc = load_example()
            doc["video"]["unique_value"] = ""
            bad.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
            code, out = self.run_cli("check", str(bad))
            self.assertEqual(code, 1)
            self.assertIn("BG-UNIQUE", out)

            history = pathlib.Path(tmp) / "history.yaml"
            history.write_text(yaml.safe_dump([{"frame": "so-sanh", "hook": "x"}]), encoding="utf-8")
            code, out = self.run_cli("check", str(EXAMPLE), "--history", str(history))
            self.assertEqual(code, 0)
            self.assertNotIn("BG-HISTORY", out)

    def test_unreadable_file(self):
        code, out = self.run_cli("check", "khong-ton-tai.yaml")
        self.assertEqual(code, 1)
        self.assertIn("Không đọc được", out)


if __name__ == "__main__":
    unittest.main()
