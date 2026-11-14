"""Test font thương hiệu: kit ưu tiên Be Vietnam Pro, checker vẫn chặn font ngoài."""
import os
import pathlib
import re
import unittest
from unittest import mock

from tests import support

import static_check
import worker as worker_module

KIT = support.VIDEO_FACTORY / "kit"
STYLES = KIT / "styles.css"
_FONT_FACE_RE = re.compile(r"@font-face\s*\{(.*?)\}", re.DOTALL)


def font_faces(css: str) -> list[dict[str, str]]:
    faces = []
    for block in _FONT_FACE_RE.findall(css):
        face = {}
        for key in ("font-family", "src", "font-weight"):
            match = re.search(rf"{key}\s*:\s*([^;]+);", block)
            if match:
                face[key] = match.group(1).strip()
        faces.append(face)
    return faces


def variable(css: str, name: str) -> str:
    match = re.search(rf"{name}\s*:\s*([^;]+);", css)
    if match is None:
        raise AssertionError(f"thiếu biến CSS {name}")
    return match.group(1).strip()


class KitFontTest(unittest.TestCase):
    def test_font_faces_point_at_be_vietnam_pro_files(self):
        faces = {face.get("font-weight"): face for face in font_faces(STYLES.read_text(encoding="utf-8"))}
        expected = {
            "400": "BeVietnamPro-Regular.ttf",
            "700": "BeVietnamPro-Bold.ttf",
        }
        for weight, filename in expected.items():
            with self.subTest(weight=weight):
                face = faces[weight]
                self.assertEqual(face["font-family"], '"Be Vietnam Pro"')
                self.assertIn(f"../fonts/{filename}", face["src"])
                # Đường dẫn trong bản dựng (fonts/ cạnh index.html) phải được checker chấp nhận.
                self.assertEqual(
                    static_check.normalize_reference(f"fonts/{filename}"),
                    (f"fonts/{filename}", ""),
                )

    def test_font_stack_puts_be_vietnam_pro_before_dejavu(self):
        css = STYLES.read_text(encoding="utf-8")
        for name in ("--font-body", "--font-display"):
            with self.subTest(name=name):
                stack = variable(css, name)
                self.assertIn('"Be Vietnam Pro"', stack)
                self.assertIn('"DejaVu Sans"', stack)
                self.assertLess(stack.index('"Be Vietnam Pro"'), stack.index('"DejaVu Sans"'))

    def test_local_font_is_allowed_and_external_font_is_still_blocked(self):
        local = (
            '<style>@font-face { font-family: "Be Vietnam Pro"; '
            'src: url("fonts/BeVietnamPro-Regular.ttf"); }</style>'
        )
        expected = [("s1", 4.0), ("s2", 5.0)]
        ok_doc = support.composition(expected, extra=local)
        self.assertEqual(static_check.check_html(ok_doc, expected), [])

        external = local.replace(
            "fonts/BeVietnamPro-Regular.ttf",
            "https://fonts.googleapis.com/css2?family=Be+Vietnam+Pro",
        )
        bad_doc = support.composition(expected, extra=external)
        codes = [finding.code for finding in static_check.check_html(bad_doc, expected)]
        self.assertIn("EXTERNAL_FONT", codes)


class FontsDirectoryTest(unittest.TestCase):
    def test_env_override_wins_over_the_image_default(self):
        instance = object.__new__(worker_module.RenderWorker)
        with mock.patch.dict(os.environ, {"VIDEO_FACTORY_FONTS": "/mnt/brand-fonts"}, clear=True):
            self.assertEqual(instance._fonts_directory(), pathlib.Path("/mnt/brand-fonts"))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(instance._fonts_directory(), worker_module.DEFAULT_FONTS_DIR)
