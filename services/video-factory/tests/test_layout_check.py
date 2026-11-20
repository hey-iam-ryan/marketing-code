"""Hợp đồng bố cục cho Shorts: vùng an toàn, cột nội dung, auto-fit, không chồng/cắt.

Phần hình học thuần chạy ở mọi nơi. Phần đo bằng Chrome headless tự bỏ qua khi máy
không có Chrome; CI/Docker có Chrome sẽ chạy đủ 30 biến thể với chữ tiếng Việt dài.
Các ca hồi quy đúng theo bằng chứng của Giám đốc ngày 2026-11-20: thẻ người kể chuyện
lệch/đè lên hình tròn, nhãn bản đồ đè lên hình tròn, khối chữ cuối chạy tới mép phải.
"""
import re
import tempfile
import unittest
from pathlib import Path

from tests import support

import layout_check
import presets
import scene_templates

KIT = support.VIDEO_FACTORY / "kit"
STYLES = (KIT / "styles.css").read_text(encoding="utf-8")
ANIMATIONS = (KIT / "animations.css").read_text(encoding="utf-8")
CSS = STYLES + "\n" + ANIMATIONS
TEMPLATES = scene_templates.catalog()["templates"]
SAFE = layout_check.Rect.from_sequence(layout_check.SAFE_BOX)


def css_rule(selector):
    match = re.search(
        r"(?:^|\n)" + re.escape(selector) + r"\s*\{([^}]*)\}", CSS
    )
    if match is None:
        raise AssertionError(f"thiếu khối CSS {selector}")
    return match.group(1)


def css_var(name):
    match = re.search(
        r"--" + re.escape(name) + r"\s*:\s*(-?[\d.]+)px\s*;", CSS
    )
    if match is None:
        raise AssertionError(f"thiếu biến CSS --{name}")
    return float(match.group(1))


def variant_blocks():
    for match in re.finditer(r"(\.scene-body\.tpl-[^{]+)\{([^}]*)\}", CSS):
        yield match.group(1).strip(), match.group(2)


class BoxGeometryTest(unittest.TestCase):
    def test_safe_box_is_the_flat_left_shifted_shorts_stage(self):
        self.assertEqual(layout_check.STAGE_WIDTH, 1080)
        self.assertEqual(layout_check.STAGE_HEIGHT, 1920)
        self.assertEqual(SAFE.left, 96)
        self.assertEqual(SAFE.top, 288)
        self.assertEqual(SAFE.right, 888)
        self.assertEqual(SAFE.bottom, 1440)
        self.assertEqual(SAFE.width, 792)
        self.assertEqual(SAFE.height, 1152)

    def test_box_outside_every_safe_edge_is_flagged(self):
        cases = {
            "left": (80, 500, 300, 560),
            "top": (200, 270, 500, 330),
            "right": (800, 500, 900, 560),
            "bottom": (200, 1400, 500, 1460),
        }
        for edge, values in cases.items():
            with self.subTest(edge=edge):
                box = layout_check.Box(
                    label=f"box-{edge}",
                    rect=layout_check.Rect.from_sequence(values),
                    scene_id="s1",
                    element=1,
                )
                findings = layout_check.check_boxes([box])
                self.assertEqual(
                    [item.code for item in findings], ["OUTSIDE_SAFE_AREA"]
                )

    def test_sibling_overlap_is_flagged_but_nesting_is_not(self):
        parent = layout_check.Box(
            label="card", rect=layout_check.Rect.from_sequence((100, 300, 700, 800)),
            scene_id="s1", element=0,
        )
        child = layout_check.Box(
            label="caption", rect=layout_check.Rect.from_sequence((120, 650, 680, 780)),
            scene_id="s1", element=1, ancestors=(0,),
        )
        sibling = layout_check.Box(
            label="art", rect=layout_check.Rect.from_sequence((120, 320, 680, 690)),
            scene_id="s1", element=2, ancestors=(0,),
        )
        self.assertEqual(layout_check.check_boxes([parent, child]), [])
        codes = [item.code for item in layout_check.check_boxes([parent, child, sibling])]
        self.assertEqual(codes, ["OVERLAP"])

    def test_touching_edges_are_not_an_overlap(self):
        first = layout_check.Box(
            label="art", rect=layout_check.Rect.from_sequence((120, 300, 680, 600)),
            scene_id="s1", element=0,
        )
        second = layout_check.Box(
            label="caption", rect=layout_check.Rect.from_sequence((120, 600, 680, 700)),
            scene_id="s1", element=1,
        )
        self.assertEqual(layout_check.check_boxes([first, second]), [])

    def test_clipped_text_and_excess_lines_are_flagged(self):
        clipped = layout_check.Box(
            label="caption", rect=layout_check.Rect.from_sequence((120, 300, 680, 700)),
            scene_id="s1", role="text", element=0, clipped=True, lines=4, max_lines=3,
        )
        codes = [item.code for item in layout_check.check_boxes([clipped])]
        self.assertEqual(sorted(codes), ["CLIPPED_TEXT", "TOO_MANY_LINES"])


