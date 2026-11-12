"""Test checker tĩnh: chặn từng mẫu mạng/tài nguyên ngoài và chấp nhận kit mẫu."""
import pathlib
import unittest

from tests import support

import presets
import static_check

KIT = support.VIDEO_FACTORY / "kit"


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
        ]
        for body, code in cases:
            with self.subTest(body=body):
                self.assert_blocked(body, code)

    def test_external_script_and_stylesheet(self):
        self.assert_blocked(
            '<script src="https://evil.example/a.js"></script>', "EXTERNAL_SCRIPT"
        )
        self.assert_blocked('<script src="assets/a.js"></script>', "EXTERNAL_SCRIPT")
        self.assert_blocked(
            '<link rel="stylesheet" href="assets/theme.css">', "EXTERNAL_STYLESHEET"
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

    def test_empty_composition(self):
        self.assertEqual(static_check.check_html("", []), [static_check.Finding("EMPTY", "", "composition rỗng")])


if __name__ == "__main__":
    unittest.main()
