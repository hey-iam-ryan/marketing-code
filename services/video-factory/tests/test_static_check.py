"""Test checker tĩnh: chặn từng mẫu mạng/tài nguyên ngoài và chấp nhận kit mẫu."""
import pathlib
import re
import unittest

from tests import support

import presets
import scene_templates
import static_check

KIT = support.VIDEO_FACTORY / "kit"


def sample_template_slots(name: str) -> dict[str, object]:
    """Slot mẫu tối thiểu (theo catalog) để dựng mọi template x biến thể."""
    slots: dict[str, object] = {}
    for slot_name, spec in scene_templates.catalog()["templates"][name]["slots"].items():
        kind = spec["type"]
        if kind == "text_list":
            slots[slot_name] = ["Chữ mẫu"] * int(spec.get("min_items", 1))
        elif kind == "emphasis":
            slots[slot_name] = ["mẫu"]
        elif kind == "asset":
            slots[slot_name] = (
                "assets/s2-clip.mp4" if spec.get("media") == "clip" else "assets/s1-news.jpg"
            )
        else:
            slots[slot_name] = "Chữ mẫu"
    return slots


def html_with(body: str, *, s1_body: str = "") -> str:
    return presets.build_shell(
        support.scene_section("s1", 4, 0, s1_body)
        + "\n"
        + support.scene_section("s2", 5, 4, body),
        9,
    )


def codes(findings):
    return [finding.code for finding in findings]


