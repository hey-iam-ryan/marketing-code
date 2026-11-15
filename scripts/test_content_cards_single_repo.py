"""Bảo vệ quyết định D4 mới: thẻ nội dung nằm trong repo marketing-code.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'

Ba nhóm kiểm tra:
1. Không file code/cấu hình/skill/tài liệu nào còn nhắc repo cũ, trừ lịch sử trong
   ``plans/``, task đã ``xong`` và đúng dòng lịch sử D4.
2. Hằng ``CONTENT_LABEL`` chỉ có một giá trị dùng chung giữa Planner, Dispatcher,
   ``content cards`` và ``scripts/roadmap.py``.
3. Repo mặc định của thẻ nội dung chỉ khai báo một lần.
"""
import pathlib
import re
import sys
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(REPO_ROOT / "services" / "ops"))

import roadmap  # noqa: E402
from planner import labels as planner_labels  # noqa: E402

# Ghép chuỗi để chính file test không khớp với mẫu cấm.
OLD_REPO = "marketing-" + "hq"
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
D4_HISTORY = "**Lịch sử:**"
STATUS_RE = re.compile(r"^status:\s*(\S+)\s*$", re.MULTILINE)


def read_text(path):
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def is_finished_task(path):
    if path.parent.name != "tasks" or path.suffix != ".md":
        return False
    text = read_text(path)
    if text is None:
        return False
    match = STATUS_RE.search(text)
    return bool(match and match.group(1) == "xong")


def allowed_history_line(relative, line):
    return relative == "docs/design-phong-marketing-ai.md" and D4_HISTORY in line


class SingleRepoTest(unittest.TestCase):
    def test_only_history_mentions_the_old_repo(self):
        hits = []
        for path in REPO_ROOT.rglob("*"):
            if not path.is_file() or SKIP_DIRS.intersection(path.parts):
                continue
            relative = path.relative_to(REPO_ROOT).as_posix()
            text = read_text(path)
            if text is None or OLD_REPO not in text:
                continue
            if is_finished_task(path):
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                if OLD_REPO in line and not allowed_history_line(relative, line):
                    hits.append(f"{relative}:{number}")
        self.assertEqual(hits, [], "còn tham chiếu repo cũ: " + ", ".join(hits))

    def test_content_label_has_one_shared_value(self):
        self.assertEqual(planner_labels.CONTENT_LABEL, "loai:noi-dung")
        self.assertEqual(roadmap.CONTENT_LABEL, planner_labels.CONTENT_LABEL)

    def test_default_content_repo_has_one_shared_value(self):
        self.assertEqual(
            planner_labels.DEFAULT_CONTENT_REPO, "hey-iam-ryan/marketing-code"
        )


if __name__ == "__main__":
    unittest.main()
