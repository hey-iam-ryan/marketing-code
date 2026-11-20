"""Kiểm thử lệnh trạng thái chỉ đọc của Ops.

DB tạm được tạo bằng chính các store thật (``OpsQueue``, ``DispatcherStore``,
``ApprovalStore``) để schema khớp production; sau đó lệnh chỉ được mở bằng URI
``mode=ro``. Test phủ: nội dung văn bản, ``--json``, mã thoát, sanitize lỗi, DB thiếu
và bảo đảm không ghi (byte/mtime không đổi, ghi qua kết nối bị từ chối).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
"""
import datetime as dt
import hashlib
import io
import json
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import dispatcher  # noqa: E402
import kanban_intake  # noqa: E402
import ops_status  # noqa: E402
from approvals import ApprovalStore  # noqa: E402
from dispatcher import DispatcherStore  # noqa: E402
from ops_queue import OpsQueue, TransientError  # noqa: E402

NOW = 1_800_000_000.0
RAW_ERROR = (
    "gọi https://api.example.test/x lỗi tại /srv/ops/secret.db"
    " token=abcdefghijklmnopqrstuvwxyz0123456789"
)


class FakePlatform:
    """Nền tảng giả: vn-0003 lỗi tạm thời, các nội dung khác đăng thành công."""

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        if payload["content_id"] == "vn-0003":
            raise TransientError(RAW_ERROR)
        return "remote-1"


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.dispatcher_db = str(self.root / "ops-dispatcher.db")
        self.approvals_db = str(self.root / "ops-approvals.db")
        self.queue_db = str(self.root / "ops.db")
        self.status_file = str(self.root / "status" / "dispatcher-status.json")
        self.env = {
            "DISPATCHER_STATE_DB": self.dispatcher_db,
            "DISPATCHER_STATUS_FILE": self.status_file,
            "APPROVAL_STATE_DB": self.approvals_db,
            "OPS_REPORT_QUEUES": f"ops={self.queue_db}",
            "DISPATCHER_MAX_STEP_ATTEMPTS": "5",
            "REPORT_TIMEZONE": "Asia/Saigon",
        }
        self.out = io.StringIO()
        self.err = io.StringIO()

    def tearDown(self):
        self.tmp.cleanup()

    # ------------------------------------------------------------------ dữ liệu

    def advance(self, store, content_id):
        state = dispatcher.NEW
        for next_state in (
            dispatcher.TEXT_DONE,
            dispatcher.SCRIPT_REVIEW,
            dispatcher.RENDERING,
            dispatcher.RENDERED,
            dispatcher.PACKAGED,
            dispatcher.PACKAGE_REVIEW,
            dispatcher.QUEUED,
        ):
            self.assertTrue(
                store.update(
                    content_id,
                    expected_state=state,
                    new_state=next_state,
                    now=NOW - 9000,
                )
            )
            state = next_state

    def build_dispatcher(self):
        clock = {"now": NOW - 7200}
        store = DispatcherStore(
            self.dispatcher_db, clock=lambda: clock["now"]
        )
        try:
            # Job đang lỗi và đã dừng sau 5 lần thử.
            store.create(content_id="vn-0001", card_number=11, now=NOW - 7200)
            self.assertTrue(
                store.update(
                    "vn-0001",
                    expected_state=dispatcher.NEW,
                    now=NOW - 3600,
                    last_error=RAW_ERROR,
                    step_attempts=5,
                    next_attempt_at=None,
                )
            )
            # Job đã xếp hàng: trạng thái cuối, không nằm trong danh sách đang chạy.
            store.create(content_id="vn-0002", card_number=12, now=NOW - 7200)
            self.advance(store, "vn-0002")
            # Job đang chạy bình thường.
            store.create(content_id="vn-0003", card_number=13, now=NOW - 7200)
            clock["now"] = NOW - 1800
            self.assertTrue(
                store.update(
                    "vn-0003",
                    expected_state=dispatcher.NEW,
                    new_state=dispatcher.TEXT_DONE,
                    now=NOW - 1800,
                )
            )
            dispatcher.write_status_snapshot(
                self.status_file,
                dispatcher.build_status_snapshot(
                    store,
                    NOW,
                    max_step_attempts=dispatcher.DEFAULT_MAX_STEP_ATTEMPTS,
                ),
            )
        finally:
            store.close()

    def build_approvals(self):
        store = ApprovalStore(self.approvals_db)
        try:
            store.create_request(
                short_id="AbCdEfGh",
                kind="package",
                content_id="vn-0001",
                created_at=NOW - 7200,
            )
            store.create_request(
                short_id="IjKlMnOp",
                kind="script",
                content_id="vn-0002",
                created_at=NOW - 1800,
            )
            store.decide("IjKlMnOp", "approved", decided_by=123, decided_at=NOW - 900)
            store.create_request(
                short_id="QrStUvWx",
                kind="package",
                content_id="vn-0003",
                created_at=NOW - 86400,
            )
            store.expire("QrStUvWx")
            store.create_request(
                short_id="YzAbCdEf",
                kind="package",
                content_id="vn-0004",
                created_at=NOW - 172800,
            )
            store.decide(
                "YzAbCdEf", "rejected", decided_by=123, decided_at=NOW - 90000
            )
        finally:
            store.close()

    def build_queue(self, paused=True):
        queue = OpsQueue(self.queue_db, max_retries=0)
        try:
            queue.approve("vn-0001", "telegram-main", "h1", run_at=NOW + 3600)
            queue.approve("vn-0002", "telegram-main", "h2", run_at=NOW - 200)
            queue.approve("vn-0003", "telegram-main", "h3", run_at=NOW - 100)
            hashes = {"vn-0002": "h2", "vn-0003": "h3"}
            queue.publish_due(
                NOW, FakePlatform(), lambda content_id: hashes.get(content_id)
            )
            if paused:
                queue.pause()
                # Duyệt lại sau pause để có job queued trong lúc đang tạm dừng.
                queue.approve("vn-0001", "telegram-main", "h1", run_at=NOW + 3600)
        finally:
            queue.close()

    def build_all(self):
        self.build_dispatcher()
        self.build_approvals()
        self.build_queue()

    # ------------------------------------------------------------------ tiện ích

    def run_status(self, argv=None):
        return ops_status.main(
            [] if argv is None else argv,
            env=self.env,
            clock=lambda: NOW,
            stdout=self.out,
            stderr=self.err,
        )

    def fingerprint(self, path):
        data = pathlib.Path(path).read_bytes()
        stat = pathlib.Path(path).stat()
        return hashlib.sha256(data).hexdigest(), stat.st_mtime_ns

    # ------------------------------------------------------------------ văn bản

    def test_human_output_shows_dispatcher_approvals_and_queues(self):
        self.build_all()

        code = self.run_status()

        self.assertEqual(code, 1, self.err.getvalue())
        self.assertEqual(self.err.getvalue(), "")
        text = self.out.getvalue()
        self.assertIn("Ops status —", text)
        self.assertIn("(Asia/Saigon)", text)
        self.assertIn("Dispatcher (DISPATCHER_STATE_DB): 3 jobs", text)
        self.assertIn(
            "new: 1 · text_done: 1 · script_review: 0 · rendering: 0 · rendered: 0"
            " · packaged: 0 · package_review: 0 · queued: 1 · rejected: 0",
            text,
        )
        self.assertIn("vn-0001 · card #11 · new · 1 hour 0 minutes", text)
        self.assertIn("stopped after 5 attempts", text)
        self.assertIn("vn-0003 · card #13 · text_done · 30 minutes", text)
        self.assertNotIn("vn-0002 · card", text)
        self.assertIn("Approvals (APPROVAL_STATE_DB): 1 pending request", text)
        self.assertIn("package · vn-0001 · AbCdEfGh · 2 hours 0 minutes", text)
        self.assertIn("Expired: 1 (total) · decided today: 1", text)
        self.assertIn(
            "- ops: paused · queued: 1 · sending: 0 · sent: 1 · failed: 1"
            " · cancelled: 0",
            text,
        )
        self.assertIn("vn-0003 · telegram-main · 1 attempt", text)
        self.assertIn("exit code 1", text)
        # Lỗi được làm sạch trước khi in.
        self.assertIn("[url]", text)
        self.assertIn("[path]", text)
        self.assertIn("[token]", text)
        self.assertNotIn("https://", text)
        self.assertNotIn("/srv/", text)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz0123456789", text)

    def test_missing_databases_are_reported_without_error(self):
        for name in ("DISPATCHER_STATE_DB", "APPROVAL_STATE_DB"):
            self.env[name] = str(self.root / "missing" / f"{name}.db")
        self.env["OPS_REPORT_QUEUES"] = f"ops={self.root / 'missing' / 'ops.db'}"

        code = self.run_status()

        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(self.err.getvalue(), "")
        self.assertGreaterEqual(self.out.getvalue().count("none yet"), 3)
        self.assertFalse((self.root / "missing").exists())

    def test_exit_zero_when_nothing_is_failing(self):
        store = DispatcherStore(self.dispatcher_db)
        try:
            store.create(content_id="vn-0001", card_number=1, now=NOW - 100)
            self.advance(store, "vn-0001")
        finally:
            store.close()
        approvals = ApprovalStore(self.approvals_db)
        try:
            approvals.create_request(
                short_id="AbCdEfGh",
                kind="package",
                content_id="vn-0001",
                created_at=NOW - 100,
            )
        finally:
            approvals.close()
        queue = OpsQueue(self.queue_db)
        try:
            queue.approve("vn-0001", "telegram-main", "h1", run_at=NOW - 100)
            queue.publish_due(NOW, FakePlatform(), lambda content_id: "h1")
        finally:
            queue.close()

        code = self.run_status()

        self.assertEqual(code, 0, self.err.getvalue())
        self.assertNotIn("exit code 1", self.out.getvalue())
        self.assertIn("No running or failed jobs.", self.out.getvalue())

    # ------------------------------------------------------------------ JSON

    def test_json_output_has_the_documented_shape(self):
        self.build_all()

        code = self.run_status(["--json"])

        self.assertEqual(code, 1, self.err.getvalue())
        data = json.loads(self.out.getvalue())
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["generated_at"], NOW)
        self.assertEqual(data["timezone"], "Asia/Saigon")
        self.assertIs(data["failing"], True)

        self.assertEqual(
            set(data["dispatcher"]["counts"]), set(dispatcher.STATES)
        )
        self.assertEqual(data["dispatcher"]["counts"]["new"], 1)
        self.assertEqual(data["dispatcher"]["counts"]["text_done"], 1)
        self.assertEqual(data["dispatcher"]["counts"]["queued"], 1)
        jobs = data["dispatcher"]["jobs"]
        self.assertEqual(len(jobs), 2)
        failing = jobs[0]
        self.assertEqual(failing["content_id"], "vn-0001")
        self.assertEqual(failing["card_number"], 11)
        self.assertEqual(failing["state"], "new")
        self.assertEqual(failing["step_attempts"], 5)
        self.assertIs(failing["stopped"], True)
        self.assertEqual(failing["last_error"], "gọi [url] lỗi tại [path] [token]")
        self.assertGreater(failing["age_seconds"], 0)

        approvals_data = data["approvals"]
        self.assertIs(approvals_data["present"], True)
        self.assertEqual(len(approvals_data["pending"]), 1)
        pending = approvals_data["pending"][0]
        self.assertEqual(pending["short_id"], "AbCdEfGh")
        self.assertEqual(pending["kind"], "package")
        self.assertEqual(pending["content_id"], "vn-0001")
        self.assertGreater(pending["age_seconds"], 0)
        self.assertEqual(approvals_data["expired"], 1)
        self.assertEqual(approvals_data["decided_today"], 1)

        queue = data["queues"]["ops"]
        self.assertIs(queue["present"], True)
        self.assertIs(queue["paused"], True)
        self.assertEqual(
            queue["counts"],
            {"queued": 1, "sending": 0, "sent": 1, "failed": 1, "cancelled": 0},
        )
        self.assertEqual(len(queue["failed"]), 1)
        failed = queue["failed"][0]
        self.assertEqual(failed["content_id"], "vn-0003")
        self.assertEqual(failed["account"], "telegram-main")
        self.assertEqual(failed["attempts"], 1)
        self.assertEqual(failed["next_attempt_at"], NOW - 100)
        self.assertIn("[url]", failed["last_error"])
        self.assertNotIn("https://", json.dumps(data))

    def test_status_shows_active_delegation_and_auto_approved_counts(self):
        self.build_dispatcher()
        store = ApprovalStore(self.approvals_db)
        try:
            delegation = store.grant_delegation(
                granted_at=NOW - 3600,
                expires_at=NOW + 3600,
                max_videos_per_day=3,
                granted_by=111,
            )
            store.create_request(
                short_id="AutoPkg1",
                kind="package",
                content_id="vn-0005",
                created_at=NOW - 1800,
                package_hash="sha256:" + "a" * 64,
                targets=("telegram-main",),
            )
            store.decide_auto(
                "AutoPkg1", delegation.id, decided_by=111, decided_at=NOW - 900
            )
            store.record_delegation_event(
                at=NOW - 3600,
                event="granted",
                delegation_id=delegation.id,
                actor_id=111,
                detail="hours=24,videos=3",
            )
        finally:
            store.close()

        status = ops_status.collect_status(self.env, NOW)

        delegation_status = status["approvals"]["delegation"]
        self.assertIs(delegation_status["present"], True)
        self.assertEqual(delegation_status["active"]["id"], delegation.id)
        self.assertEqual(delegation_status["active"]["max_videos_per_day"], 3)
        self.assertEqual(delegation_status["videos_today"], 1)
        self.assertEqual(delegation_status["events"][0]["event"], "granted")

        code = self.run_status()

        self.assertEqual(code, 1)  # job lỗi của dispatcher vẫn giữ mã thoát 1
        text = self.out.getvalue()
        self.assertIn("Auto-approval delegation: until ", text)
        self.assertIn("up to 3 videos/day", text)
        self.assertIn("today: 1 video, 0 scripts", text)

    def test_dispatcher_jobs_reader_reports_state_age_and_safe_error(self):
        self.build_all()
        before = self.fingerprint(self.dispatcher_db)

        data = ops_status.collect_dispatcher_jobs(self.env, NOW)

        self.assertIs(data["ok"], True)
        self.assertIs(data["present"], True)
        self.assertIs(data["stale"], False)
        self.assertEqual(data["generated_at"], NOW)
        self.assertEqual(data["age_seconds"], 0)
        self.assertEqual(data["max_age_seconds"], 300)
        jobs = {job["content_id"]: job for job in data["jobs"]}
        failing = jobs["vn-0001"]
        self.assertEqual(failing["state"], "new")
        self.assertIs(failing["active"], True)
        self.assertEqual(failing["minutes_in_state"], 120)
        self.assertEqual(failing["step_attempts"], 5)
        self.assertIs(failing["stopped"], True)
        self.assertEqual(
            failing["last_error"], "gọi [url] lỗi tại [path] [token]"
        )
        running = jobs["vn-0003"]
        self.assertEqual(running["state"], "text_done")
        self.assertEqual(running["minutes_in_state"], 30)
        self.assertIsNone(running["last_error"])
        self.assertEqual(self.fingerprint(self.dispatcher_db), before)

    def test_dispatcher_jobs_reader_reports_missing_snapshot(self):
        self.env["DISPATCHER_STATUS_FILE"] = str(self.root / "missing.json")

        with self.assertLogs("ops_status", level="WARNING"):
            data = ops_status.collect_dispatcher_jobs(self.env, NOW)

        self.assertIs(data["ok"], False)
        self.assertIs(data["present"], False)
        self.assertIs(data["stale"], False)
        self.assertEqual(data["code"], "status_snapshot_missing")
        self.assertIn("Ops has not updated its status", data["error"])
        self.assertEqual(data["jobs"], [])
        self.assertEqual(data["counts"][dispatcher.NEW], 0)
        self.assertFalse((self.root / "missing.json").exists())

    def test_dispatcher_jobs_reader_flags_a_stale_snapshot(self):
        self.build_all()
        payload = json.loads(pathlib.Path(self.status_file).read_text())
        payload["generated_at"] = NOW - 600
        pathlib.Path(self.status_file).write_text(json.dumps(payload))

        with self.assertLogs("ops_status", level="WARNING") as logs:
            data = ops_status.collect_dispatcher_jobs(self.env, NOW)

        self.assertIs(data["ok"], False)
        self.assertIs(data["present"], True)
        self.assertIs(data["stale"], True)
        self.assertEqual(data["code"], "status_snapshot_stale")
        self.assertEqual(
            data["error"],
            "Ops has not updated its status for 10 minutes; Ops may be stopped",
        )
        self.assertEqual(data["age_seconds"], 600)
        self.assertTrue(data["jobs"])
        self.assertIn("cũ 10 phút", " ".join(logs.output))

    def test_dispatcher_jobs_reader_rejects_invalid_json(self):
        pathlib.Path(self.status_file).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(self.status_file).write_text("{khong-phai-json", encoding="utf-8")

        with self.assertLogs("ops_status", level="WARNING"), self.assertRaises(
            ops_status.DispatcherStatusError
        ) as caught:
            ops_status.collect_dispatcher_jobs(self.env, NOW)

        self.assertEqual(caught.exception.code, "status_snapshot_invalid")
        self.assertNotIn("khong-phai-json", str(caught.exception))

    def test_dispatcher_jobs_reader_rejects_a_broken_shape(self):
        self.build_all()
        payload = json.loads(pathlib.Path(self.status_file).read_text())
        payload["jobs"] = [{"content_id": "vn-0001"}]
        pathlib.Path(self.status_file).write_text(json.dumps(payload))

        with self.assertLogs("ops_status", level="WARNING"), self.assertRaises(
            ops_status.DispatcherStatusError
        ) as caught:
            ops_status.collect_dispatcher_jobs(self.env, NOW)

        self.assertEqual(caught.exception.code, "status_snapshot_invalid")

    def test_dispatcher_jobs_reader_reports_unreadable_snapshot(self):
        pathlib.Path(self.status_file).mkdir(parents=True)

        with self.assertLogs("ops_status", level="WARNING"), self.assertRaises(
            ops_status.DispatcherStatusError
        ) as caught:
            ops_status.collect_dispatcher_jobs(self.env, NOW)

        self.assertEqual(caught.exception.code, "status_snapshot_unreadable")
        self.assertIn("Ops may be stopped", str(caught.exception))

    def test_approval_target_queues_are_used_when_report_queues_are_unset(self):
        self.build_queue(paused=False)
        del self.env["OPS_REPORT_QUEUES"]
        self.env["APPROVAL_TARGET_QUEUES"] = f"telegram-main={self.queue_db}"

        code = self.run_status(["--json"])

        self.assertEqual(code, 1, self.err.getvalue())
        queues = json.loads(self.out.getvalue())["queues"]
        self.assertIn("telegram-main", queues)
        self.assertEqual(queues["telegram-main"]["counts"]["sent"], 1)

    def test_duplicate_queue_paths_are_reported_once(self):
        self.build_queue(paused=False)
        self.env["APPROVAL_TARGET_QUEUES"] = (
            f"telegram-main={self.queue_db},telegram-backup={self.queue_db}"
        )

        self.run_status(["--json"])

        queues = json.loads(self.out.getvalue())["queues"]
        self.assertEqual(list(queues), ["ops"])

    # ------------------------------------------------------------------ chỉ đọc

    def test_readonly_opens_reject_writes_and_leave_files_unchanged(self):
        self.build_all()
        paths = (self.dispatcher_db, self.approvals_db, self.queue_db)
        before = {path: self.fingerprint(path) for path in paths}

        code = self.run_status(["--json"])
        self.assertEqual(code, 1, self.err.getvalue())
        self.assertEqual({path: self.fingerprint(path) for path in paths}, before)

        for path in paths:
            conn = ops_status.open_readonly(path)
            self.assertIsNotNone(conn)
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("CREATE TABLE should_not_exist (value TEXT)")
            finally:
                conn.close()

        self.assertEqual({path: self.fingerprint(path) for path in paths}, before)

    def test_open_readonly_uses_mode_ro_uri(self):
        self.build_queue(paused=False)
        with mock.patch(
            "ops_status.sqlite3.connect", wraps=sqlite3.connect
        ) as connect:
            conn = ops_status.open_readonly(self.queue_db)
            conn.close()

        uri = connect.call_args.args[0]
        self.assertIn("?mode=ro", uri)
        self.assertIs(connect.call_args.kwargs["uri"], True)

    def test_open_readonly_returns_none_for_missing_or_memory(self):
        self.assertIsNone(ops_status.open_readonly(str(self.root / "missing.db")))
        self.assertIsNone(ops_status.open_readonly(":memory:"))

    # ------------------------------------------------------------------ mã thoát

    def test_bad_configuration_exits_2(self):
        cases = (
            ({"OPS_REPORT_QUEUES": "ops"}, "OPS_REPORT_QUEUES"),
            ({"DISPATCHER_MAX_STEP_ATTEMPTS": "0"}, "DISPATCHER_MAX_STEP_ATTEMPTS"),
            ({"REPORT_TIMEZONE": "Not/AZone"}, "REPORT_TIMEZONE"),
        )
        for extra, expected in cases:
            with self.subTest(expected):
                self.out, self.err = io.StringIO(), io.StringIO()
                self.env.update(extra)
                code = self.run_status(["--json"])
                self.assertEqual(code, 2)
                self.assertEqual(self.out.getvalue(), "")
                self.assertIn(expected, self.err.getvalue())
                self.assertNotIn("Traceback", self.err.getvalue())
                self.env = {
                    key: value
                    for key, value in self.env.items()
                    if key not in extra
                }

    def test_unknown_argument_exits_2(self):
        code = self.run_status(["--watch"])

        self.assertEqual(code, 2)
        self.assertEqual(self.out.getvalue(), "")
        self.assertIn("python3 -m ops_status", self.err.getvalue())