class ForbiddenPatternTest(unittest.TestCase):
    def assert_blocked(self, body: str, code: str) -> None:
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertIn(code, codes(findings), msg=f"{body!r} -> {findings}")
        self.assertIn("s2", static_check.failing_scene_ids(findings))

    def test_network_apis(self):
        cases = [
            ("<script>fetch('/x')</script>", "NETWORK_FETCH"),
            ("<script>new XMLHttpRequest()</script>", "NETWORK_XHR"),
            ("<script>new WebSocket('ws://x')</script>", "NETWORK_WEBSOCKET"),
            ("<script>new EventSource('/x')</script>", "NETWORK_EVENTSOURCE"),
            ("<script>navigator.sendBeacon('/x')</script>", "NETWORK_SENDBEACON"),
            ("<script>import('/x.js')</script>", "DYNAMIC_IMPORT"),
        ]
        for body, code in cases:
            with self.subTest(body=body):
                self.assert_blocked(body, code)

    def test_external_urls(self):
        cases = [
            ('<img src="http://evil.example/a.png">', "EXTERNAL_URL"),
            ('<img src="https://evil.example/a.png">', "EXTERNAL_URL"),
            ('<img src="//evil.example/a.gif">', "PROTOCOL_RELATIVE"),
            ('<img src="assets/ok.png" srcset="https://evil.example/a.png 2x">', "EXTERNAL_URL"),
            ("<script>const u = 'https://evil.example';</script>", "EXTERNAL_URL"),
        ]
        for body, code in cases:
            with self.subTest(body=body):
                self.assert_blocked(body, code)

    def test_forbidden_tags(self):
        cases = [
            ('<iframe src="assets/a.html"></iframe>', "FORBIDDEN_TAG"),
            ('<object data="assets/a.svg"></object>', "FORBIDDEN_TAG"),
            ('<embed src="assets/a.svg">', "FORBIDDEN_TAG"),
            ('<frame src="assets/a.html">', "FORBIDDEN_TAG"),
        ]
        for body, code in cases:
            with self.subTest(body=body):
                self.assert_blocked(body, code)

    def test_external_script_and_stylesheet(self):
        self.assert_blocked(
            '<script src="https://evil.example/a.js"></script>', "EXTERNAL_SCRIPT"
        )
        self.assert_blocked('<script src="assets/a.js"></script>', "EXTERNAL_SCRIPT")
        self.assert_blocked('<script src="kit/other.js"></script>', "EXTERNAL_SCRIPT")
        self.assert_blocked('<script src="kit/lottie.min.js"></script>', "EXTERNAL_SCRIPT")
        self.assert_blocked(
            '<link rel="stylesheet" href="assets/theme.css">', "EXTERNAL_STYLESHEET"
        )

    def test_only_the_exact_bundled_lottie_runner_is_allowed(self):
        body = '<script src="kit/lottie-runner.js"></script>'
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertEqual(findings, [])

        self.assert_blocked(
            '<script src="kit/nested/../other.js"></script>', "EXTERNAL_SCRIPT"
        )
        self.assert_blocked(
            '<script src="kit/../kit/lottie-runner.js"></script>', "EXTERNAL_SCRIPT"
        )
        self.assert_blocked(
            '<script src="kit/%6cottie-runner.js"></script>', "EXTERNAL_SCRIPT"
        )

    def test_script_must_be_unique_and_have_no_type(self):
        runner = '<script src="kit/lottie-runner.js"></script>'
        findings = static_check.check_html(
            html_with(runner + runner), [("s1", 4), ("s2", 5)]
        )
        self.assertIn("SCRIPT_DUPLICATE", codes(findings))
        self.assertNotIn("EXTERNAL_SCRIPT", codes(findings))

        for attribute in ('type="module"', 'type="text/javascript"'):
            with self.subTest(attribute=attribute):
                self.assert_blocked(
                    f'<script src="kit/lottie-runner.js" {attribute}></script>',
                    "ATTR_NOT_ALLOWED",
                )

    def test_lottie_data_source_must_be_bundled_animation_json(self):
        body = '<div data-lottie-src="kit/animations/mood-sparkle.json"></div>'
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertEqual(findings, [])
        self.assert_blocked(
            '<div data-lottie-src="https://evil.example/a.json"></div>', "EXTERNAL_URL"
        )
        self.assert_blocked(
            '<div data-lottie-src="kit/other.json"></div>', "INVALID_REF"
        )
        self.assert_blocked(
            '<div data-lottie-src="kit/animations/other.json"></div>', "INVALID_REF"
        )
        self.assert_blocked(
            '<div data-lottie-src="kit/animations/../animations/mood-sparkle.json"></div>',
            "INVALID_REF",
        )

    def test_illustrated_narrator_kit_scene_passes_checker(self):
        composition = (KIT / "scenes" / "illustrated-narrator.html").read_text(encoding="utf-8")
        findings = static_check.check_html(composition, [("s1", 4)])
        self.assertEqual(findings, [])

    def test_referenced_kit_paths_match_the_checkers_normalisation(self):
        composition = html_with(
            '<img src="/opt/video-factory/kit/characters/peep-37.svg" alt="Người kể">'
            '<img src="kit/%63haracters/peep-37.svg" alt="trùng">'
            '<div data-lottie-src="kit/animations/mood-sparkle.json"></div>'
            '<a href="#s2">neo</a>'
        )
        self.assertEqual(
            static_check.referenced_kit_paths(composition),
            [
                "kit/animations.css",
                "kit/animations/mood-sparkle.json",
                "kit/characters/peep-37.svg",
                "kit/styles.css",
            ],
        )

    def test_every_accepted_reference_shape_is_tracked(self):
        cases = {
            "srcset": '<img srcset="kit/characters/peep-37.svg 1x" alt="Người kể">',
            "srcset-normalized": (
                '<img srcset="kit/%63haracters/peep-37.svg 2x, '
                '/opt/video-factory/kit/characters/peep-37.svg 1x" alt="Người kể">'
            ),
            "poster": '<video poster="kit/characters/peep-37.svg"></video>',
            "style-url": '<div style="background: url(kit/characters/peep-37.svg)">x</div>',
            "style-image-set": (
                '<div style="background: image-set(\'kit/characters/peep-37.svg\' 1x)">x</div>'
            ),
            "style-block-url": (
                '<style>.scene { background-image: url("kit/characters/peep-37.svg"); }</style>'
            ),
        }
        for name, body in cases.items():
            with self.subTest(name=name):
                composition = html_with(body)
                self.assertEqual(
                    static_check.check_html(composition, [("s1", 4), ("s2", 5)]),
                    [],
                )
                self.assertIn(
                    "kit/characters/peep-37.svg",
                    static_check.referenced_kit_paths(composition),
                )

    def test_non_kit_references_are_not_tracked(self):
        composition = html_with(
            '<img src="assets/photo.jpg" '
            'srcset="assets/a.png 1x" '
            'style="background: url(assets/bg.png)">'
        )
        self.assertEqual(
            static_check.referenced_kit_paths(composition),
            ["kit/animations.css", "kit/styles.css"],
        )

    def test_external_refs_and_css(self):
        cases = [
            ('<img src="assets/ok.png" style="background: url(https://evil.example/a.png)">', "EXTERNAL_URL"),
            ('<img src="/tmp/a.png">', "EXTERNAL_REF"),
            ('<img src="../outside.png">', "EXTERNAL_REF"),
            ("<style>@import 'theme.css';</style>", "CSS_IMPORT"),
            ('<link rel="stylesheet" href="/opt/video-factory/kit/styles.css">'
             '<style>@font-face { src: url("https://fonts.googleapis.com/css"); }</style>', "EXTERNAL_FONT"),
        ]
        for body, code in cases:
            with self.subTest(body=body):
                self.assert_blocked(body, code)

    def test_kit_paths_are_allowed(self):
        body = (
            '<link rel="stylesheet" href="/opt/video-factory/kit/styles.css">'
            '<img src="assets/photo.jpg">'
            '<audio src="assets/narration.wav"></audio>'
            '<a href="#s2">neo</a>'
        )
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertEqual(findings, [])



