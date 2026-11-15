"""Test danh mục cảnh, kiểm tra kế hoạch và bộ dựng cảnh xác định (T051 phase 1).

Mỗi template x mỗi biến thể phải dựng được và đạt ``static_check``; chữ do model gửi
(``<script>``, dấu nháy + ``onload=``, ``url(http://...)``, ``{{X}}``, ``</section>``)
phải nằm nguyên trong text đã escape, không thành thẻ/thuộc tính; lỗi kế hoạch phải
theo từng cảnh để Ops sửa được cảnh sai mà vẫn dựng cảnh đúng.
"""
import json
import re
import unittest

from tests import support

import presets
import scene_templates
import static_check

KIT = support.VIDEO_FACTORY / "kit"
STYLES = (KIT / "styles.css").read_text(encoding="utf-8")
ANIMATIONS = (KIT / "animations.css").read_text(encoding="utf-8")
CSS = STYLES + "\n" + ANIMATIONS
LOTTIE_RUNNER = presets.LOTTIE_RUNNER

ASSETS = ["assets/s1-news.jpg", "assets/s2-clip.mp4"]
STAGE_HEIGHT = 1920
VARIANT_TOTAL = 30  # 10 template x 2-3 biến thể, đúng số modifier trong styles.css

CATALOG = scene_templates.catalog()
TEMPLATES = CATALOG["templates"]

KIT_SCENE_NAMES = {
    "big-number",
    "clip-in-frame",
    "illustrated-narrator",
    "kinetic-quote",
    "map",
    "news-image-zoom",
    "split-compare",
    "sticker-pop",
    "timeline",
    "transition",
}

SAMPLE_TEXT = {
    "kicker": "HỒ SƠ ĐẦU TIÊN",
    "label": "HỒ SƠ ĐẦU TIÊN",
    "value": "1998",
    "support": "Một câu hỗ trợ ngắn cho cảnh này",
    "caption": "Thành phố bán cầu thang công cộng",
    "standfirst": "Hồ sơ cho thấy giao dịch diễn ra nhiều năm trước.",
    "left_label": "NĂM 1998",
    "left_value": "Bán một lần",
    "right_label": "NĂM 2026",
    "right_value": "Trả tiền mỗi năm",
    "headline": "Trước khi có kết cục",
}
SAMPLE_LINES = {
    "lines": ["Thành phố đã bán", "cầu thang công cộng"],
    "events": ["Mốc một", "Mốc hai", "Mốc ba"],
}
HOSTILE_PAYLOADS = (
    "<script>x</script>",
    '" onload="x',
    "url(http://x)",
    "</section>",
    "{{X}}",
)


# --------------------------------------------------------------------------- #
# Helper
# --------------------------------------------------------------------------- #


def sample_slots(name: str) -> dict[str, object]:
    slots: dict[str, object] = {}
    for slot_name, spec in TEMPLATES[name]["slots"].items():
        kind = spec["type"]
        if kind == "text":
            slots[slot_name] = SAMPLE_TEXT[slot_name]
        elif kind == "text_list":
            slots[slot_name] = list(SAMPLE_LINES[slot_name])[: spec["max_items"]]
        elif kind == "emphasis":
            slots[slot_name] = ["cầu thang"]
        elif kind == "asset":
            slots[slot_name] = (
                "assets/s2-clip.mp4" if spec.get("media") == "clip" else "assets/s1-news.jpg"
            )
    return slots


def hostile_slots(name: str) -> dict[str, object]:
    """Slot đầy chuỗi thù địch nhưng vẫn vừa giới hạn ký tự của catalog."""
    slots: dict[str, object] = {}
    for slot_name, spec in TEMPLATES[name]["slots"].items():
        payloads = [item for item in HOSTILE_PAYLOADS if len(item) <= spec["max_chars"]]
        kind = spec["type"]
        if kind == "asset":
            slots[slot_name] = (
                "assets/s2-clip.mp4" if spec.get("media") == "clip" else "assets/s1-news.jpg"
            )
        elif kind == "text":
            slots[slot_name] = max(payloads, key=len)
        else:
            slots[slot_name] = payloads[: spec["max_items"]]
    return slots