class LayoutContractTest(unittest.TestCase):
    def test_css_variables_match_the_checker_contract(self):
        self.assertEqual(css_var("layout-safe-top"), layout_check.SAFE_TOP)
        self.assertEqual(css_var("layout-safe-bottom"), layout_check.SAFE_BOTTOM)
        self.assertEqual(css_var("layout-safe-left"), layout_check.SAFE_LEFT)
        self.assertEqual(css_var("layout-safe-right"), layout_check.SAFE_RIGHT)
        self.assertEqual(css_var("layout-column-width"), layout_check.COLUMN_WIDTH)

    def test_safe_area_respects_current_shorts_guidance(self):
        # Google Ads universal vertical: top 15%, right 17.8% (checked 2026-11-20).
        self.assertGreaterEqual(layout_check.SAFE_TOP, 0.15 * layout_check.STAGE_HEIGHT)
        self.assertGreaterEqual(layout_check.SAFE_BOTTOM, 0.25 * layout_check.STAGE_HEIGHT)
        self.assertGreaterEqual(layout_check.SAFE_RIGHT, 0.12 * layout_check.STAGE_WIDTH)
        self.assertGreaterEqual(layout_check.SAFE_LEFT, 0.05 * layout_check.STAGE_WIDTH)

    def test_one_shared_column_centres_every_scene(self):
        safe = css_rule(".scene-safe")
        self.assertIn("var(--layout-safe-top)", safe)
        self.assertIn("var(--layout-safe-bottom)", safe)
        self.assertIn("var(--layout-safe-left)", safe)
        self.assertIn("var(--layout-safe-right)", safe)
        self.assertIn("align-items: center", safe)
        body = css_rule(".scene-body")
        self.assertIn("width: var(--layout-column-width)", body)
        self.assertIn("max-width: 100%", body)
        self.assertIn("align-items: center", body)
        self.assertIn("justify-content: center", body)
        self.assertIn("gap: var(--layout-gap)", body)

    def test_variants_do_not_reintroduce_off_centre_or_oversized_blocks(self):
        for selector, block in variant_blocks():
            with self.subTest(selector=selector):
                self.assertNotIn("margin-right: auto", block)
                self.assertNotIn("margin-left: auto", block)
                for width in re.finditer(r"(?<!max-)\bwidth\s*:\s*(\d+)px", block):
                    self.assertLessEqual(
                        int(width.group(1)), layout_check.COLUMN_WIDTH
                    )

    def test_progress_bar_is_in_flow_inside_the_safe_area(self):
        progress = css_rule(".scene-progress")
        self.assertIn("position: relative", progress)
        self.assertNotRegex(progress, r"\btop\s*:\s*270px")

    def test_every_fit_class_declares_a_min_and_max(self):
        for name in ("fit-title", "fit-quote", "fit-caption", "fit-support",
                     "fit-label", "fit-value", "fit-event", "fit-sticker",
                     "fit-compare"):
            with self.subTest(name=name):
                blocks = re.findall(
                    r"(?:^|\n)\.scene-body \." + re.escape(name) + r"\s*\{([^}]*)\}",
                    CSS,
                )
                sized = [block for block in blocks if "font-size: var(--fit," in block]
                self.assertTrue(sized, f"thiếu font-size tự co cho .{name}")
                size = re.search(r"var\(--fit,\s*(\d+)px\)", sized[0])
                self.assertIsNotNone(size)
                self.assertGreaterEqual(int(size.group(1)), 40)

    def test_fit_font_size_stays_inside_bounds_and_line_budget(self):
        short = scene_templates.fit_font_size(
            "1998", width=792, max_lines=1, min_size=96, max_size=176
        )
        self.assertEqual(short.size, 176)
        long = scene_templates.fit_font_size(
            "Thành phố bán cầu thang công cộng cho một người mua bí ẩn nhiều năm trước.",
            width=792, max_lines=4, min_size=40, max_size=54,
        )
        self.assertGreaterEqual(long.size, 40)
        self.assertLessEqual(long.size, 54)
        self.assertLessEqual(long.lines, 4)

    def test_every_variant_emits_fit_classes_and_pixel_sizes(self):
        samples = layout_check._long_samples()
        for name, item in TEMPLATES.items():
            for variant in item["variants"]:
                slots = {}
                for slot_name, spec in item["slots"].items():
                    kind = spec["type"]
                    if kind == "text":
                        slots[slot_name] = str(samples["text"][slot_name])[: spec["max_chars"]]
                    elif kind == "text_list":
                        slots[slot_name] = [
                            str(line)[: spec["max_chars"]]
                            for line in samples["lists"][slot_name][: spec["max_items"]]
                        ]
                    elif kind == "emphasis":
                        slots[slot_name] = ["cầu thang"]
                    elif kind == "asset":
                        slots[slot_name] = (
                            "assets/probe-clip.mp4"
                            if spec.get("media") == "clip"
                            else "assets/probe-image.jpg"
                        )
                section = scene_templates.render_scene(
                    {"id": "s1", "template": name, "variant": variant, "slots": slots},
                    scene_id="s1",
                    start_s=0,
                    duration_s=4,
                    assets=["assets/probe-clip.mp4", "assets/probe-image.jpg"],
                )
                with self.subTest(template=name, variant=variant):
                    self.assertIn("fit-", section)
                    sizes = [
                        int(value)
                        for value in re.findall(r"--fit:\s*(\d+)px", section)
                    ]
                    self.assertTrue(sizes)
                    self.assertTrue(all(40 <= size <= 176 for size in sizes), sizes)