LEGACY_DISPATCHER_SCHEMA = """
CREATE TABLE dispatcher_jobs (
    content_id      TEXT PRIMARY KEY,
    card_number     INTEGER NOT NULL UNIQUE,
    state           TEXT NOT NULL,
    reason          TEXT,
    script_hash     TEXT,
    script_summary  TEXT,
    script_request  TEXT,
    render_token    TEXT,
    package_hash    TEXT,
    package_request TEXT,
    last_error      TEXT,
    card_status     TEXT,
    card_comment    TEXT,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
"""


class TimelineTest(unittest.TestCase):
    """Dòng thời gian T036: sự kiện bước, hai lần chờ duyệt, đăng và tổng."""

    CONTENT_ID = "vn-0001"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.dispatcher_db = str(self.root / "ops-dispatcher.db")
        self.approvals_db = str(self.root / "ops-approvals.db")
        self.queue_db = str(self.root / "ops.db")
        self.env = {
            "DISPATCHER_STATE_DB": self.dispatcher_db,
            "APPROVAL_STATE_DB": self.approvals_db,
            "OPS_REPORT_QUEUES": f"ops={self.queue_db}",
            "REPORT_TIMEZONE": "Asia/Saigon",
        }
        self.t0 = NOW - 10_000.0
        # Đồng hồ store đi theo mốc từng bước để sự kiện có thời gian thật.
        self.dispatcher_clock = {"now": self.t0}
        self.out = io.StringIO()
        self.err = io.StringIO()

    def tearDown(self):
        self.tmp.cleanup()

    # ------------------------------------------------------------------ dữ liệu

    def step(self, store, expected, new_state, at, **fields):
        self.dispatcher_clock["now"] = at
        self.assertTrue(
            store.update(
                self.CONTENT_ID,
                expected_state=expected,
                new_state=new_state,
                now=at,
                **fields,
            )
        )

    def build_lifecycle(self):
        """Chu kỳ đầy đủ với mốc cố định: 10+1+15+40+5+1+10 phút rồi đăng 20 phút."""
        t0 = self.t0
        self.dispatcher_clock["now"] = t0
        store = DispatcherStore(
            self.dispatcher_db, clock=lambda: self.dispatcher_clock["now"]
        )
        try:
            store.create(content_id=self.CONTENT_ID, card_number=7, now=t0)
            self.step(store, dispatcher.NEW, dispatcher.TEXT_DONE, t0 + 600)
            self.step(
                store,
                dispatcher.TEXT_DONE,
                dispatcher.SCRIPT_REVIEW,
                t0 + 660,
                script_request="ScriptAA",
            )
            self.step(
                store,
                dispatcher.SCRIPT_REVIEW,
                dispatcher.RENDERING,
                t0 + 1_560,
            )
            self.step(
                store, dispatcher.RENDERING, dispatcher.RENDERED, t0 + 3_960
            )
            self.step(store, dispatcher.RENDERED, dispatcher.PACKAGED, t0 + 4_260)
            self.step(
                store,
                dispatcher.PACKAGED,
                dispatcher.PACKAGE_REVIEW,
                t0 + 4_320,
                package_request="PackBBBB",
            )
            self.step(
                store,
                dispatcher.PACKAGE_REVIEW,
                dispatcher.QUEUED,
                t0 + 4_920,
            )
        finally:
            store.close()

        approvals = ApprovalStore(self.approvals_db)
        try:
            approvals.create_request(
                short_id="ScriptAA",
                kind="script",
                content_id=self.CONTENT_ID,
                created_at=t0 + 660,
            )
            approvals.decide(
                "ScriptAA", "approved", decided_by=111, decided_at=t0 + 1_560
            )
            approvals.create_request(
                short_id="PackBBBB",
                kind="package",
                content_id=self.CONTENT_ID,
                created_at=t0 + 4_320,
            )
            approvals.decide(
                "PackBBBB", "approved", decided_by=111, decided_at=t0 + 4_920
            )
        finally:
            approvals.close()

        with mock.patch("ops_queue.time.time", return_value=t0 + 6_120):
            queue = OpsQueue(self.queue_db)
            try:
                queue.approve(
                    self.CONTENT_ID,
                    "telegram-main",
                    "hash-vn-0001",
                    run_at=t0 + 4_920,
                )
                queue.publish_due(
                    t0 + 6_120,
                    FakePlatform(),
                    lambda content_id: "hash-vn-0001",
                )
            finally:
                queue.close()

    def build_legacy_job(self):
        """DB tạo trước thay đổi: có job nhưng chưa có bảng ``job_events``."""
        conn = sqlite3.connect(self.dispatcher_db)
        try:
            conn.executescript(LEGACY_DISPATCHER_SCHEMA)
            conn.execute(
                "INSERT INTO dispatcher_jobs"
                " (content_id, card_number, state, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    self.CONTENT_ID,
                    7,
                    dispatcher.SCRIPT_REVIEW,
                    NOW - 5_000,
                    NOW - 100,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------ tiện ích

    def run_timeline(self, argv=None):
        return ops_status.main(
            ["timeline", self.CONTENT_ID] if argv is None else argv,
            env=self.env,
            clock=lambda: NOW,
            stdout=self.out,
            stderr=self.err,
        )

    def fingerprint(self, path):
        data = pathlib.Path(path).read_bytes()
        stat = pathlib.Path(path).stat()
        return hashlib.sha256(data).hexdigest(), stat.st_mtime_ns

    # ------------------------------------------------------------------ văn bản

    def test_human_output_maps_the_time_log_codes(self):
        self.build_lifecycle()

        code = self.run_timeline()

        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(self.err.getvalue(), "")
        text = self.out.getvalue()
        self.assertIn("Timeline vn-0001 —", text)
        self.assertIn("(Asia/Saigon)", text)
        self.assertIn("new → text_done", text)
        self.assertIn("kich-ban", text)
        self.assertIn("giong-doc+dung", text)
        self.assertIn("caption", text)
        self.assertEqual(text.count("Waiting for the Director"), 2)
        self.assertIn("script", text)
        self.assertIn("package", text)
        self.assertIn("ops · telegram-main", text)
        self.assertIn("- kich-ban: 10 minutes", text)
        self.assertIn("- giong-doc+dung: 40 minutes", text)
        self.assertIn("- caption: 5 minutes", text)
        self.assertIn("- duyet-sua: 25 minutes", text)
        self.assertIn("- dang: 20 minutes", text)
        self.assertIn("Total: 1 hour 42 minutes", text)

    def test_json_output_has_steps_waits_publishes_and_total(self):
        self.build_lifecycle()

        code = self.run_timeline(["timeline", self.CONTENT_ID, "--json"])

        self.assertEqual(code, 0, self.err.getvalue())
        data = json.loads(self.out.getvalue())
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["content_id"], self.CONTENT_ID)
        self.assertEqual(data["generated_at"], NOW)
        self.assertEqual(data["timezone"], "Asia/Saigon")
        self.assertIs(data["present"], True)
        self.assertEqual(data["state"], "queued")

        steps = data["steps"]
        self.assertEqual(
            [(step["from_state"], step["to_state"]) for step in steps],
            [
                ("new", "text_done"),
                ("text_done", "script_review"),
                ("script_review", "rendering"),
                ("rendering", "rendered"),
                ("rendered", "packaged"),
                ("packaged", "package_review"),
                ("package_review", "queued"),
            ],
        )
        self.assertEqual(steps[0]["start_at"], self.t0)
        self.assertEqual(steps[0]["duration_seconds"], 600.0)
        self.assertEqual(steps[0]["code"], "kich-ban")
        self.assertEqual(steps[2]["duration_seconds"], 900.0)
        self.assertIsNone(steps[2]["code"])
        self.assertEqual(steps[3]["code"], "giong-doc+dung")
        self.assertEqual(steps[4]["code"], "caption")
        self.assertEqual(steps[-1]["start_at"], self.t0 + 4_320)
        self.assertEqual(steps[-1]["duration_seconds"], 600.0)
        self.assertIsNone(steps[-1]["code"])

        waits = {wait["kind"]: wait for wait in data["approval_waits"]}
        self.assertEqual(set(waits), {"script", "package"})
        self.assertEqual(waits["script"]["label"], "Waiting for the Director")
        self.assertEqual(waits["script"]["short_id"], "ScriptAA")
        self.assertEqual(waits["script"]["created_at"], self.t0 + 660)
        self.assertEqual(waits["script"]["decided_at"], self.t0 + 1_560)
        self.assertEqual(waits["script"]["duration_seconds"], 900.0)
        self.assertEqual(waits["package"]["duration_seconds"], 600.0)

        self.assertEqual(len(data["publishes"]), 1)
        publish = data["publishes"][0]
        self.assertEqual(publish["queue"], "ops")
        self.assertEqual(publish["account"], "telegram-main")
        self.assertEqual(publish["state"], "sent")
        self.assertEqual(publish["run_at"], self.t0 + 4_920)
        self.assertEqual(publish["sent_at"], self.t0 + 6_120)
        self.assertEqual(publish["duration_seconds"], 1_200.0)
        self.assertEqual(publish["remote_id"], "remote-1")

        self.assertEqual(
            data["codes"],
            {
                "kich-ban": 600.0,
                "giong-doc+dung": 2_400.0,
                "caption": 300.0,
                "duyet-sua": 1_500.0,
                "dang": 1_200.0,
            },
        )
        self.assertEqual(data["total_seconds"], 6_120.0)

    def test_old_job_without_events_is_missing_data_not_an_error(self):
        self.build_legacy_job()

        code = self.run_timeline(["timeline", self.CONTENT_ID, "--json"])

        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(self.err.getvalue(), "")
        data = json.loads(self.out.getvalue())
        self.assertIs(data["present"], True)
        self.assertEqual(data["state"], "script_review")
        self.assertEqual(data["steps"], [])
        self.assertEqual(
            data["codes"],
            {
                "kich-ban": None,
                "giong-doc+dung": None,
                "caption": None,
                "duyet-sua": None,
                "dang": None,
            },
        )
        self.assertIsNone(data["total_seconds"])
        self.assertEqual(len(data["approval_waits"]), 2)
        self.assertIsNone(data["approval_waits"][0]["duration_seconds"])
        self.assertEqual(data["publishes"], [])

        self.out = io.StringIO()
        code = self.run_timeline()
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertIn("no data yet", self.out.getvalue())

        # Lệnh chỉ đọc không được tạo bảng mới trên DB cũ.
        conn = sqlite3.connect(self.dispatcher_db)
        try:
            self.assertEqual(
                conn.execute("PRAGMA table_info(job_events)").fetchall(), []
            )
        finally:
            conn.close()

    def test_non_contiguous_events_are_missing_data_and_total_uses_the_last_chain(self):
        self.build_lifecycle()
        # Mô phỏng sự kiện bị thiếu: job tạo trước migration hoặc Ops cũ ghi
        # trong lúc deploy, nên chuỗi nhảy từ text_done sang rendering.
        conn = sqlite3.connect(self.dispatcher_db)
        try:
            conn.execute(
                "DELETE FROM job_events WHERE content_id = ? AND to_state = ?",
                (self.CONTENT_ID, dispatcher.SCRIPT_REVIEW),
            )
            conn.commit()
        finally:
            conn.close()

        code = self.run_timeline(["timeline", self.CONTENT_ID, "--json"])

        self.assertEqual(code, 0, self.err.getvalue())
        data = json.loads(self.out.getvalue())
        steps = {
            (step["from_state"], step["to_state"]): step
            for step in data["steps"]
        }
        self.assertEqual(
            steps[("new", "text_done")]["duration_seconds"], 600.0
        )
        gap = steps[("script_review", "rendering")]
        self.assertIsNone(gap["start_at"])
        self.assertIsNone(gap["duration_seconds"])
        self.assertIsNone(gap["code"])
        self.assertEqual(
            steps[("rendering", "rendered")]["duration_seconds"], 2_400.0
        )
        self.assertEqual(data["codes"]["kich-ban"], 600.0)
        self.assertEqual(data["codes"]["duyet-sua"], 1_500.0)
        # Tổng chỉ tính chuỗi liền mạch cuối, từ sự kiện rendering.
        self.assertEqual(data["total_start"], self.t0 + 1_560)
        self.assertEqual(data["total_seconds"], 6_120.0 - 1_560.0)

        self.out = io.StringIO()
        code = self.run_timeline()
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertIn(
            "script_review → rendering · start no data yet",
            self.out.getvalue(),
        )

    def test_history_starting_mid_flight_keeps_the_first_transition(self):
        self.build_lifecycle()
        # Job đã chạy từ trước khi có job_events (hoặc Ops cũ tạo trong lúc
        # deploy): bảng chỉ còn từ chuyển tiếp text_done → script_review.
        conn = sqlite3.connect(self.dispatcher_db)
        try:
            conn.execute(
                "DELETE FROM job_events WHERE content_id = ?"
                " AND (from_state IS NULL OR to_state = ?)",
                (self.CONTENT_ID, dispatcher.TEXT_DONE),
            )
            conn.commit()
        finally:
            conn.close()

        code = self.run_timeline(["timeline", self.CONTENT_ID, "--json"])

        self.assertEqual(code, 0, self.err.getvalue())
        data = json.loads(self.out.getvalue())
        first = data["steps"][0]
        self.assertEqual(
            (first["from_state"], first["to_state"]),
            (dispatcher.TEXT_DONE, dispatcher.SCRIPT_REVIEW),
        )
        self.assertIsNone(first["start_at"])
        self.assertEqual(first["end_at"], self.t0 + 660)
        self.assertIsNone(first["duration_seconds"])
        self.assertIsNone(first["code"])
        # Chuyển tiếp sau đó vẫn nối tiếp bình thường.
        self.assertEqual(data["steps"][1]["start_at"], self.t0 + 660)
        self.assertEqual(data["steps"][1]["duration_seconds"], 900.0)
        self.assertIsNone(data["codes"]["kich-ban"])
        self.assertEqual(data["total_start"], self.t0 + 660)

        self.out = io.StringIO()
        code = self.run_timeline()
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertIn(
            "text_done → script_review · start no data yet",
            self.out.getvalue(),
        )

    def test_unknown_content_id_is_missing_data(self):
        self.build_lifecycle()

        code = ops_status.main(
            ["timeline", "vn-9999"],
            env=self.env,
            clock=lambda: NOW,
            stdout=self.out,
            stderr=self.err,
        )

        self.assertEqual(code, 0, self.err.getvalue())
        self.assertIn("no data yet", self.out.getvalue())

    def test_publish_remote_id_is_sanitized_and_capped(self):
        self.dispatcher_clock["now"] = self.t0
        store = DispatcherStore(
            self.dispatcher_db, clock=lambda: self.dispatcher_clock["now"]
        )
        try:
            store.create(
                content_id=self.CONTENT_ID, card_number=7, now=self.t0
            )
        finally:
            store.close()

        raw_remote_id = (
            "https://api.example.test/x /srv/ops/secret.db"
            " token=abcdefghijklmnopqrstuvwxyz0123456789 " + "ghi-chu " * 200
        )

        class UnsafePlatform:
            def find_by_key(self, key):
                return None

            def publish(self, key, payload):
                return raw_remote_id

        with mock.patch("ops_queue.time.time", return_value=self.t0 + 60):
            queue = OpsQueue(self.queue_db)
            try:
                queue.approve(
                    self.CONTENT_ID,
                    "telegram-main",
                    "hash-vn-0001",
                    run_at=self.t0,
                )
                queue.publish_due(
                    self.t0 + 60,
                    UnsafePlatform(),
                    lambda content_id: "hash-vn-0001",
                )
            finally:
                queue.close()

        code = self.run_timeline(["timeline", self.CONTENT_ID, "--json"])

        self.assertEqual(code, 0, self.err.getvalue())
        remote_id = json.loads(self.out.getvalue())["publishes"][0]["remote_id"]
        self.assertIn("[url]", remote_id)
        self.assertIn("[path]", remote_id)
        self.assertIn("[token]", remote_id)
        self.assertNotIn("https://", remote_id)
        self.assertNotIn("/srv/", remote_id)
        self.assertNotIn(
            "abcdefghijklmnopqrstuvwxyz0123456789", remote_id
        )
        self.assertLessEqual(len(remote_id), dispatcher.MAX_ERROR_CHARS)

    def test_timeline_command_does_not_modify_the_databases(self):
        self.build_lifecycle()
        paths = (self.dispatcher_db, self.approvals_db, self.queue_db)
        before = {path: self.fingerprint(path) for path in paths}

        self.assertEqual(self.run_timeline(), 0)
        self.out = io.StringIO()
        self.assertEqual(
            self.run_timeline(["timeline", self.CONTENT_ID, "--json"]), 0
        )

        self.assertEqual({path: self.fingerprint(path) for path in paths}, before)

    def test_timeline_arguments_are_validated(self):
        for argv in (["timeline"], ["timeline", "vn-0001", "extra"], ["timeline", "--watch"]):
            with self.subTest(argv):
                self.out, self.err = io.StringIO(), io.StringIO()
                code = self.run_timeline(argv)
                self.assertEqual(code, 2)
                self.assertEqual(self.out.getvalue(), "")
                self.assertIn("python3 -m ops_status", self.err.getvalue())


