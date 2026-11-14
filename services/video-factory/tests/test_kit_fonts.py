"""Test font thương hiệu: kit ưu tiên Be Vietnam Pro, checker vẫn chặn font ngoài."""
import os
import pathlib
import re
import tempfile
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
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.image_fonts = self.root / "image-fonts"
        self.image_fonts.mkdir()
        (self.image_fonts / "BeVietnamPro-Regular.ttf").write_bytes(b"TTF")
        self.instance = object.__new__(worker_module.RenderWorker)

    def tearDown(self):
        self.tmp.cleanup()

    def test_usable_env_directory_wins_over_the_image_fonts(self):
        operator = self.root / "operator-fonts"
        operator.mkdir()
        with mock.patch.dict(os.environ, {"VIDEO_FACTORY_FONTS": str(operator)}, clear=True):
            self.assertEqual(self.instance._fonts_directory(), operator)

    def test_empty_env_uses_the_image_fonts(self):
        for value in ("", "   "):
            with self.subTest(value=value):
                with mock.patch.dict(os.environ, {"VIDEO_FACTORY_FONTS": value}, clear=True):
                    self.assertEqual(self.instance._fonts_directory(), worker_module.DEFAULT_FONTS_DIR)

    def test_missing_env_directory_warns_once_and_uses_the_image_fonts(self):
        missing = self.root / "operator-fonts"
        workdir = self.root / "work"
        workdir.mkdir()
        with mock.patch.dict(os.environ, {"VIDEO_FACTORY_FONTS": str(missing)}, clear=True):
            with mock.patch.object(worker_module, "DEFAULT_FONTS_DIR", self.image_fonts):
                with self.assertLogs(level="WARNING") as captured:
                    self.instance._copy_fonts(workdir)

        self.assertEqual(len(captured.output), 1)
        self.assertIn("operator-fonts", captured.output[0])
        self.assertNotIn(str(missing), captured.output[0])
        self.assertTrue((workdir / "fonts" / "BeVietnamPro-Regular.ttf").is_file())

    def test_empty_env_copies_the_image_fonts(self):
        workdir = self.root / "work-empty"
        workdir.mkdir()
        with mock.patch.dict(os.environ, {"VIDEO_FACTORY_FONTS": ""}, clear=True):
            with mock.patch.object(worker_module, "DEFAULT_FONTS_DIR", self.image_fonts):
                self.instance._copy_fonts(workdir)
        self.assertTrue((workdir / "fonts" / "BeVietnamPro-Regular.ttf").is_file())
