"""Test preset dự phòng: hợp lệ với checker, escape dữ liệu, chọn asset theo loại."""
import unittest

from tests import support

import presets
import static_check


class PresetTest(unittest.TestCase):
    def test_build_composition_passes_checker(self):
        script = support.script_doc()
        durations = support.planned_durations(script)
        assets = ["assets/s2-news.jpg"]
        html = presets.build_preset_composition(script, durations, assets)
        expected = [(scene["id"], durations[scene["id"]]) for scene in script["scenes"]]
        self.assertEqual(static_check.check_html(html, expected), [])
        self.assertIn("assets/s2-news.jpg", html)
        self.assertIn("preset-card", html)

    def test_shell_has_hyperframes_attributes_and_relative_kit_paths(self):
        script = support.script_doc()
        durations = support.planned_durations(script)
        html = presets.build_preset_composition(script, durations, ["assets/s2-news.jpg"])
        total = sum(durations.values())
        self.assertIn('data-composition-id="main"', html)
        self.assertIn('data-width="1080"', html)
        self.assertIn('data-height="1920"', html)
        self.assertIn(f'data-duration="{total:.3f}"', html)
        self.assertIn(f'data-total-duration="{total:.3f}"', html)
        self.assertIn('data-start="0" data-no-timeline', html)
        self.assertIn('href="kit/styles.css"', html)
        self.assertIn('href="kit/animations.css"', html)
        self.assertNotIn("/opt/video-factory", html)
        self.assertIn('class="scene clip scene-safe"', html)
        self.assertIn('scene-body', html)
        self.assertIn('data-start="0.000"', html)
        self.assertIn('data-start="4.000"', html)

    def test_shell_declares_no_gsap_timeline(self):
        """Thiếu data-start="0"/data-no-timeline, HyperFrames chờ timeline 45 giây."""
        html = presets.build_shell(support.scene_section("s1", 4, 0), 4)
        self.assertIn(
            '<main id="composition" data-composition-id="main" data-start="0" '
            'data-no-timeline ',
            html,
        )
        self.assertNotIn('data-no-timeline="', html)
        self.assertEqual(static_check.check_html(html, [("s1", 4)]), [])

    def test_shell_without_lottie_is_the_original_bytes(self):
        """``lottie`` mặc định False: preset cũ giữ nguyên từng byte."""
        section = support.scene_section("s1", 4, 0)
        expected = (
            "<!DOCTYPE html>\n"
            '<html lang="vi">\n'
            "<head>\n"
            '  <link rel="stylesheet" href="kit/styles.css">\n'
            '  <link rel="stylesheet" href="kit/animations.css">\n'
            "  <title>Video Factory preset</title>\n"
            "</head>\n"
            "<body>\n"
            '  <main id="composition" data-composition-id="main" data-start="0" '
            'data-no-timeline data-width="1080" data-height="1920" '
            'data-duration="4.000" data-total-duration="4.000">\n'
            f"{section}\n"
            "  </main>\n"
            "</body>\n"
            "</html>\n"
        )
        self.assertEqual(presets.build_shell(section, 4), expected)
        self.assertEqual(presets.build_shell(section, 4, lottie=False), expected)
        self.assertNotIn("<script", expected)

    def test_shell_adds_exactly_one_lottie_runner_when_asked(self):
        section = support.scene_section("s1", 4, 0)
        html = presets.build_shell(section, 4, lottie=True)
        self.assertEqual(
            html.count(f'<script src="{presets.LOTTIE_RUNNER}"></script>'), 1
        )
        self.assertIn(
            '  <script src="kit/lottie-runner.js"></script>\n</head>', html
        )
        self.assertEqual(static_check.check_html(html, [("s1", 4)]), [])

    def test_preset_composition_still_has_no_lottie_script(self):
        script = support.script_doc()
        durations = support.planned_durations(script)
        html = presets.build_preset_composition(script, durations, ["assets/s2-news.jpg"])
        self.assertNotIn("lottie-runner", html)
        self.assertNotIn("<script", html)

    def test_fragment_alone_is_valid_scene(self):
        script = support.script_doc()
        section = presets.build_scene_section(
            script["scenes"][0], duration_s=4, start_s=0, assets=[]
        )
        html = presets.build_shell(section, 4)
        self.assertEqual(
            static_check.extract_scenes(html)[0].scene_id, script["scenes"][0]["id"]
        )
        self.assertEqual(static_check.check_html(html, [("s1", 4)]), [])

    def test_narration_is_escaped_not_markup(self):
        scene = {
            "id": "s1",
            "duration_s": 4,
            "narration": '</script><script>fetch("/x")</script> Xin chào',
            "visual": {"type": "text_card", "on_screen_text": "<b>Tiêu đề</b>"},
        }
        section = presets.build_scene_section(scene, duration_s=4, start_s=0, assets=[])
        self.assertNotIn("<script>", section)
        self.assertNotIn("</script>", section)
        self.assertIn("&lt;b&gt;Tiêu đề&lt;/b&gt;", section)
        html = presets.build_shell(section, 4)
        self.assertEqual(static_check.check_html(html, [("s1", 4)]), [])

    def test_asset_selection_by_media_type(self):
        image_scene = {"id": "s2", "duration_s": 5, "narration": "x", "visual": {"type": "news_image"}}
        clip_scene = {"id": "s3", "duration_s": 5, "narration": "y", "visual": {"type": "news_clip"}}
        assets = ["assets/s2-news.jpg", "assets/s3-news.mp4"]
        self.assertEqual(presets.select_asset(image_scene, assets, kind="image"), "assets/s2-news.jpg")
        self.assertEqual(presets.select_asset(clip_scene, assets, kind="clip"), "assets/s3-news.mp4")
        self.assertIsNone(presets.select_asset(image_scene, ["assets/clip.mp4"], kind="image"))

    def test_media_scene_without_asset_falls_back_to_text(self):
        scene = {"id": "s2", "duration_s": 5, "narration": "x", "visual": {"type": "news_image"}}
        self.assertEqual(presets.preset_kind(scene, []), "text")

    def test_unknown_placeholder_is_rejected(self):
        with self.assertRaises(presets.PresetError):
            presets._render_template("<p>{{MISSING}}</p>", {})

    def test_invalid_scene_data_is_rejected(self):
        with self.assertRaises(presets.PresetError):
            presets.build_scene_section({"id": "", "duration_s": 1}, duration_s=1, start_s=0)


if __name__ == "__main__":
    unittest.main()