INTAKE_HEADING = "Board cards (Kanban intake, KANBAN_INTAKE_STATE_DB)"


class IntakeStatusTest(unittest.TestCase):
    """Sổ nhận thẻ Kanban trong trạng thái Ops (T069), đọc chỉ đọc."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.intake_db = str(self.root / "ops-kanban-intake.db")
        self.dispatcher_db = str(self.root / "ops-dispatcher.db")
        self.env = {
            "KANBAN_INTAKE_STATE_DB": self.intake_db,
            "DISPATCHER_STATE_DB": self.dispatcher_db,
            "APPROVAL_STATE_DB": str(self.root / "ops-approvals.db"),
            "OPS_REPORT_QUEUES": f"ops={self.root / 'ops.db'}",
            "REPORT_TIMEZONE": "Asia/Saigon",
        }
        self.out = io.StringIO()
        self.err = io.StringIO()

    def tearDown(self):
        self.tmp.cleanup()

    # ------------------------------------------------------------------ dữ liệu

    def create_schema(self):
        store = kanban_intake.IntakeStore(self.intake_db)
        store.close()

    def insert(
        self, task_id, issue_number, content_id, state, created_at, updated_at
    ):
        conn = sqlite3.connect(self.intake_db)
        try:
            conn.execute(
                "INSERT INTO kanban_intake"
                " (task_id, issue_number, content_id, state, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (task_id, issue_number, content_id, state, created_at, updated_at),
            )
            conn.commit()
        finally:
            conn.close()

    def build_rejected_job(self, content_id="vn-0400", card_number=400):
        store = DispatcherStore(self.dispatcher_db, clock=lambda: NOW - 600)
        try:
            store.create(content_id=content_id, card_number=card_number, now=NOW - 600)
            self.assertTrue(
                store.update(
                    content_id,
                    expected_state=dispatcher.NEW,
                    new_state=dispatcher.REJECTED,
                    now=NOW - 300,
                    reason="Thẻ đã đóng",
                )
            )
        finally:
            store.close()

    # ------------------------------------------------------------------ tiện ích

    def run_status(self, argv=None):
        return ops_status.main(
            [] if argv is None else argv,
            env=self.env,
            clock=lambda: NOW,
            stdout=self.out,
            stderr=self.err,
        )

    def status_json(self):
        code = self.run_status(["--json"])
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(self.err.getvalue(), "")
        return json.loads(self.out.getvalue())

    def local_time(self, epoch):
        return dt.datetime.fromtimestamp(epoch, ZoneInfo("Asia/Saigon")).strftime(
            "%d/%m/%Y %H:%M"
        )

    # ------------------------------------------------------------------ DB thiếu

    def test_missing_database_reports_no_data_without_error(self):
        data = self.status_json()

        intake = data["intake"]
        self.assertIs(intake["present"], False)
        self.assertEqual(
            intake["counts"],
            {
                "created": 0,
                "cancelled": 0,
                "rejected": 0,
                "error": 0,
                "other": 0,
            },
        )
        self.assertEqual(intake["total"], 0)
        self.assertEqual(intake["recent"], [])
        self.assertEqual(
            intake["duplicates"], {"issue_numbers": [], "content_ids": []}
        )
        self.assertEqual(intake["cancelled"], [])
        self.assertFalse(pathlib.Path(self.intake_db).exists())

        self.out = io.StringIO()
        code = self.run_status()
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertIn(f"{INTAKE_HEADING}: none yet", self.out.getvalue())

        # JSON cũ vẫn còn nguyên và version không đổi khi chỉ thêm khóa.
        self.assertEqual(data["version"], 1)
        for key in ("generated_at", "timezone", "failing", "dispatcher", "approvals"):
            self.assertIn(key, data)
        self.assertEqual(set(data["queues"]), {"ops"})

    def test_missing_table_is_empty_instead_of_an_error(self):
        sqlite3.connect(self.intake_db).close()

        data = self.status_json()

        self.assertIs(data["intake"]["present"], True)
        self.assertEqual(data["intake"]["total"], 0)
        self.assertEqual(data["intake"]["recent"], [])

        self.out = io.StringIO()
        code = self.run_status()
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertIn(f"{INTAKE_HEADING}: 0 cards", self.out.getvalue())
        self.assertIn("No cards yet.", self.out.getvalue())

    def test_unreadable_intake_db_does_not_break_status(self):
        pathlib.Path(self.intake_db).write_bytes(b"not a sqlite database at all" * 100)
        code = self.run_status(["--json"])
        self.assertEqual(code, 0, self.err.getvalue())
        data = json.loads(self.out.getvalue())
        self.assertIn("dispatcher", data)
        self.assertEqual(data["intake"]["error"], "unreadable")

    def test_cancelled_list_is_capped(self):
        self.create_schema()
        for index in range(15):
            self.insert(
                f"t_{index:02d}", 500 + index, f"vn-{500 + index:04d}",
                "cancelled", NOW - 1000 + index, NOW - 500 + index,
            )
        data = ops_status.collect_status(self.env, NOW)
        self.assertEqual(len(data["intake"]["cancelled"]), 10)
        self.assertEqual(data["intake"]["counts"]["cancelled"], 15)

    def test_default_database_path_comes_from_kanban_intake(self):
        self.create_schema()
        self.insert("t_a", 10, "vn-0010", "created", NOW - 60, NOW - 60)
        del self.env["KANBAN_INTAKE_STATE_DB"]

        with mock.patch.object(
            kanban_intake, "DEFAULT_STATE_DB", self.intake_db
        ):
            data = self.status_json()

        self.assertIs(data["intake"]["present"], True)
        self.assertEqual(data["intake"]["total"], 1)

    # ------------------------------------------------------------------ số liệu

    def test_state_counts_and_last_ten_ordering(self):
        self.create_schema()
        for index in range(12):
            self.insert(
                f"t_{index:02d}",
                200 + index,
                f"vn-{index:04d}",
                "created",
                NOW - 5000 + index,
                NOW - 1000 + index * 60,
            )

        data = self.status_json()

        intake = data["intake"]
        self.assertIs(intake["present"], True)
        self.assertEqual(intake["total"], 12)
        self.assertEqual(intake["counts"]["created"], 12)
        self.assertEqual(intake["counts"]["other"], 0)
        self.assertEqual(len(intake["recent"]), 10)
        self.assertEqual(
            [record["task_id"] for record in intake["recent"]],
            [f"t_{index:02d}" for index in range(11, 1, -1)],
        )
        newest = intake["recent"][0]
        self.assertEqual(newest["issue_number"], 211)
        self.assertEqual(newest["content_id"], "vn-0011")
        self.assertEqual(newest["created_at"], NOW - 5000 + 11)
        self.assertEqual(newest["updated_at"], NOW - 1000 + 11 * 60)

    def test_unknown_states_are_counted_as_other(self):
        self.create_schema()
        for index, state in enumerate(
            ("created", "cancelled", "rejected", "error", "mystery")
        ):
            self.insert(f"t_{index}", 300 + index, None, state, NOW, NOW + index)

        intake = self.status_json()["intake"]

        self.assertEqual(intake["total"], 5)
        self.assertEqual(
            intake["counts"],
            {
                "created": 1,
                "cancelled": 1,
                "rejected": 1,
                "error": 1,
                "other": 1,
            },
        )

    def test_duplicate_issue_numbers_and_content_ids_are_reported(self):
        self.create_schema()
        self.insert("t_a", 500, "vn-0500", "created", NOW - 40, NOW - 40)
        self.insert("t_b", 500, "vn-0501", "created", NOW - 30, NOW - 30)
        self.insert("t_c", 501, "vn-0501", "created", NOW - 20, NOW - 20)
        self.insert("t_d", 502, None, "created", NOW - 10, NOW - 10)
        self.insert("t_e", 503, None, "created", NOW, NOW)

        intake = self.status_json()["intake"]

        self.assertEqual(
            intake["duplicates"]["issue_numbers"],
            [{"issue_number": 500, "task_ids": ["t_a", "t_b"]}],
        )
        self.assertEqual(
            intake["duplicates"]["content_ids"],
            [{"content_id": "vn-0501", "task_ids": ["t_b", "t_c"]}],
        )

    def test_cancelled_records_show_the_dispatcher_job_state(self):
        self.create_schema()
        self.build_rejected_job()
        self.insert("t_k1", 400, "vn-0400", "cancelled", NOW - 90, NOW - 60)
        self.insert("t_k2", 401, "vn-0401", "cancelled", NOW - 90, NOW - 30)
        self.insert("t_k3", 402, None, "cancelled", NOW - 90, NOW - 20)
        self.insert("t_k4", 403, "vn-0403", "created", NOW - 90, NOW - 10)

        data = self.status_json()

        cancelled = data["intake"]["cancelled"]
        self.assertEqual(
            [(item["task_id"], item["dispatcher_state"]) for item in cancelled],
            [("t_k2", None), ("t_k1", "rejected")],
        )
        self.out = io.StringIO()
        code = self.run_status()
        self.assertEqual(code, 0, self.err.getvalue())
        text = self.out.getvalue()
        self.assertIn("Cancelled: t_k1 · vn-0400 · Dispatcher: rejected", text)
        self.assertIn("Cancelled: t_k2 · vn-0401 · Dispatcher: no job", text)
        self.assertNotIn("Cancelled: t_k3", text)

    # ------------------------------------------------------------------ an toàn

    def test_card_titles_and_bodies_never_leak_and_recent_fields_are_fixed(self):
        self.create_schema()
        self.insert("t_a", 600, "vn-0600", "created", NOW - 60, NOW - 60)
        conn = sqlite3.connect(self.intake_db)
        try:
            conn.execute("CREATE TABLE kanban_cards (title TEXT, body TEXT)")
            conn.execute(
                "INSERT INTO kanban_cards VALUES (?, ?)",
                ("TIÊU-ĐỀ-BÍ-MẬT", "THÂN-THẺ-BÍ-MẬT"),
            )
            conn.commit()
        finally:
            conn.close()

        data = self.status_json()

        self.assertEqual(
            set(data["intake"]["recent"][0]),
            {
                "task_id",
                "issue_number",
                "content_id",
                "state",
                "created_at",
                "updated_at",
            },
        )
        self.out = io.StringIO()
        self.assertEqual(self.run_status(), 0, self.err.getvalue())
        dumped = json.dumps(data, ensure_ascii=False) + self.out.getvalue()
        self.assertNotIn("TIÊU-ĐỀ-BÍ-MẬT", dumped)
        self.assertNotIn("THÂN-THẺ-BÍ-MẬT", dumped)

    def test_reading_the_ledger_leaves_the_database_unchanged(self):
        self.create_schema()
        self.insert("t_a", 700, "vn-0700", "created", NOW - 60, NOW - 60)
        before = self.fingerprint(self.intake_db)

        self.status_json()

        self.assertEqual(self.fingerprint(self.intake_db), before)
        conn = ops_status.open_readonly(self.intake_db)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("CREATE TABLE should_not_exist (value TEXT)")
        finally:
            conn.close()

    def fingerprint(self, path):
        data = pathlib.Path(path).read_bytes()
        stat = pathlib.Path(path).stat()
        return hashlib.sha256(data).hexdigest(), stat.st_mtime_ns

    # ------------------------------------------------------------------ văn bản

    def test_text_output_has_the_english_intake_block(self):
        self.create_schema()
        self.build_rejected_job()
        self.insert("t_k1", 400, "vn-0400", "cancelled", NOW - 120, NOW - 60)
        self.insert("t_c1", 401, "vn-0401", "created", NOW - 60, NOW)

        code = self.run_status()

        self.assertEqual(code, 0, self.err.getvalue())
        text = self.out.getvalue()
        self.assertIn(f"{INTAKE_HEADING}: 2 cards", text)
        self.assertIn(
            "By state: created: 1 · cancelled: 1 · rejected: 0"
            " · error: 0 · other: 0",
            text,
        )
        self.assertIn("Latest:", text)
        self.assertIn(
            f"- t_c1 · Issue #401 · vn-0401 · created"
            f" · created at {self.local_time(NOW - 60)}"
            f" · updated at {self.local_time(NOW)}",
            text,
        )
        self.assertIn(
            f"- t_k1 · Issue #400 · vn-0400 · cancelled"
            f" · created at {self.local_time(NOW - 120)}"
            f" · updated at {self.local_time(NOW - 60)}",
            text,
        )
        self.assertIn("Cancelled: t_k1 · vn-0400 · Dispatcher: rejected", text)
        self.assertIn("Duplicate issue/content_id: none", text)
        self.assertNotIn("exit code 1", text)


class FakeScheduledPlatform(FakePlatform):
    """Nền tảng giả thêm ``cancel_scheduled`` để hủy video đã hẹn (T075)."""

    def __init__(self):
        self.deleted = []

    def cancel_scheduled(self, remote_id):
        self.deleted.append(remote_id)


class ScheduledPublishStatusTest(unittest.TestCase):
    """Video hẹn giờ và sổ hủy hẹn trong trạng thái Ops (T075), đọc chỉ đọc."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.queue_db = str(self.root / "ops.db")
        self.env = {
            "DISPATCHER_STATE_DB": str(self.root / "missing-dispatcher.db"),
            "APPROVAL_STATE_DB": str(self.root / "missing-approvals.db"),
            "OPS_REPORT_QUEUES": f"youtube-main={self.queue_db}",
            "REPORT_TIMEZONE": "Asia/Saigon",
        }
        self.out = io.StringIO()
        self.err = io.StringIO()

    def tearDown(self):
        self.tmp.cleanup()

    # ------------------------------------------------------------------ dữ liệu

    def build_scheduled(self):
        """Một job hẹn giờ còn lên, một job đã hủy, một job đã qua giờ, một job đăng ngay."""
        queue = OpsQueue(self.queue_db, max_retries=0)
        platform = FakeScheduledPlatform()
        try:
            queue.approve(
                "vn-1001", "youtube-main", "h1",
                run_at=NOW - 60, publish_at=NOW + 3600,
            )
            queue.approve(
                "vn-1002", "youtube-main", "h2",
                run_at=NOW - 60, publish_at=NOW + 7200,
            )
            queue.approve(
                "vn-1003", "youtube-main", "h3",
                run_at=NOW - 60, publish_at=NOW - 3600,
            )
            queue.approve(
                "vn-1004", "youtube-main", "h4", run_at=NOW + 3600
            )
            hashes = {
                "vn-1001": "h1",
                "vn-1002": "h2",
                "vn-1003": "h3",
                "vn-1004": "h4",
            }
            queue.publish_due(NOW, platform, lambda cid: hashes.get(cid))
            queue.attach_platform(platform)
            self.assertIsNotNone(
                queue.cancel_scheduled("vn-1002", "youtube-main", NOW, reason=RAW_ERROR)
            )
        finally:
            queue.close()
        return platform

    def insert_cancellation(
        self, content_id, account, publish_at, cancelled_at, reason="cancel"
    ):
        """Ghi thẳng một dòng sổ khi test cần dữ liệu không đi qua ``cancel_scheduled``."""
        conn = sqlite3.connect(self.queue_db)
        try:
            conn.execute(
                "INSERT INTO scheduled_cancellations"
                " (content_id, account, remote_id, publish_at, cancelled_at, reason)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (content_id, account, "remote-x", publish_at, cancelled_at, reason),
            )
            conn.commit()
        finally:
            conn.close()

    def create_old_schema(self, with_ledger=False, with_publish_at=False):
        """DB hàng đợi kiểu trước T075: không cột ``publish_at``, không sổ hủy."""
        columns = [
            "content_id TEXT NOT NULL",
            "account TEXT NOT NULL",
            "approved_hash TEXT NOT NULL",
            "state TEXT NOT NULL",
            "remote_id TEXT",
            "attempts INTEGER NOT NULL DEFAULT 0",
            "next_attempt_at REAL NOT NULL",
            "run_at REAL NOT NULL",
            "last_error TEXT",
            "updated_at REAL NOT NULL",
        ]
        if with_publish_at:
            columns.append("publish_at REAL")
        conn = sqlite3.connect(self.queue_db)
        try:
            conn.execute(
                "CREATE TABLE jobs ("
                + ", ".join(columns)
                + ", PRIMARY KEY (content_id, account))"
            )
            conn.execute(
                "INSERT INTO jobs (content_id, account, approved_hash, state,"
                " attempts, next_attempt_at, run_at, updated_at"
                + (", publish_at" if with_publish_at else "")
                + ") VALUES (?, ?, ?, ?, ?, ?, ?, ?"
                + (", ?" if with_publish_at else "")
                + ")",
                (
                    ("vn-0901", "youtube-main", "h1", "queued", 0,
                     NOW - 60, NOW - 60, NOW - 60)
                    + ((NOW + 3600,) if with_publish_at else ())
                ),
            )
            if with_ledger:
                conn.execute(
                    "CREATE TABLE scheduled_cancellations ("
                    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    " content_id TEXT NOT NULL, account TEXT NOT NULL,"
                    " remote_id TEXT NOT NULL, publish_at REAL NOT NULL,"
                    " cancelled_at REAL NOT NULL, reason TEXT NOT NULL)"
                )
                conn.execute(
                    "INSERT INTO scheduled_cancellations"
                    " (content_id, account, remote_id, publish_at, cancelled_at, reason)"
                    " VALUES ('vn-0902', 'youtube-main', 'remote-9', ?, ?, 'cancel')",
                    (NOW + 7200, NOW - 300),
                )
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------ tiện ích

    def run_status(self, argv=None):
        return ops_status.main(
            [] if argv is None else argv,
            env=self.env,
            clock=lambda: NOW,
            stdout=self.out,
            stderr=self.err,
        )

    def status_json(self):
        code = self.run_status(["--json"])
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(self.err.getvalue(), "")
        return json.loads(self.out.getvalue())

    def scheduled(self):
        return self.status_json()["queues"]["youtube-main"]["scheduled"]

    def local_time(self, epoch):
        return dt.datetime.fromtimestamp(epoch, ZoneInfo("Asia/Saigon")).strftime(
            "%d/%m/%Y %H:%M"
        )

    def fingerprint(self, path):
        data = pathlib.Path(path).read_bytes()
        stat = pathlib.Path(path).stat()
        return hashlib.sha256(data).hexdigest(), stat.st_mtime_ns

    # ------------------------------------------------------------------ JSON

    def test_json_shows_upcoming_publishes_and_the_cancellation_ledger(self):
        self.build_scheduled()

        scheduled = self.scheduled()

        self.assertEqual(
            scheduled["upcoming"],
            [
                {
                    "content_id": "vn-1001",
                    "account": "youtube-main",
                    "state": "sent",
                    "publish_at": NOW + 3600,
                }
            ],
        )
        self.assertEqual(len(scheduled["cancellations"]), 1)
        cancellation = scheduled["cancellations"][0]
        self.assertEqual(cancellation["content_id"], "vn-1002")
        self.assertEqual(cancellation["account"], "youtube-main")
        self.assertEqual(cancellation["publish_at"], NOW + 7200)
        self.assertEqual(cancellation["cancelled_at"], NOW)
        self.assertEqual(cancellation["outcome"], "cancelled")
        self.assertEqual(
            cancellation["reason"], "gọi [url] lỗi tại [path] [token]"
        )

    def test_cancellation_window_is_seven_days_newest_first(self):
        self.build_scheduled()
        self.insert_cancellation(
            "vn-0901", "youtube-main", NOW - 1000, NOW - 8 * 86400
        )
        self.insert_cancellation(
            "vn-0902", "youtube-main", NOW - 1000, NOW - 5
        )

        cancellations = self.scheduled()["cancellations"]

        self.assertEqual(
            [row["content_id"] for row in cancellations], ["vn-1002", "vn-0902"]
        )
        self.assertEqual(
            {row["content_id"]: row["outcome"] for row in cancellations},
            {"vn-1002": "cancelled", "vn-0902": "missing"},
        )

    def test_cancellation_outcome_shows_a_later_publish_attempt(self):
        self.build_scheduled()
        queue = OpsQueue(self.queue_db, max_retries=0)
        platform = FakeScheduledPlatform()
        try:
            queue.approve(
                "vn-1002", "youtube-main", "h2b",
                run_at=NOW - 60, publish_at=NOW + 10800,
            )
            queue.publish_due(NOW, platform, lambda content_id: "h2b")
        finally:
            queue.close()

        (cancellation,) = self.scheduled()["cancellations"]

        self.assertEqual(cancellation["outcome"], "sent")

    def test_old_queue_without_schedule_columns_omits_the_section(self):
        self.create_old_schema()

        data = self.status_json()

        self.assertIs(data["queues"]["youtube-main"]["present"], True)
        self.assertNotIn("scheduled", data["queues"]["youtube-main"])

    def test_missing_publish_at_column_keeps_the_ledger(self):
        self.create_old_schema(with_ledger=True)

        scheduled = self.scheduled()

        self.assertNotIn("upcoming", scheduled)
        self.assertEqual(len(scheduled["cancellations"]), 1)
        self.assertEqual(scheduled["cancellations"][0]["content_id"], "vn-0902")
        self.assertEqual(scheduled["cancellations"][0]["outcome"], "missing")

    def test_reading_scheduled_data_leaves_the_database_unchanged(self):
        self.build_scheduled()
        before = self.fingerprint(self.queue_db)

        self.status_json()

        self.assertEqual(self.fingerprint(self.queue_db), before)
        conn = ops_status.open_readonly(self.queue_db)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("CREATE TABLE should_not_exist (value TEXT)")
        finally:
            conn.close()

    # ------------------------------------------------------------------ văn bản

    def test_text_output_shows_scheduled_publishes_and_cancellations(self):
        self.build_scheduled()

        code = self.run_status()

        self.assertEqual(code, 0, self.err.getvalue())
        text = self.out.getvalue()
        self.assertIn("Scheduled: 1 video", text)
        self.assertIn(
            f"- vn-1001 · youtube-main · goes live {self.local_time(NOW + 3600)} · sent",
            text,
        )
        self.assertIn("Scheduled cancellations (7 days): 1", text)
        self.assertIn(
            f"- vn-1002 · cancelled {self.local_time(NOW)}"
            " · reason: gọi [url] lỗi tại [path] [token]"
            " · outcome: cancelled, video did not go live",
            text,
        )
        self.assertNotIn("https://", text)
        self.assertNotIn("/srv/", text)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz0123456789", text)


if __name__ == "__main__":
    unittest.main()