class AllowlistTest(unittest.TestCase):
    def assert_blocked(self, body: str, code: str) -> None:
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertIn(code, codes(findings), msg=f"{body!r} -> {findings}")
        self.assertIn("s2", static_check.failing_scene_ids(findings))

    def test_duplicate_attributes_are_rejected(self):
        self.assert_blocked(
            '<img src="assets/a.png" src="https://evil.example/a.png">', "DUPLICATE_ATTR"
        )

    def test_meta_form_and_base_are_rejected(self):
        self.assert_blocked('<meta http-equiv="refresh" content="0;url=https://evil">', "FORBIDDEN_TAG")
        self.assert_blocked('<meta charset="utf-8">', "FORBIDDEN_TAG")
        self.assert_blocked('<form action="https://evil"><input name="x"></form>', "FORBIDDEN_TAG")
        self.assert_blocked('<base href="https://evil/">', "FORBIDDEN_TAG")

    def test_svg_is_rejected(self):
        self.assert_blocked(
            '<svg><use xlink:href="https://evil.example/sprite.svg#x"></use></svg>',
            "FORBIDDEN_TAG",
        )
        self.assert_blocked('<svg href="assets/a.svg"></svg>', "FORBIDDEN_TAG")

    def test_event_handlers_and_inline_scripts_are_rejected(self):
        self.assert_blocked('<div onclick="fetch(1)">bấm</div>', "EVENT_ATTR")
        self.assert_blocked("<script>var x = 1;</script>", "SCRIPT_INLINE")
        self.assert_blocked('<script src="/opt/video-factory/kit/a.js">fetch(1)</script>', "SCRIPT_INLINE")

    def test_unknown_tags_and_attributes_are_rejected(self):
        self.assert_blocked("<blink>sai</blink>", "TAG_NOT_ALLOWED")
        self.assert_blocked('<div data-random="1">sai</div>', "ATTR_NOT_ALLOWED")

    def test_link_rel_must_be_stylesheet(self):
        self.assert_blocked(
            '<link rel="preload" href="/opt/video-factory/kit/styles.css">', "LINK_REL"
        )
        findings = static_check.check_html(
            html_with('<link rel="stylesheet" href="/opt/video-factory/kit/styles.css">'),
            [("s1", 4), ("s2", 5)],
        )
        self.assertEqual(findings, [])

    def test_every_url_attribute_is_checked_after_html_unescape(self):
        cases = [
            ('<img src="http&#58;//evil.example/a.png">', "EXTERNAL_URL"),
            ('<img src="assets/ok.png" srcset="assets/a.png 1x, https://evil.example/b.png 2x">', "EXTERNAL_URL"),
            ('<video poster="//evil.example/p.jpg"></video>', "PROTOCOL_RELATIVE"),
            ('<video background="https://evil.example/bg.png"></video>', "EXTERNAL_URL"),
            ('<img data="https://evil.example/a.png">', "EXTERNAL_URL"),
            ('<img action="https://evil.example/a">', "EXTERNAL_URL"),
            ('<link rel="stylesheet" href="/opt/video-factory/kit/styles.css" '
             'imagesrcset="https://evil.example/a.png 1x">', "EXTERNAL_URL"),
            ('<img src="%2e%2e/secret.png">', "EXTERNAL_REF"),
        ]
        for body, code in cases:
            with self.subTest(body=body):
                self.assert_blocked(body, code)

    def test_kit_relative_paths_are_allowed(self):
        body = (
            '<link rel="stylesheet" href="kit/styles.css">'
            '<img src="assets/sub/photo.jpg">'
            '<img src="data:image/png;base64,AAAA">'
            '<a href="#s2">neo</a>'
        )
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertEqual(findings, [])

    def test_font_paths_are_allowed_relative_and_legacy_absolute(self):
        body = (
            '<style>@font-face { font-family: "X"; '
            'src: url("fonts/BeVietnamPro-Regular.ttf"); }</style>'
            '<div style="background: url(/opt/video-factory/fonts/BeVietnamPro-Bold.ttf)">x</div>'
        )
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertEqual(findings, [])


