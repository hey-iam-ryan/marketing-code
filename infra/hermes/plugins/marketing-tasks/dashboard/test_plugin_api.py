"""Test cho API chỉ đọc của plugin Tasks (T083).

Chạy:
    python3 -m unittest discover -s infra/hermes/plugins/marketing-tasks/dashboard -p 'test_*.py'
"""
from __future__ import annotations

import importlib.util
import os
import pathlib
import shutil
import tempfile
import unittest
from unittest import mock

import plugin_api

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover - chỉ máy không cài FastAPI
    FastAPI = None
    TestClient = None

DASHBOARD_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = DASHBOARD_DIR.parents[3].parent
FIXTURES = DASHBOARD_DIR / "fixtures"


def load_roadmap():
    spec = importlib.util.spec_from_file_location("roadmap_under_test", REPO_ROOT / "scripts" / "roadmap.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FixtureCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tasks = pathlib.Path(tmp.name) / "tasks"
        self.streams = pathlib.Path(tmp.name) / "streams"
        shutil.copytree(FIXTURES / "tasks", self.tasks)
        shutil.copytree(FIXTURES / "streams", self.streams)

    def payload(self):
        return plugin_api.build_tasks_payload(str(self.tasks), str(self.streams))

    def by_id(self, payload):
        return {task["id"]: task for task in payload["tasks"]}


class ParseTest(unittest.TestCase):
    def test_statuses_and_keys_match_roadmap(self):
        roadmap = load_roadmap()
        self.assertEqual(plugin_api.STATUSES, roadmap.STATUSES)
        self.assertEqual(plugin_api.TASK_KEYS, roadmap.TASK_KEYS)
        self.assertEqual(plugin_api.STREAM_KEYS, roadmap.STREAM_KEYS)

    def test_parse_front_matches_roadmap_on_every_real_file(self):
        roadmap = load_roadmap()
        for folder in ("tasks", "streams"):
            for path in sorted((REPO_ROOT / folder).glob("*.md")):
                text = path.read_text(encoding="utf-8")
                with self.subTest(file=path.name):
                    self.assertEqual(plugin_api.parse_front(text), roadmap.parse_front(text))

    def test_split_owner(self):
        self.assertEqual(plugin_api.split_owner("[Ryan] Làm X"), ("Ryan", "Làm X"))
        self.assertEqual(plugin_api.split_owner("Không tiền tố"), ("", "Không tiền tố"))
        self.assertEqual(plugin_api.split_owner("[Ryan]"), ("", "[Ryan]"))
        self.assertEqual(plugin_api.split_owner("POC: [x] y"), ("", "POC: [x] y"))

    def test_count_criteria_only_inside_the_section(self):
        body = (
            "## Mục tiêu\n- [x] ngoài\n\n## Tiêu chí nghiệm thu\n"
            "- [x] a\n- [ ] b\n  - [X] c lồng\n* [x] không phải gạch đầu dòng chuẩn\n"
            "\n## Ghi chú\n- [ ] ngoài\n"
        )
        self.assertEqual(plugin_api.count_criteria(body), {"done": 2, "total": 3})
        self.assertEqual(plugin_api.count_criteria("không có mục"), {"done": 0, "total": 0})


class PayloadTest(FixtureCase):
    def test_every_status_is_present_with_fields(self):
        payload = self.payload()
        self.assertEqual(payload["version"], 1)
        self.assertRegex(payload["generatedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        tasks = self.by_id(payload)
        statuses = {task["status"] for task in tasks.values()}
        self.assertEqual(statuses, set(plugin_api.STATUSES))
        self.assertEqual(
            tasks["T903"],
            {
                "id": "T903",
                "title": "In progress task",
                "owner": "Ryan",
                "stream": "S1",
                "status": "dang-lam",
                "issue": 903,
                "criteria": {"done": 2, "total": 3},
            },
        )

    def test_task_without_prefix_has_empty_owner_and_no_issue(self):
        task = self.by_id(self.payload())["T907"]
        self.assertEqual(task["owner"], "")
        self.assertEqual(task["title"], "No owner prefix task")
        self.assertIsNone(task["issue"])

    def test_streams_are_listed(self):
        self.assertEqual(
            self.payload()["streams"],
            [
                {"id": "S1", "title": "Stream one", "status": "dang-lam"},
                {"id": "S2", "title": "Stream two", "status": "xong"},
            ],
        )

    def test_broken_file_is_skipped_and_reported_by_basename(self):
        payload = self.payload()
        self.assertNotIn("T908", self.by_id(payload))
        self.assertIn({"file": "T908-broken.md", "reason": "bad_frontmatter"}, payload["problems"])
        self.assertEqual(len(payload["tasks"]), 7)

    def test_oversize_file_is_skipped(self):
        head = '---\nid: T909\ntitle: "[Ryan] Oversize"\nstatus: ready\n---\n'
        (self.tasks / "T909-oversize.md").write_text(head + "x" * plugin_api.MAX_FILE_BYTES)
        payload = self.payload()
        self.assertNotIn("T909", self.by_id(payload))
        self.assertIn({"file": "T909-oversize.md", "reason": "too_large"}, payload["problems"])

    def test_symlink_is_skipped_even_when_target_is_valid(self):
        os.symlink("T901-inbox.md", self.tasks / "T910-link.md")
        payload = self.payload()
        self.assertIn({"file": "T910-link.md", "reason": "not_regular_file"}, payload["problems"])
        self.assertEqual(len([t for t in payload["tasks"] if t["id"] == "T901"]), 1)

    def test_validation_reasons_follow_roadmap_rules(self):
        cases = {
            "T920-keys.md": ('id: T920\ntitle: "x"\nstatus: ready\nextra: 1', "bad_keys"),
            "T921-status.md": ('id: T921\ntitle: "x"\nstatus: nope', "bad_status"),
            "T922-issue.md": ('id: T922\ntitle: "x"\nstatus: ready\nissue: abc', "bad_issue"),
            "T923-id.md": ('id: X1\ntitle: "x"\nstatus: ready', "bad_id"),
            "T924-title.md": ('id: T924\ntitle: ""\nstatus: ready', "missing_title"),
            "T925-dup.md": ('id: T901\ntitle: "dup"\nstatus: ready', "duplicate_id"),
        }
        for name, (front, _) in cases.items():
            (self.tasks / name).write_text(f"---\n{front}\n---\nbody\n")
        (self.tasks / "T926-bytes.md").write_bytes(b"---\nid: T926\n\xff\xfe\n---\n")
        problems = self.payload()["problems"]
        for name, (_, reason) in cases.items():
            with self.subTest(file=name):
                self.assertIn({"file": name, "reason": reason}, problems)
        self.assertIn({"file": "T926-bytes.md", "reason": "bad_encoding"}, problems)

    def test_non_matching_names_are_ignored(self):
        (self.tasks / "README.md").write_text("# nope")
        (self.tasks / "notes.txt").write_text("nope")
        self.assertEqual(len(self.payload()["tasks"]), 7)

    def test_too_many_files_is_capped_and_reported(self):
        with mock.patch.object(plugin_api, "MAX_FILES", 3):
            payload = self.payload()
        self.assertEqual(len(payload["tasks"]), 3)
        self.assertIn({"file": "tasks", "reason": "too_many_files"}, payload["problems"])

    def test_missing_directories_give_empty_lists_and_fixed_codes(self):
        payload = plugin_api.build_tasks_payload("/nonexistent/x/tasks", "/nonexistent/x/streams")
        self.assertEqual(payload["tasks"], [])
        self.assertEqual(payload["streams"], [])
        self.assertEqual(
            payload["problems"],
            [{"file": "tasks", "reason": "missing"}, {"file": "streams", "reason": "missing"}],
        )
        self.assertNotIn("nonexistent", repr(payload))

    def test_payload_exposes_no_body_text_or_paths(self):
        text = repr(self.payload())
        self.assertNotIn("không tính", text)
        self.assertNotIn(str(self.tasks), text)

    def test_env_overrides_directories(self):
        with mock.patch.dict(os.environ, {"TASKS_DIR": "/a", "STREAMS_DIR": "/b"}):
            self.assertEqual((plugin_api.tasks_dir(), plugin_api.streams_dir()), ("/a", "/b"))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(plugin_api.tasks_dir(), "/opt/repo/tasks")
            self.assertEqual(plugin_api.streams_dir(), "/opt/repo/streams")


class RealRepoTest(unittest.TestCase):
    def test_totals_match_roadmap_check_semantics(self):
        roadmap = load_roadmap()
        payload = plugin_api.build_tasks_payload(str(REPO_ROOT / "tasks"), str(REPO_ROOT / "streams"))
        self.assertEqual(payload["problems"], [])
        self.assertEqual(len(payload["tasks"]), len(list((REPO_ROOT / "tasks").glob("T*.md"))))
        loaded = roadmap.load(REPO_ROOT)
        self.assertEqual(len(payload["tasks"]), len(loaded.tasks))
        self.assertEqual(len(payload["streams"]), len(loaded.streams))
        self.assertEqual(
            sorted((t["id"], t["status"]) for t in payload["tasks"]),
            sorted((t.id, t.status) for t in loaded.tasks),
        )


@unittest.skipUnless(FastAPI is not None, "FastAPI chưa được cài")
class RouteTest(FixtureCase):
    def client(self):
        app = FastAPI()
        app.include_router(plugin_api.router, prefix="/api/plugins/marketing-tasks")
        return TestClient(app)

    def test_get_tasks_returns_payload(self):
        with mock.patch.dict(os.environ, {"TASKS_DIR": str(self.tasks), "STREAMS_DIR": str(self.streams)}):
            response = self.client().get("/api/plugins/marketing-tasks/tasks")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["tasks"]), 7)

    def test_only_get_is_routed(self):
        client = self.client()
        for method in ("post", "put", "patch", "delete"):
            with self.subTest(method=method):
                self.assertEqual(getattr(client, method)("/api/plugins/marketing-tasks/tasks").status_code, 405)


if __name__ == "__main__":
    unittest.main()
