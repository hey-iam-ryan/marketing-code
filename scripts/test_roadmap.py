"""Kiểm thử scripts/roadmap.py: nạp streams/ + tasks/, kiểm tra, render và kế hoạch đồng bộ label.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
import contextlib
import io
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


class ContentOverlapCheck(unittest.TestCase):
    def test_task_pointing_to_a_content_card_is_reported(self):
        repo = Repo(self)
        repo.stream("S1-phase-1.md", stream_md())
        repo.task("T001-a.md", task_md(issue=4))
        doc = repo.root / "roadmap.md"
        doc.write_text(roadmap.render(repo.load()), encoding="utf-8")
        self.assertEqual(roadmap.check(repo.root, doc, {4: [roadmap.CONTENT_LABEL]}), [
            "tasks/T001-a.md: Issue #4 có label loai:noi-dung (thẻ nội dung),"
            " không được dùng cho việc dev"
        ])
        self.assertEqual(roadmap.check(repo.root, doc, {4: ["tt:ready"]}), [])


class LabelsJson(unittest.TestCase):
    def test_parses_gh_issue_list_output(self):
        raw = [
            {"number": 4, "labels": [{"name": roadmap.CONTENT_LABEL}, {"name": "tt:ready"}]},
            {"number": 5, "labels": []},
        ]
        self.assertEqual(roadmap.parse_labels_json(raw), {
            4: [roadmap.CONTENT_LABEL, "tt:ready"],
            5: [],
        })

    def test_rejects_shapes_gh_does_not_output(self):
        for raw in ({4: [roadmap.CONTENT_LABEL]}, [{"labels": []}], [{"number": 4, "labels": ["x"]}]):
            with self.assertRaises(ValueError):
                roadmap.parse_labels_json(raw)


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

    def test_content_label_issues_are_skipped(self):
        rm = self.build()
        labels = {
            2: ["tt:dang-lam"],
            3: ["tt:xong", roadmap.CONTENT_LABEL],
            4: ["tt:inbox"],
        }
        self.assertEqual(roadmap.plan_sync(rm, labels), [])

    def test_items_without_issue_are_skipped(self):
        rm = self.build()
        labels = {2: ["tt:dang-lam"], 3: ["tt:xong"], 4: ["tt:inbox"]}
        self.assertEqual(roadmap.plan_sync(rm, labels), [])


class FakeGh:
    """gh giả: lưu Issue trong bộ nhớ, ghi lại mọi lệnh."""

    def __init__(self, issues=None, next_number=100):
        self.issues = issues or {}  # số -> dict(state, stateReason, labels, body, title)
        self.next = next_number
        self.calls = []

    def __call__(self, args, stdin=None):
        import json
        self.calls.append(args)
        if args[:2] == ["issue", "view"]:
            n = int(args[2])
            if n not in self.issues:
                raise roadmap.GhError(f"issue {n} not found")
            i = self.issues[n]
            return json.dumps({"state": i.get("state", "OPEN"), "stateReason": i.get("stateReason", ""),
                               "labels": [{"name": x} for x in i.get("labels", [])],
                               "title": i.get("title", ""), "body": i.get("body", "")})
        if args[:2] == ["issue", "edit"]:
            i = self.issues[int(args[2])]
            if "--title" in args:
                i["title"] = args[args.index("--title") + 1]
            if "--body-file" in args:
                i["body"] = stdin
            if "--add-label" in args:
                i["labels"] = [*i.get("labels", []), args[args.index("--add-label") + 1]]
            if "--remove-label" in args:
                drop = args[args.index("--remove-label") + 1].split(",")
                i["labels"] = [x for x in i["labels"] if x not in drop]
            return ""
        if args[:2] == ["issue", "list"]:
            return json.dumps([
                {
                    "number": n,
                    "body": i.get("body", ""),
                    "labels": [{"name": x} for x in i.get("labels", [])],
                }
                for n, i in self.issues.items()
            ])
        if args[:2] == ["issue", "create"]:
            n = self.next
            self.next += 1
            labels = [args[k + 1] for k, a in enumerate(args) if a == "--label"]
            title = args[args.index("--title") + 1]
            self.issues[n] = {"title": title, "body": stdin or "", "labels": labels}
            return f"https://github.com/o/r/issues/{n}\n"
        return ""


class SetFrontField(unittest.TestCase):
    def test_replaces_existing_field_and_keeps_rest_identical(self):
        text = task_md()
        out = roadmap.set_front_field(text, "status", "xong")
        self.assertEqual(out, text.replace("status: inbox", "status: xong"))

    def test_inserts_missing_issue_before_status(self):
        text = "---\nid: T001\ntitle: A\nstream: S1\nstatus: inbox\nwait: []\n---\nThân\n"
        out = roadmap.set_front_field(text, "issue", "7", before="status")
        self.assertEqual(out, "---\nid: T001\ntitle: A\nstream: S1\nissue: 7\nstatus: inbox\nwait: []\n---\nThân\n")

    def test_does_not_touch_body_that_looks_like_a_field(self):
        text = task_md().replace("Chi tiết.", "status: giả trong thân")
        out = roadmap.set_front_field(text, "status", "xong")
        self.assertIn("status: giả trong thân", out)
        self.assertIn("status: xong\n", out)


class PlanPull(unittest.TestCase):
    def rm(self, status="dang-lam"):
        repo = Repo(self)
        repo.stream("S1-phase-1.md", stream_md())
        repo.task("T001-a.md", task_md(issue=3, status=status))
        return repo.load()

    def test_closed_as_completed_becomes_done(self):
        pull, warns = roadmap.plan_pull(self.rm(), 3, "CLOSED", "COMPLETED", ["tt:dang-lam"])
        self.assertEqual((pull.item_id, pull.old, pull.new), ("T001", "dang-lam", "xong"))
        self.assertEqual(warns, [])

    def test_closed_not_planned_only_warns(self):
        pull, warns = roadmap.plan_pull(self.rm(), 3, "CLOSED", "NOT_PLANNED", ["tt:dang-lam"])
        self.assertIsNone(pull)
        self.assertTrue(any("NOT_PLANNED" in w for w in warns))

    def test_open_with_new_status_label_is_pulled(self):
        pull, _ = roadmap.plan_pull(self.rm(), 3, "OPEN", "", ["tt:cho-duyet", "phase-1"])
        self.assertEqual(pull.new, "cho-duyet")

    def test_open_with_same_label_is_noop(self):
        self.assertEqual(roadmap.plan_pull(self.rm(), 3, "OPEN", "", ["tt:dang-lam"]), (None, []))

    def test_open_without_or_with_many_status_labels_warns(self):
        for labels in ([], ["tt:xong", "tt:ready"]):
            pull, warns = roadmap.plan_pull(self.rm(), 3, "OPEN", "", labels)
            self.assertIsNone(pull)
            self.assertEqual(len(warns), 1)

    def test_unknown_issue_warns(self):
        pull, warns = roadmap.plan_pull(self.rm(), 99, "CLOSED", "COMPLETED", [])
        self.assertIsNone(pull)
        self.assertTrue(any("#99" in w for w in warns))

    def test_already_done_closed_issue_is_noop(self):
        self.assertEqual(roadmap.plan_pull(self.rm("xong"), 3, "CLOSED", "COMPLETED", ["tt:xong"]), (None, []))


class PullCommand(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.repo.stream("S1-phase-1.md", stream_md())
        self.repo.task("T001-a.md", task_md(issue=3, status="dang-lam"))
        self.doc = self.repo.root / "roadmap.md"
        self.doc.write_text(roadmap.render(self.repo.load()), encoding="utf-8")

    def test_apply_updates_file_and_roadmap(self):
        gh = FakeGh({3: {"state": "CLOSED", "stateReason": "COMPLETED", "labels": ["tt:dang-lam"]}})
        self.assertEqual(roadmap.pull(self.repo.root, self.doc, 3, True, gh), 0)
        self.assertIn("status: xong", (self.repo.root / "tasks" / "T001-a.md").read_text(encoding="utf-8"))
        self.assertEqual(roadmap.check(self.repo.root, self.doc), [])

    def test_apply_writes_pr_title_file_when_requested(self):
        import os
        title_file = self.repo.root / "pr-title.txt"
        gh = FakeGh({3: {"state": "CLOSED", "stateReason": "COMPLETED", "labels": []}})
        os.environ["ROADMAP_PR_TITLE_FILE"] = str(title_file)
        self.addCleanup(os.environ.pop, "ROADMAP_PR_TITLE_FILE", None)
        self.assertEqual(roadmap.pull(self.repo.root, self.doc, 3, True, gh), 0)
        self.assertEqual(title_file.read_text(encoding="utf-8").strip(), "chore(roadmap): T001 to xong from issue #3")

    def test_dry_run_changes_nothing(self):
        before = (self.repo.root / "tasks" / "T001-a.md").read_text(encoding="utf-8")
        gh = FakeGh({3: {"state": "CLOSED", "stateReason": "COMPLETED", "labels": []}})
        self.assertEqual(roadmap.pull(self.repo.root, self.doc, 3, False, gh), 0)
        self.assertEqual((self.repo.root / "tasks" / "T001-a.md").read_text(encoding="utf-8"), before)

    def test_pull_that_breaks_validation_is_rolled_back(self):
        # T002 chờ T001; kéo T001 về inbox khiến T002 (dang-lam) vi phạm quy tắc chờ.
        self.repo.task("T002-b.md", task_md("T002", "B", issue=4, status="dang-lam", wait="[T001]"))
        self.repo.task("T001-a.md", task_md(issue=3, status="xong"))
        self.doc.write_text(roadmap.render(self.repo.load()), encoding="utf-8")
        before = (self.repo.root / "tasks" / "T001-a.md").read_text(encoding="utf-8")
        gh = FakeGh({3: {"state": "OPEN", "labels": ["tt:inbox"]}})
        self.assertEqual(roadmap.pull(self.repo.root, self.doc, 3, True, gh), 1)
        self.assertEqual((self.repo.root / "tasks" / "T001-a.md").read_text(encoding="utf-8"), before)

    def test_gh_failure_returns_error(self):
        self.assertEqual(roadmap.pull(self.repo.root, self.doc, 3, True, FakeGh({})), 1)


class CreateIssues(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.repo.stream("S2-phase-2.md", stream_md("S2", "Phase 2", issue=8, phase=2))
        self.repo.stream("S9-new.md", "---\nid: S9\ntitle: Luồng mới\nphase: 3\nstatus: inbox\n---\nMục tiêu mới.\n")
        self.repo.task("T001-a.md", "---\nid: T001\ntitle: Việc A\nstream: S9\nstatus: xong\nwait: []\n---\nChi tiết A.\n")
        self.repo.task("T002-b.md", "---\nid: T002\ntitle: Việc B\nstream: S9\nstatus: ready\nwait: [T001]\n---\nChi tiết B.\n")
        self.repo.task("T003-c.md", task_md("T003", "Đã có", stream="S2", issue=3))
        self.doc = self.repo.root / "roadmap.md"

    def read(self, name):
        return (self.repo.root / "tasks" / name).read_text(encoding="utf-8")

    def test_creates_streams_first_then_tasks_in_dependency_order_and_writes_numbers(self):
        gh = FakeGh()
        self.assertEqual(roadmap.create_issues(self.repo.root, self.doc, True, gh), 0)
        titles = [i["title"] for _, i in sorted(gh.issues.items())]
        self.assertEqual(titles, ["Luồng mới", "Việc A", "Việc B"])
        self.assertIn("issue: 100\n", (self.repo.root / "streams" / "S9-new.md").read_text(encoding="utf-8"))
        self.assertIn("issue: 101\n", self.read("T001-a.md"))
        self.assertIn("issue: 102\n", self.read("T002-b.md"))
        self.assertEqual(roadmap.check(self.repo.root, self.doc), [])

    def test_bodies_labels_and_markers(self):
        gh = FakeGh()
        roadmap.create_issues(self.repo.root, self.doc, True, gh)
        stream, a, b = gh.issues[100], gh.issues[101], gh.issues[102]
        self.assertEqual(sorted(stream["labels"]), ["epic", "phase-3", "tt:inbox"])
        self.assertEqual(sorted(b["labels"]), ["phase-3", "tt:ready"])
        self.assertIn("<!-- roadmap-id: T002 -->", b["body"])
        self.assertIn("**Epic:** #100", b["body"])
        self.assertIn("**Chờ:** #101", b["body"])
        self.assertIn("Chi tiết B.", b["body"])

    def test_dry_run_creates_nothing(self):
        gh = FakeGh()
        self.assertEqual(roadmap.create_issues(self.repo.root, self.doc, False, gh), 0)
        self.assertEqual(gh.issues, {})
        self.assertNotIn("issue:", self.read("T001-a.md"))

    def test_content_card_marker_is_not_adopted(self):
        gh = FakeGh(
            {
                55: {
                    "body": "<!-- roadmap-id: T001 -->\nThẻ nội dung",
                    "labels": [roadmap.CONTENT_LABEL],
                }
            },
            next_number=100,
        )
        roadmap.create_issues(self.repo.root, self.doc, True, gh)
        self.assertIn("issue: 101\n", self.read("T001-a.md"))
        self.assertEqual(gh.issues[55]["labels"], [roadmap.CONTENT_LABEL])

    def test_existing_marker_is_adopted_not_duplicated(self):
        gh = FakeGh({55: {"body": "<!-- roadmap-id: T001 -->\nĐã tạo trước đó", "labels": []}}, next_number=100)
        roadmap.create_issues(self.repo.root, self.doc, True, gh)
        self.assertIn("issue: 55\n", self.read("T001-a.md"))
        self.assertEqual(len([c for c in gh.calls if c[:2] == ["issue", "create"]]), 2)  # S9 và T002

    def test_second_run_is_idempotent(self):
        gh = FakeGh()
        roadmap.create_issues(self.repo.root, self.doc, True, gh)
        before = len(gh.issues)
        roadmap.create_issues(self.repo.root, self.doc, True, gh)
        self.assertEqual(len(gh.issues), before)


class IssueBlock(unittest.TestCase):
    def build(self, body="Chi tiết."):
        repo = Repo(self)
        repo.stream("S1-phase-1.md", stream_md())
        repo.task("T001-a.md", task_md(issue=3, status="xong").replace("Chi tiết.", body))
        repo.task("T002-b.md", task_md("T002", "B", issue=4, wait="[T001]"))
        return repo.load()

    def test_task_block_has_metadata_and_body(self):
        rm = self.build()
        block = roadmap.issue_block(rm.tasks[1], rm)
        self.assertTrue(block.startswith("<!-- roadmap-id: T002 -->"))
        self.assertTrue(block.endswith(roadmap.BLOCK_END))
        self.assertIn("**Epic:** #2", block)
        self.assertIn("**Chờ:** #3", block)
        self.assertIn(roadmap.BODY_SEP + "\nChi tiết.", block)

    def test_stream_block_lists_tasks_with_status(self):
        rm = self.build()
        block = roadmap.issue_block(rm.streams[0], rm)
        self.assertIn("1/2 task xong", block)
        self.assertIn("- T001 — Việc A — `xong` — #3", block)

    def test_body_pointing_back_to_own_issue_is_not_copied(self):
        rm = self.build("Chi tiết, checklist và thảo luận: Issue #3.")
        self.assertNotIn(roadmap.BODY_SEP, roadmap.issue_block(rm.tasks[0], rm))

    def test_merge_prepends_block_and_keeps_existing_text(self):
        out = roadmap.merge_issue_body("- [ ] checklist tay\r\n", "<!-- roadmap-id: T001 -->\nX\n" + roadmap.BLOCK_END)
        self.assertTrue(out.startswith("<!-- roadmap-id: T001 -->"))
        self.assertTrue(out.endswith("- [ ] checklist tay\n"))

    def test_merge_replaces_only_the_block(self):
        old = "Trước\n<!-- roadmap-id: T001 -->\ncũ\n" + roadmap.BLOCK_END + "\n\nSau"
        out = roadmap.merge_issue_body(old, "<!-- roadmap-id: T001 -->\nmới\n" + roadmap.BLOCK_END)
        self.assertEqual(out, "Trước\n<!-- roadmap-id: T001 -->\nmới\n" + roadmap.BLOCK_END + "\n\nSau\n")

    def test_block_body_round_trip(self):
        rm = self.build("Dòng 1\n\nDòng 2")
        body = roadmap.merge_issue_body("ghi chú", roadmap.issue_block(rm.tasks[0], rm))
        self.assertEqual(roadmap.block_body(body), "Dòng 1\n\nDòng 2")
        self.assertIsNone(roadmap.block_body("không có khối"))


class SyncContent(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.repo.stream("S1-phase-1.md", stream_md())
        self.repo.task("T001-a.md", task_md(issue=3, status="dang-lam"))
        self.gh = FakeGh({2: {"title": "Phase 1", "labels": ["tt:dang-lam"]},
                          3: {"title": "Tên cũ", "body": "- [ ] việc tay", "labels": ["tt:dang-lam"]}})

    def test_apply_updates_title_and_block_then_is_idempotent(self):
        self.assertEqual(roadmap.sync(self.repo.load(), True, self.gh), 0)
        issue = self.gh.issues[3]
        self.assertEqual(issue["title"], "Việc A")
        self.assertIn("Chi tiết.", issue["body"])
        self.assertTrue(issue["body"].rstrip().endswith("- [ ] việc tay"))
        edits = len([c for c in self.gh.calls if c[:2] == ["issue", "edit"]])
        roadmap.sync(self.repo.load(), True, self.gh)
        self.assertEqual(len([c for c in self.gh.calls if c[:2] == ["issue", "edit"]]), edits)

    def test_dry_run_edits_nothing(self):
        roadmap.sync(self.repo.load(), False, self.gh)
        self.assertEqual([c for c in self.gh.calls if c[:2] == ["issue", "edit"]], [])

    def test_content_cards_are_never_edited(self):
        self.gh.issues[3]["labels"] = [roadmap.CONTENT_LABEL, "tt:inbox"]
        self.assertEqual(roadmap.sync(self.repo.load(), True, self.gh), 0)
        self.assertEqual(self.gh.issues[3]["title"], "Tên cũ")
        self.assertIn("- [ ] việc tay", self.gh.issues[3]["body"])
        self.assertEqual(self.gh.issues[3]["labels"], [roadmap.CONTENT_LABEL, "tt:inbox"])
        edits = [c for c in self.gh.calls if c[:2] == ["issue", "edit"]]
        self.assertEqual([c for c in edits if c[2] == "3"], [])

    def test_only_limits_content_but_not_labels(self):
        self.gh.issues[3]["labels"] = ["tt:inbox"]
        roadmap.sync(self.repo.load(), True, self.gh, only={"S1"})
        self.assertEqual(self.gh.issues[3]["title"], "Tên cũ")
        self.assertEqual(self.gh.issues[3]["labels"], ["tt:dang-lam"])

    def test_changed_scope_adds_parent_stream_and_dependents(self):
        self.repo.task("T002-b.md", task_md("T002", "B", issue=4, wait="[T001]"))
        rm = self.repo.load()
        self.assertEqual(roadmap.changed_scope(rm, ["tasks/T001-a.md"]), {"T001", "S1", "T002"})
        self.assertIsNone(roadmap.changed_scope(rm, ["tasks/T999-da-xoa.md"]))


class PullContent(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.repo.stream("S1-phase-1.md", stream_md())
        self.repo.task("T001-a.md", task_md(issue=3, status="dang-lam"))
        self.doc = self.repo.root / "roadmap.md"
        self.doc.write_text(roadmap.render(self.repo.load()), encoding="utf-8")
        rm = self.repo.load()
        block = roadmap.issue_block(rm.tasks[0], rm).replace("Chi tiết.", "Mô tả sửa trên Issue")
        self.gh = FakeGh({3: {"title": 'Việc "A" mới', "body": block + "\n\nngoài khối", "labels": ["tt:xong"]}})

    def read(self):
        return (self.repo.root / "tasks" / "T001-a.md").read_text(encoding="utf-8")

    def test_title_and_body_are_pulled_but_status_is_not(self):
        code = roadmap.pull(self.repo.root, self.doc, 3, True, self.gh, fields=("title", "body"))
        self.assertEqual(code, 0)
        item = self.repo.load().tasks[0]
        self.assertEqual((item.title, item.body, item.status), ('Việc "A" mới', "Mô tả sửa trên Issue\n", "dang-lam"))
        self.assertEqual(roadmap.check(self.repo.root, self.doc), [])

    def test_only_requested_fields_are_pulled(self):
        roadmap.pull(self.repo.root, self.doc, 3, True, self.gh, fields=("title",))
        self.assertIn("Chi tiết.", self.read())

    def test_content_card_is_skipped_with_a_note_and_exit_zero(self):
        self.gh.issues[3]["labels"] = [roadmap.CONTENT_LABEL, "tt:ready"]
        self.gh.issues[3]["state"] = "CLOSED"
        self.gh.issues[3]["stateReason"] = "COMPLETED"
        before = self.read()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(
                roadmap.pull(self.repo.root, self.doc, 3, True, self.gh), 0
            )
        self.assertIn("thẻ nội dung", out.getvalue())
        self.assertNotIn("::error", out.getvalue())
        self.assertEqual(self.read(), before)
        self.assertEqual(
            [c for c in self.gh.calls if c[:2] == ["issue", "edit"]], []
        )

    def test_issue_without_body_section_keeps_file_body(self):
        self.gh.issues[3]["body"] = "đã xóa khối"
        self.assertEqual(roadmap.pull(self.repo.root, self.doc, 3, True, self.gh, fields=("body",)), 0)
        self.assertIn("Chi tiết.", self.read())

    def test_pr_title_has_digest_for_content(self):
        import os
        title_file = self.repo.root / "pr-title.txt"
        os.environ["ROADMAP_PR_TITLE_FILE"] = str(title_file)
        self.addCleanup(os.environ.pop, "ROADMAP_PR_TITLE_FILE", None)
        roadmap.pull(self.repo.root, self.doc, 3, True, self.gh, fields=("title", "body"))
        title = title_file.read_text(encoding="utf-8").strip()
        self.assertRegex(title, r"^chore\(roadmap\): sync T001 body\+title from issue #3 \([0-9a-f]{7}\)$")
        self.assertLessEqual(len(title), 72)


if __name__ == "__main__":
    unittest.main()
