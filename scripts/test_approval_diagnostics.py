"""Kiểm thử phần đọc dữ liệu và kết luận của chẩn đoán duyệt Telegram.

Không chạy Docker, không gọi mạng: mọi đầu vào là fixture giống dữ liệu probe trong
container ``ops`` và log Ops. Chạy:

    python3 -m unittest discover -s scripts -p 'test_*.py'
"""
from __future__ import annotations

import copy
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import approval_diagnostics as ad  # noqa: E402

NOW = 1_800_000_000.0
BOT_TOKEN = "123456789:" + "A" * 35
CHAT_ID = "-1001234567890"
USER_ID = "987654321"
APPROVER_ID = "222333444"


def probe_clean(text, limit=200):
    """Chạy đúng hàm ``clean`` nằm trong probe (trích từ ``_OPS_PROBE``)."""
    source = ad._OPS_PROBE
    start = source.index("def clean(")
    end = source.index("\nenabled =", start)
    namespace = {"os": os, "re": re}
    exec(source[start:end], namespace)
    return namespace["clean"](text, limit)


def base_probe():
    return {
        "approval_enabled": True,
        "token_present": True,
        "webhook": {
            "checked": True,
            "url_set": False,
            "pending_update_count": 0,
            "last_error_date": None,
            "last_error_message": None,
            "error": None,
        },
        "store": {
            "present": True,
            "path": "/data/ops-approvals.db",
            "error": None,
            "pending": [],
            "decisions": [],
            "offset": 111,
        },
        "processes": ["python3 (pid 7)"],
    }


def make_report(holders=(), probe=None, logs=(), collectors=()):
    data = base_probe() if probe is None else probe
    return ad.Report(
        release="rel-2026",
        started="2026-01-01T00:00:00",
        health="healthy",
        holders=tuple(holders),
        ops=ad.ops_probe_from(data, NOW),
        logs=tuple(logs),
        collectors=tuple(collectors),
    )


def holder(service, variable, digest):
    return ad.TokenHolder(service=service, variable=variable, hash_prefix=digest)


class SanitizeTest(unittest.TestCase):
    def test_removes_token_chat_id_and_user_id(self):
        raw = (
            f"bot {BOT_TOKEN} chat_id={CHAT_ID} user id {USER_ID}"
            " tại /home/ops/marketing-deploy/current"
        )
        out = ad.sanitize_text(raw, home="/home/ops")
        self.assertNotIn(BOT_TOKEN, out)
        self.assertNotIn(CHAT_ID, out)
        self.assertNotIn(USER_ID, out)
        self.assertIn("~/marketing-deploy/current", out)
        self.assertIn("[token]", out)

    def test_strips_bearer_and_github_tokens(self):
        out = ad.sanitize_text(
            "Authorization: Bearer abc.def token ghp_" + "a" * 40
        )
        self.assertNotIn("abc.def", out)
        self.assertNotIn("ghp_" + "a" * 40, out)

    def test_caps_length_and_collapses_whitespace(self):
        out = ad.sanitize_text("a\n\n b   c", limit=5)
        self.assertEqual(out, "a b c")