class CssEscapeTest(unittest.TestCase):
    def assert_blocked(self, body: str, code: str) -> None:
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertIn(code, codes(findings), msg=f"{body!r} -> {findings}")

    def test_import_with_css_escapes(self):
        self.assert_blocked("<style>@\\69mport 'theme.css';</style>", "CSS_IMPORT")
        self.assert_blocked("<style>@im\\port 'theme.css';</style>", "CSS_IMPORT")

    def test_escaped_url_scheme_is_rejected(self):
        self.assert_blocked(
            "<style>div{background:url(\\68 ttps://evil.example/a.png)}</style>", "EXTERNAL_URL"
        )
        self.assert_blocked(
            '<div style="background:url(\\68 ttps://evil.example/a.png)">x</div>',
            "EXTERNAL_URL",
        )

    def test_image_set_urls_are_checked(self):
        self.assert_blocked(
            '<style>div{background:image-set("https://evil.example/a.png" 1x)}</style>',
            "EXTERNAL_URL",
        )
        findings = static_check.check_html(
            html_with(
                '<style>div{background:image-set("assets/a.png" 1x type("image/png"))}</style>'
            ),
            [("s1", 4), ("s2", 5)],
        )
        self.assertEqual(findings, [])

    def test_image_set_after_nested_url_is_still_checked(self):
        self.assert_blocked(
            '<style>div{background:image-set(url(assets/a.png) 1x, "//evil.example/b.png" 2x)}</style>',
            "PROTOCOL_RELATIVE",
        )

    def test_import_string_target_is_checked(self):
        self.assert_blocked("<style>@import '//evil.example/theme.css';</style>", "PROTOCOL_RELATIVE")
        self.assert_blocked("<style>@import \"file:///etc/passwd\";</style>", "EXTERNAL_URL")

    def test_any_non_data_scheme_is_rejected(self):
        self.assert_blocked(
            "<style>div{background:url(javascript:alert(1))}</style>", "EXTERNAL_URL"
        )
        self.assert_blocked("<style>div{background:url(file:///etc/passwd)}</style>", "EXTERNAL_URL")

    def test_unclosed_style_and_script_are_rejected(self):
        self.assert_blocked("<style>body{color:red}", "UNCLOSED_TAG")
        self.assert_blocked('<script src="/opt/video-factory/kit/a.js">', "UNCLOSED_TAG")


class PathNormalisationTest(unittest.TestCase):
    def assert_blocked(self, body: str, code: str) -> None:
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertIn(code, codes(findings), msg=f"{body!r} -> {findings}")

    def test_traversal_variants_are_rejected(self):
        cases = [
            ('<img src="../outside.png">', "EXTERNAL_REF"),
            ('<img src="%2e%2e/outside.png">', "EXTERNAL_REF"),
            ('<img src="%252e%252e/outside.png">', "EXTERNAL_REF"),
            ('<img src="%252525252e%252525252e/outside.png">', "EXTERNAL_REF"),
            ('<img src="assets/%2e%2e/outside.png">', "EXTERNAL_REF"),
            ('<img src="assets\\..\\outside.png">', "INVALID_REF"),
        ]
        for body, code in cases:
            with self.subTest(body=body):
                self.assert_blocked(body, code)

    def test_encoded_scheme_is_rejected(self):
        self.assert_blocked('<img src="https:%2f%2fevil.example/a.png">', "EXTERNAL_URL")

    def test_control_chars_and_spaces_in_paths_are_rejected(self):
        self.assert_blocked('<img src="assets/a%20b.png">', "INVALID_REF")
        self.assert_blocked('<img src="assets/a%00b.png">', "INVALID_REF")
        self.assert_blocked('<img src="assets/a\tb.png">', "INVALID_REF")

    def test_kit_refuses_traversal(self):
        self.assert_blocked(
            '<link rel="stylesheet" href="kit/../../x.js">', "EXTERNAL_STYLESHEET"
        )
        self.assert_blocked(
            '<script src="/opt/video-factory/kit/%2e%2e/x.js"></script>', "EXTERNAL_SCRIPT"
        )

    def test_absolute_kit_and_assets_subpaths_are_allowed(self):
        body = (
            '<link rel="stylesheet" href="/opt/video-factory/kit/styles.css">'
            '<img src="assets/sub/photo.jpg">'
        )
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertEqual(findings, [])