def entry(
    name: str,
    variant: object = None,
    *,
    slots: dict[str, object] | None = None,
    scene_id: str = "s1",
    **extra: object,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": scene_id,
        "template": name,
        "slots": sample_slots(name) if slots is None else slots,
    }
    if variant is not None:
        payload["variant"] = variant
    payload.update(extra)
    return payload


def render(
    payload: dict[str, object],
    *,
    scene_id: str = "s1",
    start_s: float = 0.0,
    duration_s: float = 4.0,
    assets: list[str] | None = None,
) -> tuple[str, str]:
    section = scene_templates.render_scene(
        payload,
        scene_id=scene_id,
        start_s=start_s,
        duration_s=duration_s,
        assets=ASSETS if assets is None else assets,
    )
    return section, scene_templates.build_document([section], start_s + duration_s)


def codes(errors: list[dict[str, str]]) -> list[tuple[str, str]]:
    return [(item["scene_id"], item["code"]) for item in errors]


def css_block(selector: str) -> str:
    match = re.search(r"(?:^|\n)" + re.escape(selector) + r"\s*\{([^}]*)\}", CSS)
    if match is None:
        raise AssertionError(f"thiếu khối CSS {selector}")
    return match.group(1)


def css_padding(block: str) -> tuple[float, float]:
    match = re.search(r"padding\s*:\s*([^;]+);", block)
    if match is None:
        raise AssertionError("khối CSS không khai báo padding")
    values = [float(item.removesuffix("px")) for item in match.group(1).split()]
    if len(values) == 3:
        return values[0], values[2]
    if len(values) == 4:
        return values[0], values[2]
    if len(values) == 2:
        return values[0], values[0]
    return values[0], values[0]


def css_font_sizes(selector: str) -> list[float]:
    """Mọi ``font-size`` trong khối CSS có selector chứa đúng ``selector``."""
    sizes: list[float] = []
    pattern = re.compile(r"([^{}]+)\{([^}]*)\}")
    for match in pattern.finditer(CSS):
        selectors = [item.strip() for item in match.group(1).split(",")]
        if selector not in selectors:
            continue
        for size in re.finditer(r"font-size\s*:\s*([\d.]+)px", match.group(2)):
            sizes.append(float(size.group(1)))
    return sizes


def css_classes(css_text: str) -> set[str]:
    """Tên class xuất hiện trong selector của CSS."""
    found: set[str] = set()
    for block in re.finditer(r"([^{}]+)\{", css_text):
        for selector in block.group(1).split(","):
            found.update(re.findall(r"\.([A-Za-z][A-Za-z0-9_-]*)", selector))
    return found


def section_classes(section: str) -> set[str]:
    names: set[str] = set()
    for attr in re.findall(r'class="([^"]*)"', section):
        names.update(attr.split())
    return names


# --------------------------------------------------------------------------- #
# Danh mục
# --------------------------------------------------------------------------- #


