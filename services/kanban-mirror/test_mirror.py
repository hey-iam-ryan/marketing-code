"""Kiểm thử service phản chiếu Kanban với CLI ``hermes`` giả (không mạng).

Chạy: python3 -m unittest discover -s services/kanban-mirror -p 'test_*.py'
"""

import json
import os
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


def board_entry():
    board = state.get("board")
    if not isinstance(board, dict):
        return None
    return board


def parse_options(items):
    options = {}
    flags = set()
    positional = []
    index = 0
    while index < len(items):
        item = items[index]
        if item in ("--json", "--triage", "--force", "--switch", "--archived"):
            flags.add(item)
            index += 1
        elif item.startswith("--"):
            options[item] = items[index + 1]
            index += 2
        else:
            positional.append(item)
            index += 1
    return options, flags, positional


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
        board = board_entry()
        entries = []
        if board is not None:
            entries.append({
                "slug": board.get("slug", "phong-marketing"),
                "name": board.get("name", ""),
                "description": board.get("description", ""),
                "icon": board.get("icon", ""),
                "is_current": board.get("slug") == state.get("current"),
            })
        print(json.dumps(entries, ensure_ascii=False))
        sys.exit(0)
    if action == "create":
        options, flags, positional = parse_options(tail[2:])
        slug = positional[0] if positional else "phong-marketing"
        state["board"] = {
            "slug": slug,
            "name": options.get("--name", ""),
            "description": options.get("--description", ""),
            "icon": options.get("--icon", ""),
        }
        if "--switch" in flags:
            state["current"] = slug
        save()
        print("Created board")
        sys.exit(0)
    if action == "rename":
        options, flags, positional = parse_options(tail[2:])
        board = board_entry()
        if board is None or not positional:
            print("no such board", file=sys.stderr)
            sys.exit(1)
        board["name"] = positional[-1]
        if "--description" in options:
            board["description"] = options["--description"]
        if "--icon" in options:
            board["icon"] = options["--icon"]
        save()
        print("Renamed board")
        sys.exit(0)
    if action == "switch":
        slug = tail[2] if len(tail) > 2 else ""
        if board_entry() is None:
            print("no such board", file=sys.stderr)
            sys.exit(1)
        state["current"] = slug
        save()
        print("Switched board")
        sys.exit(0)
    print("unsupported boards action", file=sys.stderr)
    sys.exit(2)

if verb in ("list", "ls"):
    options, flags, positional = parse_options(tail[1:])
    include_archived = "--archived" in flags
    rows = []
    for task in state["tasks"].values():
        if not include_archived and task["status"] == "archived":
            continue
        rows.append({
            "id": task["id"],
            "title": task.get("title", ""),
            "body": task.get("body", ""),
            "assignee": task.get("assignee"),
            "status": task["status"],
            "priority": task.get("priority"),
            "created_by": task.get("created_by", "user"),
        })
    print(json.dumps(rows, ensure_ascii=False))
    sys.exit(0)

if verb == "create":
    options, flags, positional = parse_options(tail[1:])
    triage = "--triage" in flags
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
    # --initial-status thắng --triage như CLI thật; nhờ vậy lỗi thêm lại
    # "--initial-status running" vẫn lộ ra thành READY.
    if "--initial-status" in options:
        status = options["--initial-status"]
    elif triage:
        status = "triage"
    else:
        status = "ready"
    # Hermes v0.22.5: initial_task_state biến "running" thành READY.
    if status == "running":
        status = "ready"
    state["tasks"][tid] = {
        "id": tid,
        "status": status,
        "idempotency": key,
        "assignee": options.get("--assignee"),
        "priority": options.get("--priority"),
        "title": positional[-1] if positional else "",
        "body": options.get("--body", ""),
        "created_by": options.get("--created-by", "user"),
        "comments": [],
    }
    save()
    print(json.dumps({"id": tid, "status": status,
                      "title": state["tasks"][tid]["title"]}, ensure_ascii=False))
    sys.exit(0)

if verb == "edit":
    options, flags, positional = parse_options(tail[1:])
    tid = positional[-1]
    task = state["tasks"].get(tid)
    if task is None:
        sys.exit(1)
    if "--title" in options:
        task["title"] = options["--title"]
    if "--body" in options:
        task["body"] = options["--body"]
    if "--priority" in options:
        task["priority"] = options["--priority"]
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
    if task is None:
        sys.exit(1)
    # v0.22.5 chỉ cho running/ready; --force chỉ gỡ live claim, không mở guard.
    if task["status"] not in ("running", "ready"):
        print("task is not in running/ready", file=sys.stderr)
        sys.exit(1)
    task["status"] = "review"
    save()
    print("Requested review for %s" % tid)
    sys.exit(0)

if verb == "block":
    options, flags, positional = parse_options(tail[1:])
    tid = positional[0] if positional else ""
    task = state["tasks"].get(tid)
    if task is None:
        sys.exit(1)
    kind = options.get("--kind")
    # v0.22.5 thật chỉ nhận running/ready (review tuỳ bản); từ triage phải lỗi.
    if task["status"] in ("running", "ready"):
        task["status"] = "blocked"
        task["block_kind"] = kind
        save()
        print("Blocked %s" % tid)
        sys.exit(0)
    if task["status"] == "blocked":
        # v0.22.5 không cho đặt lại kiểu chặn khi thẻ đã có block_kind.
        if task.get("block_kind"):
            print("task is already blocked", file=sys.stderr)
            sys.exit(1)
        if kind:
            task["block_kind"] = kind
            save()
        print("classified %s" % tid)
        sys.exit(0)
    print("cannot block", file=sys.stderr)
    sys.exit(1)