class TimingAndDuplicateTest(unittest.TestCase):
    def test_non_finite_durations_are_rejected(self):
        for value in ("nan", "inf", "-inf", "0", "-1"):
            with self.subTest(value=value):
                html = presets.build_shell(
                    f'<section data-scene-id="s1" data-duration="{value}" '
                    'style="--start: 0s; --d: 4s;"></section>',
                    4,
                )
                findings = static_check.check_html(html, [])
                self.assertIn("SCENE_DURATION", codes(findings))

    def test_duplicate_scene_ids_are_reported(self):
        html = presets.build_shell(
            support.scene_section("s1", 4, 0) + support.scene_section("s1", 4, 4), 8
        )
        findings = static_check.check_html(html, [])
        self.assertIn("SCENE_DUPLICATE", codes(findings))
        self.assertEqual(static_check.failing_scene_ids(findings), ["s1"])

    def test_missing_or_wrong_animation_timing_is_reported(self):
        cases = [
            '<section data-scene-id="s1" data-duration="4"></section>',
            '<section data-scene-id="s1" data-duration="4" style="--start: 1s; --d: 4s;"></section>',
            '<section data-scene-id="s1" data-duration="4" style="--start: 0s; --d: 3s;"></section>',
        ]
        for section in cases:
            with self.subTest(section=section):
                findings = static_check.check_html(presets.build_shell(section, 4), [("s1", 4)])
                self.assertIn("SCENE_TIMING", codes(findings))

    def test_animation_timing_within_tolerance_is_accepted(self):
        section = support.scene_section("s1", 4, 0).replace("--d: 4s", "--d: 4.1s")
        findings = static_check.check_html(presets.build_shell(section, 4), [("s1", 4)])
        self.assertEqual(findings, [])


class DurationTest(unittest.TestCase):
    def test_missing_scene_and_total_mismatch(self):
        html = presets.build_shell(support.scene_section("s1", 4, 0), 4)
        findings = static_check.check_html(html, [("s1", 4), ("s2", 5)])
        self.assertIn("SCENE_MISSING", codes(findings))
        self.assertIn("DURATION_MISMATCH", codes(findings))

    def test_per_scene_drift_over_tolerance(self):
        html = presets.build_shell(
            support.scene_section("s1", 4, 0) + support.scene_section("s2", 5.4, 4), 9.4
        )
        findings = static_check.check_html(html, [("s1", 4), ("s2", 5)])
        self.assertIn("SCENE_DURATION", codes(findings))
        self.assertEqual(static_check.failing_scene_ids(findings), ["s2"])

    def test_unknown_and_duplicate_scene(self):
        html = presets.build_shell(
            support.scene_section("s1", 4, 0)
            + support.scene_section("s9", 2, 4)
            + support.scene_section("s9", 2, 6),
            8,
        )
        findings = static_check.check_html(html, [("s1", 4)])
        self.assertIn("SCENE_UNKNOWN", codes(findings))
        self.assertEqual(static_check.failing_scene_ids(findings), ["s9"])