class CatalogTest(unittest.TestCase):
    def test_catalog_is_small_json_and_covers_the_ten_kit_scenes(self):
        data = scene_templates.catalog()
        text = json.dumps(data, ensure_ascii=False)
        self.assertLess(len(text), 8000, "catalog phải đủ nhỏ để đưa vào prompt")
        self.assertEqual(json.loads(text), data)
        self.assertEqual(set(TEMPLATES), KIT_SCENE_NAMES)
        self.assertIn("custom", CATALOG)
        for name, item in TEMPLATES.items():
            with self.subTest(template=name):
                self.assertTrue(item["use_when"])
                self.assertGreaterEqual(len(item["variants"]), 2)
                self.assertLessEqual(len(item["variants"]), 3)
                self.assertIn(item["default_variant"], item["variants"])
                for slot_name, slot in item["slots"].items():
                    self.assertIn("type", slot)
                    self.assertIn("required", slot)
                    if slot["type"] == "asset":
                        self.assertIn(slot["media"], {"image", "clip"})
                    else:
                        self.assertGreater(slot["max_chars"], 0)

    def test_catalog_matches_the_kit_sample_names(self):
        kit_names = {path.stem for path in (KIT / "scenes").glob("*.html")}
        self.assertEqual(set(scene_templates.template_names()), kit_names)

    def test_narrator_catalog_declares_the_four_moods(self):
        narrator = TEMPLATES["illustrated-narrator"]
        self.assertEqual(
            narrator["moods"], ["curious", "surprised", "humorous", "reassuring"]
        )
        self.assertIn(narrator["default_mood"], narrator["moods"])

    def test_every_variant_has_a_css_modifier(self):
        total = 0
        for name, item in TEMPLATES.items():
            for variant in item["variants"]:
                total += 1
                with self.subTest(template=name, variant=variant):
                    self.assertIn(f".tpl-{name}--{variant}", CSS)
        self.assertEqual(total, VARIANT_TOTAL)

    def test_safe_area_keeps_text_out_of_the_shorts_ui_zones(self):
        top, bottom = css_padding(css_block(".scene-safe"))
        self.assertGreaterEqual(top, 0.12 * STAGE_HEIGHT)
        self.assertGreaterEqual(bottom, 0.20 * STAGE_HEIGHT)

    def test_text_classes_respect_the_font_size_floor(self):
        floors = {
            ".headline": 64,
            ".tpl-kicker": 40,
            ".tpl-support": 40,
            ".tpl-caption": 40,
            ".big-number-label": 40,
            ".big-number-value": 40,
            ".compare-label": 40,
            ".compare-value": 40,
            ".timeline-event": 40,
            ".character-caption": 40,
            ".map-label": 40,
            ".sticker": 40,
        }
        for selector, floor in floors.items():
            with self.subTest(selector=selector):
                sizes = css_font_sizes(selector)
                self.assertTrue(sizes, f"{selector} phải khai báo font-size")
                self.assertGreaterEqual(min(sizes), floor)

    def test_every_rendered_class_has_a_rule_in_the_css(self):
        """Mọi class bộ dựng có thể phát ra cho 30 tổ hợp phải có quy tắc CSS."""
        declared = css_classes(CSS)
        emitted: set[str] = set()
        modifiers: set[str] = set()
        for name, item in TEMPLATES.items():
            for variant in item["variants"]:
                with self.subTest(template=name, variant=variant):
                    section = scene_templates.render_scene(
                        entry(name, variant),
                        scene_id="s1",
                        start_s=0,
                        duration_s=4,
                        assets=ASSETS,
                    )
                    classes = section_classes(section)
                    self.assertEqual(
                        [item for item in classes if item.startswith("layout-")], []
                    )
                    modifiers.update(
                        item
                        for item in classes
                        if re.fullmatch(r"tpl-.+--.+", item)
                    )
                    emitted.update(classes)
        self.assertEqual(len(modifiers), VARIANT_TOTAL)
        # `clip` là marker của HyperFrames, không phải class trang trí.
        required = (emitted - {"clip"}) | {"scene-safe", "scene-body"}
        self.assertEqual(sorted(required - declared), [])


# --------------------------------------------------------------------------- #
# Dựng cảnh
# --------------------------------------------------------------------------- #


