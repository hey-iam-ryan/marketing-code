"""Kiểm thử scripts/roadmap.py: nạp streams/ + tasks/, kiểm tra, render và kế hoạch đồng bộ label.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import roadmap  # noqa: E402


def stream_md(sid="S1", title="Phase 1", issue=2, status="dang-lam", phase=1):
    return f"---\nid: {sid}\ntitle: {title}\nphase: {phase}\nissue: {issue}\nstatus: {status}\n---\nMục tiêu.\n"


def task_md(tid="T001", title="Việc A", stream="S1", issue=3, status="inbox", wait="[]"):
    return (f"---\nid: {tid}\ntitle: {title}\nstream: {stream}\nissue: {issue}\n"
            f"status: {status}\nwait: {wait}\n---\nChi tiết.\n")


class Repo:
    """Thư mục tạm có streams/ và tasks/."""

    def __init__(self, test):
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "streams").mkdir()
        (self.root / "tasks").mkdir()

    def stream(self, name, text):
        (self.root / "streams" / name).write_text(text, encoding="utf-8")

    def task(self, name, text):
        (self.root / "tasks" / name).write_text(text, encoding="utf-8")

    def load(self):
        return roadmap.load(self.root)


class ParseFront(unittest.TestCase):
    def test_parses_scalars_lists_and_body(self):
        meta, body = roadmap.parse_front("---\nid: T001\ntitle: A: b\nwait: [T002, T003]\nempty: []\n---\nThân\n")
        self.assertEqual(meta, {"id": "T001", "title": "A: b", "wait": ["T002", "T003"], "empty": []})
        self.assertEqual(body, "Thân\n")

    def test_quotes_are_stripped(self):
        meta, _ = roadmap.parse_front('---\ntitle: "Có: dấu hai chấm"\n---\n')
        self.assertEqual(meta["title"], "Có: dấu hai chấm")

    def test_missing_frontmatter_is_error(self):
        with self.assertRaises(roadmap.RoadmapError):
            roadmap.parse_front("không có frontmatter")

    def test_malformed_line_is_error(self):
        with self.assertRaises(roadmap.RoadmapError):
            roadmap.parse_front("---\nid T001\n---\n")


class Validate(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.repo.stream("S1-phase-1.md", stream_md())

    def errors(self):
        return roadmap.validate(self.repo.load())

    def test_valid_repo_has_no_errors(self):
        self.repo.task("T001-a.md", task_md())
        self.repo.task("T002-b.md", task_md("T002", "Việc B", issue=4, wait="[T001]"))
        self.assertEqual(self.errors(), [])

    def test_duplicate_id(self):
        self.repo.task("T001-a.md", task_md())
        self.repo.task("T001-b.md", task_md(issue=4))
        self.assertTrue(any("trùng id" in e for e in self.errors()))

    def test_filename_must_start_with_id(self):
        self.repo.task("wrong-name.md", task_md())
        self.assertTrue(any("tên file" in e for e in self.errors()))

    def test_invalid_status(self):
        self.repo.task("T001-a.md", task_md(status="doing"))
        self.assertTrue(any("trạng thái" in e for e in self.errors()))

    def test_unknown_stream(self):
        self.repo.task("T001-a.md", task_md(stream="S9"))
        self.assertTrue(any("stream" in e and "S9" in e for e in self.errors()))

    def test_unknown_and_self_wait(self):
        self.repo.task("T001-a.md", task_md(wait="[T001, T099]"))
        errs = self.errors()
        self.assertTrue(any("T099" in e for e in errs))
        self.assertTrue(any("chờ chính nó" in e for e in errs))

    def test_cycle_is_detected(self):
        self.repo.task("T001-a.md", task_md(wait="[T002]"))
        self.repo.task("T002-b.md", task_md("T002", "B", issue=4, wait="[T001]"))
        self.assertTrue(any("vòng" in e for e in self.errors()))

    def test_duplicate_issue(self):
        self.repo.task("T001-a.md", task_md(issue=3))
        self.repo.task("T002-b.md", task_md("T002", "B", issue=3))
        self.assertTrue(any("Issue #3" in e for e in self.errors()))

    def test_ready_or_in_progress_requires_finished_waits(self):
        self.repo.task("T001-a.md", task_md(status="dang-lam"))
        self.repo.task("T002-b.md", task_md("T002", "B", issue=4, status="ready", wait="[T001]"))
        self.assertTrue(any("T002" in e and "T001" in e for e in self.errors()))

    def test_ready_ok_when_wait_is_done(self):
        self.repo.task("T001-a.md", task_md(status="xong"))
        self.repo.task("T002-b.md", task_md("T002", "B", issue=4, status="ready", wait="[T001]"))
        self.assertEqual(self.errors(), [])

    def test_issue_is_optional_for_tasks(self):
        self.repo.task("T001-a.md", "---\nid: T001\ntitle: A\nstream: S1\nstatus: inbox\nwait: []\n---\n")
        self.assertEqual(self.errors(), [])


class Render(unittest.TestCase):
    def test_render_is_deterministic_and_lists_everything(self):
        repo = Repo(self)
        repo.stream("S1-phase-1.md", stream_md())
        repo.task("T002-b.md", task_md("T002", "Việc B", issue=4, status="xong"))
        repo.task("T001-a.md", task_md("T001", "Việc A", issue=3, wait="[T002]"))
        out = roadmap.render(repo.load())
        self.assertEqual(out, roadmap.render(repo.load()))
        self.assertIn("Không sửa tay", out)
        self.assertIn("S1", out)
        self.assertIn("| T001 | Việc A | inbox | T002 | #3 |", out)
        self.assertLess(out.index("T001"), out.index("T002 | Việc B"))
        self.assertIn("1/2", out)  # tiến độ


class CheckFreshness(unittest.TestCase):
    def test_stale_roadmap_doc_is_reported(self):
        repo = Repo(self)
        repo.stream("S1-phase-1.md", stream_md())
        repo.task("T001-a.md", task_md())
        doc = repo.root / "roadmap.md"
        self.assertTrue(any("roadmap" in e for e in roadmap.check(repo.root, doc)))  # chưa có file
        doc.write_text(roadmap.render(repo.load()), encoding="utf-8")
        self.assertEqual(roadmap.check(repo.root, doc), [])
        repo.task("T001-a.md", task_md(status="xong"))
        self.assertTrue(any("cũ" in e for e in roadmap.check(repo.root, doc)))


class PlanSync(unittest.TestCase):
    def build(self):
        repo = Repo(self)
        repo.stream("S1-phase-1.md", stream_md(status="dang-lam"))
        repo.task("T001-a.md", task_md(issue=3, status="xong"))
        repo.task("T002-b.md", task_md("T002", "B", issue=4, status="inbox"))
        repo.task("T003-c.md", "---\nid: T003\ntitle: C\nstream: S1\nstatus: inbox\nwait: []\n---\n")
        return repo.load()

    def test_changes_only_where_labels_differ(self):
        rm = self.build()
        labels = {2: ["epic", "tt:dang-lam"], 3: ["tt:dang-lam", "phase-1"], 4: ["tt:inbox"]}
        changes = roadmap.plan_sync(rm, labels)
        self.assertEqual([(c.issue, c.add, c.remove) for c in changes], [(3, "tt:xong", ["tt:dang-lam"])])

    def test_missing_status_label_is_added(self):
        rm = self.build()
        labels = {2: ["epic"], 3: ["tt:xong"], 4: ["tt:inbox"]}
        changes = roadmap.plan_sync(rm, labels)
        self.assertEqual([(c.issue, c.add, c.remove) for c in changes], [(2, "tt:dang-lam", [])])

    def test_multiple_status_labels_collapse_to_one(self):
        rm = self.build()
        labels = {2: ["tt:dang-lam"], 3: ["tt:xong", "tt:ready"], 4: ["tt:inbox"]}
        changes = roadmap.plan_sync(rm, labels)
        self.assertEqual([(c.issue, c.add, c.remove) for c in changes], [(3, "tt:xong", ["tt:ready"])])

    def test_items_without_issue_are_skipped(self):
        rm = self.build()
        labels = {2: ["tt:dang-lam"], 3: ["tt:xong"], 4: ["tt:inbox"]}
        self.assertEqual(roadmap.plan_sync(rm, labels), [])


if __name__ == "__main__":
    unittest.main()