class CompositionShellTest(unittest.TestCase):
    """Khung bắt buộc của HyperFrames 0.9.26: <main> gốc + cảnh có clip/data-start."""

    def test_shell_carries_hyperframes_root_attributes(self):
        html = presets.build_shell(support.scene_section("s1", 4, 0), 4)
        self.assertIn('data-composition-id="main"', html)
        self.assertIn('data-width="1080"', html)
        self.assertIn('data-height="1920"', html)
        self.assertIn('data-duration="4.000"', html)
        self.assertEqual(static_check.check_html(html, [("s1", 4)]), [])

    def test_root_start_and_no_timeline_are_allowed(self):
        html = presets.build_shell(support.scene_section("s1", 4, 0), 4)
        self.assertIn('data-start="0" data-no-timeline', html)
        self.assertEqual(static_check.check_html(html, [("s1", 4)]), [])

    def test_root_data_start_must_be_zero(self):
        shell = presets.build_shell(support.scene_section("s1", 4, 0), 4)
        for value in ("1.5", "-1", "abc", "nan"):
            with self.subTest(value=value):
                html = shell.replace(
                    'data-start="0" data-no-timeline',
                    f'data-start="{value}" data-no-timeline',
                )
                findings = static_check.check_html(html, [("s1", 4)])
                self.assertIn("COMPOSITION_START", codes(findings))
                # Lỗi toàn composition: Ops dựng lại toàn bộ bằng preset.
                self.assertEqual(static_check.failing_scene_ids(findings), [])

    def test_root_data_no_timeline_must_be_boolean(self):
        shell = presets.build_shell(support.scene_section("s1", 4, 0), 4)
        html = shell.replace("data-no-timeline", 'data-no-timeline="true"')
        findings = static_check.check_html(html, [("s1", 4)])
        self.assertIn("BOOLEAN_ATTR", codes(findings))
        self.assertEqual(static_check.failing_scene_ids(findings), [])

    def test_root_data_no_timeline_with_its_own_name_is_accepted(self):
        shell = presets.build_shell(support.scene_section("s1", 4, 0), 4)
        html = shell.replace("data-no-timeline", 'data-no-timeline="data-no-timeline"')
        self.assertEqual(static_check.check_html(html, [("s1", 4)]), [])

    def test_missing_root_data_duration_is_reported(self):
        html = presets.build_shell(support.scene_section("s1", 4, 0), 4).replace(
            ' data-duration="4.000"', ""
        )
        findings = static_check.check_html(html, [("s1", 4)])
        self.assertIn("DURATION_ROOT", codes(findings))

    def test_root_data_duration_must_match_the_scenes(self):
        html = presets.build_shell(support.scene_section("s1", 4, 0), 9)
        findings = static_check.check_html(html, [("s1", 4)])
        self.assertIn("DURATION_ROOT", codes(findings))
        # Lỗi toàn composition: không gán cho cảnh nào để Ops dựng lại bằng preset.
        self.assertEqual(static_check.failing_scene_ids(findings), [])

    def test_missing_composition_id_is_reported(self):
        html = presets.build_shell(support.scene_section("s1", 4, 0), 4).replace(
            'data-composition-id="main" ', ""
        )
        self.assertIn("COMPOSITION_ROOT", codes(static_check.check_html(html, [("s1", 4)])))

    def test_missing_frame_size_is_reported(self):
        html = presets.build_shell(support.scene_section("s1", 4, 0), 4).replace(
            ' data-height="1920"', ""
        )
        self.assertIn("COMPOSITION_SIZE", codes(static_check.check_html(html, [("s1", 4)])))

    def test_scene_data_start_must_match_the_timeline(self):
        sections = support.scene_section("s1", 4, 0) + support.scene_section("s2", 5, 4)
        broken = sections.replace('data-start="4"', 'data-start="5"')
        findings = static_check.check_html(presets.build_shell(broken, 9), [("s1", 4), ("s2", 5)])
        self.assertIn("SCENE_TIMING", codes(findings))
        self.assertEqual(static_check.failing_scene_ids(findings), ["s2"])

    def test_scene_data_start_must_match_the_css_start(self):
        section = support.scene_section("s1", 4, 0).replace(
            'data-start="0"', 'data-start="0.6"'
        )
        findings = static_check.check_html(presets.build_shell(section, 4), [("s1", 4)])
        self.assertIn("SCENE_TIMING", codes(findings))

    def test_missing_scene_data_start_is_reported(self):
        section = support.scene_section("s1", 4, 0).replace('data-start="0" ', "")
        findings = static_check.check_html(presets.build_shell(section, 4), [("s1", 4)])
        self.assertIn("SCENE_TIMING", codes(findings))

    def test_scene_needs_the_clip_class(self):
        section = support.scene_section("s1", 4, 0).replace(
            'class="scene clip"', 'class="scene"'
        )
        findings = static_check.check_html(presets.build_shell(section, 4), [("s1", 4)])
        self.assertIn("SCENE_CLIP", codes(findings))
        self.assertEqual(static_check.failing_scene_ids(findings), ["s1"])

    def test_empty_base_template_is_accepted(self):
        text = (KIT / "base.html").read_text(encoding="utf-8")
        self.assertEqual(static_check.check_html(text, []), [])

    def test_section_timing_without_a_scene_id_is_reported(self):
        # HyperFrames chỉ đặt cảnh vào timeline qua data-scene-id; một <section> lồng
        # mang data-start/data-duration là cảnh lậu, không được kiểm tra thời lượng.
        body = (
            '<section class="clip" data-start="50" data-duration="999">'
            '<p class="caption">Cảnh lồng</p></section>'
        )
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertIn("ORPHAN_TIMING", codes(findings))
        self.assertEqual(static_check.failing_scene_ids(findings), ["s2"])

    def test_top_level_section_timing_without_a_scene_id_is_reported(self):
        text = presets.build_shell(
            support.scene_section("s1", 4, 0)
            + "\n"
            + support.scene_section("s2", 5, 4)
            + '\n<section class="clip" data-start="50" data-duration="999"></section>',
            9,
        )
        findings = static_check.check_html(text, [("s1", 4), ("s2", 5)])
        self.assertIn("ORPHAN_TIMING", codes(findings))

    def test_kit_preset_samples_still_pass_the_orphan_timing_rule(self):
        # presets/ dựng section có data-scene-id; quy tắc mới không được bắt oan.
        for path in sorted((KIT / "presets").glob("*.html")):
            with self.subTest(path=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("ORPHAN_TIMING", [f.code for f in static_check.check_html(text, [])])


class SceneMarkupTest(unittest.TestCase):
    """HIGH-1/HIGH-2 (T051 fix 2): markup khai báo và thẻ khung tài liệu trong cảnh.

    Trình duyệt (HTML5 parser) là nguồn sự thật: ``<![CDATA[ >`` là một bogus comment
    kết thúc ở ``>`` đầu tiên nên phần sau là thẻ thật, còn ``html.parser`` của Python gom
    cả khối vào một declaration. Một ``<body style="visibility:hidden">`` lạc trong cảnh
    được HTML5 parser gộp thuộc tính vào ``<body>`` thật của composition.
    """

    def assert_blocked(self, body: str, code: str) -> None:
        findings = static_check.check_html(html_with(body), [("s1", 4), ("s2", 5)])
        self.assertIn(code, codes(findings), msg=f"{body!r} -> {findings}")
        self.assertIn("s2", static_check.failing_scene_ids(findings))

    def test_cdata_cannot_hide_markup_from_python_while_the_browser_reads_it(self):
        for body in (
            '<![CDATA[ > <audio src="assets/a.mp3"></audio> ]]>',
            '<![CDATA[ > <style>body{display:none}</style> ]]>',
            '<![CDATA[ > <iframe src="assets/a.html"></iframe> ]]>',
            '<![CDATA[ > <link rel="stylesheet" href="assets/a.css"> ]]>',
        ):
            with self.subTest(body=body):
                self.assert_blocked(body, "MARKUP_DECLARATION")

    def test_abrupt_comments_are_rejected_on_py312_and_py314(self):
        # py3.12: ``<!-->`` nuốt tới ``-->``; py3.14: comment rỗng rồi đọc thẻ. Trình duyệt
        # luôn đóng bogus comment ở ``>`` đầu tiên nên thẻ sau nó là thật.
        for body in (
            '<!--> <audio src="assets/a.mp3"></audio> -->',
            '<!---> <audio src="assets/a.mp3"></audio> -->',
            '<!-- ghi chú --> <audio src="assets/a.mp3"></audio>',
        ):
            with self.subTest(body=body):
                self.assert_blocked(body, "MARKUP_DECLARATION")

    def test_doctype_and_processing_instructions_inside_a_scene_are_rejected(self):
        self.assert_blocked("<!DOCTYPE html><p>x</p>", "MARKUP_DECLARATION")
        self.assert_blocked('<?xml version="1.0"?><p>x</p>', "MARKUP_DECLARATION")

    def test_document_shell_tags_inside_a_scene_are_rejected(self):
        for tag in ("html", "head", "body", "title", "main"):
            with self.subTest(tag=tag):
                self.assert_blocked(
                    f'<{tag} style="display:none"></{tag}><p>x</p>', "DOCUMENT_TAG_IN_SCENE"
                )

    def test_the_document_shell_keeps_its_own_markup(self):
        # <!DOCTYPE>, html/head/body/main và chú thích ngoài vùng cảnh vẫn hợp lệ: quy tắc
        # chỉ áp cho HTML bên trong một cảnh.
        sections = (
            support.scene_section("s1", 4, 0)
            + "\n<!-- ghi chú giữa hai cảnh -->\n"
            + support.scene_section("s2", 5, 4)
        )
        text = presets.build_shell(sections, 9)
        self.assertEqual(static_check.check_html(text, [("s1", 4), ("s2", 5)]), [])

    def test_kit_samples_presets_and_every_template_variant_stay_green(self):
        blocked = {"MARKUP_DECLARATION", "DOCUMENT_TAG_IN_SCENE"}
        paths = sorted(KIT.glob("scenes/*.html")) + [KIT / "base.html"]
        for path in paths:
            with self.subTest(path=path.name):
                text = path.read_text(encoding="utf-8")
                expected = [
                    (scene.scene_id, scene.duration)
                    for scene in static_check.extract_scenes(text)
                    if scene.duration is not None
                ]
                findings = static_check.check_html(text, expected)
                self.assertEqual([item for item in findings if item.code in blocked], [])
        for path in sorted((KIT / "presets").glob("*.html")):
            with self.subTest(path=path.name, kind="preset"):
                findings = static_check.check_html(
                    path.read_text(encoding="utf-8"), []
                )
                self.assertEqual([item for item in findings if item.code in blocked], [])

        templates = scene_templates.catalog()["templates"]
        sections: list[str] = []
        expected: list[tuple[str, float]] = []
        cursor = 0.0
        for name, item in templates.items():
            for variant in item["variants"]:
                scene_id = f"s{len(expected) + 1}"
                with self.subTest(template=name, variant=variant):
                    sections.append(
                        scene_templates.render_scene(
                            {
                                "id": scene_id,
                                "template": name,
                                "variant": variant,
                                "slots": sample_template_slots(name),
                            },
                            scene_id=scene_id,
                            start_s=cursor,
                            duration_s=4.0,
                            assets=["assets/s2-clip.mp4", "assets/s1-news.jpg"],
                        )
                    )
                expected.append((scene_id, 4.0))
                cursor += 4.0
        self.assertEqual(len(expected), 30)
        document = scene_templates.build_document(sections, cursor)
        findings = static_check.check_html(document, expected)
        self.assertEqual([item.as_dict() for item in findings], [])


class KitSamplesTest(unittest.TestCase):
    def test_samples_pass(self):
        for path in sorted(KIT.glob("scenes/*.html")) + [KIT / "base.html"]:
            with self.subTest(path=path.name):
                text = path.read_text(encoding="utf-8")
                scenes = static_check.extract_scenes(text)
                expected = [(scene.scene_id, scene.duration) for scene in scenes]
                self.assertEqual(static_check.check_html(text, expected), [])

    def test_scene_fragment(self):
        text = (KIT / "scenes" / "transition.html").read_text(encoding="utf-8")
        scenes = static_check.extract_scenes(text)
        self.assertEqual([scene.scene_id for scene in scenes], ["s6", "s7"])
        self.assertNotIn('data-scene-id="s7"', scenes[0].fragment)
        self.assertIn('data-scene-id="s7"', scenes[1].fragment)

    def test_motion_design_utilities_are_defined_in_the_kit(self):
        css = (KIT / "animations.css").read_text(encoding="utf-8")
        for selector in (
            ".word-reveal",
            ".emphasis-marker",
            ".emphasis-underline",
            ".scene-progress",
            ".cta-lockup",
        ):
            with self.subTest(selector=selector):
                self.assertIn(selector, css)

    def test_text_positions_respect_shorts_safe_bands(self):
        styles = (KIT / "styles.css").read_text(encoding="utf-8")
        animations = (KIT / "animations.css").read_text(encoding="utf-8")

        def declarations(css, selector):
            match = re.search(re.escape(selector) + r"\s*\{([^{}]*)\}", css)
            self.assertIsNotNone(match, f"missing CSS rule for {selector}")
            return match.group(1)

        standfirst = declarations(styles, ".news-standfirst")
        bottom = re.search(r"\bbottom\s*:\s*(\d+(?:\.\d+)?)px", standfirst)
        self.assertIsNotNone(bottom)
        self.assertGreaterEqual(float(bottom.group(1)), 1920 * 0.20)

        caption = declarations(styles, ".preset-image .caption")
        self.assertNotRegex(caption, r"\bposition\s*:\s*absolute")
        self.assertIn("font-size: 48px", caption)
        image = declarations(styles, ".preset-image img")
        self.assertIn("max-height: 940px", image)
        scene = declarations(styles, ".scene")
        self.assertIn("align-items: center", scene)

        progress = declarations(animations, ".scene-progress")
        top = re.search(r"\btop\s*:\s*(\d+(?:\.\d+)?)px", progress)
        self.assertIsNotNone(top)
        self.assertGreaterEqual(float(top.group(1)), 1920 * 0.12)

        compact_number = declarations(animations, ".big-number-value.compact")
        self.assertIn("font-size: clamp(112px, 13vw, 144px)", compact_number)

        self.assertEqual(animations.count("@keyframes sweep-x"), 1)
        marker = declarations(animations, ".emphasis-marker::before")
        self.assertIn(
            "color-mix(in srgb, var(--brand-accent) 42%, transparent)", marker
        )

    def test_empty_composition(self):
        self.assertEqual(static_check.check_html("", []), [static_check.Finding("EMPTY", "", "composition rỗng")])


if __name__ == "__main__":
    unittest.main()