class RenderMatrixTest(unittest.TestCase):
    def test_every_template_variant_renders_and_passes_the_checker(self):
        for name, item in TEMPLATES.items():
            for variant in item["variants"]:
                with self.subTest(template=name, variant=variant):
                    section, html = render(entry(name, variant))
                    self.assertEqual(static_check.check_html(html, [("s1", 4.0)]), [])
                    self.assertIn(f"tpl-{name}--{variant}", section)
                    self.assertIn('class="scene clip scene-safe"', section)
                    self.assertIn("scene-body", section)
                    self.assertNotIn("layout-", section)
                    self.assertIn('data-scene-id="s1"', section)
                    self.assertIn("--start: 0.000s; --d: 4.000s;", section)

    def test_all_templates_share_one_document_and_timeline(self):
        sections = []
        expected = []
        cursor = 0.0
        for name, item in TEMPLATES.items():
            for variant in item["variants"]:
                scene_id = f"s{len(expected) + 1}"
                duration = 3.0
                sections.append(
                    scene_templates.render_scene(
                        entry(name, variant, scene_id=scene_id),
                        scene_id=scene_id,
                        start_s=cursor,
                        duration_s=duration,
                        assets=ASSETS,
                    )
                )
                expected.append((scene_id, duration))
                cursor += duration
        html = scene_templates.build_document(sections, cursor)
        self.assertEqual(static_check.check_html(html, expected), [])
        self.assertEqual(len(static_check.extract_scenes(html)), len(expected))

    def test_hostile_slot_text_stays_in_text(self):
        for name, item in TEMPLATES.items():
            for variant in item["variants"]:
                with self.subTest(template=name, variant=variant):
                    payload = entry(name, variant, slots=hostile_slots(name))
                    _section, html = render(payload)
                    findings = static_check.check_html(html, [("s1", 4.0)])
                    self.assertEqual(findings, [], [item.as_dict() for item in findings])
                    without_runner = html.replace(
                        f'<script src="{LOTTIE_RUNNER}"></script>', ""
                    )
                    self.assertNotIn("<script", without_runner.casefold())
                    self.assertNotIn("<style", without_runner.casefold())
                    self.assertEqual(without_runner.count("</section>"), 1)
                    self.assertIn("&lt;script&gt;x&lt;/script&gt;", without_runner)
                    self.assertNotIn(' onload="', html)

    def test_word_reveal_indexes_are_sequential(self):
        section, _ = render(
            entry(
                "kinetic-quote",
                slots={"lines": ["Một hai ba", "bốn năm"], "kicker": "", "support": ""},
            )
        )
        indexes = [int(item) for item in re.findall(r"--i: (\d+);", section)]
        self.assertEqual(indexes, list(range(len(indexes))))
        self.assertGreaterEqual(len(indexes), 5)
        self.assertIn("<br>", section)

    def test_emphasis_uses_the_style_declared_per_slot(self):
        slots = sample_slots("split-compare")
        slots.update(
            {
                "left_label": "NĂM 1998",
                "left_value": "Bán một lần năm 1998",
                "right_label": "NĂM 2026",
                "right_value": "Trả tiền mỗi năm",
                "emphasis": ["1998", "mỗi năm"],
            }
        )
        section, _ = render(entry("split-compare", slots=slots))
        self.assertIn('<span class="emphasis-underline">1998</span>', section)
        self.assertIn('<span class="emphasis-marker">mỗi năm</span>', section)

    def test_overlapping_emphasis_terms_keep_the_first_listed_match(self):
        slots = sample_slots("split-compare")
        slots.update(
            {
                "left_label": "Cách đây 28 năm",
                "left_value": "28 năm trước",
                "right_label": "NĂM 2026",
                "right_value": "Trả tiền mỗi năm",
                "emphasis": ["28 năm trước", "28"],
            }
        )
        section, _ = render(entry("split-compare", slots=slots))
        self.assertIn('<span class="emphasis-marker">28 năm trước</span>', section)
        self.assertNotIn('<span class="emphasis-marker">28</span>', section)

        slots["emphasis"] = ["28", "28 năm trước"]
        section, _ = render(entry("split-compare", slots=slots))
        self.assertIn('<span class="emphasis-marker">28</span>', section)
        self.assertNotIn('<span class="emphasis-marker">28 năm trước</span>', section)

    def test_emphasis_needle_is_matched_literally_and_escaped(self):
        slots = sample_slots("split-compare")
        slots.update(
            {
                "left_value": "Giá a+b* thấy <b> ở đây",
                "emphasis": ["a+b*", "<b>"],
            }
        )
        section, _ = render(entry("split-compare", slots=slots))
        self.assertIn('<span class="emphasis-marker">a+b*</span>', section)
        self.assertIn('<span class="emphasis-marker">&lt;b&gt;</span>', section)

    def test_big_number_reveals_the_value_and_compacts_long_values(self):
        section, _ = render(entry("big-number"))
        self.assertIn('<span class="word-reveal" style="--i: 0;">1998</span>', section)

        slots = sample_slots("big-number")
        slots["value"] = "1.200.000"
        section, _ = render(entry("big-number", slots=slots))
        self.assertIn('class="big-number-value compact"', section)

    def test_narrator_mood_becomes_a_class_and_defaults_to_curious(self):
        section, _ = render(entry("illustrated-narrator", mood="surprised"))
        self.assertIn("character-mood-surprised", section)
        section, _ = render(entry("illustrated-narrator"))
        self.assertIn("character-mood-curious", section)

    def test_cta_variant_uses_the_kit_lockup(self):
        section, _ = render(entry("transition", "cta"))
        self.assertIn("cta-lockup", section)

    def test_document_injects_the_lottie_runner_only_when_needed(self):
        narrator_section = scene_templates.render_scene(
            entry("illustrated-narrator"),
            scene_id="s1",
            start_s=0,
            duration_s=4,
            assets=ASSETS,
        )
        quote_section = scene_templates.render_scene(
            entry("kinetic-quote"),
            scene_id="s2",
            start_s=4,
            duration_s=3,
            assets=ASSETS,
        )
        html = scene_templates.build_document([narrator_section, quote_section], 7)
        self.assertEqual(html.count(LOTTIE_RUNNER), 1)
        self.assertEqual(
            static_check.check_html(html, [("s1", 4.0), ("s2", 3.0)]), []
        )
        plain = scene_templates.build_document([quote_section], 3)
        self.assertNotIn("lottie-runner", plain)

    def test_document_reuses_the_preset_shell(self):
        section = support.scene_section("s1", 4, 0)
        html = scene_templates.build_document([section], 4)
        self.assertEqual(html, presets.build_shell(section, 4))
        main = re.search(r"<main[^>]*>", html)
        self.assertIsNotNone(main)
        assert main is not None
        self.assertIn('data-composition-id="main"', main.group(0))
        self.assertIn('data-width="1080"', main.group(0))
        self.assertIn('data-duration="4.000"', main.group(0))


