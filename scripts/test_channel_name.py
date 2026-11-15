"""Kiểm thử CI: kênh đã đổi tên sang B52 Blast, không còn tên cũ trong prompt và danh tính.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'

Tên kênh đổi theo quyết định của Giám đốc ngày 2026-11-15: B52 Blast (YouTube
``@B52Blast``) thay cho Biết Thêm (``@bietthem.x``). Kênh vẫn tiếng Việt, cùng
định dạng, nhân vật dẫn, giọng điệu, trụ cột và quy tắc; chỉ tên và handle đổi.
"""
import pathlib
import re
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent

CHANNEL_NAME = "B52 Blast"
CHANNEL_HANDLE = "@B52Blast"
OLD_NAME = "Biết Thêm"
OLD_HANDLE_PATTERN = re.compile(r"bietthem", re.IGNORECASE)

PROMPT_FILES = (
    "services/ops/content/scoring.py",
    "services/ops/content/motion.py",
    "services/ops/content/text_pipeline.py",
    "services/ops/content/captions.py",
)
HERMES_FILES = (
    "skills/truong-phong/SKILL.md",
    "infra/hermes/SOUL.md",
)


def read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


class ChannelNameTest(unittest.TestCase):
    def test_prompt_files_name_the_new_channel_and_not_the_old_name(self):
        for relative in PROMPT_FILES:
            with self.subTest(path=relative):
                text = read(relative)
                self.assertIn(CHANNEL_NAME, text)
                self.assertNotIn(OLD_NAME, text)
                self.assertIsNone(OLD_HANDLE_PATTERN.search(text))

    def test_no_python_system_prompt_still_names_the_old_channel(self):
        hits = []
        for path in (REPO_ROOT / "services").rglob("*.py"):
            if path.name.startswith("test_"):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if "SYSTEM_PROMPT" in text and OLD_NAME in text:
                hits.append(str(path.relative_to(REPO_ROOT)))
        self.assertEqual(hits, [], f"prompt còn tên kênh cũ: {', '.join(hits)}")

    def test_hermes_identity_files_name_the_new_channel_and_not_the_old_name(self):
        for relative in HERMES_FILES:
            with self.subTest(path=relative):
                text = read(relative)
                self.assertIn(CHANNEL_NAME, text)
                self.assertNotIn(OLD_NAME, text)
                self.assertIsNone(OLD_HANDLE_PATTERN.search(text))

    def test_bible_only_keeps_the_old_name_in_its_changelog(self):
        bible = read("templates/channel-bible.vn.md")
        body = bible.split("## 11. Lịch sử thay đổi", 1)[0]
        self.assertIn(CHANNEL_NAME, body)
        self.assertNotIn(OLD_NAME, body)
        self.assertIsNone(OLD_HANDLE_PATTERN.search(body))
        changelog = bible.split("## 11. Lịch sử thay đổi", 1)[1]
        self.assertIn("thay cho Biết Thêm", changelog)

    def test_hermes_identity_uses_the_new_handle(self):
        for relative in HERMES_FILES:
            with self.subTest(path=relative):
                self.assertIn(CHANNEL_HANDLE, read(relative))

    def test_bible_keeps_the_ordinary_words_biet_them(self):
        # "biết thêm" ở mục 1 là cụm từ thường, không phải tên kênh.
        self.assertIn(
            "cho người thích biết thêm điều lạ",
            read("templates/channel-bible.vn.md"),
        )


if __name__ == "__main__":
    unittest.main()
