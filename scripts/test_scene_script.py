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
LEGACY = pathlib.Path(__file__).resolve().parent / "fixtures" / "scene-script.legacy.yaml"


def load_example() -> dict:
    return yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))


def codes(findings, level="error") -> list[str]:
    return [f.code for f in findings if f.level == level]


class ValidateTest(unittest.TestCase):
    def test_example_is_valid(self):
        self.assertEqual(scene_script.validate(load_example()), [])

    def test_scene_timing_table_uses_cumulative_durations(self):
        table = scene_script.scene_timing_table(load_example())

        self.assertEqual(
            table,
            [
                {"scene_id": "s1", "start_s": 0, "end_s": 4},
                {"scene_id": "s2", "start_s": 4, "end_s": 12},
                {"scene_id": "s3", "start_s": 12, "end_s": 17},
                {"scene_id": "s4", "start_s": 17, "end_s": 25},
                {"scene_id": "s5", "start_s": 25, "end_s": 32},
                {"scene_id": "s6", "start_s": 32, "end_s": 37},
            ],
        )

    def test_scene_timing_table_sums_fractional_durations_without_float_drift(self):
        doc = load_example()
        doc["scenes"][0]["duration_s"] = 0.1
        doc["scenes"][1]["duration_s"] = 0.2

        table = scene_script.scene_timing_table(doc)

        self.assertEqual(table[1], {"scene_id": "s2", "start_s": 0.1, "end_s": 0.3})
        self.assertEqual(table[2]["start_s"], 0.3)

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

    def test_optional_video_mood_must_be_in_the_closed_vocabulary(self):
        doc = load_example()
        self.assertEqual(scene_script.validate(doc), [])
        for mood in sorted(scene_script.AUDIO_MOODS):
            with self.subTest(accepted=mood):
                doc["video"]["mood"] = mood
                self.assertEqual(scene_script.validate(doc), [])

        for mood in ("Hồi hộp", "hopeful", "Tense", "", "   ", ["tense"], {"name": "tense"}, 1):
            with self.subTest(mood=mood):
                doc["video"]["mood"] = mood
                findings = scene_script.validate(doc)
                self.assertEqual(codes(findings), ["SCHEMA"])
                self.assertEqual(findings[0].path, "$.video.mood")
                self.assertIn("chọn một trong", findings[0].message)
                self.assertIn("tense", findings[0].message)

    def test_mood_vocabulary_matches_the_channel(self):
        """Tập mood do Giám đốc chốt cho kênh chuyện lạ có thật."""
        self.assertEqual(
            scene_script.AUDIO_MOODS,
            {"calm", "curious", "dramatic", "funny", "mysterious", "tense", "warm"},
        )
        doc = load_example()
        doc["video"]["mood"] = "mysterious"
        self.assertEqual(scene_script.validate(doc), [])

    def test_optional_scene_audio_effect_must_be_in_the_closed_vocabulary(self):
        doc = load_example()
        self.assertEqual(scene_script.validate(doc), [])
        for effect in sorted(scene_script.AUDIO_EFFECTS):
            with self.subTest(accepted=effect):
                doc["scenes"][0]["audio"] = {"effect": effect}
                self.assertEqual(scene_script.validate(doc), [])

        invalid_values = ("", "   ", "Hồi hộp", "whoosh-2", "emphasis", "bad effect", "../effect", [], {})
        for effect in invalid_values:
            with self.subTest(effect=effect):
                doc["scenes"][0]["audio"] = {"effect": effect}
                findings = scene_script.validate(doc)
                self.assertEqual(codes(findings), ["SCHEMA"])
                self.assertEqual(findings[0].path, "$.scenes[0].audio.effect")
                self.assertIn("chọn một trong", findings[0].message)
                self.assertIn("whoosh", findings[0].message)
                self.assertIn("bỏ trống trường audio", findings[0].message)

        doc["scenes"][0]["audio"] = "whoosh"
        findings = scene_script.validate(doc)
        self.assertEqual(codes(findings), ["SCHEMA"])
        self.assertEqual(findings[0].path, "$.scenes[0].audio")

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

    def test_first_scene_hook_card_is_three_to_six_words(self):
        doc = load_example()
        for text in ("Hai đô", "Một cái cầu thang công cộng bị bán thật"):
            with self.subTest(text=text):
                doc["scenes"][0]["visual"]["on_screen_text"] = text
                findings = scene_script.validate(doc)
                self.assertEqual(codes(findings), ["BG-HOOK-CARD"])
                self.assertEqual(
                    findings[0].path, "$.scenes[0].visual.on_screen_text"
                )
        for text in ("Hai đô thật", "Hai đô cho một cầu thang"):
            with self.subTest(text=text):
                doc["scenes"][0]["visual"]["on_screen_text"] = text
                self.assertEqual(scene_script.validate(doc), [])

    def test_hook_card_rule_applies_to_short_format_only(self):
        doc = load_example()
        doc["video"]["format"] = "long"
        doc["scenes"][0]["visual"]["on_screen_text"] = (
            "Một câu mở đầu dài hơn sáu từ cho video dài"
        )
        self.assertEqual(scene_script.validate(doc), [])

    def test_optional_hook_and_ending_patterns_are_closed_vocabularies(self):
        doc = load_example()
        del doc["video"]["hook_pattern"]
        del doc["video"]["ending_pattern"]
        self.assertEqual(scene_script.validate(doc), [])

        for value in sorted(scene_script.HOOK_PATTERNS):
            with self.subTest(key="hook_pattern", value=value):
                doc["video"]["hook_pattern"] = value
                self.assertEqual(scene_script.validate(doc), [])
        for value in sorted(scene_script.ENDING_PATTERNS):
            with self.subTest(key="ending_pattern", value=value):
                doc["video"]["ending_pattern"] = value
                self.assertEqual(scene_script.validate(doc), [])

        for key, value in (
            ("hook_pattern", "mo-ho"),
            ("hook_pattern", ""),
            ("hook_pattern", 3),
            ("ending_pattern", "ket-thuc-chung"),
            ("ending_pattern", "  "),
            ("ending_pattern", ["cau-noi-vong"]),
        ):
            with self.subTest(key=key, value=value):
                fresh = load_example()
                fresh["video"][key] = value
                findings = scene_script.validate(fresh)
                self.assertEqual(codes(findings), ["SCHEMA"])
                self.assertEqual(findings[0].path, f"$.video.{key}")
                self.assertIn("chọn một trong", findings[0].message)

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

    def test_third_party_ratio_limit(self):
        doc = load_example()
        for scene in doc["scenes"]:
            scene["duration_s"] = 2  # 6 cảnh x 2 giây = 12 giây; cảnh bên thứ ba là s2, s3
        self.assertEqual(scene_script.validate(doc), [])  # 4/12 ≈ 33% vẫn đạt
        doc["scenes"][1]["duration_s"] = 6  # 8/16 = đúng 50%
        self.assertEqual(scene_script.validate(doc), [])
        doc["scenes"][2]["visual"] = {
            "type": "stock",
            "description": "Cảnh stock thay cho clip",
            "asset": {"source": "<nguồn>", "license": "licensed"},
        }
        self.assertEqual(scene_script.validate(doc), [])  # stock cũng tính, vẫn đúng 50%
        doc["scenes"][1]["duration_s"] = 6.1  # 8,1/16,1 ≈ 50,3%
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-THIRD-PARTY"])

    def test_short_total_length_limit(self):
        doc = load_example()
        durations = [50, 60, 5, 20, 20, 15]  # tổng 170 giây; news_clip s3 giữ 5 giây
        for scene, duration in zip(doc["scenes"], durations):
            scene["duration_s"] = duration
        self.assertEqual(scene_script.validate(doc), [])
        doc["scenes"][0]["duration_s"] = 61  # 181 giây
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-LENGTH"])
        doc["video"]["format"] = "long"  # định dạng dài không có giới hạn này
        self.assertEqual(scene_script.validate(doc), [])

    def test_max_total_seconds_by_format(self):
        self.assertEqual(scene_script.max_total_seconds("short"), 180.0)
        self.assertIsNone(scene_script.max_total_seconds("long"))
        self.assertIsNone(scene_script.max_total_seconds(None))

    def test_old_data_script_still_passes(self):
        doc = load_example()
        doc["video"]["frame"] = "con-so-cua-tuan"
        del doc["video"]["facts"]
        doc["scenes"][1]["visual"] = {"type": "chart_code", "description": "Biểu đồ cột dựng bằng code"}
        doc["scenes"][2]["visual"] = {
            "type": "stock",
            "description": "Cảnh stock minh họa",
            "asset": {"source": "https://example.org/stock", "license": "licensed"},
        }
        self.assertEqual(scene_script.validate(doc), [])

    def test_legacy_example_with_catalogue_license_passes(self):
        legacy = yaml.safe_load(LEGACY.read_text(encoding="utf-8"))
        self.assertEqual(scene_script.validate(legacy), [])

    def test_ai_visual_requires_flag_and_label(self):
        doc = load_example()
        doc["scenes"][2]["visual"] = {
            "type": "ai_image",
            "description": "Ảnh minh họa do AI tạo",
            "asset": {"source": "<tên công cụ>", "license": "licensed"},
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


class SceneTimingTableTest(unittest.TestCase):
    def test_returns_no_rows_without_a_scene_list(self):
        for doc in (["x"], {}, {"scenes": "x"}, {"scenes": []}):
            with self.subTest(doc=doc):
                self.assertEqual(scene_script.scene_timing_table(doc), [])

    def test_first_scene_invalid_returns_no_rows(self):
        doc = load_example()
        doc["scenes"][0]["duration_s"] = 0
        self.assertEqual(scene_script.scene_timing_table(doc), [])

    def test_non_mapping_scene_stops_the_table_after_the_valid_prefix(self):
        doc = load_example()
        doc["scenes"][1] = "x"
        self.assertEqual(
            scene_script.scene_timing_table(doc),
            [{"scene_id": "s1", "start_s": 0, "end_s": 4}],
        )

    def test_invalid_scene_fields_stop_the_table_after_the_valid_prefix(self):
        def with_scene(**fields) -> dict:
            doc = load_example()
            doc["scenes"][1].update(fields)
            return doc

        def without(key: str) -> dict:
            doc = load_example()
            del doc["scenes"][1][key]
            return doc

        cases = (
            ("thiếu id", without("id")),
            ("id rỗng", with_scene(id="  ")),
            ("thiếu duration_s", without("duration_s")),
            ("duration_s không phải số", with_scene(duration_s="4")),
            ("duration_s là bool", with_scene(duration_s=True)),
            ("duration_s bằng 0", with_scene(duration_s=0)),
            ("duration_s âm", with_scene(duration_s=-1)),
            ("duration_s NaN", with_scene(duration_s=float("nan"))),
            ("duration_s vô cực", with_scene(duration_s=float("inf"))),
        )
        for label, doc in cases:
            with self.subTest(case=label):
                self.assertEqual(
                    scene_script.scene_timing_table(doc),
                    [{"scene_id": "s1", "start_s": 0, "end_s": 4}],
                )


class StorytellingTest(unittest.TestCase):
    def test_all_frames_accepted(self):
        for frame in sorted(scene_script.FRAMES):
            doc = load_example()
            doc["video"]["frame"] = frame
            with self.subTest(frame=frame):
                self.assertEqual(scene_script.validate(doc), [])

    def test_news_visuals_require_asset(self):
        for index in (1, 2):
            doc = load_example()
            with self.subTest(index=index):
                self.assertEqual(scene_script.validate(doc), [])
                del doc["scenes"][index]["visual"]["asset"]
                self.assertEqual(codes(scene_script.validate(doc)), ["BG-ASSET"])

    def test_code_visuals_need_no_asset(self):
        for vtype in ("map_code", "timeline_code"):
            doc = load_example()
            doc["scenes"][1]["visual"] = {"type": vtype, "description": "Đồ họa dựng bằng code"}
            with self.subTest(vtype=vtype):
                self.assertEqual(scene_script.validate(doc), [])

    def test_ai_generated_license_is_accepted(self):
        doc = load_example()
        doc["scenes"][1]["visual"] = {
            "type": "ai_image", "description": "Hình hoạt hình minh họa",
            "asset": {"source": "sdxl-base-1.0", "license": "ai-generated"},
        }
        doc["video"]["ai_disclosure"]["synthetic_images"] = True
        self.assertEqual(scene_script.validate(doc), [])

    def test_ai_license_rejected_for_news_images(self):
        doc = load_example()
        doc["scenes"][1]["visual"]["type"] = "news_image"
        doc["scenes"][1]["visual"]["asset"]["license"] = "ai-generated"
        self.assertIn("BG-LICENSE", codes(scene_script.validate(doc)))

    def test_ai_license_rejected_for_code_visuals_with_optional_asset(self):
        doc = load_example()
        doc["scenes"][1]["visual"]["type"] = "chart_code"
        doc["scenes"][1]["visual"]["asset"]["license"] = "ai-generated"
        self.assertIn("BG-LICENSE", codes(scene_script.validate(doc)))

    def test_license_catalogue(self):
        doc = load_example()
        for license_name in sorted(scene_script.LICENSES - {"fair-use-claim", "ai-generated"}):
            doc["scenes"][1]["visual"]["asset"]["license"] = license_name
            with self.subTest(license=license_name):
                self.assertEqual(scene_script.validate(doc), [])
        doc["scenes"][1]["visual"]["asset"]["license"] = "all-rights-reserved"
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-LICENSE"])

    def test_license_aliases(self):
        doc = load_example()
        for alias in (
            "CC BY 4.0",
            "cc0",
            "CC0-1.0",
            "CC-BY-4.0",
            "CC-BY-SA-4.0",
            "Pexels License",
            "Pixabay License",
        ):
            doc["scenes"][1]["visual"]["asset"]["license"] = alias
            with self.subTest(alias=alias):
                self.assertEqual(scene_script.validate(doc), [])

    def test_fair_use_license_warns_but_passes(self):
        doc = load_example()
        doc["scenes"][1]["visual"]["asset"]["license"] = "fair-use-claim"
        found = scene_script.validate(doc)
        self.assertEqual(codes(found), [])
        self.assertIn("BG-FAIR-USE", codes(found, "warning"))
        self.assertTrue(scene_script.build_report(found)["passed"])

    def test_news_clip_max_length(self):
        doc = load_example()
        doc["scenes"][2]["duration_s"] = 5  # đúng 5 giây vẫn đạt
        self.assertEqual(scene_script.validate(doc), [])
        doc["scenes"][2]["duration_s"] = 5.1
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-CLIP-LEN"])

    def test_third_party_scene_requires_narration(self):
        doc = load_example()
        del doc["scenes"][1]["narration"]
        found = scene_script.validate(doc)
        self.assertIn("BG-NARRATED", codes(found))
        self.assertIn("SCHEMA", codes(found))

    def test_story_frame_requires_facts(self):
        doc = load_example()
        del doc["video"]["facts"]
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-FACT-2SRC"])
        doc["video"]["facts"] = []
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-FACT-2SRC"])

    def test_fact_needs_two_distinct_domains(self):
        doc = load_example()
        doc["video"]["facts"][0]["sources"] = ["https://example.org/bai-bao-a"]
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-FACT-2SRC"])
        doc["video"]["facts"][0]["sources"] = ["https://example.org/a", "https://www.example.org/b"]
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-FACT-2SRC"])
        doc["video"]["facts"][0]["sources"] = ["https://example.org/a", "https://example.net/b"]
        self.assertEqual(scene_script.validate(doc), [])

    def test_fact_rejects_same_site_without_scheme(self):
        doc = load_example()
        doc["video"]["facts"][0]["sources"] = ["example.org/a", "example.org/b"]
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-FACT-2SRC"])
        doc["video"]["facts"][0]["sources"] = ["www.example.org/a", "example.org:8080/b"]
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-FACT-2SRC"])

    def test_fact_requires_text_and_source_list(self):
        doc = load_example()
        doc["video"]["facts"][0]["text"] = ""
        doc["video"]["facts"][1]["sources"] = "https://example.org/a"
        self.assertEqual(codes(scene_script.validate(doc)), ["BG-FACT-2SRC", "BG-FACT-2SRC"])

    def test_non_story_frame_needs_no_facts(self):
        doc = load_example()
        doc["video"]["frame"] = "con-so-cua-tuan"
        del doc["video"]["facts"]
        self.assertEqual(scene_script.validate(doc), [])


class HistoryTest(unittest.TestCase):
    def test_third_consecutive_frame_is_blocked(self):
        doc = load_example()
        history = [{"frame": "so-sanh", "hook": "a"}, {"frame": "chuyen-la", "hook": "b"},
                   {"frame": "chuyen-la", "hook": "c"}]
        self.assertEqual(codes(scene_script.check_history(doc, history)), ["BG-FRAME"])

    def test_two_in_a_row_is_allowed(self):
        doc = load_example()
        history = [{"frame": "chuyen-la", "hook": "a"}, {"frame": "chuyen-la", "hook": "b"},
                   {"frame": "so-sanh", "hook": "c"}]
        self.assertEqual(scene_script.check_history(doc, history), [])

    def test_duplicate_hook_ignores_case_and_punctuation(self):
        doc = load_example()
        history = [{"frame": "chuyen-la",
                    "hook": "HÓA RA thành phố này từng bán một cầu thang công cộng cho một người lạ"}]
        self.assertEqual(codes(scene_script.check_history(doc, history)), ["BG-HOOK-DUP"])

    def test_old_hook_outside_window_is_ignored(self):
        doc = load_example()
        history = [{"frame": "so-sanh", "hook": doc["video"]["hook"]}]
        history += [{"frame": "so-sanh", "hook": f"hook khác {i}"} for i in range(scene_script.HISTORY_WINDOW)]
        self.assertEqual(scene_script.check_history(doc, history), [])

    def test_third_same_hook_or_ending_pattern_is_blocked(self):
        doc = load_example()
        entries = [
            {"frame": "so-sanh", "hook": "a",
             "hook_pattern": doc["video"]["hook_pattern"],
             "ending_pattern": doc["video"]["ending_pattern"]},
            {"frame": "chuyen-la", "hook": "b",
             "hook_pattern": doc["video"]["hook_pattern"],
             "ending_pattern": doc["video"]["ending_pattern"]},
        ]

        found = scene_script.check_history(doc, entries)

        self.assertEqual(
            codes(found), ["BG-HOOK-PATTERN", "BG-ENDING-PATTERN"]
        )
        self.assertEqual(
            [finding.path for finding in found],
            ["$.video.hook_pattern", "$.video.ending_pattern"],
        )

    def test_two_same_patterns_in_a_row_are_allowed(self):
        doc = load_example()
        history = [
            {"frame": "so-sanh", "hook": "a",
             "hook_pattern": doc["video"]["hook_pattern"],
             "ending_pattern": doc["video"]["ending_pattern"]},
            {"frame": "chuyen-la", "hook": "b",
             "hook_pattern": "hanh-dong",
             "ending_pattern": "bai-hoc-sac"},
        ]
        self.assertEqual(scene_script.check_history(doc, history), [])

    def test_history_without_patterns_keeps_old_videos_valid(self):
        doc = load_example()
        history = [{"frame": "so-sanh", "hook": "a"}, {"frame": "chuyen-la", "hook": "b"}]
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
