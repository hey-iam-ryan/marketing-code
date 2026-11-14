"""Kiểm thử lệnh trạng thái chỉ đọc của Ops.

DB tạm được tạo bằng chính các store thật (``OpsQueue``, ``DispatcherStore``,
``ApprovalStore``) để schema khớp production; sau đó lệnh chỉ được mở bằng URI
``mode=ro``. Test phủ: nội dung văn bản, ``--json``, mã thoát, sanitize lỗi, DB thiếu
và bảo đảm không ghi (byte/mtime không đổi, ghi qua kết nối bị từ chối).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
"""
import hashlib
import io
import json
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import dispatcher  # noqa: E402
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
        self.env = {
            "DISPATCHER_STATE_DB": self.dispatcher_db,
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
        store = DispatcherStore(self.dispatcher_db)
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
            self.assertTrue(
                store.update(
                    "vn-0003",
                    expected_state=dispatcher.NEW,
                    new_state=dispatcher.TEXT_DONE,
                    now=NOW - 1800,
                )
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
        self.assertIn("Trạng thái Ops —", text)
        self.assertIn("(Asia/Saigon)", text)
        self.assertIn("Dispatcher (DISPATCHER_STATE_DB): 3 job", text)
        self.assertIn(
            "new: 1 · text_done: 1 · script_review: 0 · rendering: 0 · rendered: 0"
            " · packaged: 0 · package_review: 0 · queued: 1 · rejected: 0",
            text,
        )
        self.assertIn("vn-0001 · thẻ #11 · new · 1 giờ 0 phút", text)
        self.assertIn("đã dừng sau 5 lần thử", text)
        self.assertIn("vn-0003 · thẻ #13 · text_done · 30 phút", text)
        self.assertNotIn("vn-0002 · thẻ", text)
        self.assertIn("Duyệt (APPROVAL_STATE_DB): 1 yêu cầu chờ", text)
        self.assertIn("package · vn-0001 · AbCdEfGh · 2 giờ 0 phút", text)
        self.assertIn("Hết hiệu lực: 1 (tổng) · đã quyết định hôm nay: 1", text)
        self.assertIn(
            "- ops: đang tạm dừng · queued: 1 · sending: 0 · sent: 1 · failed: 1"
            " · cancelled: 0",
            text,
        )
        self.assertIn("vn-0003 · telegram-main · 1 lần thử", text)
        self.assertIn("mã thoát 1", text)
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
        self.assertGreaterEqual(self.out.getvalue().count("chưa có"), 3)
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
        self.assertNotIn("mã thoát 1", self.out.getvalue())
        self.assertIn("Không có job đang chạy hoặc lỗi.", self.out.getvalue())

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


if __name__ == "__main__":
    unittest.main()
