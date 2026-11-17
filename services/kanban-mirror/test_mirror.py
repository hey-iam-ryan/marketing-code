"""Kiểm thử service phản chiếu Kanban với CLI ``hermes`` giả (không mạng).

Chạy: python3 -m unittest discover -s services/kanban-mirror -p 'test_*.py'
"""

import json
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import mirror  # noqa: E402

NOW = 1_800_000_000.0
CONTENT_ID = "vn-0001"

FAKE_CLI = r'''#!/usr/bin/env python3
import json
import os
import sys

log_path = os.environ["FAKE_HERMES_LOG"]
state_path = os.environ["FAKE_HERMES_STATE"]
fail_path = os.environ["FAKE_HERMES_FAIL"]
argv = sys.argv[1:]
with open(log_path, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(argv, ensure_ascii=False) + "\n")

try:
    with open(state_path, encoding="utf-8") as handle:
        state = json.load(handle)
except Exception:
    state = {"board": False, "tasks": {}, "next": 1}


def save():
    with open(state_path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False)


tail = argv[3:] if len(argv) > 3 and argv[1] == "--board" else argv[1:]
verb = tail[0] if tail else ""


def take_failure(name):
    try:
        with open(fail_path, encoding="utf-8") as handle:
            fails = json.load(handle)
    except Exception:
        return False
    if fails.get(name, 0) <= 0:
        return False
    fails[name] -= 1
    with open(fail_path, "w", encoding="utf-8") as handle:
        json.dump(fails, handle)
    return True


if take_failure(verb):
    print("forced failure", file=sys.stderr)
    sys.exit(1)

if verb == "boards":
    action = tail[1] if len(tail) > 1 else "list"
    if action == "list":
        boards = [] if not state.get("board") else [
            {"slug": "phong-marketing", "name": "Phòng Marketing"}
        ]
        print(json.dumps(boards, ensure_ascii=False))
        sys.exit(0)
    if action == "create":
        state["board"] = True
        save()
        print("Created board")
        sys.exit(0)
    print("unsupported boards action", file=sys.stderr)
    sys.exit(2)

if verb == "create":
    options = {}
    triage = False
    index = 1
    positional = []
    while index < len(tail):
        item = tail[index]
        if item == "--triage":
            triage = True
            index += 1
        elif item in ("--json",):
            index += 1
        elif item.startswith("--"):
            options[item] = tail[index + 1]
            index += 2
        else:
            positional.append(item)
            index += 1
    key = options.get("--idempotency-key")
    existing = None
    for tid, task in state["tasks"].items():
        if task.get("idempotency") == key and task.get("status") != "archived":
            existing = tid
            break
    if existing is not None:
        task = state["tasks"][existing]
        print(json.dumps({"id": existing, "status": task["status"],
                          "title": task.get("title")}, ensure_ascii=False))
        sys.exit(0)
    tid = "t_%d" % state["next"]
    state["next"] += 1
    status = "triage" if triage else options.get("--initial-status", "running")
    state["tasks"][tid] = {
        "id": tid,
        "status": status,
        "idempotency": key,
        "assignee": options.get("--assignee"),
        "title": positional[-1] if positional else "",
        "body": options.get("--body", ""),
        "comments": [],
    }
    save()
    print(json.dumps({"id": tid, "status": status,
                      "title": state["tasks"][tid]["title"]}, ensure_ascii=False))
    sys.exit(0)

if verb == "edit":
    options = {}
    index = 1
    positional = []
    while index < len(tail):
        item = tail[index]
        if item.startswith("--"):
            options[item] = tail[index + 1]
            index += 2
        else:
            positional.append(item)
            index += 1
    tid = positional[-1]
    task = state["tasks"].get(tid)
    if task is None:
        sys.exit(1)
    if "--title" in options:
        task["title"] = options["--title"]
    if "--body" in options:
        task["body"] = options["--body"]
    save()
    print("Edited %s" % tid)
    sys.exit(0)

if verb == "assign":
    tid = tail[1]
    task = state["tasks"].get(tid)
    if task is None:
        sys.exit(1)
    task["assignee"] = tail[2]
    save()
    print("Assigned %s" % tid)
    sys.exit(0)

if verb == "comment":
    options = {}
    index = 1
    positional = []
    while index < len(tail):
        item = tail[index]
        if item.startswith("--"):
            options[item] = tail[index + 1]
            index += 2
        else:
            positional.append(item)
            index += 1
    tid = positional[0]
    task = state["tasks"].get(tid)
    if task is None:
        sys.exit(1)
    task["comments"].append({
        "author": options.get("--author"),
        "max_len": options.get("--max-len"),
        "text": positional[1] if len(positional) > 1 else "",
    })
    save()
    print("Comment added to %s" % tid)
    sys.exit(0)

if verb == "request-review":
    tid = tail[-1]
    task = state["tasks"].get(tid)
    if task is None or task["status"] != "running":
        print("cannot request review", file=sys.stderr)
        sys.exit(1)
    task["status"] = "review"
    save()
    print("Requested review for %s" % tid)
    sys.exit(0)

if verb == "block":
    tid = tail[3]
    task = state["tasks"].get(tid)
    if task is None:
        sys.exit(1)
    if task["status"] == "running":
        task["status"] = "blocked"
        save()
        print("Blocked %s" % tid)
        sys.exit(0)
    if task["status"] == "blocked":
        print("classified %s" % tid)
        sys.exit(0)
    print("cannot block", file=sys.stderr)
    sys.exit(1)

if verb == "complete":
    tid = tail[-1]
    task = state["tasks"].get(tid)
    if task is None or task["status"] not in ("running", "review", "blocked"):
        print("cannot complete", file=sys.stderr)
        sys.exit(1)
    task["status"] = "done"
    save()
    print("Completed %s" % tid)
    sys.exit(0)

if verb == "archive":
    tid = tail[-1]
    task = state["tasks"].get(tid)
    if task is None:
        sys.exit(1)
    task["status"] = "archived"
    save()
    print("Archived %s" % tid)
    sys.exit(0)

if verb == "show":
    tid = tail[-1] if tail[-1].startswith("t_") else tail[1]
    task = state["tasks"].get(tid)
    if task is None:
        sys.exit(1)
    print(json.dumps({"task": task}, ensure_ascii=False))
    sys.exit(0)

print("unsupported verb %r" % verb, file=sys.stderr)
sys.exit(2)
'''