class KitSamplesUseTheContractTest(unittest.TestCase):
    def test_all_ten_sample_scenes_use_the_shared_safe_area(self):
        for path in sorted((KIT / "scenes").glob("*.html")):
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertIn("scene-safe", text)
                self.assertIn("scene-body", text)


class ProbeDocumentTest(unittest.TestCase):
    def test_probe_uses_the_kit_as_base_for_relative_font_urls(self):
        with tempfile.TemporaryDirectory(prefix="layout-kit-") as name:
            kit = Path(name) / "kit"
            kit.mkdir()
            (kit / "styles.css").write_text(
                '@font-face{font-family:"X";src:url("../fonts/X.ttf")}',
                encoding="utf-8",
            )
            html = (
                '<!doctype html><html><head>'
                '<link rel="stylesheet" href="kit/styles.css">'
                "</head><body></body></html>"
            )
            probe = layout_check.prepare_probe(html, kit)
            base = kit.resolve().as_uri().rstrip("/") + "/"
        self.assertIn(f'<base href="{base}">', probe)
        self.assertIn("../fonts/X.ttf", probe)
        self.assertNotIn('href="kit/styles.css"', probe)

    def test_probe_waits_for_fonts_before_reporting(self):
        with tempfile.TemporaryDirectory(prefix="layout-kit-") as name:
            probe = layout_check.prepare_probe(
                "<html><head></head><body></body></html>", name
            )
        self.assertIn("document.fonts.ready", probe)
        self.assertIn("setTimeout(reportAfterFonts, 120)", probe)
        self.assertNotIn("setTimeout(reportOnce, 120)", probe)