# --------------------------------------------------------------------------- #
# Thời gian và tham số dựng
# --------------------------------------------------------------------------- #


class TimingTest(unittest.TestCase):
    def test_timing_comes_from_arguments_only(self):
        payload = entry("kinetic-quote")
        payload["start_s"] = 99
        payload["duration_s"] = 77
        payload["data-start"] = "99"
        filler = support.scene_section("s0", 4.5, 0)
        section = scene_templates.render_scene(
            payload, scene_id="s1", start_s=4.5, duration_s=3.25, assets=ASSETS
        )
        self.assertIn('data-start="4.500"', section)
        self.assertIn('data-duration="3.250"', section)
        self.assertIn("--start: 4.500s; --d: 3.250s;", section)
        self.assertNotIn("99", section)
        html = scene_templates.build_document([filler, section], 7.75)
        self.assertEqual(static_check.check_html(html, [("s0", 4.5), ("s1", 3.25)]), [])

    def test_bad_timing_is_rejected(self):
        payload = entry("kinetic-quote")
        cases = (
            ({"start_s": -1, "duration_s": 4}, "start_s"),
            ({"start_s": 0, "duration_s": 0}, "duration_s"),
            ({"start_s": 0, "duration_s": float("nan")}, "duration_s"),
            ({"start_s": 0, "duration_s": "bốn"}, "duration_s"),
        )
        for kwargs, name in cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(scene_templates.SceneTemplateError) as caught:
                    scene_templates.render_scene(
                        payload,
                        scene_id="s1",
                        assets=ASSETS,
                        **kwargs,  # type: ignore[arg-type]
                    )
                self.assertIn(name, str(caught.exception))

    def test_invalid_scene_id_is_rejected(self):
        payload = entry("kinetic-quote")
        with self.assertRaises(scene_templates.SceneTemplateError) as caught:
            scene_templates.render_scene(
                payload, scene_id='s1" onload="x', start_s=0, duration_s=4, assets=ASSETS
            )
        self.assertIn("scene_id_invalid", str(caught.exception))

    def test_scene_id_argument_wins_over_the_entry_id(self):
        payload = entry("kinetic-quote", scene_id="s9")
        section = scene_templates.render_scene(
            payload, scene_id="s1", start_s=0, duration_s=4, assets=ASSETS
        )
        self.assertIn('data-scene-id="s1"', section)
        self.assertNotIn("s9", section)

    def test_custom_scenes_are_not_rendered_as_templates(self):
        payload = {
            "id": "s1",
            "template": "custom",
            "html": support.scene_section("s1", 4, 0),
        }
        scenes, errors = scene_templates.validate_scene_plan({"scenes": [payload]}, ["s1"])
        self.assertEqual(errors, [])
        self.assertEqual(scenes[0]["template"], "custom")
        with self.assertRaises(scene_templates.SceneTemplateError) as caught:
            scene_templates.render_scene(
                payload, scene_id="s1", start_s=0, duration_s=4, assets=ASSETS
            )
        self.assertIn("custom", str(caught.exception))


