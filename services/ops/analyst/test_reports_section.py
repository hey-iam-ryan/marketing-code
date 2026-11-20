"""Phần Analyst là tuỳ chọn trong báo cáo tuần T022; lỗi Analyst không chặn báo cáo."""
import datetime as dt
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from analyst.store import AnalystStore  # noqa: E402
from ops_queue import Job, State  # noqa: E402
from reports import (  # noqa: E402
    MAX_MESSAGE_LENGTH,
    ReportKind,
    ReportRunner,
    ReportSchedule,
    ReportSettings,
    ReportStateStore,
    build_report,
    format_message,
)

TZ = ZoneInfo("Asia/Saigon")
NOW = dt.datetime(2026, 11, 11, 7, 30, tzinfo=TZ).timestamp()


def job():
    return Job(
        content_id="c1",
        account="youtube-main",
        approved_hash="hash",
        state=State.SENT,
        remote_id="vid-1",
        attempts=0,
        next_attempt_at=0.0,
        run_at=0.0,
        last_error=None,
        updated_at=NOW - 60,
    )


def analyst_section():
    return {
        "version": 1,
        "lines": [
            "Phân tích tuần (YouTube, 7 ngày):",
            "- Top 1: “Video A” — 100 lượt xem, giữ chân 40,0%, mốc 72h",
            "- Đề xuất: chưa có quy tắc nào đủ bằng chứng (cần ≥ 3 video).",
        ],
    }


class ReportSectionTest(unittest.TestCase):
    def test_weekly_report_includes_analyst_lines(self):
        report = build_report(
            ReportKind.WEEKLY,
            {"youtube": [job()]},
            NOW,
            analyst=analyst_section(),
        )
        message = format_message(report)

        self.assertIn("analyst", report)
        self.assertIn("Phân tích tuần", message)
        self.assertIn("Top 1", message)
        self.assertIn("By platform:", message)

    def test_morning_report_has_no_analyst_field_by_default(self):
        report = build_report(ReportKind.MORNING, {}, NOW)
        self.assertNotIn("analyst", report)

    def test_invalid_analyst_section_is_rejected_or_ignored(self):
        with self.assertRaises(TypeError):
            build_report(ReportKind.WEEKLY, {}, NOW, analyst=["not", "a", "mapping"])
        report = build_report(
            ReportKind.WEEKLY, {}, NOW, analyst={"version": 1}
        )
        message = format_message(report)
        self.assertIn("Ops weekly report", message)

    def test_line_limit_and_length_are_enforced(self):
        section = {
            "lines": ["x" * 900] * 100,
        }
        message = format_message(
            build_report(ReportKind.WEEKLY, {}, NOW, analyst=section)
        )
        self.assertLessEqual(len(message.encode("utf-16-le")) // 2, MAX_MESSAGE_LENGTH)
        self.assertNotIn("x" * 900, message)


class RunnerAnalystTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(pathlib.Path(self.tmp.name) / "reports.db")
        self.messages = []

    def settings(self, **schedule):
        return ReportSettings(
            schedule=ReportSchedule(**schedule),
            chat_id="-100123",
            message_thread_id=7,
            state_db=self.path,
            queues={"youtube": ":memory:"},
        )

    def runner(self, source=None, **options):
        runner = ReportRunner(
            self.settings(weekly_day=2, weekly_time=dt.time(7, 30)),
            ReportStateStore(self.path),
            send=self.messages.append,
            source=lambda: {"youtube": [job()]},
            analyst_source=source,
            **options,
        )
        self.addCleanup(runner.close)
        return runner

    def test_source_is_called_for_weekly_report(self):
        calls = []

        def source(now, slot):
            calls.append((now, slot))
            return analyst_section()

        runner = self.runner(source)
        self.assertEqual(runner.tick(NOW), [ReportKind.WEEKLY])
        self.assertEqual(calls, [(NOW, NOW)])
        self.assertIn("Phân tích tuần", self.messages[0])

    def test_morning_report_does_not_call_analyst(self):
        calls = []

        def source(now, slot):
            calls.append((now, slot))
            return analyst_section()

        runner = ReportRunner(
            self.settings(morning_time=dt.time(7, 30)),
            ReportStateStore(self.path),
            send=self.messages.append,
            source=lambda: {"youtube": []},
            analyst_source=source,
        )
        self.addCleanup(runner.close)
        self.assertEqual(runner.tick(NOW), [ReportKind.MORNING])
        self.assertEqual(calls, [])
        self.assertNotIn("Phân tích tuần", self.messages[0])

    def test_analyst_failure_still_sends_weekly_report(self):
        def broken(_now, _slot):
            raise RuntimeError("secret-value-123 in DB path")

        runner = self.runner(broken)
        with self.assertLogs("reports", level="WARNING") as logs:
            self.assertEqual(runner.tick(NOW), [ReportKind.WEEKLY])

        self.assertEqual(len(self.messages), 1)
        self.assertIn("Ops weekly report", self.messages[0])
        self.assertNotIn("Phân tích tuần", self.messages[0])
        self.assertNotIn("secret-value-123", str(logs.output))

    def test_source_returning_none_keeps_old_format(self):
        runner = self.runner(lambda now, slot: None)
        runner.tick(NOW)
        self.assertNotIn("Phân tích tuần", self.messages[0])

    def test_analyst_is_off_when_environment_is_unconfigured(self):
        with mock.patch.dict(os.environ, {"ANALYST_ENABLED": ""}, clear=True):
            runner = ReportRunner(
                self.settings(weekly_day=2, weekly_time=dt.time(7, 30)),
                ReportStateStore(self.path),
                send=self.messages.append,
                source=lambda: {"youtube": [job()]},
            )
            self.addCleanup(runner.close)
            runner.tick(NOW)

        self.assertEqual(len(self.messages), 1)
        self.assertNotIn("Phân tích tuần", self.messages[0])

    def test_analyst_is_wired_from_environment_without_runner_changes(self):
        analyst_db = str(pathlib.Path(self.tmp.name) / "analyst.db")
        store = AnalystStore(analyst_db)
        store.upsert_video("youtube", "vid-1", "youtube-main", NOW - 86_400.0)
        store.save_snapshot(
            "youtube", "vid-1", "72h", NOW, views=10, avg_view_percentage=25.0
        )
        store.close()
        environment = {
            "ANALYST_ENABLED": "1",
            "ANALYST_DB": analyst_db,
            "ANALYST_QUEUES": "youtube=" + str(pathlib.Path(self.tmp.name) / "ops.db"),
            "ANALYST_PROPOSALS_DIR": str(pathlib.Path(self.tmp.name) / "proposals"),
            "REPORT_TIMEZONE": "Asia/Saigon",
        }
        with mock.patch.dict(os.environ, environment, clear=True):
            runner = ReportRunner(
                self.settings(weekly_day=2, weekly_time=dt.time(7, 30)),
                ReportStateStore(self.path),
                send=self.messages.append,
                source=lambda: {"youtube": [job()]},
            )
            self.addCleanup(runner.close)
            runner.tick(NOW)

        self.assertIn("Phân tích tuần", self.messages[0])
        self.assertIn("chưa cấu hình model", self.messages[0])
        self.assertIn("Ops weekly report", self.messages[0])


if __name__ == "__main__":
    unittest.main()
