"""Kiểm thử CI: Channel Bible chỉ có một nguồn trong repo và Planner khớp file.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'

Bốn nhóm kiểm tra (phase 02 của plan 261114-0928-bible-single-source):
1. Không file nào ngoài ``plans/`` nhắc bản Bible cũ trong repo nội dung cũ.
2. Mã khung trong từ khóa Planner khớp đúng mục 6 của Bible, cả hai chiều.
3. Tên và ngày của mục định kỳ trong Planner khớp mục 7 của Bible.
4. Bible VN đã chốt: mục 1–8 không còn ``(đề xuất)`` hay trường ``<…>``.
"""
import pathlib
import re
import sys
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent
sys.path.insert(0, str(REPO_ROOT / "services" / "ops"))

from planner.settings import (  # noqa: E402
    DEFAULT_BIBLE,
    FRAME_KEYWORDS,
    parse_bible_frame_codes,
    parse_bible_recurring_segment,
    parse_bible_version,
    split_bible_sections,
)

BIBLE = REPO_ROOT / "templates" / "channel-bible.vn.md"
# Ghép chuỗi để chính file test không khớp với mẫu cấm.
FORBIDDEN_REFERENCE = "marketing-" + "hq" + "/channel-bible"
SKIP_DIRS = {
    ".git",
    "plans",
    "__pycache__",
    ".venv",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
}


def read_bible() -> str:
    return BIBLE.read_text(encoding="utf-8")


class SingleSourceTest(unittest.TestCase):
    def test_no_file_outside_plans_references_the_old_copy(self):
        hits = []
        for path in REPO_ROOT.rglob("*"):
            if not path.is_file() or SKIP_DIRS.intersection(path.parts):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if FORBIDDEN_REFERENCE in text:
                hits.append(str(path.relative_to(REPO_ROOT)))
        self.assertEqual(hits, [], f"còn tham chiếu bản Bible cũ: {', '.join(hits)}")


class FrameParityTest(unittest.TestCase):
    def test_default_profile_version_matches_bible(self):
        self.assertEqual(DEFAULT_BIBLE.version, parse_bible_version(read_bible()))

    def test_planner_keywords_match_bible_section_six(self):
        codes = parse_bible_frame_codes(read_bible())
        planner_codes = tuple(FRAME_KEYWORDS)
        self.assertEqual(
            set(planner_codes) - set(codes),
            set(),
            "Planner có mã khung không có trong mục 6 của Bible",
        )
        self.assertEqual(
            set(codes) - set(planner_codes),
            set(),
            "Bible có mã khung mà Planner chưa có từ khóa",
        )
        self.assertEqual(
            planner_codes,
            codes,
            "Thứ tự khung trong Planner phải theo đúng mục 6 của Bible",
        )


class RecurringSegmentTest(unittest.TestCase):
    def test_recurring_segment_matches_bible_section_seven(self):
        segment = parse_bible_recurring_segment(read_bible())
        self.assertIsNotNone(segment)
        self.assertIsNotNone(DEFAULT_BIBLE.recurring)
        self.assertEqual(DEFAULT_BIBLE.recurring.name, segment.name)
        self.assertEqual(DEFAULT_BIBLE.recurring.weekday, segment.weekday)


class BibleIsFinalTest(unittest.TestCase):
    def test_sections_one_to_eight_have_no_placeholders(self):
        sections = split_bible_sections(read_bible())
        for number in range(1, 9):
            self.assertIn(number, sections, f"Bible thiếu mục {number}")
            body = sections[number]
            self.assertNotIn("(đề xuất)", body, f"mục {number} còn nhãn (đề xuất)")
            placeholder = re.search(r"<[^<>\n]*>", body)
            self.assertIsNone(placeholder, f"mục {number} còn trường {placeholder and placeholder.group(0)}")


if __name__ == "__main__":
    unittest.main()