# --------------------------------------------------------------------------- #
# Tài nguyên
# --------------------------------------------------------------------------- #


class AssetTest(unittest.TestCase):
    def test_asset_must_be_in_the_package_list(self):
        slots = sample_slots("news-image-zoom")
        slots["asset"] = "assets/other.jpg"
        payload = entry("news-image-zoom", slots=slots)
        scenes, errors = scene_templates.validate_scene_plan(
            {"scenes": [payload]}, ["s1"], ASSETS
        )
        self.assertEqual(scenes, [])
        self.assertEqual(codes(errors), [("s1", "asset_not_allowed")])
        with self.assertRaises(scene_templates.SceneTemplateError) as caught:
            scene_templates.render_scene(
                payload, scene_id="s1", start_s=0, duration_s=4, assets=ASSETS
            )
        self.assertIn("asset_not_allowed", str(caught.exception))

    def test_image_slot_rejects_a_clip_and_a_clip_slot_rejects_an_image(self):
        image_slots = sample_slots("news-image-zoom")
        image_slots["asset"] = "assets/s2-clip.mp4"
        clip_slots = sample_slots("clip-in-frame")
        clip_slots["asset"] = "assets/s1-news.jpg"
        _, image_errors = scene_templates.validate_scene_plan(
            {"scenes": [entry("news-image-zoom", slots=image_slots)]}, ["s1"], ASSETS
        )
        _, clip_errors = scene_templates.validate_scene_plan(
            {"scenes": [entry("clip-in-frame", slots=clip_slots)]}, ["s1"], ASSETS
        )
        self.assertEqual(codes(image_errors), [("s1", "asset_media")])
        self.assertEqual(codes(clip_errors), [("s1", "asset_media")])

    def test_unsafe_asset_paths_are_rejected(self):
        cases = {
            "assets/../secret.jpg": "asset_not_allowed",
            "https://example.org/a.jpg": "asset_not_allowed",
            "kit/characters/peep-37.svg": "asset_not_allowed",
            "assets/%2e%2e/secret.jpg": "asset_not_allowed",
            "assets/a b.jpg": "asset_not_allowed",
            "": "slot_empty",
        }
        for ref, code in cases.items():
            with self.subTest(ref=ref):
                slots = sample_slots("news-image-zoom")
                slots["asset"] = ref
                _, errors = scene_templates.validate_scene_plan(
                    {"scenes": [entry("news-image-zoom", slots=slots)]}, ["s1"], ASSETS
                )
                self.assertEqual(codes(errors), [("s1", code)])


# --------------------------------------------------------------------------- #
# Kiểm tra kế hoạch
# --------------------------------------------------------------------------- #