def event(event_id, to_state, *, from_state=None, at=NOW, note=None, seconds=None):
    return {
        "id": event_id,
        "at": at,
        "from": from_state,
        "to": to_state,
        "note": note,
        "seconds": seconds,
    }


def job(
    *,
    content_id=CONTENT_ID,
    state="new",
    card_number=7,
    title="Vì sao Einstein nổi tiếng",
    events=None,
    **overrides,
):
    data = {
        "content_id": content_id,
        "card_number": card_number,
        "title": title,
        "state": state,
        "active": state not in ("queued", "rejected"),
        "stopped": False,
        "step_attempts": 0,
        "last_error": None,
        "updated_at": NOW,
        "brand_guard": None,
        "approvals": [],
        "publish_link": None,
        "events": events
        or [event(1, "new", note="tạo job")],
    }
    data.update(overrides)
    return data


class MirrorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        hermes = self.bin / "hermes"
        hermes.write_text(FAKE_CLI, encoding="utf-8")
        hermes.chmod(hermes.stat().st_mode | stat.S_IXUSR)
        self.log = self.root / "commands.jsonl"
        self.fake_state = self.root / "cli-state.json"
        self.fail = self.root / "fail.json"
        self.fail.write_text("{}", encoding="utf-8")
        self.feed = self.root / "activity.json"
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = mock.patch.dict(
            "os.environ",
            {
                "PATH": f"{self.bin}:{pathlib.Path('/usr/bin')}:"
                f"{pathlib.Path('/bin')}",
                "FAKE_HERMES_LOG": str(self.log),
                "FAKE_HERMES_STATE": str(self.fake_state),
                "FAKE_HERMES_FAIL": str(self.fail),
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def settings(self, **overrides):
        values = {
            "enabled": True,
            "board": "phong-marketing",
            "interval_seconds": 30,
            "activity_file": str(self.feed),
            "hermes_home": str(self.home),
            "state_path": str(self.home / "kanban-mirror" / "state.json"),
        }
        values.update(overrides)
        return mirror.MirrorSettings(**values)

    def write_feed(self, jobs):
        self.feed.write_text(
            json.dumps(
                {
                    "version": 1,
                    "generated_at": NOW,
                    "window_seconds": 604800,
                    "truncated": False,
                    "jobs": jobs,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def commands(self):
        if not self.log.exists():
            return []
        return [
            json.loads(line)
            for line in self.log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def cli_state(self):
        return json.loads(self.fake_state.read_text(encoding="utf-8"))

    def task_for(self, content_id=CONTENT_ID):
        tasks = self.cli_state()["tasks"]
        for task in tasks.values():
            if (
                task.get("idempotency") == f"ops:{content_id}"
                and task.get("status") != "archived"
            ):
                return task
        return None

    def active_tasks(self, content_id=CONTENT_ID):
        return [
            task
            for task in self.cli_state()["tasks"].values()
            if task.get("idempotency") == f"ops:{content_id}"
            and task.get("status") != "archived"
        ]

    def verbs(self):
        result = []
        for argv in self.commands():
            tail = argv[3:] if len(argv) > 3 and argv[1] == "--board" else argv[1:]
            if tail:
                result.append(" ".join(tail[:2]) if tail[0] == "boards" else tail[0])
        return result

    def test_new_job_is_triage_and_dispatcher_stays_untouched(self):
        self.write_feed([job()])
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()

        task = self.task_for()
        self.assertIsNotNone(task)
        self.assertEqual(task["status"], "triage")
        self.assertEqual(task["assignee"], "Copywriter")
        self.assertIn("boards create", self.verbs())
        create = next(
            argv
            for argv in self.commands()
            if len(argv) > 3 and argv[1] == "--board" and argv[3] == "create"
        )
        self.assertIn("--triage", create)
        for forbidden in ("unblock", "promote", "reopen-review", "schedule"):
            self.assertNotIn(forbidden, self.verbs())
        self.assertEqual(
            [item["status"] for item in self.cli_state()["tasks"].values()],
            ["triage"],
        )

    def test_full_lifecycle_maps_columns_and_recreates_when_needed(self):
        mirror_service = mirror.KanbanMirror(self.settings())
        events = [event(1, "new", note="tạo job")]

        self.write_feed([job(state="new", events=list(events))])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "triage")

        events.append(event(2, "text_done", from_state="new", seconds=10))
        self.write_feed([job(state="text_done", events=list(events))])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "running")
        self.assertIn("archive", self.verbs())

        events.append(
            event(3, "script_review", from_state="text_done", seconds=20)
        )
        self.write_feed([job(state="script_review", events=list(events))])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "review")

        events.append(event(4, "rendering", from_state="script_review", seconds=30))
        self.write_feed([job(state="rendering", events=list(events))])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "running")

        events.append(event(5, "rendered", from_state="rendering", seconds=40))
        events.append(event(6, "packaged", from_state="rendered", seconds=50))
        events.append(
            event(7, "package_review", from_state="packaged", seconds=60)
        )
        self.write_feed([job(state="package_review", events=list(events))])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "review")

        events.append(event(8, "queued", from_state="package_review", seconds=70))
        self.write_feed([job(state="queued", events=list(events))])
        mirror_service.tick()
        final = self.task_for()
        self.assertEqual(final["status"], "done")
        self.assertEqual(len(self.active_tasks()), 1)
        self.assertEqual(len(final["comments"]), 8)
        self.assertEqual(
            [item["status"] for item in self.cli_state()["tasks"].values()].count(
                "archived"
            ),
            2,
        )
        for argv in self.commands():
            self.assertNotIn("ready", argv)
            if "unblock" in argv or "promote" in argv or "reopen-review" in argv:
                self.fail(f"lệnh nguy hiểm: {argv}")

    def test_rejected_job_is_blocked_with_capability(self):
        mirror_service = mirror.KanbanMirror(self.settings())
        events = [
            event(1, "new", note="tạo job"),
            event(
                2,
                "rejected",
                from_state="new",
                seconds=30,
                note="Giám đốc từ chối kịch bản",
            ),
        ]
        self.write_feed([job(state="rejected", events=events, last_error="bị từ chối")])

        mirror_service.tick()

        task = self.task_for()
        self.assertEqual(task["status"], "blocked")
        block = next(argv for argv in self.commands() if "block" in argv)
        self.assertIn("capability", block)

    def test_restart_repeats_no_create_edit_or_comment(self):
        events = [event(1, "new", note="tạo job")]
        events.append(event(2, "text_done", from_state="new", seconds=10))
        self.write_feed([job(state="text_done", events=events)])
        mirror.KanbanMirror(self.settings()).tick()
        before = len(self.commands())
        comments_before = len(self.task_for()["comments"])

        mirror.KanbanMirror(self.settings()).tick()

        new_commands = self.commands()[before:]
        mutating = [
            argv
            for argv in new_commands
            if any(
                verb in argv
                for verb in ("create", "edit", "comment", "assign", "archive")
            )
        ]
        self.assertEqual(mutating, [])
        self.assertEqual(len(self.task_for()["comments"]), comments_before)
        self.assertEqual(len(self.active_tasks()), 1)

    def test_comment_is_deduplicated_and_sanitized(self):
        note = (
            "xem https://example.test/bai tại /srv/ops/secret.db"
            " chat -1001234567890 token=abcdefghijklmnopqrstuvwxyz0123456789"
        )
        self.write_feed([job(events=[event(1, "new", note=note)])])
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()
        mirror_service.tick()

        task = self.task_for()
        self.assertEqual(len(task["comments"]), 1)
        comment = task["comments"][0]
        self.assertEqual(comment["author"], "Copywriter")
        self.assertEqual(comment["max_len"], str(mirror.MAX_COMMENT_CHARS))
        self.assertIn("[url]", comment["text"])
        self.assertIn("[path]", comment["text"])
        self.assertIn("[chat]", comment["text"])
        self.assertIn("[token]", comment["text"])
        self.assertNotIn("https://", comment["text"])
        self.assertNotIn("/srv/", comment["text"])
        self.assertLessEqual(len(comment["text"]), mirror.MAX_COMMENT_CHARS)

    def test_cli_failure_is_retried_without_crashing(self):
        self.fail.write_text(json.dumps({"create": 1}), encoding="utf-8")
        self.write_feed([job()])
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()
        self.assertIsNone(self.task_for())

        mirror_service.tick()
        self.assertIsNotNone(self.task_for())

    def test_comment_failure_keeps_the_event_for_the_next_tick(self):
        self.write_feed(
            [
                job(
                    state="text_done",
                    events=[
                        event(1, "new", note="tạo job"),
                        event(2, "text_done", from_state="new", seconds=10),
                    ],
                )
            ]
        )
        mirror_service = mirror.KanbanMirror(self.settings())
        mirror_service.tick()
        self.assertEqual(len(self.task_for()["comments"]), 2)
        self.fail.write_text(json.dumps({"comment": 1}), encoding="utf-8")

        self.write_feed(
            [
                job(
                    state="text_done",
                    events=[
                        event(1, "new", note="tạo job"),
                        event(2, "text_done", from_state="new", seconds=10),
                        event(3, "text_done", from_state="text_done", seconds=5),
                    ],
                )
            ]
        )
        mirror_service.tick()
        self.assertEqual(len(self.task_for()["comments"]), 2)

        mirror_service.tick()
        self.assertEqual(len(self.task_for()["comments"]), 3)

    def test_feed_size_limits_bound_jobs_and_events(self):
        raw = {
            "version": 1,
            "jobs": [
                job(content_id=f"vn-{index:04d}", card_number=index)
                for index in range(1, 206)
            ],
        }
        self.feed.write_text(json.dumps(raw), encoding="utf-8")
        self.assertEqual(len(mirror._read_activity(str(self.feed))), mirror.MAX_JOBS)

        events = [event(1, "new")]
        for number in range(2, 62):
            events.append(
                event(number, "text_done", from_state="new", seconds=number)
            )
        self.write_feed([job(state="text_done", events=events)])
        mirror.KanbanMirror(self.settings()).tick()
        self.assertEqual(
            len(self.task_for()["comments"]), mirror.MAX_EVENTS_PER_JOB
        )

    def test_invalid_jobs_and_broken_feed_are_skipped(self):
        mirror_service = mirror.KanbanMirror(self.settings())
        self.feed.write_text("{not json", encoding="utf-8")
        self.assertEqual(mirror_service.tick(), [])

        self.write_feed(
            [
                job(content_id="../../etc/passwd"),
                job(state="not-a-state"),
                job(content_id="vn-0002", title="Hợp lệ"),
            ]
        )
        touched = mirror_service.tick()
        self.assertEqual(touched, ["vn-0002"])
        self.assertIsNotNone(self.task_for("vn-0002"))
        self.assertIsNone(self.task_for("../../etc/passwd"))

    def test_disabled_mirror_does_nothing(self):
        self.write_feed([job()])
        mirror_service = mirror.KanbanMirror(self.settings(enabled=False))

        self.assertEqual(mirror_service.tick(), [])
        self.assertEqual(self.commands(), [])

    def test_settings_fall_back_safely(self):
        settings = mirror.settings_from_env(
            {
                "KANBAN_MIRROR_ENABLED": "true",
                "KANBAN_MIRROR_BOARD": "Phòng Marketing",
                "KANBAN_MIRROR_INTERVAL_SECONDS": "5",
                "HERMES_HOME": "/opt/data",
            }
        )
        self.assertTrue(settings.enabled)
        self.assertEqual(settings.board, mirror.DEFAULT_BOARD)
        self.assertEqual(settings.interval_seconds, mirror.MIN_INTERVAL_SECONDS)
        self.assertEqual(
            settings.state_path,
            "/opt/data/kanban-mirror/state.json",
        )

        off = mirror.settings_from_env({})
        self.assertFalse(off.enabled)


if __name__ == "__main__":
    unittest.main()