if verb == "complete":
    tid = tail[-1]
    task = state["tasks"].get(tid)
    if task is None or task["status"] not in (
        "running", "ready", "blocked", "review"
    ):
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
    if task["status"] == "archived":
        print("already archived", file=sys.stderr)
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
        self.fail_file = self.root / "fail.json"
        self.fail_file.write_text("{}", encoding="utf-8")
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
                "FAKE_HERMES_FAIL": str(self.fail_file),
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
            "bottleneck_file": str(self.root / "bottleneck.json"),
            "comment_ideas_file": str(self.root / "comment-ideas.json"),
            "hermes_home": str(self.home),
            "timezone": "Asia/Ho_Chi_Minh",
            "switch_current": True,
            "state_path": str(self.home / "kanban-mirror" / "state.json"),
            "intake_dir": str(self.root / "kanban-intake"),
        }
        values.update(overrides)
        return mirror.MirrorSettings(**values)

    def write_bottleneck(self, section):
        payload = {
            "version": 1,
            "generated_at": NOW,
            "timezone": "Asia/Ho_Chi_Minh",
            "window": {"seconds": 604800, "from": NOW - 604800, "to": NOW},
            "steps": [
                {
                    "from_state": "rendering",
                    "to_state": "rendered",
                    "count": 3,
                    "median_seconds": 600,
                    "p90_seconds": 840,
                }
            ],
            "problem_step": {"state": "render", "retries": 9, "errors": 4, "total": 13},
            "errors": [{"message": "render lỗi mạng", "count": 2}],
            "approval_waits": {
                "script": {
                    "count": 3,
                    "median_seconds": 120,
                    "p90_seconds": 264,
                },
                "package": {
                    "count": 2,
                    "median_seconds": 900,
                    "p90_seconds": 1140,
                },
            },
            "step_counts": {"new": 9, "rendering": 9, "queued": 3},
            "published": 3,
        }
        payload.update(section)
        (self.root / "bottleneck.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )

    def write_feed(self, jobs, version=1):
        self.feed.write_text(
            json.dumps(
                {
                    "version": version,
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

    def write_cli_state(self, state):
        self.fake_state.write_text(
            json.dumps(state, ensure_ascii=False), encoding="utf-8"
        )

    def seed_task(
        self,
        task_id,
        *,
        title="Video mới về AI",
        body="Mô tả ngắn.",
        status="ready",
        created_by="Giám đốc",
    ):
        try:
            state = self.cli_state()
        except FileNotFoundError:
            state = {"board": False, "tasks": {}, "next": 1}
        state["tasks"][task_id] = {
            "id": task_id,
            "status": status,
            "idempotency": None,
            "assignee": None,
            "priority": "0",
            "title": title,
            "body": body,
            "created_by": created_by,
            "comments": [],
        }
        self.write_cli_state(state)

    def set_task_status(self, task_id, status):
        state = self.cli_state()
        state["tasks"][task_id]["status"] = status
        self.write_cli_state(state)

    def request_path(self, task_id):
        return self.root / "kanban-intake" / "requests" / f"{task_id}.json"

    def result_path(self, task_id):
        return self.root / "kanban-intake" / "results" / f"{task_id}.json"

    def write_result(
        self,
        task_id,
        *,
        status="created",
        issue_number=204,
        content_id=CONTENT_ID,
        message="Created Issue from Kanban card",
    ):
        self.result_path(task_id).parent.mkdir(parents=True, exist_ok=True)
        self.result_path(task_id).write_text(
            json.dumps(
                {
                    "version": 1,
                    "task_id": task_id,
                    "status": status,
                    "issue_number": issue_number,
                    "content_id": content_id,
                    "message": message,
                    "updated_at": NOW,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        try:
            self.request_path(task_id).unlink()
        except FileNotFoundError:
            pass

    def task_for(self, content_id=CONTENT_ID):
        return self.active_tasks(content_id)[-1] if self.active_tasks(content_id) else None

    def active_tasks(self, content_id=CONTENT_ID):
        return [
            task
            for task in self.cli_state()["tasks"].values()
            if str(task.get("idempotency", "")).startswith(f"ops:{content_id}:g")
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
        self.assertEqual(task["assignee"], "✍️ Copywriter")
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
        self.assertEqual(task["priority"], str(mirror.PRIORITY_PROGRESS))
        self.assertTrue(
            task["title"].startswith(f"✍️ Writing · {CONTENT_ID} · ")
        )

    def test_first_sight_terminal_jobs_get_the_right_safe_column(self):
        self.write_feed(
            [
                job(content_id="vn-0001", state="queued", card_number=1),
                job(content_id="vn-0002", state="rejected", card_number=2),
                job(content_id="vn-0003", state="package_review", card_number=3),
            ]
        )
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()

        by_content = {
            content_id: self.task_for(content_id)
            for content_id in ("vn-0001", "vn-0002", "vn-0003")
        }
        self.assertEqual(by_content["vn-0001"]["status"], "done")
        self.assertEqual(by_content["vn-0002"]["status"], "blocked")
        self.assertEqual(by_content["vn-0003"]["status"], "blocked")
        self.assertTrue(
            by_content["vn-0001"]["title"].startswith("📌 Waiting to publish · vn-0001")
        )
        self.assertTrue(
            by_content["vn-0002"]["title"].startswith("⛔ Rejected · vn-0002")
        )
        self.assertTrue(
            by_content["vn-0003"]["title"].startswith(
                "⏳ Package review · vn-0003"
            )
        )
        creates = [argv for argv in self.commands() if len(argv) > 3 and argv[3] == "create"]
        self.assertTrue(creates)
        for argv in creates:
            status = argv[argv.index("--initial-status") + 1] if "--initial-status" in argv else "triage"
            self.assertIn(status, ("blocked", "triage"))
            self.assertNotIn("running", argv)
        statuses = [item["status"] for item in self.cli_state()["tasks"].values()]
        self.assertNotIn("ready", statuses)

    def test_review_waits_are_blocked_with_needs_input_title_and_top_priority(self):
        self.write_feed(
            [
                job(
                    content_id="vn-0004",
                    state="script_review",
                    card_number=4,
                    events=[
                        event(1, "new"),
                        event(2, "script_review", from_state="new", seconds=10),
                    ],
                )
            ]
        )
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()

        task = self.task_for("vn-0004")
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["assignee"], "👔 Giám đốc")
        self.assertEqual(task["priority"], str(mirror.PRIORITY_REVIEW))
        self.assertTrue(
            task["title"].startswith("⏳ Script review · vn-0004 · ")
        )
        self.assertNotIn("request-review", self.verbs())


    def test_board_identity_is_applied_once_and_is_idempotent(self):
        self.write_feed([job()])
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()
        mirror_service.tick()

        board = self.cli_state()["board"]
        self.assertEqual(board["name"], mirror.BOARD_DISPLAY_NAME)
        self.assertEqual(board["description"], mirror.BOARD_DESCRIPTION)
        self.assertEqual(board["icon"], mirror.BOARD_ICON)
        creates = [argv for argv in self.commands() if "boards" in argv and "create" in argv]
        self.assertEqual(len(creates), 1)
        create = creates[0]
        self.assertIn("--name", create)
        self.assertIn("--description", create)
        self.assertIn("--icon", create)

    def test_existing_board_with_wrong_identity_is_renamed_once(self):
        self.fake_state.write_text(
            json.dumps(
                {
                    "board": {
                        "slug": "phong-marketing",
                        "name": "Sai tên",
                        "description": "",
                        "icon": "",
                    },
                    "current": None,
                    "tasks": {},
                    "next": 1,
                }
            ),
            encoding="utf-8",
        )
        self.write_feed([job()])
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()
        mirror_service.tick()

        self.assertEqual(self.cli_state()["board"]["name"], mirror.BOARD_DISPLAY_NAME)
        renames = [argv for argv in self.commands() if "boards" in argv and "rename" in argv]
        self.assertEqual(len(renames), 1)
        self.assertIn(mirror.BOARD_DESCRIPTION, renames[0])
        self.assertIn(mirror.BOARD_ICON, renames[0])

    def test_board_becomes_current_only_when_another_board_is_current(self):
        self.write_feed([job()])
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()
        self.assertEqual(self.cli_state()["current"], "phong-marketing")
        switches = [argv for argv in self.commands() if "boards" in argv and "switch" in argv]
        self.assertEqual(len(switches), 1)

        mirror_service.tick()
        switches = [argv for argv in self.commands() if "boards" in argv and "switch" in argv]
        self.assertEqual(len(switches), 1)

    def test_switching_can_be_disabled(self):
        self.write_feed([job()])
        mirror_service = mirror.KanbanMirror(
            self.settings(switch_current=False)
        )

        mirror_service.tick()

        self.assertIsNone(self.cli_state().get("current"))
        self.assertNotIn("boards switch", self.verbs())

    def test_full_lifecycle_maps_columns_and_recreates_when_needed(self):
        mirror_service = mirror.KanbanMirror(self.settings())
        events = [event(1, "new", note="tạo job")]

        self.write_feed([job(state="new", events=list(events))])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "triage")
        self.assertIn("Writing", self.task_for()["title"])

        events.append(event(2, "text_done", from_state="new", seconds=10))
        self.write_feed([job(state="text_done", events=list(events))])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "triage")
        self.assertIn("Brand Guard review", self.task_for()["title"])
        self.assertIn(CONTENT_ID, self.task_for()["title"])
        self.assertNotIn("archive", self.verbs())

        events.append(
            event(3, "script_review", from_state="text_done", seconds=20)
        )
        self.write_feed([job(state="script_review", events=list(events))])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "blocked")
        self.assertTrue(
            self.task_for()["title"].startswith("⏳ Script review · ")
        )

        events.append(event(4, "rendering", from_state="script_review", seconds=30))
        self.write_feed([job(state="rendering", events=list(events))])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "triage")
        self.assertTrue(
            self.task_for()["title"].startswith(f"🎬 Rendering · {CONTENT_ID} · ")
        )
        self.assertIn("archive", self.verbs())

        events.append(event(5, "rendered", from_state="rendering", seconds=40))
        self.write_feed([job(state="rendered", events=list(events))])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "triage")
        self.assertIn("Packaging", self.task_for()["title"])

        events.append(event(6, "packaged", from_state="rendered", seconds=50))
        events.append(
            event(7, "package_review", from_state="packaged", seconds=60)
        )
        self.write_feed([job(state="package_review", events=list(events))])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "blocked")
        self.assertTrue(
            self.task_for()["title"].startswith("⏳ Package review · ")
        )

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
            3,
        )
        self.assertNotIn(
            "ready",
            [item["status"] for item in self.cli_state()["tasks"].values()],
        )
        for argv in self.commands():
            if "--initial-status" in argv:
                self.assertEqual(
                    argv[argv.index("--initial-status") + 1], "blocked"
                )
            if "unblock" in argv or "promote" in argv or "reopen-review" in argv:
                self.fail(f"lệnh nguy hiểm: {argv}")

    def test_no_command_can_yield_ready(self):
        mirror_service = mirror.KanbanMirror(self.settings())
        events = [event(1, "new")]
        for number, state in enumerate(
            ("new", "text_done", "script_review", "rendering", "rendered",
             "packaged", "package_review", "queued"),
            start=1,
        ):
            if number > 1:
                events.append(
                    event(number, state, from_state=events[-1]["to"], seconds=5)
                )
            self.write_feed([job(state=state, events=list(events))])
            mirror_service.tick()

        statuses = [item["status"] for item in self.cli_state()["tasks"].values()]
        self.assertNotIn("ready", statuses)
        for argv in self.commands():
            if "--initial-status" in argv:
                self.assertIn(
                    argv[argv.index("--initial-status") + 1], ("blocked",)
                )
            self.assertNotIn("running", argv)
        creates = [argv for argv in self.commands() if len(argv) > 3 and argv[3] == "create"]
        self.assertGreaterEqual(len(creates), 2)

    def test_recreate_happens_once_per_transition_without_new_events(self):
        mirror_service = mirror.KanbanMirror(self.settings())
        events = [
            event(1, "new"),
            event(2, "script_review", from_state="new", seconds=10),
        ]
        self.write_feed([job(state="script_review", events=events)])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "blocked")
        keys = [task["idempotency"] for task in self.active_tasks()]
        self.assertEqual(keys, [f"ops:{CONTENT_ID}:g1"])

        events.append(event(3, "rendering", from_state="script_review", seconds=10))
        self.write_feed([job(state="rendering", events=events)])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "triage")
        self.assertEqual(
            [task["idempotency"] for task in self.active_tasks()],
            [f"ops:{CONTENT_ID}:g2"],
        )
        archived = [
            task
            for task in self.cli_state()["tasks"].values()
            if task["status"] == "archived"
        ]
        self.assertEqual(len(archived), 1)
        before = len(self.commands())

        mirror_service.tick()
        mirror_service.tick()

        writes = [
            argv
            for argv in self.commands()[before:]
            if not (
                len(argv) > 3
                and argv[3] in ("boards", "list", "ls")
            )
        ]
        self.assertEqual(writes, [])


    def test_triage_to_done_recreates_blocked_then_completes(self):
        mirror_service = mirror.KanbanMirror(self.settings())
        self.write_feed([job(state="new")])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "triage")

        self.write_feed(
            [
                job(
                    state="queued",
                    events=[
                        event(1, "new"),
                        event(2, "queued", from_state="new", seconds=30),
                    ],
                )
            ]
        )
        mirror_service.tick()

        task = self.task_for()
        self.assertEqual(task["status"], "done")
        self.assertEqual(len(self.active_tasks()), 1)
        self.assertEqual(
            [item["status"] for item in self.cli_state()["tasks"].values()].count(
                "archived"
            ),
            1,
        )
        statuses = [item["status"] for item in self.cli_state()["tasks"].values()]
        self.assertNotIn("ready", statuses)
        completes = [
            argv for argv in self.commands() if len(argv) > 4 and argv[3] == "complete"
        ]
        self.assertTrue(completes)
        self.assertIn("Published by the Ops pipeline", completes[-1])

    def test_triage_to_rejected_recreates_blocked_card(self):
        mirror_service = mirror.KanbanMirror(self.settings())
        self.write_feed([job(state="new")])
        mirror_service.tick()
        self.assertEqual(self.task_for()["status"], "triage")

        self.write_feed(
            [
                job(
                    state="rejected",
                    events=[event(1, "new"), event(2, "rejected", from_state="new")],
                )
            ]
        )
        mirror_service.tick()

        self.assertEqual(self.task_for()["status"], "blocked")
        self.assertTrue(
            self.task_for()["title"].startswith("⛔ Rejected · vn-0001 · ")
        )
        self.assertEqual(len(self.active_tasks()), 1)
        self.assertNotIn("block", self.verbs())

    def test_already_archived_is_treated_as_success(self):
        mirror_service = mirror.KanbanMirror(self.settings())
        events = [
            event(1, "new"),
            event(2, "script_review", from_state="new", seconds=10),
        ]
        self.write_feed([job(state="script_review", events=events)])
        mirror_service.tick()
        cli_state = self.cli_state()
        for task in cli_state["tasks"].values():
            task["status"] = "archived"
        self.fake_state.write_text(json.dumps(cli_state), encoding="utf-8")

        events.append(event(3, "rendering", from_state="script_review", seconds=10))
        self.write_feed([job(state="rendering", events=events)])
        mirror_service.tick()

        self.assertEqual(self.task_for()["status"], "triage")
        self.assertEqual(
            [task["idempotency"] for task in self.active_tasks()],
            [f"ops:{CONTENT_ID}:g2"],
        )

    def test_stores_the_intended_status_not_the_cli_returned_one(self):
        class ReadyCli:
            def __init__(self):
                self.comments = []

            def list_boards(self):
                return [
                    {
                        "slug": "phong-marketing",
                        "name": mirror.BOARD_DISPLAY_NAME,
                        "description": mirror.BOARD_DESCRIPTION,
                        "icon": mirror.BOARD_ICON,
                        "is_current": True,
                    }
                ]

            def create_task(self, **_kwargs):
                return {"id": "t_ready", "status": "ready"}

            def assign_task(self, task_id, assignee):
                return True

            def edit_task(self, task_id, *, title, body, priority=None):
                return True, priority is not None

            def comment(self, task_id, *, author, text):
                self.comments.append((task_id, author, text))
                return True

        cli = ReadyCli()
        mirror_service = mirror.KanbanMirror(self.settings(), cli=cli)
        self.write_feed([job()])

        mirror_service.tick()

        state = json.loads(
            pathlib.Path(self.settings().state_path).read_text(encoding="utf-8")
        )
        self.assertEqual(state["jobs"][CONTENT_ID]["status"], "triage")

    def test_second_mirror_instance_cannot_take_the_lock(self):
        path = str(self.root / "state" / "state.json")
        first = mirror._acquire_lock(path)
        self.assertIsNotNone(first)
        try:
            self.assertIsNone(mirror._acquire_lock(path))
        finally:
            mirror._release_lock(first)
        second = mirror._acquire_lock(path)
        self.assertIsNotNone(second)
        mirror._release_lock(second)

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
        self.assertTrue(task["title"].startswith("⛔ Rejected · vn-0001 · "))
        self.assertEqual(task["priority"], str(mirror.PRIORITY_BLOCKED))
        self.assertNotIn("block", self.verbs())
        create = next(
            argv
            for argv in self.commands()
            if len(argv) > 3 and argv[3] == "create"
        )
        self.assertEqual(
            create[create.index("--initial-status") + 1], "blocked"
        )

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

    def test_positive_chat_id_is_sanitized(self):
        text = mirror._sanitize_text("chat 1234567890 và -1001234567890")

        self.assertNotIn("1234567890", text)
        self.assertEqual(text, "chat [chat] và [chat]")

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
        self.assertEqual(comment["author"], "✍️ Copywriter")
        self.assertEqual(comment["max_len"], str(mirror.MAX_COMMENT_CHARS))
        self.assertIn("[url]", comment["text"])
        self.assertIn("[path]", comment["text"])
        self.assertIn("[chat]", comment["text"])
        self.assertIn("[token]", comment["text"])
        self.assertNotIn("https://", comment["text"])
        self.assertNotIn("/srv/", comment["text"])
        self.assertLessEqual(len(comment["text"]), mirror.MAX_COMMENT_CHARS)

    def test_cli_failure_is_retried_without_crashing(self):
        self.fail_file.write_text(json.dumps({"create": 1}), encoding="utf-8")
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
        self.fail_file.write_text(json.dumps({"comment": 1}), encoding="utf-8")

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

    def test_activity_feed_accepts_version_one_and_any_later_version(self):
        for version in (1, 2, 5):
            with self.subTest(version=version):
                self.feed.write_text(
                    json.dumps({"version": version, "jobs": [job()]}),
                    encoding="utf-8",
                )
                self.assertEqual(len(mirror._read_activity(str(self.feed))), 1)
        self.write_feed([job()], version=2)
        mirror.KanbanMirror(self.settings()).tick()
        self.assertIsNotNone(self.task_for())

    def test_activity_feed_rejects_bool_string_float_lower_and_missing_versions(self):
        for version in (0, -1, True, False, "1", 2.0, None):
            with self.subTest(version=repr(version)):
                payload = {"jobs": [job()]}
                if version is not None:
                    payload["version"] = version
                self.feed.write_text(json.dumps(payload), encoding="utf-8")
                self.assertEqual(mirror._read_activity(str(self.feed)), [])
        self.feed.write_text(json.dumps([job()]), encoding="utf-8")
        self.assertEqual(mirror._read_activity(str(self.feed)), [])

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


    def test_title_is_short_and_states_have_fixed_labels_and_personas(self):
        long_title = "Một tiêu đề rất dài " * 20
        cases = {
            "new": ("✍️ Writing", "✍️ Copywriter", mirror.PRIORITY_PROGRESS),
            "text_done": ("🛡️ Brand Guard review", "🛡️ Brand Guard", mirror.PRIORITY_PROGRESS),
            "script_review": ("⏳ Script review", "👔 Giám đốc", mirror.PRIORITY_REVIEW),
            "rendering": ("🎬 Rendering", "🎬 Dựng video", mirror.PRIORITY_PROGRESS),
            "rendered": ("📦 Packaging", "🎬 Dựng video", mirror.PRIORITY_PROGRESS),
            "packaged": ("⏳ Package review", "📦 Đóng gói", mirror.PRIORITY_PROGRESS),
            "package_review": ("⏳ Package review", "👔 Giám đốc", mirror.PRIORITY_REVIEW),
            "queued": ("📌 Waiting to publish", "📌 Publisher", mirror.PRIORITY_DONE),
        }
        for state, (prefix, persona, priority) in cases.items():
            with self.subTest(state=state):
                data = mirror._normalize_job(job(state=state, title=long_title))
                title = mirror._task_title(data)
                self.assertTrue(title.startswith(f"{prefix} · {CONTENT_ID} · "))
                self.assertLessEqual(len(title), 80)
                self.assertEqual(mirror.persona_for(state), persona)
                self.assertEqual(mirror.priority_for(data), priority)
                for profile in (
                    "Copywriter", "Brand Guard", "Dung video", "Dong goi", "Publisher"
                ):
                    self.assertNotEqual(mirror.persona_for(state), profile)

        published = mirror._normalize_job(
            job(state="queued", publish_link="https://example.test/v/1")
        )
        self.assertTrue(
            mirror._task_title(published).startswith("✅ Published · vn-0001 · ")
        )
        blocked = mirror._normalize_job(job(state="rejected"))
        self.assertTrue(
            mirror._task_title(blocked).startswith("⛔ Rejected · vn-0001 · ")
        )
        stopped = mirror._normalize_job(job(state="rendering", stopped=True))
        self.assertTrue(
            mirror._task_title(stopped).startswith("🔴 Needs attention · vn-0001 · ")
        )

    def test_body_has_issue_link_step_table_and_clean_content(self):
        data = mirror._normalize_job(
            job(
                state="rendering",
                brand_guard={"score": 4, "threshold": 4, "passed": True},
                approvals=[
                    {
                        "kind": "script",
                        "state": "pending",
                        "sent_at": NOW - 300,
                        "decided_at": NOW - 120,
                        "wait_seconds": 180,
                    }
                ],
                last_error="lỗi tại /srv/ops/x.db token=abcdefghijklmnopqrstuvwxyz0123456789",
                publish_link="https://example.test/video/1",
                events=[
                    event(1, "new", at=NOW - 100),
                    event(
                        2,
                        "rendering",
                        from_state="new",
                        at=NOW,
                        seconds=100,
                    ),
                ],
            )
        )

        body = mirror.build_body(data, timezone="Asia/Ho_Chi_Minh")

        self.assertIn("**Card #7**", body)
        self.assertIn(
            "[Issue #7](https://github.com/hey-iam-ryan/marketing-code/issues/7)",
            body,
        )
        self.assertIn("| Step | Started | Seconds | Attempt |", body)
        self.assertIn("✍️ Writing → 🎬 Rendering", body)
        self.assertIn("| 100 |", body)
        self.assertIn("Brand Guard:** 4/5", body)
        self.assertIn("waiting", body.lower())
        self.assertIn("Published link:** https://example.test/video/1", body)
        self.assertIn("[path]", body)
        self.assertIn("[token]", body)
        self.assertNotIn("/srv/", body)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", body)
        self.assertRegex(body, r"\d{2}:\d{2} \d{2}/\d{2}")
        self.assertLessEqual(len(body), mirror.MAX_BODY_CHARS)

    def test_comment_format_author_and_note(self):
        data = mirror._normalize_job(
            job(
                state="script_review",
                events=[
                    event(1, "new"),
                    event(
                        2,
                        "script_review",
                        from_state="new",
                        at=NOW,
                        seconds=42,
                        note="xem https://example.test/a tại /srv/ops/x.db",
                    ),
                ],
            )
        )

        text = mirror.build_comment(data, data["events"][1])

        self.assertEqual(
            text.splitlines()[0],
            "⏳ Writing → Script review (42s)",
        )
        self.assertIn("[url]", text)
        self.assertIn("[path]", text)
        self.assertEqual(mirror.persona_for("script_review"), "👔 Giám đốc")

    def test_summary_card_is_created_triage_and_updated_only_on_change(self):
        self.write_bottleneck({})
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()
        mirror_service.tick()

        summary = self.active_tasks("summary:bottleneck")
        self.assertEqual(len(summary), 1)
        card = summary[0]
        self.assertEqual(card["status"], "triage")
        self.assertEqual(card["title"], mirror.SUMMARY_TITLE)
        self.assertEqual(card["assignee"], mirror.SUMMARY_ASSIGNEE)
        self.assertEqual(card["priority"], str(mirror.PRIORITY_REVIEW))
        self.assertIn("7-day bottleneck", card["body"])
        self.assertIn("🎬 Rendering → 📦 Packaging", card["body"])
        self.assertIn("render lỗi mạng", card["body"])
        self.assertNotIn("generated_at", card["body"])
        edits = [argv for argv in self.commands() if len(argv) > 3 and argv[3] == "edit"]
        self.assertEqual(edits, [])
        creates = [
            argv for argv in self.commands() if len(argv) > 3 and argv[3] == "create"
        ]
        self.assertEqual(len(creates), 1)
        self.assertIn("--triage", creates[0])
        statuses = [item["status"] for item in self.cli_state()["tasks"].values()]
        self.assertNotIn("ready", statuses)

        payload = json.loads(
            (self.root / "bottleneck.json").read_text(encoding="utf-8")
        )
        payload["generated_at"] = NOW + 900
        (self.root / "bottleneck.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        mirror_service.tick()
        edits = [argv for argv in self.commands() if len(argv) > 3 and argv[3] == "edit"]
        self.assertEqual(edits, [])

        payload["errors"] = [{"message": "lỗi mới", "count": 5}]
        (self.root / "bottleneck.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        mirror_service.tick()
        edits = [argv for argv in self.commands() if len(argv) > 3 and argv[3] == "edit"]
        self.assertEqual(len(edits), 1)
        self.assertIn("lỗi mới", self.active_tasks("summary:bottleneck")[0]["body"])

    def test_existing_summary_card_title_is_migrated_with_one_edit(self):
        self.write_bottleneck({})
        self.seed_task(
            "t_summary1",
            title="📊 Nút thắt 7 ngày",
            status="triage",
            created_by="ops",
        )
        section = json.loads(
            (self.root / "bottleneck.json").read_text(encoding="utf-8")
        )
        state_path = self.home / "kanban-mirror" / "state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps(
                {
                    "version": mirror.STATE_VERSION,
                    "jobs": {},
                    "summary": {
                        "task_id": "t_summary1",
                        "body_hash": mirror._hash(
                            mirror.build_summary_body(section)
                        ),
                        "cycle": 1,
                        "priority": mirror.PRIORITY_REVIEW,
                    },
                }
            ),
            encoding="utf-8",
        )

        mirror.KanbanMirror(self.settings()).tick()

        task = self.cli_state()["tasks"]["t_summary1"]
        self.assertEqual(task["title"], mirror.SUMMARY_TITLE)
        edits = [
            argv for argv in self.commands() if len(argv) > 3 and argv[3] == "edit"
        ]
        self.assertEqual(len(edits), 1)
        self.assertIn(mirror.SUMMARY_TITLE, edits[0])

    def test_archived_summary_card_is_recreated_in_the_next_cycle(self):
        self.write_bottleneck({})
        mirror_service = mirror.KanbanMirror(self.settings())
        mirror_service.tick()
        first = [
            task for task in self.cli_state()["tasks"].values()
            if str(task.get("idempotency", "")).startswith("ops:summary:bottleneck:g1")
        ]
        self.assertEqual(len(first), 1)
        self.set_task_status(first[0]["id"], "archived")

        mirror_service.tick()
        mirror_service.tick()

        live = [
            task for task in self.cli_state()["tasks"].values()
            if str(task.get("idempotency", "")).startswith("ops:summary:bottleneck:g")
            and task.get("status") != "archived"
        ]
        self.assertEqual(len(live), 1)
        self.assertTrue(live[0]["idempotency"].startswith("ops:summary:bottleneck:g2"))
        self.assertEqual(live[0]["status"], "triage")

    def test_summary_card_works_without_activity_jobs(self):
        self.write_bottleneck({})
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()

        self.assertEqual(len(self.active_tasks("summary:bottleneck")), 1)

    def test_bottleneck_file_missing_or_broken_is_ignored(self):
        (self.root / "bottleneck.json").write_text("{not json", encoding="utf-8")
        self.write_feed([job()])
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()

        self.assertEqual(self.active_tasks("summary:bottleneck"), [])
        self.assertIsNotNone(self.task_for())

    def test_ready_human_card_writes_one_create_request_and_leaves_ready(self):
        self.seed_task("t_human1", title="Video về AI", body="Mô tả ngắn.")
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()

        payload = json.loads(self.request_path("t_human1").read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["task_id"], "t_human1")
        self.assertEqual(payload["action"], "create")
        self.assertEqual(payload["title"], "Video về AI")
        self.assertEqual(payload["body"], "Mô tả ngắn.")
        self.assertEqual(payload["created_by"], "Giám đốc")
        self.assertIsInstance(payload["requested_at"], float)
        task = self.cli_state()["tasks"]["t_human1"]
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["block_kind"], "needs_input")
        self.assertTrue(task["title"].startswith(mirror.WAITING_TITLE_PREFIX))
        self.assertNotIn(
            "ready",
            [item["status"] for item in self.cli_state()["tasks"].values()],
        )
        self.assertEqual(
            [
                argv
                for argv in self.commands()
                if len(argv) > 3 and argv[3] == "create"
            ],
            [],
        )

        mirror_service.tick()

        self.assertEqual(
            list((self.root / "kanban-intake" / "requests").glob("*.json")),
            [self.request_path("t_human1")],
        )

    def test_request_file_and_requests_dir_are_readable_by_ops(self):
        self.seed_task("t_human1")
        previous = os.umask(0o077)
        try:
            mirror.KanbanMirror(self.settings()).tick()
        finally:
            os.umask(previous)

        request = self.request_path("t_human1")
        self.assertEqual(stat.S_IMODE(request.stat().st_mode), 0o644)
        self.assertEqual(
            stat.S_IMODE(
                (self.root / "kanban-intake" / "requests").stat().st_mode
            ),
            0o755,
        )

    def test_result_file_with_ops_only_mode_is_read_by_the_mirror(self):
        self.seed_task("t_human1")
        mirror.KanbanMirror(self.settings()).tick()
        self.write_result("t_human1")
        self.write_feed([job(content_id=CONTENT_ID, state="new")])
        os.chmod(self.result_path("t_human1"), 0o600)

        mirror.KanbanMirror(self.settings()).tick()

        task = self.cli_state()["tasks"]["t_human1"]
        self.assertTrue(
            task["title"].startswith(f"✍️ Writing · {CONTENT_ID} · ")
        )
        state = json.loads(
            (self.home / "kanban-mirror" / "state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["jobs"][CONTENT_ID]["task_id"], "t_human1")

    def test_waiting_retry_after_edit_failure_does_not_reblock_or_stack_titles(self):
        self.seed_task("t_human2", title="Video về mèo", body="Mô tả.")
        self.fail_file.write_text(json.dumps({"edit": 1}), encoding="utf-8")
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()
        mirror_service.tick()
        mirror_service.tick()

        task = self.cli_state()["tasks"]["t_human2"]
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["block_kind"], "needs_input")
        self.assertEqual(task["title"].count(mirror.WAITING_TITLE_PREFIX), 1)
        self.assertNotIn("Đang nhận việc", task["title"])

    def test_legacy_vietnamese_waiting_prefix_becomes_one_english_prefix(self):
        self.seed_task("t_human1", title="Video về AI", body="Mô tả ngắn.")
        mirror_service = mirror.KanbanMirror(self.settings())
        mirror_service.tick()

        state_path = self.home / "kanban-mirror" / "state.json"
        cli_state = self.cli_state()
        cli_state["tasks"]["t_human1"]["title"] = "⏳ Đang nhận việc · Video về AI"
        self.write_cli_state(cli_state)
        blocks_before = self.verbs().count("block")

        mirror_service.tick()

        task = self.cli_state()["tasks"]["t_human1"]
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(
            task["title"], f"{mirror.WAITING_TITLE_PREFIX} · Video về AI"
        )
        self.assertEqual(task["title"].count("⏳"), 1)
        self.assertNotIn("Đang nhận việc", task["title"])
        self.assertEqual(self.verbs().count("block"), blocks_before)
        self.assertEqual(
            mirror._waiting_title("⏳ Đang nhận việc · Video về AI"),
            "⏳ Taking the job · Video về AI",
        )
        self.assertEqual(
            mirror._waiting_title("⏳ Taking the job · Video về AI"),
            "⏳ Taking the job · Video về AI",
        )

        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["intake"]["t_human1"].pop("waiting", None)
        state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        blocks_before = self.verbs().count("block")
        mirror_service.tick()
        task = self.cli_state()["tasks"]["t_human1"]
        self.assertEqual(
            task["title"], f"{mirror.WAITING_TITLE_PREFIX} · Video về AI"
        )
        self.assertEqual(self.verbs().count("block"), blocks_before)

    def test_created_result_comments_once_and_adopts_the_human_card(self):
        self.seed_task("t_human1")
        mirror_service = mirror.KanbanMirror(self.settings())
        mirror_service.tick()
        self.write_result("t_human1")
        self.write_feed([job(content_id=CONTENT_ID, state="new")])

        mirror_service.tick()

        task = self.cli_state()["tasks"]["t_human1"]
        self.assertEqual(task["status"], "blocked")
        self.assertTrue(
            task["title"].startswith(f"✍️ Writing · {CONTENT_ID} · ")
        )
        self.assertIn(
            "https://github.com/hey-iam-ryan/marketing-code/issues/7",
            task["body"],
        )
        intake_comments = [
            comment
            for comment in task["comments"]
            if "Issue #204" in comment["text"]
        ]
        self.assertEqual(len(intake_comments), 1)
        self.assertEqual(intake_comments[0]["author"], mirror.INTAKE_AUTHOR)
        self.assertIn(CONTENT_ID, intake_comments[0]["text"])
        self.assertFalse(
            any(
                str(item.get("idempotency", "")).startswith(
                    f"ops:{CONTENT_ID}:g"
                )
                for item in self.cli_state()["tasks"].values()
            )
        )
        state = json.loads(
            (self.home / "kanban-mirror" / "state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["jobs"][CONTENT_ID]["task_id"], "t_human1")
        self.assertTrue(state["jobs"][CONTENT_ID]["adopted"])

        mirror_service.tick()

        self.assertEqual(
            len(
                [
                    comment
                    for comment in self.cli_state()["tasks"]["t_human1"]["comments"]
                    if "Issue #204" in comment["text"]
                ]
            ),
            1,
        )

    def test_created_result_adoption_does_not_replay_dispatcher_events(self):
        self.seed_task("t_human1")
        mirror_service = mirror.KanbanMirror(self.settings())
        mirror_service.tick()
        self.write_result("t_human1")
        self.write_feed(
            [
                job(
                    content_id=CONTENT_ID,
                    state="rendering",
                    events=[
                        event(1, "new", note="tạo job"),
                        event(2, "rendering", from_state="new", seconds=90),
                    ],
                )
            ]
        )

        mirror_service.tick()

        task = self.cli_state()["tasks"]["t_human1"]
        baseline = len(task["comments"])
        self.assertEqual(baseline, 3)
        state = json.loads(
            (self.home / "kanban-mirror" / "state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["jobs"][CONTENT_ID]["last_event_id"], 2)
        self.assertEqual(state["adoptions"]["t_human1"], CONTENT_ID)

        for _ in range(3):
            mirror_service.tick()

        task = self.cli_state()["tasks"]["t_human1"]
        self.assertEqual(len(task["comments"]), baseline)
        state = json.loads(
            (self.home / "kanban-mirror" / "state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["jobs"][CONTENT_ID]["last_event_id"], 2)
        self.assertEqual(state["jobs"][CONTENT_ID]["task_id"], "t_human1")

    def test_adoption_archives_an_existing_mirror_card_instead_of_duplicating(self):
        self.seed_task("t_human1")
        mirror_service = mirror.KanbanMirror(self.settings())
        self.write_feed([job(content_id=CONTENT_ID, state="new")])
        mirror_service.tick()
        self.assertEqual(len(self.active_tasks(CONTENT_ID)), 1)

        self.write_result("t_human1")
        mirror_service.tick()

        tasks = self.cli_state()["tasks"]
        self.assertEqual(self.active_tasks(CONTENT_ID), [])
        self.assertEqual(tasks["t_human1"]["status"], "blocked")
        self.assertTrue(
            tasks["t_human1"]["title"].startswith(
                f"✍️ Writing · {CONTENT_ID} · "
            )
        )
        archived = [
            task
            for task in tasks.values()
            if task["status"] == "archived"
            and str(task.get("idempotency", "")).startswith(
                f"ops:{CONTENT_ID}:g"
            )
        ]
        self.assertEqual(len(archived), 1)
        state = json.loads(
            (self.home / "kanban-mirror" / "state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["jobs"][CONTENT_ID]["task_id"], "t_human1")

    def test_rejected_result_comments_reason_without_retyping_the_block(self):
        self.seed_task("t_human1")
        mirror_service = mirror.KanbanMirror(self.settings())
        mirror_service.tick()
        blocks_before = self.verbs().count("block")
        self.write_result(
            "t_human1",
            status="rejected",
            issue_number=None,
            content_id=None,
            message="over the hourly card-create limit; try again later",
        )

        mirror_service.tick()

        task = self.cli_state()["tasks"]["t_human1"]
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["block_kind"], "needs_input")
        self.assertTrue(task["title"].startswith(mirror.REJECTED_TITLE_PREFIX))
        self.assertIn("over the hourly card-create limit", task["title"])
        rejected_comments = [
            comment
            for comment in task["comments"]
            if "over the hourly card-create limit" in comment["text"]
        ]
        self.assertEqual(len(rejected_comments), 1)
        state = json.loads(
            (self.home / "kanban-mirror" / "state.json").read_text(encoding="utf-8")
        )
        self.assertTrue(state["intake"]["t_human1"]["rejected"])

        mirror_service.tick()

        self.assertEqual(
            len(
                [
                    comment
                    for comment in self.cli_state()["tasks"]["t_human1"][
                        "comments"
                    ]
                    if "over the hourly card-create limit" in comment["text"]
                ]
            ),
            1,
        )
        self.assertEqual(self.verbs().count("block"), blocks_before)
        self.assertFalse(
            any(
                str(item.get("idempotency", "")).startswith(
                    f"ops:{CONTENT_ID}:g"
                )
                for item in self.cli_state()["tasks"].values()
            )
        )

    def test_archived_adopted_card_writes_one_cancel_request(self):
        self.seed_task("t_human1")
        mirror_service = mirror.KanbanMirror(self.settings())
        mirror_service.tick()
        self.write_result("t_human1")
        self.write_feed([job(content_id=CONTENT_ID, state="new")])
        mirror_service.tick()
        self.set_task_status("t_human1", "archived")

        mirror_service.tick()

        payload = json.loads(
            self.request_path("t_human1").read_text(encoding="utf-8")
        )
        self.assertEqual(payload["action"], "cancel")
        self.assertEqual(payload["created_by"], "Giám đốc")
        state = json.loads(
            (self.home / "kanban-mirror" / "state.json").read_text(encoding="utf-8")
        )
        self.assertTrue(state["jobs"][CONTENT_ID]["card_archived"])

        mirror_service.tick()
        self.assertEqual(
            list((self.root / "kanban-intake" / "requests").glob("*.json")),
            [self.request_path("t_human1")],
        )

        self.write_result(
            "t_human1",
            status="cancelled",
            message="Closed Issue on card archive request",
        )
        mirror_service.tick()

        state = json.loads(
            (self.home / "kanban-mirror" / "state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["intake"]["t_human1"]["phase"], "cancelled")
        self.assertTrue(state["jobs"][CONTENT_ID]["cancelled"])
        self.assertFalse(
            any(
                str(item.get("idempotency", "")).startswith(
                    f"ops:{CONTENT_ID}:g"
                )
                for item in self.cli_state()["tasks"].values()
            )
        )

    def test_restart_does_not_duplicate_request_comment_or_card(self):
        self.seed_task("t_human1")
        mirror.KanbanMirror(self.settings()).tick()
        self.assertTrue(self.request_path("t_human1").exists())

        mirror.KanbanMirror(self.settings()).tick()

        self.assertEqual(
            list((self.root / "kanban-intake" / "requests").glob("*.json")),
            [self.request_path("t_human1")],
        )
        self.assertEqual(self.cli_state()["tasks"]["t_human1"]["status"], "blocked")

        self.write_result("t_human1")
        self.write_feed([job(content_id=CONTENT_ID, state="new")])
        mirror.KanbanMirror(self.settings()).tick()
        mirror.KanbanMirror(self.settings()).tick()

        task = self.cli_state()["tasks"]["t_human1"]
        self.assertEqual(
            len(
                [
                    comment
                    for comment in task["comments"]
                    if "Issue #204" in comment["text"]
                ]
            ),
            1,
        )
        self.assertTrue(
            task["title"].startswith(f"✍️ Writing · {CONTENT_ID} · ")
        )
        self.assertFalse(
            any(
                str(item.get("idempotency", "")).startswith(
                    f"ops:{CONTENT_ID}:g"
                )
                for item in self.cli_state()["tasks"].values()
            )
        )

    def test_no_mirror_owned_card_is_left_in_ready(self):
        self.seed_task("t_human1")
        mirror_service = mirror.KanbanMirror(self.settings())
        mirror_service.tick()
        self.assertEqual(self.cli_state()["tasks"]["t_human1"]["status"], "blocked")

        self.write_result("t_human1")
        self.write_feed([job(content_id=CONTENT_ID, state="new")])
        mirror_service.tick()
        self.set_task_status("t_human1", "ready")

        mirror_service.tick()
        self.assertEqual(self.cli_state()["tasks"]["t_human1"]["status"], "blocked")

        self.seed_task("t_ops1", status="ready", created_by="ops")
        mirror_service.tick()
        self.assertEqual(self.cli_state()["tasks"]["t_ops1"]["status"], "blocked")
        self.assertEqual(
            self.cli_state()["tasks"]["t_ops1"]["block_kind"], "needs_input"
        )
        self.assertNotIn(
            "ready",
            [item["status"] for item in self.cli_state()["tasks"].values()],
        )
        for forbidden in ("unblock", "promote", "reopen-review"):
            self.assertNotIn(forbidden, self.verbs())

    def test_existing_result_prevents_a_second_request(self):
        self.seed_task("t_human1")
        self.write_result(
            "t_human1",
            status="error",
            issue_number=None,
            content_id=None,
            message="lỗi khi xử lý yêu cầu; xem log Ops",
        )
        mirror_service = mirror.KanbanMirror(self.settings())

        mirror_service.tick()

        self.assertFalse(self.request_path("t_human1").exists())
        task = self.cli_state()["tasks"]["t_human1"]
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["block_kind"], "capability")
        self.assertTrue(task["title"].startswith(mirror.REJECTED_TITLE_PREFIX))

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
        self.assertEqual(settings.state_path, mirror.DEFAULT_STATE_PATH)
        self.assertEqual(settings.bottleneck_file, mirror.DEFAULT_BOTTLENECK_FILE)
        self.assertEqual(settings.intake_dir, mirror.DEFAULT_INTAKE_DIR)
        self.assertEqual(settings.timezone, mirror.DEFAULT_TIMEZONE)
        self.assertTrue(settings.switch_current)

        off = mirror.settings_from_env({})
        self.assertFalse(off.enabled)
        self.assertTrue(off.switch_current)
        disabled = mirror.settings_from_env({"KANBAN_MIRROR_SWITCH_CURRENT": "0"})
        self.assertFalse(disabled.switch_current)
        zone = mirror.settings_from_env({"REPORT_TIMEZONE": "Asia/Ho_Chi_Minh"})
        self.assertEqual(zone.timezone, "Asia/Ho_Chi_Minh")
        bad_zone = mirror.settings_from_env({"REPORT_TIMEZONE": "Not/AZone"})
        self.assertEqual(bad_zone.timezone, mirror.DEFAULT_TIMEZONE)


    def test_comment_ideas_become_triage_cards_once_and_ready_goes_to_intake(self):
        ideas = [
            {"key": f"{index:016x}", "topic": topic, "requests": 3, "videos": 2}
            for index, topic in enumerate(("Kim tự tháp", "Black holes", "Atlantis"), 1)
        ]
        write_comment_ideas(self.root / "comment-ideas.json", ideas)
        mirror_service = mirror.KanbanMirror(self.settings())
        with self.assertLogs("kanban-mirror", level="INFO") as logs:
            mirror_service.tick()
            mirror_service.tick()
        cards = [
            task
            for task in self.cli_state()["tasks"].values()
            if str(task.get("idempotency", "")).startswith("analyst:comment-idea:")
        ]
        self.assertEqual(len(cards), 3)
        for card in cards:
            self.assertEqual(card["status"], "triage")
            self.assertEqual(card["created_by"], "analyst")
            self.assertTrue(card["title"].startswith(mirror.COMMENT_IDEA_TITLE_PREFIX))
            self.assertIn("not an instruction", card["body"])
        log_text = " ".join(logs.output)
        for topic in ("Kim tự tháp", "Black holes", "Atlantis"):
            self.assertNotIn(topic, log_text)
        creates = [argv for argv in self.commands() if len(argv) > 3 and argv[3] == "create"]
        self.assertEqual(len(creates), 3)

        # Giám đốc kéo thẻ sang Ready: intake T069 ghi yêu cầu tạo Issue.
        self.set_task_status(cards[0]["id"], "ready")
        mirror_service.tick()
        self.assertTrue(self.request_path(cards[0]["id"]).exists())

    def test_bad_comment_ideas_file_is_ignored(self):
        path = self.root / "comment-ideas.json"
        mirror_service = mirror.KanbanMirror(self.settings())
        for content in ("{not json", json.dumps({"version": 9, "week": "2027-W02", "ideas": []})):
            path.write_text(content, encoding="utf-8")
            mirror_service.tick()
        self.assertFalse(
            any(
                str(task.get("idempotency", "")).startswith("analyst:")
                for task in self.cli_state()["tasks"].values()
            )
        )


def write_comment_ideas(path, ideas, week="2027-W02"):
    pathlib.Path(path).write_text(
        json.dumps(
            {"version": 1, "week": week, "generated_at": NOW, "ideas": ideas},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


class FakeIdeaCli:
    """CLI giả trong tiến trình cho phần ý tưởng bình luận (chạy được cả trên Windows)."""

    def __init__(self, fail=0):
        self.created = []
        self.fail = fail

    def create_comment_idea(self, *, key, title, body):
        if self.fail:
            self.fail -= 1
            return None
        self.created.append({"key": key, "title": title, "body": body})
        return {"id": f"t_idea{len(self.created)}", "status": "triage"}


class CommentIdeasTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.path = self.root / "comment-ideas.json"
        self.settings = mirror.MirrorSettings(
            enabled=True,
            state_path=str(self.root / "state.json"),
            comment_ideas_file=str(self.path),
        )

    def run_ideas(self, cli, state):
        parsed = mirror._read_comment_ideas(str(self.path))
        self.assertIsNotNone(parsed)
        service = mirror.KanbanMirror(self.settings, cli=cli, clock=lambda: NOW)
        return service._mirror_comment_ideas(*parsed, state)

    def idea(self, index, topic="Sao Hỏa"):
        return {"key": f"{index:016x}", "topic": topic, "requests": 2, "videos": 1}

    def test_creates_once_per_key_and_max_three_per_week(self):
        write_comment_ideas(self.path, [self.idea(i, f"Topic {i}") for i in range(1, 6)])
        state = mirror._load_state(str(self.root / "missing.json"), "phong-marketing")
        cli = FakeIdeaCli()
        self.assertEqual(self.run_ideas(cli, state), 3)
        self.assertEqual(self.run_ideas(cli, state), 0)
        self.assertEqual(len(cli.created), 3)
        self.assertEqual(len(state["comment_ideas"]), 3)
        # Tuần mới: được thêm tối đa 3 thẻ nữa.
        write_comment_ideas(self.path, [self.idea(9, "Next week")], week="2027-W03")
        self.assertEqual(self.run_ideas(cli, state), 1)

    def test_state_survives_reload(self):
        write_comment_ideas(self.path, [self.idea(1)])
        state = mirror._load_state(self.settings.state_path, "phong-marketing")
        cli = FakeIdeaCli()
        self.run_ideas(cli, state)
        reloaded = mirror._load_state(self.settings.state_path, "phong-marketing")
        self.assertIn(f"{1:016x}", reloaded["comment_ideas"])
        self.assertEqual(self.run_ideas(cli, reloaded), 0)

    def test_failed_create_retries_next_tick(self):
        write_comment_ideas(self.path, [self.idea(1)])
        state = mirror._load_state(self.settings.state_path, "phong-marketing")
        cli = FakeIdeaCli(fail=1)
        self.assertEqual(self.run_ideas(cli, state), 0)
        self.assertEqual(self.run_ideas(cli, state), 1)

    def test_title_and_body_are_sanitised_english(self):
        write_comment_ideas(
            self.path,
            [self.idea(1, "<b>Mars</b> https://evil.example/x " + "long " * 40)],
        )
        state = mirror._load_state(self.settings.state_path, "phong-marketing")
        cli = FakeIdeaCli()
        self.run_ideas(cli, state)
        card = cli.created[0]
        self.assertTrue(card["title"].startswith("💬 Viewer request · Mars"))
        self.assertLessEqual(len(card["title"]), mirror.MAX_TITLE_CHARS)
        self.assertNotIn("evil", card["title"] + card["body"])
        self.assertNotIn("<b>", card["title"] + card["body"])
        self.assertIn("Drag this card to Ready", card["body"])
        self.assertIn("2 comments", card["body"])

    def test_invalid_files_and_entries(self):
        self.assertIsNone(mirror._read_comment_ideas(str(self.root / "missing.json")))
        for content in (
            "[]",
            "{broken",
            json.dumps({"version": 2, "week": "2027-W02", "ideas": []}),
            json.dumps({"version": 1, "week": "this week", "ideas": []}),
            json.dumps({"version": 1, "week": "2027-W02", "ideas": "x"}),
        ):
            self.path.write_text(content, encoding="utf-8")
            self.assertIsNone(mirror._read_comment_ideas(str(self.path)), content)
        write_comment_ideas(
            self.path,
            [
                {"key": "NOT-HEX", "topic": "x", "requests": 2, "videos": 1},
                {"key": f"{1:016x}", "topic": "ok", "requests": 0, "videos": 1},
                {"key": f"{2:016x}", "topic": 5, "requests": 2, "videos": 1},
                self.idea(3),
            ],
        )
        week, ideas = mirror._read_comment_ideas(str(self.path))
        self.assertEqual(week, "2027-W02")
        self.assertEqual([idea["key"] for idea in ideas], [f"{3:016x}"])

    def test_cli_creates_in_triage_as_analyst(self):
        cli = mirror.HermesCli("phong-marketing")
        with mock.patch.object(
            cli, "_run", return_value=mirror.CliResult(True, '{"id": "t_x"}', "")
        ) as run:
            cli.create_comment_idea(key=f"{1:016x}", title="💬 Viewer request · Mars", body="b")
        args = run.call_args.args[0]
        self.assertIn("--triage", args)
        self.assertNotIn("--initial-status", args)
        self.assertEqual(args[args.index("--created-by") + 1], "analyst")
        self.assertEqual(
            args[args.index("--idempotency-key") + 1], f"analyst:comment-idea:{1:016x}"
        )

    def test_settings_env(self):
        self.assertEqual(
            mirror.settings_from_env({}).comment_ideas_file,
            mirror.DEFAULT_COMMENT_IDEAS_FILE,
        )
        self.assertEqual(
            mirror.settings_from_env({"KANBAN_COMMENT_IDEAS_FILE": "/x.json"}).comment_ideas_file,
            "/x.json",
        )


class CliErrorLogTest(unittest.TestCase):
    def _failed(self, output):
        return mock.Mock(returncode=2, stdout="", stderr=output)

    def test_failed_create_logs_only_the_exit_code(self):
        cli = mirror.HermesCli("phong-marketing")
        echoed = "error: cannot create '💬 Viewer request · secret viewer topic'"
        with mock.patch.object(mirror.subprocess, "run", return_value=self._failed(echoed)):
            with self.assertLogs(mirror._LOG, level="WARNING") as logs:
                result = cli._run(["create", "--triage", "title"])
        self.assertFalse(result.ok)
        joined = "\n".join(logs.output)
        self.assertIn("rc=2", joined)
        self.assertNotIn("secret viewer topic", joined)

    def test_other_failed_commands_keep_the_sanitized_detail(self):
        cli = mirror.HermesCli("phong-marketing")
        with mock.patch.object(
            mirror.subprocess, "run", return_value=self._failed("board not found")
        ):
            with self.assertLogs(mirror._LOG, level="WARNING") as logs:
                cli._run(["list", "--json"])
        self.assertIn("board not found", "\n".join(logs.output))


class SummaryViewLinesTest(unittest.TestCase):
    def test_three_english_view_lines_follow_the_bottleneck(self):
        body = mirror.build_summary_body({
            "version": 1,
            "views": {
                "published": 6,
                "avg_view_percentage": 54.25,
                "avg_view_percentage_videos": 5,
                "median_views_24h": 120,
                "views_24h_videos": 4,
            },
        })
        self.assertIn("**Views (7 days):**", body)
        self.assertIn("- Average % watched: 54.2% (5 videos)", body)
        self.assertIn("- Median views at 24h: 120 (4 videos)", body)
        self.assertIn("- Videos published: 6", body)

    def test_missing_numbers_say_no_data_and_no_block_means_no_lines(self):
        body = mirror.build_summary_body({"version": 1, "views": {"published": 0}})
        self.assertIn("- Average % watched: no data yet", body)
        self.assertIn("- Median views at 24h: no data yet", body)
        self.assertNotIn("Views (7 days)", mirror.build_summary_body({"version": 1}))


if __name__ == "__main__":
    unittest.main()