class ValidatePlanTest(unittest.TestCase):
    def test_plan_accepts_the_json_envelope_or_the_bare_list(self):
        payload = entry("kinetic-quote")
        for plan in ({"scenes": [payload]}, [payload]):
            scenes, errors = scene_templates.validate_scene_plan(plan, ["s1"], ASSETS)
            self.assertEqual(errors, [])
            self.assertEqual([item["id"] for item in scenes], ["s1"])
            self.assertEqual(scenes[0]["variant"], "left")
            self.assertEqual(scenes[0]["slots"]["lines"], SAMPLE_LINES["lines"])

    def test_plan_shape_errors(self):
        for plan in (None, "x", 5, {}, {"scenes": "x"}, {"scenes": {}}):
            with self.subTest(plan=plan):
                scenes, errors = scene_templates.validate_scene_plan(plan, ["s1"])
                self.assertEqual(scenes, [])
                self.assertEqual(codes(errors), [("", "plan_invalid")])
        scenes, errors = scene_templates.validate_scene_plan({"scenes": []}, ["s1"])
        self.assertEqual(scenes, [])
        self.assertEqual(codes(errors), [("", "plan_empty")])

    def test_unknown_template_variant_and_slot(self):
        cases = (
            ({"template": "hologram"}, "template_unknown"),
            ({"variant": "diagonal"}, "variant_unknown"),
            (
                {"slots": {**sample_slots("kinetic-quote"), "colour": "đỏ"}},
                "slot_unknown",
            ),
        )
        for change, code in cases:
            with self.subTest(code=code):
                payload = entry("kinetic-quote")
                payload.update(change)
                scenes, errors = scene_templates.validate_scene_plan(
                    {"scenes": [payload]}, ["s1"], ASSETS
                )
                self.assertEqual(scenes, [])
                self.assertEqual(codes(errors), [("s1", code)])

    def test_slot_type_and_limit_errors(self):
        cases = (
            ({"lines": "một chuỗi"}, "slot_type"),
            ({"lines": []}, "slot_empty"),
            ({"lines": ["a", "b", "c", "d"]}, "slot_too_many"),
            ({"lines": ["x" * 91]}, "slot_too_long"),
            ({"kicker": "x" * 49}, "slot_too_long"),
            ({"lines": ["a", ""]}, "slot_empty"),
            ({"support": True}, "slot_type"),
        )
        for change, code in cases:
            with self.subTest(code=code, change=change):
                slots = sample_slots("kinetic-quote")
                slots.update(change)
                _, errors = scene_templates.validate_scene_plan(
                    {"scenes": [entry("kinetic-quote", slots=slots)]}, ["s1"], ASSETS
                )
                self.assertEqual(codes(errors), [("s1", code)])

    def test_text_list_minimum_items(self):
        slots = sample_slots("timeline")
        slots["events"] = ["chỉ một mốc"]
        _, errors = scene_templates.validate_scene_plan(
            {"scenes": [entry("timeline", slots=slots)]}, ["s1"], ASSETS
        )
        self.assertEqual(codes(errors), [("s1", "slot_too_few")])

    def test_missing_required_slot(self):
        slots = sample_slots("kinetic-quote")
        slots.pop("lines")
        _, errors = scene_templates.validate_scene_plan(
            {"scenes": [entry("kinetic-quote", slots=slots)]}, ["s1"], ASSETS
        )
        self.assertEqual(codes(errors), [("s1", "slot_required")])

    def test_mood_validation_on_the_narrator(self):
        _, errors = scene_templates.validate_scene_plan(
            {"scenes": [entry("illustrated-narrator", mood="angry")]}, ["s1"], ASSETS
        )
        self.assertEqual(codes(errors), [("s1", "mood_unknown")])

        narrator, errors = scene_templates.validate_scene_plan(
            {"scenes": [entry("illustrated-narrator", mood="surprised")]}, ["s1"], ASSETS
        )
        self.assertEqual(errors, [])
        self.assertEqual(narrator[0]["mood"], "surprised")
        default, errors = scene_templates.validate_scene_plan(
            {"scenes": [entry("illustrated-narrator")]}, ["s1"], ASSETS
        )
        self.assertEqual(errors, [])
        self.assertEqual(default[0]["mood"], "curious")

    def test_mood_on_a_plain_template_is_an_error(self):
        _, errors = scene_templates.validate_scene_plan(
            {"scenes": [entry("kinetic-quote", mood="curious")]}, ["s1"], ASSETS
        )
        self.assertEqual(codes(errors), [("s1", "mood_unsupported")])

    def test_wrong_ids_give_per_scene_errors(self):
        scenes, errors = scene_templates.validate_scene_plan(
            {
                "scenes": [
                    entry("kinetic-quote", scene_id="s2"),
                    entry("kinetic-quote", scene_id="s1"),
                ]
            },
            ["s1", "s2"],
        )
        self.assertEqual(scenes, [])
        self.assertEqual(
            sorted(codes(errors)),
            [("s1", "scene_order"), ("s2", "scene_order")],
        )

        scenes, errors = scene_templates.validate_scene_plan(
            {"scenes": [entry("kinetic-quote", scene_id="s1")]}, ["s1", "s2"]
        )
        self.assertEqual([item["id"] for item in scenes], ["s1"])
        self.assertEqual(codes(errors), [("s2", "scene_missing")])

        scenes, errors = scene_templates.validate_scene_plan(
            {
                "scenes": [
                    entry("kinetic-quote"),
                    entry("kinetic-quote"),
                ]
            },
            ["s1", "s2"],
        )
        self.assertEqual([item["id"] for item in scenes], ["s1"])
        self.assertEqual(
            sorted(codes(errors)),
            [("s1", "scene_duplicate"), ("s2", "scene_missing")],
        )

        scenes, errors = scene_templates.validate_scene_plan(
            {
                "scenes": [
                    entry("kinetic-quote"),
                    entry("kinetic-quote", scene_id="s9"),
                ]
            },
            ["s1", "s2"],
        )
        self.assertEqual([item["id"] for item in scenes], ["s1"])
        self.assertEqual(
            sorted(codes(errors)),
            [("s2", "scene_missing"), ("s9", "scene_unknown")],
        )

        _, errors = scene_templates.validate_scene_plan(
            {
                "scenes": [
                    entry("kinetic-quote"),
                    entry("kinetic-quote", scene_id="s2"),
                    entry("kinetic-quote", scene_id="s3"),
                ]
            },
            ["s1", "s2"],
        )
        self.assertIn(("s3", "scene_unknown"), codes(errors))

    def test_entry_shape_and_missing_id(self):
        _, errors = scene_templates.validate_scene_plan(
            {"scenes": ["s1", {**entry("kinetic-quote"), "id": "  "}]}, ["s1", "s2"]
        )
        self.assertEqual(
            codes(errors),
            [
                ("s1", "scene_invalid"),
                ("s2", "scene_id_invalid"),
                ("s1", "scene_missing"),
                ("s2", "scene_missing"),
            ],
        )

    def test_a_valid_scene_next_to_an_invalid_one_still_validates(self):
        plan = {
            "scenes": [
                entry("kinetic-quote", scene_id="s1"),
                {"id": "s2", "template": "hologram", "slots": {}},
                entry("kinetic-quote", scene_id="s3"),
            ]
        }
        scenes, errors = scene_templates.validate_scene_plan(
            plan, ["s1", "s2", "s3"], ASSETS
        )
        self.assertEqual([item["id"] for item in scenes], ["s1", "s3"])
        self.assertEqual(codes(errors), [("s2", "template_unknown")])

    def test_errors_are_plain_three_key_objects(self):
        _, errors = scene_templates.validate_scene_plan(
            {"scenes": [{"id": "s1", "template": "hologram"}]}, ["s1"]
        )
        self.assertEqual(set(errors[0]), {"scene_id", "code", "message"})
        self.assertTrue(errors[0]["message"])

    def test_custom_html_is_checked_for_shape_only(self):
        cases = (
            ({"id": "s1", "template": "custom"}, "custom_html_required"),
            ({"id": "s1", "template": "custom", "html": "   "}, "custom_html_required"),
            (
                {
                    "id": "s1",
                    "template": "custom",
                    "html": "x" * (scene_templates.MAX_CUSTOM_HTML_CHARS + 1),
                },
                "custom_html_too_long",
            ),
        )
        for payload, code in cases:
            with self.subTest(code=code):
                _, errors = scene_templates.validate_scene_plan(
                    {"scenes": [payload]}, ["s1"]
                )
                self.assertEqual(codes(errors), [("s1", code)])

        custom_html = '<section class="scene clip" data-scene-id="s1"></section>'
        scenes, errors = scene_templates.validate_scene_plan(
            {
                "scenes": [
                    {
                        "id": "s1",
                        "template": "custom",
                        "html": custom_html,
                        "reason": "template không diễn tả được ý",
                    }
                ]
            },
            ["s1"],
        )
        self.assertEqual(errors, [])
        self.assertEqual(scenes[0]["template"], "custom")
        self.assertEqual(scenes[0]["html"], custom_html)
        self.assertTrue(scenes[0]["reason"])

    def test_normalized_scene_keeps_slots_capped_and_ordered(self):
        slots = sample_slots("split-compare")
        slots["emphasis"] = ["1998"]
        scenes, errors = scene_templates.validate_scene_plan(
            {"scenes": [entry("split-compare", "stacked", slots=slots)]},
            ["s1"],
            ASSETS,
        )
        self.assertEqual(errors, [])
        scene = scenes[0]
        self.assertEqual(set(scene), {"id", "template", "variant", "slots"})
        self.assertEqual(scene["variant"], "stacked")
        self.assertEqual(scene["slots"], slots)


if __name__ == "__main__":
    unittest.main()