class ChromeLayoutTest(unittest.TestCase):
    chrome = layout_check.find_chrome()

    def workdir(self):
        self._tmp = tempfile.TemporaryDirectory(prefix=".layout-check-", dir=support.REPO_ROOT)
        self.addCleanup(self._tmp.cleanup)
        return Path(self._tmp.name)

    def measure(self, document):
        return layout_check.measure_document(
            document, KIT, chrome=self.chrome, workdir=self.workdir()
        )

    def assert_clean(self, document):
        findings = layout_check.check_boxes(self.measure(document))
        self.assertEqual(
            [item.as_dict() for item in findings],
            [],
            "\n".join(str(item) for item in findings),
        )

    def test_every_template_variant_fits_with_long_vietnamese_text(self):
        if not self.chrome:
            self.skipTest("không có Chrome/Chromium để đo bố cục")
        document, _expected = layout_check.build_variant_document(scene_templates)
        findings = layout_check.check_boxes(self.measure(document))
        self.assertEqual(
            [item.as_dict() for item in findings],
            [],
            "\n".join(str(item) for item in findings),
        )

    def test_maximum_catalog_text_also_stays_inside_the_safe_area(self):
        if not self.chrome:
            self.skipTest("không có Chrome/Chromium để đo bố cục")
        document, _expected = layout_check.build_variant_document(
            scene_templates, maximum=True
        )
        findings = layout_check.check_boxes(self.measure(document))
        self.assertEqual(
            [item.as_dict() for item in findings],
            [],
            "\n".join(str(item) for item in findings),
        )

    def test_every_measured_scene_body_uses_the_same_column(self):
        if not self.chrome:
            self.skipTest("không có Chrome/Chromium để đo bố cục")
        document, _expected = layout_check.build_variant_document(scene_templates)
        bodies = [
            box for box in self.measure(document)
            if box.label == "div.scene-body" or box.label.startswith("div.scene-body.")
        ]
        self.assertEqual(len(bodies), 30)
        for body in bodies:
            with self.subTest(scene=body.scene_id):
                self.assertAlmostEqual(body.rect.left, layout_check.COLUMN_LEFT, delta=1)
                self.assertAlmostEqual(body.rect.width, layout_check.COLUMN_WIDTH, delta=1)

    def test_short_scene_group_is_centred_vertically_in_the_safe_area(self):
        if not self.chrome:
            self.skipTest("không có Chrome/Chromium để đo bố cục")
        section = scene_templates.render_scene(
            {
                "id": "s1",
                "template": "sticker-pop",
                "variant": "flat",
                "slots": {"lines": ["Giữa vỉa hè"], "support": ""},
            },
            scene_id="s1",
            start_s=0,
            duration_s=4,
            assets=[],
        )
        boxes = self.measure(scene_templates.build_document([section], 4))
        bodies = [box for box in boxes if box.label.startswith("div.scene-body")]
        self.assertEqual(len(bodies), 1)
        center = (bodies[0].rect.top + bodies[0].rect.bottom) / 2
        expected = (layout_check.SAFE_BOX[1] + layout_check.SAFE_BOX[3]) / 2
        self.assertAlmostEqual(center, expected, delta=2)

    def test_split_compare_variants_keep_the_intended_axis(self):
        if not self.chrome:
            self.skipTest("không có Chrome/Chromium để đo bố cục")
        samples = layout_check._long_samples()
        for variant in ("split", "asym", "stacked"):
            with self.subTest(variant=variant):
                section = scene_templates.render_scene(
                    {
                        "id": "s1",
                        "template": "split-compare",
                        "variant": variant,
                        "slots": {
                            "left_label": "NĂM 1998",
                            "left_value": str(samples["text"]["left_value"]),
                            "right_label": "NĂM 2026",
                            "right_value": str(samples["text"]["right_value"]),
                        },
                    },
                    scene_id="s1",
                    start_s=0,
                    duration_s=4,
                    assets=[],
                )
                boxes = self.measure(scene_templates.build_document([section], 4))
                panels = [box for box in boxes if ".compare-panel" in box.label]
                progress = [box for box in boxes if ".scene-progress" in box.label]
                self.assertEqual(len(panels), 2)
                self.assertTrue(progress)
                self.assertAlmostEqual(
                    progress[0].rect.width, layout_check.COLUMN_WIDTH, delta=1
                )
                first, second = panels
                if variant == "stacked":
                    self.assertLessEqual(first.rect.bottom, second.rect.top + 1)
                else:
                    self.assertLessEqual(first.rect.right, second.rect.left + 1)
                    self.assertGreater(
                        min(first.rect.bottom, second.rect.bottom)
                        - max(first.rect.top, second.rect.top),
                        0,
                    )

    def test_all_scenes_share_the_same_content_column(self):
        if not self.chrome:
            self.skipTest("không có Chrome/Chromium để đo bố cục")
        section = scene_templates.render_scene(
            {
                "id": "s1",
                "template": "kinetic-quote",
                "variant": "left",
                "slots": {"kicker": "HỒ SƠ", "lines": ["Một dòng chữ"], "support": ""},
            },
            scene_id="s1",
            start_s=0,
            duration_s=4,
            assets=[],
        )
        document = scene_templates.build_document([section], 4)
        boxes = self.measure(document)
        bodies = [
            box for box in boxes
            if box.label == "div.scene-body" or box.label.startswith("div.scene-body.")
        ]
        self.assertEqual(len(bodies), 1)
        body = bodies[0].rect
        self.assertAlmostEqual(body.left, layout_check.COLUMN_LEFT, delta=1)
        self.assertAlmostEqual(body.width, layout_check.COLUMN_WIDTH, delta=1)
        self.assertAlmostEqual(
            (body.left + body.right) / 2, layout_check.COLUMN_CENTER, delta=1
        )

    def test_narrator_caption_is_a_separate_region_from_the_illustration(self):
        if not self.chrome:
            self.skipTest("không có Chrome/Chromium để đo bố cục")
        for variant in TEMPLATES["illustrated-narrator"]["variants"]:
            with self.subTest(variant=variant):
                section = scene_templates.render_scene(
                    {
                        "id": "s1",
                        "template": "illustrated-narrator",
                        "variant": variant,
                        "mood": "curious",
                        "slots": {
                            "caption": "Hóa ra thành phố từng bán cầu thang công cộng!"
                        },
                    },
                    scene_id="s1",
                    start_s=0,
                    duration_s=4,
                    assets=[],
                )
                boxes = self.measure(scene_templates.build_document([section], 4))
                stages = [box for box in boxes if ".character-stage" in box.label]
                captions = [box for box in boxes if ".character-caption" in box.label and box.role == "text"]
                self.assertTrue(stages, "thiếu vùng hình minh họa .character-stage")
                self.assertTrue(captions, "thiếu caption người kể chuyện")
                self.assertEqual(
                    layout_check.check_boxes(boxes), [],
                    "\n".join(str(item) for item in layout_check.check_boxes(boxes)),
                )

    def test_map_label_sits_outside_the_map_circle(self):
        if not self.chrome:
            self.skipTest("không có Chrome/Chromium để đo bố cục")
        section = scene_templates.render_scene(
            {
                "id": "s1",
                "template": "map",
                "variant": "focus-center",
                "slots": {
                    "label": "Vị trí cầu thang",
                    "caption": "Cầu thang nằm ở đâu trong thành phố.",
                },
            },
            scene_id="s1",
            start_s=0,
            duration_s=4,
            assets=[],
        )
        boxes = self.measure(scene_templates.build_document([section], 4))
        labels = [box for box in boxes if ".map-label" in box.label]
        grids = [box for box in boxes if ".map-grid" in box.label]
        self.assertTrue(labels)
        self.assertTrue(grids)
        for label in labels:
            for grid in grids:
                self.assertEqual(label.rect.intersection_area(grid.rect), 0)
        findings = layout_check.check_boxes(boxes)
        self.assertEqual([item.as_dict() for item in findings], [])

    def test_preset_fallbacks_stay_in_the_safe_area(self):
        if not self.chrome:
            self.skipTest("không có Chrome/Chromium để đo bố cục")
        narration = (
            "Một câu chuyện rất dài về thành phố bán cầu thang công cộng cho một "
            "người mua bí ẩn và không ai để ý trong nhiều năm liền."
        )
        sections = []
        cursor = 0.0
        cases = (
            ("text_card", ""),
            ("news_image", "assets/probe-image.jpg"),
            ("news_clip", "assets/probe-clip.mp4"),
        )
        for index, (visual, asset) in enumerate(cases, start=1):
            scene_id = f"s{index}"
            scene = {
                "id": scene_id,
                "duration_s": 4,
                "narration": narration,
                "visual": {
                    "type": visual,
                    "description": "Minh họa",
                    "on_screen_text": "Thành phố bán cầu thang công cộng",
                },
            }
            sections.append(
                presets.build_scene_section(
                    scene,
                    duration_s=4,
                    start_s=cursor,
                    assets=["assets/probe-image.jpg", "assets/probe-clip.mp4"],
                )
            )
            self.assertIn(asset or "preset-card", sections[-1])
            cursor += 4
        findings = layout_check.check_boxes(
            self.measure(scene_templates.build_document(sections, cursor))
        )
        self.assertEqual(
            [item.as_dict() for item in findings],
            [],
            "\n".join(str(item) for item in findings),
        )

    def test_right_aligned_quote_stays_inside_the_right_safe_edge(self):
        if not self.chrome:
            self.skipTest("không có Chrome/Chromium để đo bố cục")
        section = scene_templates.render_scene(
            {
                "id": "s1",
                "template": "kinetic-quote",
                "variant": "right",
                "slots": {
                    "kicker": "CÂU THANG CÔNG CỘNG",
                    "lines": ["Bạn sẽ mua nó", "với giá bao nhiêu?"],
                    "support": "Để lại con số của bạn ở phần bình luận.",
                },
            },
            scene_id="s1",
            start_s=0,
            duration_s=4,
            assets=[],
        )
        boxes = self.measure(scene_templates.build_document([section], 4))
        lines = [box for box in boxes if box.role == "text-line"]
        self.assertTrue(lines)
        self.assertTrue(all(line.rect.right <= SAFE.right + 1 for line in lines))
        self.assertEqual(
            [item.as_dict() for item in layout_check.check_boxes(boxes)], []
        )


if __name__ == "__main__":
    unittest.main()