class TokenRedactionTest(unittest.TestCase):
    """Token bot phải bị che ở mọi dạng, kể cả ngay sau ``/bot`` trong URL."""

    def assert_redacted(self, raw):
        for redact in (ad.sanitize_text, probe_clean):
            out = redact(raw)
            self.assertNotIn(BOT_TOKEN, out)
            self.assertNotIn("A" * 35, out)
            self.assertIn("[token]", out)

    def test_redacts_token_in_api_url(self):
        self.assert_redacted(f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates")

    def test_redacts_token_inside_json(self):
        self.assert_redacted(
            '{"url": "https://api.telegram.org/bot' + BOT_TOKEN + '/getWebhookInfo"}'
        )

    def test_redacts_token_in_traceback(self):
        self.assert_redacted(
            "Traceback (most recent call last):\n"
            '  File "<stdin>", line 3, in <module>\n'
            "urllib.error.HTTPError: 401 for url"
            f" https://api.telegram.org/bot{BOT_TOKEN}/getMe"
        )

    def test_redacts_token_with_adjacent_punctuation(self):
        self.assert_redacted(f"({BOT_TOKEN}), [{BOT_TOKEN}]; '{BOT_TOKEN}'.")

    def test_redacts_bare_token(self):
        self.assert_redacted(f"token={BOT_TOKEN}")


class TokenHolderTest(unittest.TestCase):
    def test_parses_only_known_variables_with_hash(self):
        output = (
            "TELEGRAM_CHANNEL_BOT_TOKEN=0123456789\n"
            "TELEGRAM_BOT_TOKEN=abcdef1234\n"
            "TELEGRAM_CHANNEL_BOT_TOKEN=unavailable\n"
            "ANOTHER_TOKEN=1122334455\n"
            "rác không có dấu bằng\n"
        )
        holders = ad.parse_token_holders("ops", output)
        self.assertEqual(
            [(h.service, h.variable, h.hash_prefix) for h in holders],
            [
                ("ops", ad.APPROVAL_TOKEN_ENV, "0123456789"),
                ("ops", ad.OTHER_TOKEN_ENV, "abcdef1234"),
            ],
        )

    def test_duplicate_groups_need_at_least_two_holders(self):
        holders = [
            holder("ops", ad.APPROVAL_TOKEN_ENV, "aaaaaaaaaa"),
            holder("hermes", ad.APPROVAL_TOKEN_ENV, "aaaaaaaaaa"),
            holder("hermes", ad.OTHER_TOKEN_ENV, "bbbbbbbbbb"),
        ]
        groups = ad.duplicate_holder_groups(holders)
        self.assertEqual(list(groups), ["aaaaaaaaaa"])
        self.assertEqual(len(groups["aaaaaaaaaa"]), 2)
        self.assertEqual(
            list(ad.approval_duplicate_groups(holders)), ["aaaaaaaaaa"]
        )

    def test_send_only_service_sharing_approval_token_is_not_a_duplicate(self):
        holders = [
            holder("ops", ad.APPROVAL_TOKEN_ENV, "aaaaaaaaaa"),
            holder("ops-mcp", ad.APPROVAL_TOKEN_ENV, "aaaaaaaaaa"),
        ]
        self.assertEqual(
            list(ad.duplicate_holder_groups(holders)), ["aaaaaaaaaa"]
        )
        self.assertEqual(ad.approval_duplicate_groups(holders), {})

    def test_duplicate_of_other_bot_is_not_approval_conflict(self):
        holders = [
            holder("hermes", ad.OTHER_TOKEN_ENV, "cccccccccc"),
            holder("another", ad.OTHER_TOKEN_ENV, "cccccccccc"),
        ]
        self.assertEqual(ad.duplicate_holder_groups(holders).keys(), {"cccccccccc"})
        self.assertEqual(ad.approval_duplicate_groups(holders), {})

    def test_parse_probe_output_ignores_noise(self):
        output = (
            "warning: something\n"
            'APPROVAL_PROBE {"approval_enabled": true, "store": {"present": false}}\n'
        )
        data = ad.parse_probe_output(output)
        self.assertIsInstance(data, dict)
        self.assertTrue(data["approval_enabled"])

    def test_parse_probe_output_rejects_broken_json(self):
        self.assertIsNone(ad.parse_probe_output("APPROVAL_PROBE {hỏng}\n"))


class WebhookTest(unittest.TestCase):
    def test_reads_webhook_fields_and_sanitizes_error_message(self):
        probe = base_probe()
        probe["webhook"].update(
            url_set=True,
            pending_update_count=3,
            last_error_date=int(NOW),
            last_error_message=f"lỗi {BOT_TOKEN} tại chat_id={CHAT_ID}",
        )
        info = ad.webhook_from_probe(probe)
        self.assertIs(info.url_set, True)
        self.assertEqual(info.pending_update_count, 3)
        self.assertEqual(info.last_error_date, int(NOW))
        self.assertNotIn(BOT_TOKEN, info.last_error_message)
        self.assertNotIn(CHAT_ID, info.last_error_message)

    def test_reports_probe_error_without_token(self):
        probe = base_probe()
        probe["webhook"] = {"checked": True, "error": f"HTTP 401: {BOT_TOKEN}"}
        info = ad.webhook_from_probe(probe)
        self.assertNotIn(BOT_TOKEN, info.error)
        self.assertIn("HTTP 401", info.error)


class StoreTest(unittest.TestCase):
    def test_pending_age_decisions_and_offset(self):
        probe = base_probe()
        probe["store"]["pending"] = [
            {
                "short_id": "AbCdEfGh",
                "kind": "package",
                "content_id": "vn-0201",
                "created_at": NOW - 7200,
            }
        ]
        probe["store"]["decisions"] = [
            {
                "at": NOW - 60,
                "action": "approved",
                "content_id": "vn-0200",
                "authorized": True,
            },
            {
                "at": NOW - 120,
                "action": "rejected",
                "content_id": "vn-0199",
                "authorized": False,
            },
            {
                "at": NOW - 180,
                "action": "approved",
                "content_id": "vn-0198",
                "authorized": None,
            },
        ]
        store = ad.store_from_probe(probe, NOW)
        self.assertTrue(store.present)
        self.assertEqual(store.offset, 111)
        self.assertEqual(len(store.pending), 1)
        self.assertEqual(store.pending[0].content_id, "vn-0201")
        self.assertEqual(store.pending[0].age_seconds, 7200)
        self.assertEqual(
            [item.authorized for item in store.decisions], [True, False, None]
        )

    def test_missing_db_is_not_an_error(self):
        probe = base_probe()
        probe["store"].update(present=False, pending=[], decisions=[], offset=None)
        store = ad.store_from_probe(probe, NOW)
        self.assertFalse(store.present)
        self.assertIsNone(store.error)
        self.assertIsNone(store.offset)

    def test_invalid_approver_ids_flag_is_reported(self):
        probe = base_probe()
        probe["store"]["approver_ids_invalid"] = True
        probe["store"]["decisions"] = [
            {
                "at": NOW - 60,
                "action": "approved",
                "content_id": "vn-0200",
                "authorized": None,
            }
        ]

        store = ad.store_from_probe(probe, NOW)
        self.assertTrue(store.approver_ids_invalid)
        self.assertIsNone(store.decisions[0].authorized)
        report = ad.format_report(make_report(probe=probe))
        self.assertIn("APPROVAL_APPROVER_IDS", report)
        self.assertIn("không hợp lệ", report)
        self.assertIn("APPROVAL_APPROVER_IDS", ad.verdict_text(make_report(probe=probe)))

    def test_store_error_is_sanitized(self):
        probe = base_probe()
        probe["store"]["error"] = f"unable to open {BOT_TOKEN}"
        store = ad.store_from_probe(probe, NOW)
        self.assertNotIn(BOT_TOKEN, store.error)


class LogTest(unittest.TestCase):
    def test_filters_dedupes_strips_compose_prefix_and_keeps_last_50(self):
        lines = ["ops-1  | INFO khởi động"]
        for index in range(60):
            lines.append(f"ops-1  | INFO xử lý callback {index % 10}")
        lines.append(f"ops-1  | WARNING Từ chối nút duyệt từ user id {USER_ID}")
        lines.append(f"ops-1  | INFO chat_id={CHAT_ID} xin chào")
        out = ad.summarize_logs("\n".join(lines))
        self.assertLessEqual(len(out), 50)
        self.assertEqual(len(out), len(set(out)))
        self.assertFalse(any(line.startswith("ops-1") for line in out))
        self.assertFalse(any(USER_ID in line for line in out))
        self.assertFalse(any(CHAT_ID in line for line in out))
        self.assertTrue(any("callback" in line for line in out))

    def test_callback_seen_only_counts_processed_callbacks(self):
        self.assertFalse(
            ad.callback_seen(["Đã gửi yêu cầu duyệt vn-0201 (package)"])
        )
        self.assertTrue(ad.callback_seen(["Giám đốc duyệt vn-0201 (package): 1 tài khoản"]))
        self.assertTrue(ad.callback_seen(["Từ chối nút duyệt từ user id [số]"]))
        self.assertFalse(
            ad.callback_seen(["Không đọc được callback duyệt; thử lại lượt sau"])
        )

    def test_polling_failure_is_detected_from_getupdates_warning(self):
        self.assertTrue(
            ad.polling_failed(["Không đọc được callback duyệt; thử lại lượt sau"])
        )
        self.assertFalse(ad.polling_failed(["Giám đốc duyệt vn-0201 (package)"]))


class VerdictTest(unittest.TestCase):
    def test_ok_when_nothing_wrong(self):
        report = make_report()
        self.assertEqual(ad.verdict_issues(report), [])
        self.assertEqual(ad.verdict_text(report), "✅ ổn")

    def test_webhook_enabled_is_reported(self):
        probe = base_probe()
        probe["webhook"]["url_set"] = True
        report = make_report(probe=probe)
        self.assertIn(
            "webhook đang bật: getUpdates không nhận được nút",
            ad.verdict_issues(report),
        )

    def test_duplicate_approval_token_is_reported(self):
        holders = [
            holder("ops", ad.APPROVAL_TOKEN_ENV, "aaaaaaaaaa"),
            holder("hermes", ad.OTHER_TOKEN_ENV, "aaaaaaaaaa"),
        ]
        report = make_report(holders=holders)
        self.assertIn("hai tiến trình cùng đọc bot", ad.verdict_issues(report))

    def test_send_only_ops_mcp_sharing_token_is_not_reported(self):
        holders = [
            holder("ops", ad.APPROVAL_TOKEN_ENV, "aaaaaaaaaa"),
            holder("ops-mcp", ad.APPROVAL_TOKEN_ENV, "aaaaaaaaaa"),
        ]
        report = make_report(holders=holders)
        self.assertEqual(ad.verdict_issues(report), [])
        text = ad.format_report(report)
        self.assertNotIn("hai tiến trình cùng đọc bot", text)
        self.assertIn("giữ token (chỉ gửi)", text)

    def test_two_polling_containers_with_same_token_are_reported(self):
        holders = [
            holder("ops", ad.APPROVAL_TOKEN_ENV, "aaaaaaaaaa"),
            holder("hermes", ad.APPROVAL_TOKEN_ENV, "aaaaaaaaaa"),
        ]
        report = make_report(holders=holders)
        self.assertIn("hai tiến trình cùng đọc bot", ad.verdict_issues(report))

    def test_pending_with_failed_polling_is_not_ok(self):
        probe = base_probe()
        probe["store"]["pending"] = [
            {
                "short_id": "AbCdEfGh",
                "kind": "package",
                "content_id": "vn-0201",
                "created_at": NOW - 43_200,
            }
        ]
        logs = ("Không đọc được callback duyệt; thử lại lượt sau",)
        report = make_report(probe=probe, logs=logs)
        issues = ad.verdict_issues(report)
        self.assertIn(
            "Ops không đọc được tin từ Telegram (getUpdates lỗi)", issues
        )
        self.assertNotEqual(ad.verdict_text(report), "✅ ổn")

    def test_two_processes_in_ops_are_reported(self):
        probe = base_probe()
        probe["processes"] = ["python3 (pid 7)", "python3 (pid 9)"]
        report = make_report(probe=probe)
        self.assertIn("hai tiến trình cùng đọc bot", ad.verdict_issues(report))

    def test_pending_without_callback_log_is_reported(self):
        probe = base_probe()
        probe["store"]["pending"] = [
            {
                "short_id": "AbCdEfGh",
                "kind": "package",
                "content_id": "vn-0201",
                "created_at": NOW - 43_200,
            }
        ]
        report = make_report(
            probe=probe, logs=("Đã gửi yêu cầu duyệt vn-0201 (package)",)
        )
        self.assertIn("chưa thấy callback nào tới Ops", ad.verdict_issues(report))

    def test_pending_count_from_telegram_is_reported(self):
        probe = base_probe()
        probe["webhook"]["pending_update_count"] = 2
        report = make_report(probe=probe)
        self.assertIn("Telegram còn 2 update chưa ai đọc", ad.verdict_issues(report))

    def test_disabled_approval_is_reported_first(self):
        probe = base_probe()
        probe["approval_enabled"] = False
        report = make_report(probe=probe)
        self.assertEqual(
            ad.verdict_issues(report)[0], "duyệt Telegram đang tắt trong Ops"
        )

    def test_missing_token_is_reported(self):
        probe = base_probe()
        probe["token_present"] = False
        report = make_report(probe=probe)
        self.assertIn("thiếu token bot duyệt trong Ops", ad.verdict_issues(report))

    def test_probe_failure_is_reported(self):
        report = ad.Report(
            release="rel-2026",
            ops=ad.ops_probe_from(None, NOW),
        )
        self.assertIn(
            "không đọc được cấu hình và sổ duyệt trong Ops",
            ad.verdict_issues(report),
        )


class ReportTest(unittest.TestCase):
    def test_format_contains_sections_and_hides_secrets(self):
        probe = base_probe()
        probe["webhook"].update(
            url_set=False,
            last_error_date=int(NOW),
            last_error_message=f"lỗi {BOT_TOKEN} chat_id={CHAT_ID}",
        )
        probe["store"]["pending"] = [
            {
                "short_id": "AbCdEfGh",
                "kind": "package",
                "content_id": "vn-0201",
                "created_at": NOW - 43_200,
            }
        ]
        logs = ad.summarize_logs(
            "ops-1  | INFO Đã gửi yêu cầu duyệt vn-0201 (package)\n"
            f"ops-1  | WARNING Từ chối nút duyệt từ user id {USER_ID}"
        )
        text = ad.format_report(make_report(probe=probe, logs=logs))
        for section in (
            "getWebhookInfo",
            "Token bot trong các container",
            "Sổ duyệt",
            "Log Ops 72 giờ",
        ):
            self.assertIn(section, text)
        self.assertNotIn(BOT_TOKEN, text)
        self.assertNotIn(CHAT_ID, text)
        self.assertNotIn(USER_ID, text)
        self.assertNotIn("=====REPORT", text)

    def test_format_lists_hash_prefixes_not_values(self):
        report = make_report(
            holders=[
                holder("ops", ad.APPROVAL_TOKEN_ENV, "0123456789"),
                holder("hermes", ad.OTHER_TOKEN_ENV, "abcdef1234"),
            ]
        )
        text = ad.format_report(report)
        self.assertIn("`0123456789`", text)
        self.assertIn("`abcdef1234`", text)


PROBE_SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_requests (
    short_id    TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    content_id  TEXT NOT NULL,
    state       TEXT NOT NULL CHECK (state IN ('pending','approved','rejected','expired')),
    message_id  TEXT,
    package_hash TEXT,
    targets     TEXT,
    video_message_id TEXT,
    created_at  REAL NOT NULL,
    decided_at  REAL,
    decided_by  INTEGER
);
CREATE TABLE IF NOT EXISTS approval_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class OpsProbeExecutionTest(unittest.TestCase):
    """Chạy thật ``_OPS_PROBE`` trên SQLite và cây /proc giả trong thư mục tạm."""

    def test_probe_reads_readonly_store_and_process_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            db_path = root / "ops-approvals.db"
            conn = sqlite3.connect(str(db_path))
            conn.executescript(PROBE_SCHEMA)
            conn.execute(
                "INSERT INTO approval_requests"
                " (short_id, kind, content_id, state, created_at)"
                " VALUES (?, ?, ?, 'pending', ?)",
                ("AbCdEfGh", "package", "vn-0201", NOW - 3600),
            )
            conn.execute(
                "INSERT INTO approval_requests"
                " (short_id, kind, content_id, state, created_at, decided_at,"
                " decided_by) VALUES (?, ?, ?, 'approved', ?, ?, ?)",
                ("ZzYyXxWv", "package", "vn-0200", NOW - 7200, NOW - 60, int(USER_ID)),
            )
            conn.execute(
                "INSERT INTO approval_requests"
                " (short_id, kind, content_id, state, created_at, decided_at,"
                " decided_by) VALUES (?, ?, ?, 'approved', ?, ?, ?)",
                (
                    "AaBbCcDd",
                    "package",
                    "vn-0199",
                    NOW - 7200,
                    NOW - 30,
                    int(APPROVER_ID),
                ),
            )
            conn.execute(
                "INSERT INTO approval_meta (key, value) VALUES ('update_offset', '321')"
            )
            conn.commit()
            conn.close()

            db_path.chmod(0o444)
            before = db_path.read_bytes()

            proc_root = root / "proc"
            pid_dir = proc_root / "4242"
            pid_dir.mkdir(parents=True)
            (pid_dir / "environ").write_bytes(
                b"HOME=/app\0TELEGRAM_CHANNEL_BOT_TOKEN="
                + BOT_TOKEN.encode()
                + b"\0"
            )
            (pid_dir / "cmdline").write_bytes(b"python3\0runner.py\0")

            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "APPROVAL_ENABLED": "true",
                "APPROVAL_STATE_DB": str(db_path),
                "APPROVAL_PROBE_PROC_ROOT": str(proc_root),
                "TELEGRAM_OWNER_ID": USER_ID,
                "APPROVAL_APPROVER_IDS": APPROVER_ID,
            }
            # Python do actions/setup-python cài trên runner self-hosted là bản shared: tiến trình con
            # cần LD_LIBRARY_PATH để nạp libpython, nên giữ biến này nếu có (không chứa bí mật).
            if os.environ.get("LD_LIBRARY_PATH"):
                env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]
            try:
                proc = subprocess.run(
                    [sys.executable, "-c", ad._OPS_PROBE],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=60,
                )
            finally:
                db_path.chmod(0o644)

            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn(BOT_TOKEN, proc.stdout)
            data = ad.parse_probe_output(proc.stdout)
            self.assertIsInstance(data, dict)
            self.assertEqual(
                data["webhook"]["error"], "thiếu TELEGRAM_CHANNEL_BOT_TOKEN"
            )
            store = ad.store_from_probe(data, NOW)
            self.assertTrue(store.present)
            self.assertIsNone(store.error)
            self.assertEqual(store.offset, 321)
            self.assertEqual(
                [
                    (item.short_id, item.kind, item.content_id, item.age_seconds)
                    for item in store.pending
                ],
                [("AbCdEfGh", "package", "vn-0201", 3600)],
            )
            self.assertEqual(len(store.decisions), 2)
            self.assertEqual(
                [
                    (
                        item.action,
                        item.content_id,
                        item.authorized,
                    )
                    for item in store.decisions
                ],
                [
                    ("approved", "vn-0199", True),
                    ("approved", "vn-0200", True),
                ],
            )
            self.assertEqual(data["processes"], ["python3 (pid 4242)"])
            self.assertEqual(before, db_path.read_bytes())

            invalid_env = dict(env)
            invalid_env["APPROVAL_APPROVER_IDS"] = "*,222"
            invalid = subprocess.run(
                [sys.executable, "-c", ad._OPS_PROBE],
                capture_output=True,
                text=True,
                env=invalid_env,
                timeout=60,
            )
            self.assertEqual(invalid.returncode, 0, invalid.stderr)
            invalid_data = ad.parse_probe_output(invalid.stdout)
            invalid_store = ad.store_from_probe(invalid_data, NOW)
            self.assertTrue(invalid_store.approver_ids_invalid)
            self.assertEqual(
                [item.authorized for item in invalid_store.decisions],
                [None, None],
            )
            self.assertIn(
                "APPROVAL_APPROVER_IDS",
                ad.format_report(make_report(probe=invalid_data)),
            )


class NoConsumingCallTest(unittest.TestCase):
    def test_probe_never_calls_getupdates(self):
        self.assertNotIn("getUpdates", ad._OPS_PROBE)
        self.assertNotIn("getupdates", ad._TOKEN_HASH_SCRIPT.casefold())


if __name__ == "__main__":
    unittest.main()
