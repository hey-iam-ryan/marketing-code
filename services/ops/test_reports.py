"""Kiểm thử báo cáo sáng/tuần (việc định kỳ bằng code, không dùng LLM).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Mọi thứ chạy cục bộ với thời gian, hàm gửi và SQLite tạm; không có mạng, không có token.
"""
import datetime as dt
import hashlib
import io
import json
import pathlib
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import dispatcher  # noqa: E402
from approvals import ApprovalStore  # noqa: E402
from dev_progress import TASKS_DIR_ENV, dev_progress_section_from_env  # noqa: E402
from dispatcher import DispatcherStore  # noqa: E402
from ops_queue import (  # noqa: E402
    Job,
    OpsQueue,
    PermanentError,
    State,
    TransientError,
)
import reports  # noqa: E402
from reports import (  # noqa: E402
    ANALYST_COLLECT_INTERVAL_SECONDS,
    AnalystCollector,
    BOTTLENECK_MIN_WRITE_INTERVAL_SECONDS,
    BottleneckSnapshotWriter,
    MAX_MESSAGE_LENGTH,
    MORNING_WINDOW_SECONDS,
    REPORT_FORMAT_VERSION,
    ReportKind,
    ReportRunner,
    ReportSchedule,
    ReportSettings,
    ReportStateStore,
    WEEKLY_WINDOW_SECONDS,
    aggregate,
    bottleneck_section_from_env,
    build_pipeline_section,
    build_report,
    format_message,
    parse_time_of_day,
    parse_weekday,
    pipeline_section_from_env,
    read_queue_jobs,
    report_settings_from_env,
    write_bottleneck_snapshot,
)
from reports import main as reports_main  # noqa: E402

JOB_COLUMNS = (
    "content_id TEXT",
    "account TEXT",
    "approved_hash TEXT",
    "state TEXT",
    "remote_id TEXT",
    "attempts INTEGER",
    "next_attempt_at REAL",
    "run_at REAL",
    "last_error TEXT",
    "updated_at REAL",
)


class PublishingPlatform:
    """Nền tảng giả để đưa một job qua trạng thái ``sent`` trong DB tạm."""

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        return "remote-1"

TZ = ZoneInfo("Asia/Saigon")


def at(year, month, day, hour, minute=0):
    return dt.datetime(year, month, day, hour, minute, tzinfo=TZ).timestamp()


NOW = at(2026, 11, 11, 7, 30)  # Thứ Tư


def job(
    account="telegram-main",
    state=State.SENT,
    updated_at=NOW,
    content_id="c1",
    attempts=0,
    last_error=None,
):
    return Job(
        content_id=content_id,
        account=account,
        approved_hash="hash",
        state=state,
        remote_id="remote" if state is State.SENT else None,
        attempts=attempts,
        next_attempt_at=0.0,
        run_at=0.0,
        last_error=last_error,
        updated_at=updated_at,
    )


class AggregateTest(unittest.TestCase):
    def test_morning_window_counts_sent_and_failed_only_inside_24_hours(self):
        jobs = {
            "telegram": [
                job("telegram-main", State.SENT, NOW - 3_600),
                job("telegram-alt", State.SENT, NOW - 30 * 3_600),
                job("telegram-main", State.FAILED, NOW - 2 * 3_600),
                job("telegram-alt", State.FAILED, NOW - 40 * 3_600),
            ]
        }

        report = aggregate(jobs, NOW, MORNING_WINDOW_SECONDS)

        self.assertEqual(report["totals"]["sent"], 1)
        self.assertEqual(report["totals"]["failed"], 1)
        accounts = report["platforms"]["telegram"]["accounts"]
        self.assertEqual(accounts["telegram-main"]["sent"], 1)
        self.assertEqual(accounts["telegram-main"]["failed"], 1)
        self.assertEqual(accounts["telegram-alt"]["sent"], 0)
        self.assertEqual(accounts["telegram-alt"]["failed"], 0)

    def test_weekly_window_includes_two_days_old_but_not_eight_days_old(self):
        jobs = {
            "telegram": [job(state=State.SENT, updated_at=NOW - 2 * 86_400)],
            "youtube": [job("youtube-main", State.FAILED, NOW - 8 * 86_400)],
        }

        report = aggregate(jobs, NOW, WEEKLY_WINDOW_SECONDS)

        self.assertEqual(report["totals"]["sent"], 1)
        self.assertEqual(report["totals"]["failed"], 0)

    def test_waiting_and_in_flight_are_current_snapshot(self):
        jobs = {
            "telegram": [
                job(state=State.QUEUED, updated_at=0.0),
                job(state=State.QUEUED, updated_at=NOW - 30 * 86_400),
                job(state=State.SENDING, updated_at=NOW - 40 * 86_400),
            ]
        }

        report = aggregate(jobs, NOW, MORNING_WINDOW_SECONDS)

        self.assertEqual(report["totals"]["waiting"], 2)
        self.assertEqual(report["totals"]["in_flight"], 1)

    def test_cancelled_is_windowed_like_sent_and_failed(self):
        jobs = {
            "telegram": [
                job(state=State.CANCELLED, updated_at=NOW - 3_600),
                job(state=State.CANCELLED, updated_at=NOW - 3 * 86_400),
            ]
        }

        morning = aggregate(jobs, NOW, MORNING_WINDOW_SECONDS)
        weekly = aggregate(jobs, NOW, WEEKLY_WINDOW_SECONDS)

        self.assertEqual(morning["totals"]["cancelled"], 1)
        self.assertEqual(weekly["totals"]["cancelled"], 2)

    def test_window_boundaries_are_inclusive(self):
        jobs = {
            "telegram": [
                job(state=State.SENT, updated_at=NOW - MORNING_WINDOW_SECONDS),
                job(state=State.FAILED, updated_at=NOW - MORNING_WINDOW_SECONDS - 1),
                job(state=State.SENT, updated_at=NOW + 1),
            ]
        }

        report = aggregate(jobs, NOW, MORNING_WINDOW_SECONDS)

        self.assertEqual(report["totals"]["sent"], 1)
        self.assertEqual(report["totals"]["failed"], 0)

    def test_per_platform_and_account_counts_are_sorted_and_json_ready(self):
        jobs = {
            "youtube": [job("youtube-main", State.SENT, NOW - 60)],
            "telegram": [
                job("telegram-z", State.SENT, NOW - 60),
                job("telegram-a", State.FAILED, NOW - 60),
            ],
        }

        report = aggregate(jobs, NOW, MORNING_WINDOW_SECONDS)

        self.assertEqual(list(report["platforms"]), ["telegram", "youtube"])
        self.assertEqual(
            list(report["platforms"]["telegram"]["accounts"]),
            ["telegram-a", "telegram-z"],
        )
        self.assertEqual(json.loads(json.dumps(report)), report)

    def test_empty_source_reports_zeroes(self):
        report = aggregate({"telegram": []}, NOW, MORNING_WINDOW_SECONDS)

        self.assertEqual(
            report["totals"],
            {"sent": 0, "failed": 0, "waiting": 0, "in_flight": 0, "cancelled": 0},
        )
        self.assertEqual(report["platforms"]["telegram"]["accounts"], {})

    def test_invalid_input_is_rejected(self):
        with self.assertRaises(TypeError):
            aggregate([], NOW, 10)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            aggregate({}, NOW, 0)
        with self.assertRaises(ValueError):
            aggregate({"": []}, NOW, 10)
        with self.assertRaises(TypeError):
            aggregate({"telegram": ["not-a-job"]}, NOW, 10)  # type: ignore[list-item]
        with self.assertRaises(TypeError):
            aggregate({"telegram": []}, "now", 10)  # type: ignore[arg-type]


class BuildReportTest(unittest.TestCase):
    def test_report_has_version_kind_and_window(self):
        report = build_report(ReportKind.MORNING, {"telegram": []}, NOW)

        self.assertEqual(report["version"], REPORT_FORMAT_VERSION)
        self.assertEqual(report["kind"], "morning")
        self.assertEqual(report["window"]["seconds"], 24 * 3_600)
        self.assertEqual(report["window"]["to"], NOW)
        self.assertEqual(report["timezone"], "Asia/Saigon")
        self.assertEqual(report["generated_at"], NOW)

    def test_weekly_uses_seven_day_window(self):
        report = build_report(ReportKind.WEEKLY, {}, NOW)
        self.assertEqual(report["window"]["seconds"], 7 * 24 * 3_600)

    def test_kind_must_be_report_kind(self):
        with self.assertRaises(TypeError):
            build_report("morning", {}, NOW)  # type: ignore[arg-type]

    def test_invalid_timezone_is_rejected(self):
        with self.assertRaises(ValueError):
            build_report(ReportKind.MORNING, {}, NOW, timezone="Not/AZone")


class FormatMessageTest(unittest.TestCase):
    def test_morning_message_has_title_totals_and_platform_lines(self):
        jobs = {
            "telegram": [job(state=State.SENT, updated_at=NOW - 60)],
            "youtube": [job("youtube-main", State.FAILED, NOW - 60)],
        }
        message = format_message(build_report(ReportKind.MORNING, jobs, NOW))

        self.assertIn("Ops morning report (24 hours)", message)
        self.assertIn("Sent: 1 · Failed: 1 · Queued: 0", message)
        self.assertIn("By platform:", message)
        self.assertIn("- telegram: sent 1, failed 0, queued 0", message)
        self.assertIn("- youtube: sent 0, failed 1, queued 0", message)
        self.assertIn("(Asia/Saigon)", message)
        self.assertNotIn("telegram-main", message)  # chi tiết tài khoản ở dict số liệu

    def test_weekly_title_and_no_platform_message(self):
        message = format_message(build_report(ReportKind.WEEKLY, {}, NOW))

        self.assertIn("Ops weekly report (7 days)", message)
        self.assertIn("No platforms configured yet.", message)

    def test_message_limit_counts_utf16_code_units(self):
        platforms = {
            f"platform-{index:03d}-🚀": [
                job(state=State.SENT, updated_at=NOW - 60)
            ]
            for index in range(400)
        }
        message = format_message(build_report(ReportKind.WEEKLY, platforms, NOW))

        self.assertLessEqual(
            len(message.encode("utf-16-le")) // 2, MAX_MESSAGE_LENGTH
        )

    def test_message_is_capped_to_telegram_limit(self):
        platforms = {
            f"platform-{index:03d}": [
                job(f"account-{index:03d}", State.SENT, NOW - 60)
            ]
            for index in range(400)
        }
        message = format_message(build_report(ReportKind.WEEKLY, platforms, NOW))

        self.assertLessEqual(len(message), MAX_MESSAGE_LENGTH)

    def test_invalid_report_is_rejected(self):
        with self.assertRaises(TypeError):
            format_message([])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            format_message({"version": 99, "kind": "morning"})


class ScheduleTest(unittest.TestCase):
    def test_morning_slot_is_same_day_after_the_configured_time(self):
        schedule = ReportSchedule(morning_time=dt.time(7, 30))

        self.assertEqual(schedule.latest_slot(ReportKind.MORNING, at(2026, 11, 11, 23)), at(2026, 11, 11, 7, 30))
        self.assertEqual(schedule.latest_slot(ReportKind.MORNING, at(2026, 11, 11, 7, 30)), at(2026, 11, 11, 7, 30))
        self.assertEqual(schedule.latest_slot(ReportKind.MORNING, at(2026, 11, 11, 7, 29)), at(2026, 11, 10, 7, 30))

    def test_weekly_slot_on_configured_weekday(self):
        schedule = ReportSchedule(weekly_day=0, weekly_time=dt.time(18, 0))  # Thứ Hai

        self.assertEqual(schedule.latest_slot(ReportKind.WEEKLY, at(2026, 11, 11, 9)), at(2026, 11, 9, 18))
        self.assertEqual(schedule.latest_slot(ReportKind.WEEKLY, at(2026, 11, 9, 18)), at(2026, 11, 9, 18))
        self.assertEqual(schedule.latest_slot(ReportKind.WEEKLY, at(2026, 11, 9, 17, 59)), at(2026, 11, 2, 18))

    def test_unconfigured_kind_has_no_slot(self):
        self.assertIsNone(
            ReportSchedule(morning_time=dt.time(7, 30)).latest_slot(ReportKind.WEEKLY, NOW)
        )
        self.assertIsNone(ReportSchedule().latest_slot(ReportKind.MORNING, NOW))

    def test_schedule_order_and_weekly_pairing(self):
        schedule = ReportSchedule(
            morning_time=dt.time(7, 30), weekly_day=0, weekly_time=dt.time(18, 0)
        )
        self.assertEqual(schedule.kinds(), (ReportKind.MORNING, ReportKind.WEEKLY))

        with self.assertRaises(ValueError):
            ReportSchedule(weekly_day=0)
        with self.assertRaises(ValueError):
            ReportSchedule(weekly_time=dt.time(18, 0))
        with self.assertRaises(ValueError):
            ReportSchedule(weekly_day=7, weekly_time=dt.time(18, 0))
        with self.assertRaises(ValueError):
            ReportSchedule(timezone="Not/AZone")

    def test_parse_time_and_weekday(self):
        self.assertEqual(parse_time_of_day("X", "7:05"), dt.time(7, 5))
        self.assertEqual(parse_time_of_day("X", "07:05"), dt.time(7, 5))
        for invalid in ("24:00", "7", "07:60", "07:5", "07:05:00"):
            with self.subTest(value=invalid):
                with self.assertRaises(ValueError):
                    parse_time_of_day("X", invalid)
        self.assertEqual(parse_weekday("MON"), 0)
        self.assertEqual(parse_weekday("sun"), 6)
        self.assertEqual(parse_weekday("6"), 6)
        with self.assertRaises(ValueError):
            parse_weekday("7")


class SettingsFromEnvTest(unittest.TestCase):
    def base_env(self, **overrides):
        env = {
            "REPORT_MORNING_TIME": "07:30",
            "REPORT_TELEGRAM_CHAT_ID": "-1001234567890",
            "REPORT_TELEGRAM_THREAD_ID": "17",
        }
        env.update(overrides)
        return env

    def test_disabled_when_no_times_are_set(self):
        self.assertIsNone(report_settings_from_env({}))
        self.assertIsNone(
            report_settings_from_env({"REPORT_TELEGRAM_CHAT_ID": "-100123"})
        )

    def test_morning_only_with_defaults(self):
        settings = report_settings_from_env(self.base_env())

        self.assertIsNotNone(settings)
        self.assertEqual(settings.schedule.morning_time, dt.time(7, 30))
        self.assertEqual(settings.schedule.kinds(), (ReportKind.MORNING,))
        self.assertEqual(settings.chat_id, "-1001234567890")
        self.assertEqual(settings.message_thread_id, 17)
        self.assertEqual(settings.state_db, "/data/ops-reports.db")
        self.assertEqual(settings.queues, {"ops": "/data/ops.db"})

    def test_weekly_day_and_time_are_parsed(self):
        settings = report_settings_from_env(
            self.base_env(
                REPORT_MORNING_TIME="",
                REPORT_WEEKLY_DAY="mon",
                REPORT_WEEKLY_TIME="18:00",
            )
        )

        self.assertIsNotNone(settings)
        self.assertEqual(settings.schedule.kinds(), (ReportKind.WEEKLY,))
        self.assertEqual(settings.schedule.weekly_day, 0)
        self.assertEqual(settings.schedule.weekly_time, dt.time(18, 0))

    def test_thread_state_db_and_multiple_queues(self):
        settings = report_settings_from_env(
            self.base_env(
                REPORT_TELEGRAM_THREAD_ID="42",
                REPORT_STATE_DB="/tmp/state.db",
                OPS_REPORT_QUEUES="telegram=/data/tg.db, youtube=/data/yt.db",
            )
        )

        self.assertEqual(settings.message_thread_id, 42)
        self.assertEqual(settings.state_db, "/tmp/state.db")
        self.assertEqual(
            settings.queues, {"telegram": "/data/tg.db", "youtube": "/data/yt.db"}
        )

    def test_chat_id_is_required_once_a_time_is_set(self):
        with self.assertRaises(ValueError):
            report_settings_from_env({"REPORT_MORNING_TIME": "07:30"})

    def test_invalid_configuration_is_rejected(self):
        for overrides in (
            {"REPORT_MORNING_TIME": "25:00"},
            {"REPORT_WEEKLY_DAY": "mon"},  # thiếu giờ
            {"REPORT_TELEGRAM_THREAD_ID": ""},
            {"REPORT_TELEGRAM_THREAD_ID": "0"},
            {"REPORT_TELEGRAM_THREAD_ID": "abc"},
            {"OPS_REPORT_QUEUES": "no-separator"},
            {"OPS_REPORT_QUEUES": "a=/x,a=/y"},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    report_settings_from_env(self.base_env(**overrides))

    def test_single_topic_supplies_chat_and_thread(self):
        settings = report_settings_from_env(
            {
                "REPORT_MORNING_TIME": "07:30",
                "TELEGRAM_SINGLE_TOPIC_CHAT_ID": "-1007777777777",
                "TELEGRAM_SINGLE_TOPIC_THREAD_ID": "77",
            }
        )

        self.assertEqual(settings.chat_id, "-1007777777777")
        self.assertEqual(settings.message_thread_id, 77)

    def test_single_thread_replaces_only_the_report_thread(self):
        settings = report_settings_from_env(
            self.base_env(TELEGRAM_SINGLE_TOPIC_THREAD_ID="77")
        )

        self.assertEqual(settings.chat_id, "-1001234567890")
        self.assertEqual(settings.message_thread_id, 77)

    def test_malformed_single_topic_is_rejected(self):
        for overrides in (
            {"TELEGRAM_SINGLE_TOPIC_CHAT_ID": "-100777"},  # thiếu thread
            {"TELEGRAM_SINGLE_TOPIC_THREAD_ID": "abc"},
            {"TELEGRAM_SINGLE_TOPIC_THREAD_ID": "0"},
            {"TELEGRAM_SINGLE_TOPIC_THREAD_ID": "1"},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    report_settings_from_env(self.base_env(**overrides))


class StateStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(pathlib.Path(self.tmp.name) / "reports.db")

    def test_marker_survives_restart(self):
        store = ReportStateStore(self.path)
        store.mark_sent("morning", 100.0, 101.0)
        store.mark_sent("weekly", 200.0, 201.0)
        store.close()

        reopened = ReportStateStore(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.last_slot("morning"), 100.0)
        self.assertEqual(reopened.last_slot("weekly"), 200.0)
        self.assertIsNone(reopened.last_slot("other"))

    def test_mark_sent_updates_existing_kind(self):
        store = ReportStateStore(self.path)
        self.addCleanup(store.close)
        store.mark_sent("morning", 100.0, 101.0)
        store.mark_sent("morning", 200.0, 201.0)

        self.assertEqual(store.last_slot("morning"), 200.0)

    def test_empty_path_is_rejected(self):
        with self.assertRaises(ValueError):
            ReportStateStore("")


class FailingMarkState(ReportStateStore):
    """ReportStateStore giả: lần ghi mốc đầu tiên lỗi để thử nhánh giữ mốc trong bộ nhớ."""

    def __init__(self, db_path):
        super().__init__(db_path)
        self.fail = True

    def mark_sent(self, kind, slot, sent_at):
        if self.fail:
            raise RuntimeError("disk I/O error")
        return super().mark_sent(kind, slot, sent_at)


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(pathlib.Path(self.tmp.name) / "reports.db")
        self.messages = []
        self.sent = self.messages.append

    def settings(self, **schedule):
        return ReportSettings(
            schedule=ReportSchedule(**schedule),
            chat_id="-100123",
            message_thread_id=7,
            state_db=self.path,
            queues={"telegram": ":memory:"},
        )

    def runner(self, send=None, source=None, settings=None, state=None, **options):
        state = state or ReportStateStore(self.path)
        runner = ReportRunner(
            settings or self.settings(morning_time=dt.time(7, 30)),
            state,
            send=send or self.sent,
            source=source or (lambda: {"telegram": [job(state=State.SENT, updated_at=NOW - 60)]}),
            **options,
        )
        self.addCleanup(runner.close)
        return runner

    def test_morning_fires_exactly_once_at_the_configured_time(self):
        runner = self.runner()

        self.assertEqual(runner.tick(at(2026, 11, 11, 7, 29)), [])
        self.assertEqual(self.messages, [])
        self.assertEqual(runner.tick(at(2026, 11, 11, 7, 30)), [ReportKind.MORNING])
        self.assertEqual(len(self.messages), 1)
        self.assertEqual(runner.tick(at(2026, 11, 11, 7, 31)), [])
        self.assertEqual(len(self.messages), 1)
        self.assertEqual(runner.tick(at(2026, 11, 12, 7, 30)), [ReportKind.MORNING])
        self.assertEqual(len(self.messages), 2)

    def test_first_run_after_the_slot_sends_the_current_day_report_late(self):
        runner = self.runner()

        self.assertEqual(runner.tick(at(2026, 11, 11, 9, 15)), [ReportKind.MORNING])
        self.assertEqual(len(self.messages), 1)

    def test_first_run_does_not_send_previous_day_report(self):
        runner = self.runner()

        self.assertEqual(runner.tick(at(2026, 11, 11, 0, 30)), [])
        self.assertEqual(self.messages, [])

    def test_no_resend_after_restart(self):
        self.runner().tick(at(2026, 11, 11, 7, 30))
        self.assertEqual(len(self.messages), 1)

        restarted = self.runner()
        self.assertEqual(restarted.tick(at(2026, 11, 11, 8, 0)), [])
        self.assertEqual(len(self.messages), 1)

    def test_weekly_fires_once_on_configured_weekday(self):
        runner = self.runner(
            settings=self.settings(weekly_day=0, weekly_time=dt.time(18, 0))
        )

        self.assertEqual(runner.tick(at(2026, 11, 9, 17, 59)), [])
        self.assertEqual(runner.tick(at(2026, 11, 9, 18, 0)), [ReportKind.WEEKLY])
        self.assertEqual(runner.tick(at(2026, 11, 9, 18, 1)), [])
        self.assertEqual(runner.tick(at(2026, 11, 16, 18, 0)), [ReportKind.WEEKLY])
        self.assertEqual(len(self.messages), 2)

    def test_send_failure_does_not_mark_and_is_retried(self):
        failures = []

        def flaky(text):
            if not failures:
                failures.append(True)
                raise RuntimeError("network down")

        runner = self.runner(send=flaky)

        with self.assertLogs('reports', level="WARNING") as logs:
            self.assertEqual(runner.tick(at(2026, 11, 11, 7, 30)), [])
        self.assertNotIn("network down", str(logs.output))
        self.assertEqual(runner.tick(at(2026, 11, 11, 7, 31)), [ReportKind.MORNING])
        self.assertEqual(len(failures), 1)

    def test_both_kinds_can_fire_in_the_same_tick(self):
        runner = self.runner(
            settings=self.settings(
                morning_time=dt.time(7, 30), weekly_day=2, weekly_time=dt.time(7, 30)
            )
        )

        sent = runner.tick(at(2026, 11, 11, 7, 30))

        self.assertEqual(sent, [ReportKind.MORNING, ReportKind.WEEKLY])
        self.assertEqual(len(self.messages), 2)


    def test_permanent_error_stops_retrying_until_restart(self):
        attempts = []

        def rejected(_text):
            attempts.append(True)
            raise PermanentError("403 chat not found")

        runner = self.runner(send=rejected)
        start = at(2026, 11, 11, 7, 30)
        with self.assertLogs("reports", level="ERROR") as logs:
            self.assertEqual(runner.tick(start), [])
            self.assertEqual(runner.tick(start + 10), [])
            self.assertEqual(runner.tick(start + 3_600), [])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(sum("lỗi hẳn" in line for line in logs.output), 1)

        restarted = self.runner(send=rejected)
        self.assertEqual(restarted.tick(start + 7_200), [])
        self.assertEqual(len(attempts), 2)

    def test_transient_error_uses_exponential_backoff_with_cap(self):
        attempts = []

        def unavailable(_text):
            attempts.append(True)
            raise TransientError("503")

        runner = self.runner(
            send=unavailable, backoff_base_seconds=10, backoff_max_seconds=15
        )
        start = at(2026, 11, 11, 7, 30)
        with self.assertLogs("reports", level="WARNING"):
            self.assertEqual(runner.tick(start), [])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(runner.tick(start + 9), [])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(runner.tick(start + 10), [])
        self.assertEqual(len(attempts), 2)
        self.assertEqual(runner.tick(start + 24), [])
        self.assertEqual(len(attempts), 2)
        self.assertEqual(runner.tick(start + 25), [])
        self.assertEqual(len(attempts), 3)

    def test_retry_after_is_honoured_beyond_the_cap(self):
        attempts = []

        def limited(_text):
            attempts.append(True)
            if len(attempts) == 1:
                raise TransientError("429", retry_after=120)

        runner = self.runner(
            send=limited, backoff_base_seconds=10, backoff_max_seconds=15
        )
        start = at(2026, 11, 11, 7, 30)
        with self.assertLogs("reports", level="WARNING"):
            self.assertEqual(runner.tick(start), [])
        self.assertEqual(runner.tick(start + 30), [])
        self.assertEqual(runner.tick(start + 119), [])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(runner.tick(start + 120), [ReportKind.MORNING])
        self.assertEqual(len(attempts), 2)

    def test_mark_sent_failure_keeps_memory_marker_and_logs_once(self):
        state = FailingMarkState(self.path)
        runner = self.runner(state=state)
        start = at(2026, 11, 11, 7, 30)

        with self.assertLogs("reports", level="ERROR") as logs:
            self.assertEqual(runner.tick(start), [ReportKind.MORNING])
        self.assertEqual(len(self.messages), 1)
        for offset in (30, 60, 120):
            self.assertEqual(runner.tick(start + offset), [])
        self.assertEqual(len(self.messages), 1)
        self.assertEqual(sum("mốc báo cáo" in line for line in logs.output), 1)

        state.fail = False
        self.assertEqual(runner.tick(start + 180), [])
        self.assertEqual(state.last_slot("morning"), start)
        self.assertEqual(len(self.messages), 1)

    def test_source_is_only_called_when_a_report_is_due(self):
        calls = []

        def source():
            calls.append(True)
            return {"telegram": []}

        runner = self.runner(source=source)
        runner.tick(at(2026, 11, 11, 7, 0))
        self.assertEqual(calls, [])
        runner.tick(at(2026, 11, 11, 7, 30))
        self.assertEqual(len(calls), 1)


class DryRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(pathlib.Path(self.tmp.name) / "ops.db")
        self.state_db = str(pathlib.Path(self.tmp.name) / "reports.db")

    def make_queue(self, db_path=None):
        """Tạo DB hàng đợi tạm với đúng một job đã gửi, rồi đóng kết nối."""
        path = self.db if db_path is None else db_path
        queue = OpsQueue(path)
        try:
            queue.approve("c1", "telegram-main", "hash", run_at=0.0)
            queue.publish_due(time.time(), PublishingPlatform(), lambda _id: "hash")
        finally:
            queue.close()

    def make_jobs_table(self, db_path, columns):
        conn = sqlite3.connect(db_path)
        try:
            conn.execute(f"CREATE TABLE jobs ({', '.join(columns)})")
            conn.commit()
        finally:
            conn.close()

    def db_bytes(self, db_path=None):
        # SQLite có thể tạo tệp phụ -shm khi đọc DB WAL; nội dung .db phải nguyên vẹn.
        return pathlib.Path(db_path or self.db).read_bytes()

    def db_sha256(self, db_path=None):
        return hashlib.sha256(self.db_bytes(db_path)).hexdigest()

    def test_read_queue_jobs_reads_sent_job_without_writing(self):
        self.make_queue()
        before = self.db_sha256()

        jobs = read_queue_jobs(self.db)

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].content_id, "c1")
        self.assertEqual(jobs[0].account, "telegram-main")
        self.assertEqual(jobs[0].state, State.SENT)
        self.assertEqual(jobs[0].remote_id, "remote-1")
        self.assertEqual(self.db_sha256(), before)

    def test_read_queue_jobs_uses_read_only_uri_and_quotes_special_path(self):
        path = str(pathlib.Path(self.tmp.name) / "ops ?# name.db")
        self.make_queue(path)
        before = self.db_sha256(path)
        real_connect = sqlite3.connect

        with mock.patch("reports.sqlite3.connect", wraps=real_connect) as connect:
            jobs = read_queue_jobs(path)

        uri = connect.call_args.args[0]
        self.assertIn("mode=ro", uri)
        self.assertIn("%3F", uri)
        self.assertIn("%23", uri)
        self.assertIn("%20", uri)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(self.db_sha256(path), before)

        # Cùng URI đó phải từ chối ghi; nội dung DB vẫn nguyên vẹn.
        conn = real_connect(uri, uri=True)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute(
                    "INSERT INTO jobs (content_id, account, approved_hash, state,"
                    " remote_id, attempts, next_attempt_at, run_at, last_error,"
                    " updated_at) VALUES ('x', 'telegram-main', 'h', 'queued',"
                    " NULL, 0, 0, 0, NULL, 0)"
                )
        finally:
            conn.close()
        self.assertEqual(self.db_sha256(path), before)

    def test_read_queue_jobs_memory_is_empty(self):
        self.assertEqual(read_queue_jobs(":memory:"), [])

    def test_read_queue_jobs_missing_jobs_table_returns_empty(self):
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("CREATE TABLE other (value TEXT)")
            conn.commit()
        finally:
            conn.close()

        self.assertEqual(read_queue_jobs(self.db), [])

    def test_read_queue_jobs_rejects_missing_or_extra_columns(self):
        missing = str(pathlib.Path(self.tmp.name) / "wrong.db")
        self.make_jobs_table(missing, ["id TEXT", "payload TEXT"])
        with self.assertRaises(ValueError) as ctx:
            read_queue_jobs(missing)
        self.assertIn("thiếu cột", str(ctx.exception))
        self.assertIn("updated_at", str(ctx.exception))

        extra = str(pathlib.Path(self.tmp.name) / "extra.db")
        self.make_jobs_table(extra, list(JOB_COLUMNS) + ["extra TEXT"])
        with self.assertRaises(ValueError) as ctx:
            read_queue_jobs(extra)
        self.assertIn("thừa cột", str(ctx.exception))
        self.assertIn("extra", str(ctx.exception))

    def test_cli_exits_2_when_updated_at_is_missing(self):
        path = str(pathlib.Path(self.tmp.name) / "no-updated-at.db")
        self.make_jobs_table(
            path, [column for column in JOB_COLUMNS if not column.startswith("updated_at")]
        )
        out, err = io.StringIO(), io.StringIO()

        code = reports_main(
            ["morning"],
            env={"OPS_REPORT_QUEUES": f"telegram={path}"},
            stdout=out,
            stderr=err,
        )

        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("bảng jobs không khớp schema Job", err.getvalue())
        self.assertIn("updated_at", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_cli_dry_run_prints_from_env_queues_and_writes_nothing(self):
        self.make_queue()
        before = self.db_sha256()
        out, err = io.StringIO(), io.StringIO()

        code = reports_main(
            ["morning"],
            env={
                "REPORT_TIMEZONE": "Asia/Saigon",
                "OPS_REPORT_QUEUES": f"telegram={self.db}",
                "REPORT_STATE_DB": self.state_db,
            },
            clock=time.time,
            stdout=out,
            stderr=err,
        )

        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("Ops morning report (24 hours)", out.getvalue())
        self.assertIn("- telegram: sent 1, failed 0, queued 0", out.getvalue())
        self.assertEqual(self.db_sha256(), before)
        self.assertFalse(pathlib.Path(self.state_db).exists())

    def test_cli_weekly_dry_run_uses_the_weekly_window(self):
        self.make_queue()
        out = io.StringIO()

        code = reports_main(
            ["weekly"],
            env={"OPS_REPORT_QUEUES": f"telegram={self.db}"},
            clock=time.time,
            stdout=out,
            stderr=io.StringIO(),
        )

        self.assertEqual(code, 0)
        self.assertIn("Ops weekly report (7 days)", out.getvalue())

    def test_cli_rejects_unknown_kind(self):
        out, err = io.StringIO(), io.StringIO()

        code = reports_main(["hourly"], env={}, stdout=out, stderr=err)

        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("Dùng: python3 -m reports", err.getvalue())

    def test_cli_reports_missing_queue_without_creating_it(self):
        missing = str(pathlib.Path(self.tmp.name) / "missing.db")
        out, err = io.StringIO(), io.StringIO()

        code = reports_main(
            [],
            env={"OPS_REPORT_QUEUES": f"telegram={missing}"},
            stdout=out,
            stderr=err,
        )

        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("không tìm thấy DB hàng đợi", err.getvalue())
        self.assertFalse(pathlib.Path(missing).exists())


PIPELINE_RAW_ERROR = (
    "gọi https://api.example.test/x lỗi tại /srv/ops/secret.db"
    " token=abcdefghijklmnopqrstuvwxyz0123456789"
)


class PipelinePlatform:
    """Nền tảng giả: vn-0003 lỗi tạm thời, các nội dung khác đăng thành công."""

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        if payload["content_id"] == "vn-0003":
            raise TransientError(PIPELINE_RAW_ERROR)
        return "remote-1"


class PipelineReportTest(unittest.TestCase):
    """Phần đường ống đọc DB thật ở chế độ chỉ đọc và nằm trong tin báo cáo."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.dispatcher_db = str(self.root / "ops-dispatcher.db")
        self.approvals_db = str(self.root / "ops-approvals.db")
        self.queue_db = str(self.root / "ops.db")
        self.env = {
            "DISPATCHER_STATE_DB": self.dispatcher_db,
            "APPROVAL_STATE_DB": self.approvals_db,
            "OPS_REPORT_QUEUES": f"telegram={self.queue_db}",
            "DISPATCHER_MAX_STEP_ATTEMPTS": "5",
            "REPORT_TIMEZONE": "Asia/Saigon",
        }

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

    def build_databases(self):
        store = DispatcherStore(self.dispatcher_db)
        try:
            store.create(content_id="vn-0001", card_number=11, now=NOW - 7200)
            self.assertTrue(
                store.update(
                    "vn-0001",
                    expected_state=dispatcher.NEW,
                    now=NOW - 3600,
                    last_error=PIPELINE_RAW_ERROR,
                    step_attempts=5,
                    next_attempt_at=None,
                )
            )
            store.create(content_id="vn-0002", card_number=12, now=NOW - 7200)
            self.advance(store, "vn-0002")
            store.create(content_id="vn-0003", card_number=13, now=NOW - 7200)
            self.assertTrue(
                store.update(
                    "vn-0003",
                    expected_state=dispatcher.NEW,
                    new_state=dispatcher.TEXT_DONE,
                    now=NOW - 1800,
                )
            )
            store.create(content_id="vn-0004", card_number=14, now=NOW - 7200)
            self.assertTrue(
                store.update(
                    "vn-0004",
                    expected_state=dispatcher.NEW,
                    new_state=dispatcher.REJECTED,
                    now=NOW - 1800,
                )
            )
        finally:
            store.close()

        approvals = ApprovalStore(self.approvals_db)
        try:
            approvals.create_request(
                short_id="AbCdEfGh",
                kind="package",
                content_id="vn-0001",
                created_at=NOW - 7200,
            )
            approvals.create_request(
                short_id="IjKlMnOp",
                kind="script",
                content_id="vn-0002",
                created_at=NOW - 1800,
            )
            approvals.decide(
                "IjKlMnOp", "approved", decided_by=123, decided_at=NOW - 900
            )
        finally:
            approvals.close()

        queue = OpsQueue(self.queue_db, max_retries=0)
        try:
            queue.approve("vn-0002", "telegram-main", "h2", run_at=NOW - 200)
            queue.approve("vn-0003", "telegram-main", "h3", run_at=NOW - 100)
            hashes = {"vn-0002": "h2", "vn-0003": "h3"}
            queue.publish_due(
                NOW, PipelinePlatform(), lambda content_id: hashes.get(content_id)
            )
        finally:
            queue.close()

    def fingerprint(self, path):
        data = pathlib.Path(path).read_bytes()
        return hashlib.sha256(data).hexdigest(), pathlib.Path(path).stat().st_mtime_ns

    def test_pipeline_section_is_present_and_renders_real_databases(self):
        self.build_databases()

        section = pipeline_section_from_env(self.env, NOW)

        self.assertIsNotNone(section)
        self.assertEqual(section["counts"]["new"], 1)
        self.assertEqual(section["counts"]["text_done"], 1)
        self.assertEqual(section["counts"]["queued"], 1)
        self.assertEqual(section["counts"]["rejected"], 1)
        self.assertEqual(len(section["failing"]), 1)
        self.assertEqual(section["failing"][0]["content_id"], "vn-0001")
        self.assertEqual(section["failing"][0]["card_number"], 11)
        self.assertEqual(len(section["pending_approvals"]), 1)
        self.assertEqual(section["pending_approvals"][0]["kind"], "package")
        self.assertEqual(section["failed_jobs"][0]["platform"], "telegram")

        message = format_message(
            build_report(ReportKind.MORNING, {}, NOW, pipeline=section)
        )

        self.assertIn("Content pipeline:", message)
        self.assertIn(
            "By state: new: 1 · text_done: 1 · queued: 1 · rejected: 1",
            message,
        )
        self.assertNotIn("script_review: 0", message)
        self.assertIn("Failed/stopped:", message)
        self.assertIn("vn-0001 · card #11 · new · error:", message)
        self.assertIn("stopped after 5 attempts", message)
        self.assertIn("Awaiting approval:", message)
        self.assertIn("package · vn-0001 · 2 hours 0 minutes", message)
        self.assertIn("Publish errors:", message)
        self.assertIn("telegram · vn-0003 · telegram-main · 1 attempt", message)
        self.assertNotIn("1 attempts", message)
        for secret in (
            "https://",
            "/srv/",
            "abcdefghijklmnopqrstuvwxyz0123456789",
            self.dispatcher_db,
            self.approvals_db,
            self.queue_db,
        ):
            self.assertNotIn(secret, message)

    def test_pipeline_section_is_omitted_when_databases_are_missing(self):
        missing = self.root / "missing"
        env = {
            "DISPATCHER_STATE_DB": str(missing / "dispatcher.db"),
            "APPROVAL_STATE_DB": str(missing / "approvals.db"),
            "OPS_REPORT_QUEUES": f"telegram={missing / 'ops.db'}",
            "REPORT_TIMEZONE": "Asia/Saigon",
        }

        with self.assertLogs("reports", level="DEBUG") as logs:
            section = pipeline_section_from_env(env, NOW)

        self.assertIsNone(section)
        self.assertEqual(len(logs.records), 1)
        for path in env.values():
            self.assertNotIn(path, str(logs.output))
        report = build_report(ReportKind.MORNING, {}, NOW, pipeline=section)
        self.assertNotIn("pipeline", report)
        self.assertNotIn("Content pipeline:", format_message(report))
        self.assertFalse(missing.exists())

    def test_pipeline_section_is_omitted_when_paths_are_not_configured(self):
        with self.assertLogs("reports", level="DEBUG") as logs:
            section = pipeline_section_from_env(
                {"OPS_REPORT_QUEUES": "telegram=:memory:"}, NOW
            )

        self.assertIsNone(section)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("chưa cấu hình DB", logs.output[0])

    def test_unreadable_database_omits_the_section_without_a_path_in_the_log(self):
        broken = self.root / "broken.db"
        broken.write_bytes(b"not a sqlite database")
        env = dict(self.env, DISPATCHER_STATE_DB=str(broken))

        with self.assertLogs("reports", level="DEBUG") as logs:
            section = pipeline_section_from_env(env, NOW)

        self.assertIsNone(section)
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn(str(broken), str(logs.output))

    def test_pipeline_section_can_be_disabled(self):
        self.build_databases()

        self.assertIsNone(
            pipeline_section_from_env(
                dict(self.env, REPORT_PIPELINE_ENABLED="0"), NOW
            )
        )

    def test_databases_are_unchanged_after_building_the_report(self):
        self.build_databases()
        paths = (self.dispatcher_db, self.approvals_db, self.queue_db)
        before = {path: self.fingerprint(path) for path in paths}

        section = pipeline_section_from_env(self.env, NOW)
        format_message(build_report(ReportKind.WEEKLY, {}, NOW, pipeline=section))

        self.assertEqual({path: self.fingerprint(path) for path in paths}, before)

    def test_cli_preview_includes_the_pipeline_section(self):
        self.build_databases()
        out, err = io.StringIO(), io.StringIO()

        code = reports_main(
            ["morning"],
            env=self.env,
            clock=lambda: NOW,
            stdout=out,
            stderr=err,
        )

        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(err.getvalue(), "")
        self.assertIn("Content pipeline:", out.getvalue())
        self.assertIn("vn-0001 · card #11", out.getvalue())

    def test_long_lists_are_capped_per_section(self):
        status = {
            "version": 1,
            "dispatcher": {
                "present": True,
                "counts": {"new": 8, "text_done": 1},
                "jobs": [
                    {
                        "content_id": f"c{index:02d}",
                        "card_number": index,
                        "state": "new",
                        "step_attempts": 1,
                        "stopped": False,
                        "last_error": "lỗi " + "x" * 900,
                    }
                    for index in range(1, 9)
                ],
            },
            "approvals": {
                "present": True,
                "pending": [
                    {
                        "kind": "package",
                        "content_id": f"c{index:02d}",
                        "age_seconds": index * 60,
                    }
                    for index in range(1, 9)
                ],
            },
            "queues": {
                "telegram": {
                    "present": True,
                    "failed": [
                        {
                            "content_id": f"c{index:02d}",
                            "account": "telegram-main",
                            "attempts": 1,
                            "next_attempt_at": None,
                            "last_error": "lỗi tạm thời",
                        }
                        for index in range(1, 13)
                    ],
                }
            },
        }

        section = build_pipeline_section(status)
        message = format_message(
            build_report(ReportKind.WEEKLY, {}, NOW, pipeline=section)
        )

        self.assertEqual(message.count("card #"), 5)
        self.assertEqual(message.count("package · c"), 5)
        self.assertEqual(message.count("telegram · c"), 5)
        self.assertEqual(message.count("and 3 more"), 2)
        self.assertEqual(message.count("and 7 more"), 1)
        self.assertNotIn("x" * 900, message)
        self.assertLessEqual(
            len(message.encode("utf-16-le")) // 2, MAX_MESSAGE_LENGTH
        )


class DelegationReportTest(unittest.TestCase):
    """Ủy quyền tự duyệt hiện trong phần đường ống của báo cáo sáng (T058)."""

    def test_active_delegation_line_shows_limit_and_today_counts(self):
        section = build_pipeline_section(
            {
                "dispatcher": {"present": False, "counts": {}, "jobs": []},
                "approvals": {
                    "present": True,
                    "pending": [],
                    "delegation": {
                        "present": True,
                        "active": {
                            "id": 1,
                            "granted_at": NOW - 3600,
                            "expires_at": NOW + 3600,
                            "max_videos_per_day": 3,
                            "granted_by": 111,
                        },
                        "last": {
                            "revoked_at": None,
                            "revoke_reason": None,
                        },
                        "videos_today": 2,
                        "scripts_today": 1,
                        "events": [],
                    },
                },
                "queues": {},
            }
        )

        message = format_message(
            build_report(ReportKind.MORNING, {}, NOW, pipeline=section)
        )

        self.assertIn("Auto-approval delegation: on", message)
        self.assertIn("up to 3 videos/day", message)
        self.assertIn("today 2 videos, 1 script", message)

    def test_revoked_delegation_is_reported_as_off(self):
        section = build_pipeline_section(
            {
                "dispatcher": {"present": False, "counts": {}, "jobs": []},
                "approvals": {
                    "present": True,
                    "pending": [],
                    "delegation": {
                        "present": True,
                        "active": None,
                        "last": {
                            "revoked_at": NOW - 60,
                            "revoke_reason": "revoked",
                        },
                        "videos_today": 1,
                        "scripts_today": 0,
                        "events": [],
                    },
                },
                "queues": {},
            }
        )

        message = format_message(
            build_report(ReportKind.MORNING, {}, NOW, pipeline=section)
        )

        self.assertIn("Auto-approval delegation: off", message)


class DevProgressReportTest(unittest.TestCase):
    """Phần "Việc dev" trong báo cáo sáng, đọc tasks/*.md trong thư mục tạm."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.tasks_dir = self.root / "tasks"
        self.tasks_dir.mkdir()
        self.messages = []

    def write_task(self, task_id, title, status, criteria=()):
        lines = [
            "---",
            f"id: {task_id}",
            f'title: "{title}"',
            "stream: S1",
            f"status: {status}",
            "---",
            "",
            "## Tiêu chí nghiệm thu",
        ]
        lines += [f"- [ ] {text}" for text in criteria]
        (self.tasks_dir / f"{task_id}-task.md").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    def section(self, path=None):
        return dev_progress_section_from_env(
            {TASKS_DIR_ENV: str(self.tasks_dir if path is None else path)}
        )

    def test_morning_message_shows_counts_items_and_director_waiting(self):
        self.write_task("T001", "Việc đã xong", "xong")
        self.write_task("T002", "Việc chờ duyệt", "cho-duyet")
        self.write_task(
            "T003",
            "Việc cần Giám đốc chốt",
            "ready",
            criteria=["Giám đốc chốt hướng hình ảnh"],
        )

        report = build_report(
            ReportKind.MORNING,
            {"telegram": [job()]},
            NOW,
            dev_progress=self.section(),
        )
        message = format_message(report)

        self.assertIn("Dev work: 1/3 done", message)
        self.assertIn("- T002 · Việc chờ duyệt · cho-duyet", message)
        self.assertIn("- T003 · Việc cần Giám đốc chốt · ready", message)
        self.assertIn("Waiting for the Director: ", message)
        self.assertIn("T002 · Việc chờ duyệt", message)
        self.assertIn("T003 · Việc cần Giám đốc chốt", message)
        self.assertIn("- telegram: sent 1, failed 0, queued 0", message)

    def test_missing_tasks_directory_says_no_data_and_still_sends(self):
        report = build_report(
            ReportKind.MORNING,
            {"telegram": [job()]},
            NOW,
            dev_progress=self.section(self.root / "missing"),
        )
        message = format_message(report)

        self.assertIn("Dev work: no data yet", message)
        self.assertIn("Ops morning report (24 hours)", message)
        self.assertIn("- telegram: sent 1, failed 0, queued 0", message)
        self.assertNotIn("Waiting for the Director:", message)

    def test_long_titles_are_shortened_and_the_message_is_trimmed_safely(self):
        self.write_task("T001", "x" * 500, "inbox")
        self.write_task("T002", "y" * 500, "inbox")

        message = format_message(
            build_report(
                ReportKind.MORNING,
                {"telegram": [job()]},
                NOW,
                dev_progress=self.section(),
            )
        )

        self.assertNotIn("x" * 200, message)
        self.assertNotIn("y" * 200, message)
        self.assertLessEqual(len(message.encode("utf-16-le")) // 2, MAX_MESSAGE_LENGTH)

    def test_cli_preview_includes_dev_progress(self):
        self.write_task("T001", "Việc trong báo cáo", "dang-lam")
        out, err = io.StringIO(), io.StringIO()

        code = reports_main(
            ["morning"],
            env={
                "OPS_REPORT_QUEUES": "telegram=:memory:",
                TASKS_DIR_ENV: str(self.tasks_dir),
            },
            clock=lambda: NOW,
            stdout=out,
            stderr=err,
        )

        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(err.getvalue(), "")
        self.assertIn("Dev work: 0/1 done", out.getvalue())
        self.assertIn("- T001 · Việc trong báo cáo · dang-lam", out.getvalue())

    def test_cli_preview_without_tasks_directory_still_prints_the_report(self):
        out, err = io.StringIO(), io.StringIO()

        code = reports_main(
            ["morning"],
            env={
                "OPS_REPORT_QUEUES": "telegram=:memory:",
                TASKS_DIR_ENV: str(self.root / "missing"),
            },
            clock=lambda: NOW,
            stdout=out,
            stderr=err,
        )

        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("Ops morning report (24 hours)", out.getvalue())
        self.assertIn("Dev work: no data yet", out.getvalue())

    def test_weekly_report_does_not_include_dev_progress(self):
        self.write_task("T001", "Việc chờ duyệt", "cho-duyet")

        message = format_message(
            build_report(
                ReportKind.WEEKLY,
                {"telegram": [job()]},
                NOW,
                dev_progress=self.section(),
            )
        )

        self.assertNotIn("Dev work:", message)


class RunnerDevProgressTest(unittest.TestCase):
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
            queues={"telegram": ":memory:"},
        )

    def test_dev_progress_source_is_used_for_the_morning_report_only(self):
        calls = []
        section = {
            "available": True,
            "total": 2,
            "done": 1,
            "items": [{"id": "T002", "title": "Việc mở", "status": "ready"}],
            "remaining": 0,
            "waiting": [],
        }

        def source():
            calls.append(True)
            return section

        runner = ReportRunner(
            self.settings(
                morning_time=dt.time(7, 30), weekly_day=2, weekly_time=dt.time(7, 30)
            ),
            ReportStateStore(self.path),
            send=self.messages.append,
            source=lambda: {"telegram": []},
            dev_progress_source=source,
        )
        self.addCleanup(runner.close)

        self.assertEqual(runner.tick(NOW), [ReportKind.MORNING, ReportKind.WEEKLY])
        self.assertEqual(calls, [True])
        self.assertIn("Dev work: 1/2 done", self.messages[0])
        self.assertNotIn("Dev work:", self.messages[1])

    def test_dev_progress_source_failure_does_not_block_the_report(self):
        def broken():
            raise RuntimeError("secret-value-123 in /tmp/private-tasks")

        runner = ReportRunner(
            self.settings(morning_time=dt.time(7, 30)),
            ReportStateStore(self.path),
            send=self.messages.append,
            source=lambda: {"telegram": []},
            dev_progress_source=broken,
        )
        self.addCleanup(runner.close)

        with self.assertLogs("reports", level="DEBUG") as logs:
            sent = runner.tick(NOW)

        self.assertEqual(sent, [ReportKind.MORNING])
        self.assertEqual(len(self.messages), 1)
        self.assertIn("Ops morning report", self.messages[0])
        self.assertNotIn("Dev work:", self.messages[0])
        self.assertNotIn("secret-value-123", str(logs.output))
        self.assertNotIn("/tmp/private-tasks", str(logs.output))


class RunnerPipelineTest(unittest.TestCase):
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
            queues={"telegram": ":memory:"},
        )

    def test_pipeline_source_is_used_for_morning_and_weekly_reports(self):
        calls = []
        section = {"counts": {"new": 1}}

        def source(now):
            calls.append(now)
            return section

        runner = ReportRunner(
            self.settings(
                morning_time=dt.time(7, 30), weekly_day=2, weekly_time=dt.time(7, 30)
            ),
            ReportStateStore(self.path),
            send=self.messages.append,
            source=lambda: {"telegram": []},
            pipeline_source=source,
        )
        self.addCleanup(runner.close)

        self.assertEqual(
            runner.tick(NOW), [ReportKind.MORNING, ReportKind.WEEKLY]
        )
        self.assertEqual(calls, [NOW])
        self.assertEqual(len(self.messages), 2)
        for message in self.messages:
            self.assertIn("Content pipeline:", message)
            self.assertIn("By state: new: 1", message)

    def test_pipeline_source_failure_does_not_block_the_report(self):
        def broken(_now):
            raise RuntimeError("secret-value-123 in /tmp/private.db")

        runner = ReportRunner(
            self.settings(morning_time=dt.time(7, 30)),
            ReportStateStore(self.path),
            send=self.messages.append,
            source=lambda: {"telegram": []},
            pipeline_source=broken,
        )
        self.addCleanup(runner.close)

        with self.assertLogs("reports", level="DEBUG") as logs:
            sent = runner.tick(NOW)

        self.assertEqual(sent, [ReportKind.MORNING])
        self.assertEqual(len(self.messages), 1)
        self.assertIn("Ops morning report", self.messages[0])
        self.assertNotIn("Content pipeline:", self.messages[0])
        self.assertNotIn("secret-value-123", str(logs.output))
        self.assertNotIn("/tmp/private.db", str(logs.output))


BOTTLENECK_RAW_ERROR = (
    "Timeout gọi video-factory tại https://video.example/render?token=secret"
    " file /srv/ops/out.mp4 hash abcdefghijklmnopqrstuvwxyz0123456789"
)
BOTTLENECK_CLEAN_ERROR = (
    "Timeout gọi video-factory tại [url] file [path] hash [token]"
)


class BottleneckReportTest(unittest.TestCase):
    """Phần "Bottleneck" của báo cáo tuần, đọc job_events, ảnh chụp job và duyệt giả."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.dispatcher_db = str(self.root / "ops-dispatcher.db")
        self.approvals_db = str(self.root / "ops-approvals.db")
        self.env = {
            "DISPATCHER_STATE_DB": self.dispatcher_db,
            "APPROVAL_STATE_DB": self.approvals_db,
            "OPS_REPORT_QUEUES": "ops=:memory:",
            "REPORT_TIMEZONE": "Asia/Saigon",
        }

    def create_schema(self):
        DispatcherStore(self.dispatcher_db).close()
        ApprovalStore(self.approvals_db).close()

    def insert_dispatcher(self, events, jobs=()):
        conn = sqlite3.connect(self.dispatcher_db)
        try:
            conn.executemany(
                "INSERT INTO job_events"
                " (content_id, at, from_state, to_state, note)"
                " VALUES (?, ?, ?, ?, ?)",
                events,
            )
            conn.executemany(
                "INSERT INTO dispatcher_jobs"
                " (content_id, card_number, state, last_error, created_at, updated_at,"
                " step_attempts, step_key)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                jobs,
            )
            conn.commit()
        finally:
            conn.close()

    def insert_approvals(self, rows):
        conn = sqlite3.connect(self.approvals_db)
        try:
            conn.executemany(
                "INSERT INTO approval_requests"
                " (short_id, kind, content_id, state, created_at, decided_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                rows,
            )
            conn.commit()
        finally:
            conn.close()

    def timeline(
        self,
        content_id,
        card_number,
        start,
        transitions,
        last_error=None,
        step_attempts=0,
        step_key=None,
    ):
        events = [(content_id, start, None, dispatcher.NEW, "tạo job")]
        state = dispatcher.NEW
        at = start
        for to_state, seconds in transitions:
            at += seconds
            events.append((content_id, at, state, to_state, None))
            state = to_state
        job = (
            content_id,
            card_number,
            state,
            last_error,
            start,
            at,
            step_attempts,
            step_key,
        )
        return events, job

    def build_fixture(self):
        """DB giả có nút thắt rõ: bước dựng chậm, thử lại cùng bước, lỗi lặp lại."""
        self.create_schema()
        start = NOW - 2 * 86_400
        finish = [
            (dispatcher.TEXT_DONE, 100),
            (dispatcher.SCRIPT_REVIEW, 100),
            (dispatcher.RENDERING, 100),
            (dispatcher.RENDERED, 600),
            (dispatcher.PACKAGED, 100),
            (dispatcher.PACKAGE_REVIEW, 100),
            (dispatcher.QUEUED, 100),
        ]
        slow_finish = [
            (to_state, 900 if to_state is dispatcher.RENDERED else seconds)
            for to_state, seconds in finish
        ]
        retry_finish = [
            (dispatcher.TEXT_DONE, 100),
            (dispatcher.SCRIPT_REVIEW, 100),
            (dispatcher.RENDERING, 100),
            (dispatcher.TEXT_DONE, 50),
            (dispatcher.SCRIPT_REVIEW, 100),
            (dispatcher.RENDERING, 100),
            (dispatcher.RENDERED, 600),
            (dispatcher.PACKAGED, 100),
            (dispatcher.PACKAGE_REVIEW, 100),
            (dispatcher.QUEUED, 100),
        ]
        retry_open = [
            (dispatcher.TEXT_DONE, 100),
            (dispatcher.SCRIPT_REVIEW, 100),
            (dispatcher.RENDERING, 100),
            (dispatcher.TEXT_DONE, 50),
        ]
        stopped = [
            (dispatcher.TEXT_DONE, 100),
            (dispatcher.SCRIPT_REVIEW, 100),
            (dispatcher.RENDERING, 100),
        ]

        plans = [
            ("vn-0001", 1, finish, None, 0, None),
            ("vn-0002", 2, slow_finish, None, 0, None),
            ("vn-0003", 3, retry_finish, None, 0, None),
            ("vn-0004", 4, retry_open, None, 0, None),
            ("vn-0005", 5, stopped, BOTTLENECK_RAW_ERROR, 3, "render"),
            ("vn-0006", 6, stopped, BOTTLENECK_RAW_ERROR, 3, "render"),
            ("vn-0007", 7, stopped, "Lỗi mạng tạm thời", 2, "render"),
            ("vn-0008", 8, stopped, "Lỗi gói không hợp lệ", 1, "render"),
            ("vn-0009", 9, stopped, "Lỗi token hết hạn", 0, None),
        ]
        events, jobs = [], []
        for content_id, card_number, transitions, error, attempts, step_key in plans:
            item_events, item_job = self.timeline(
                content_id,
                card_number,
                start,
                transitions,
                error,
                attempts,
                step_key,
            )
            events.extend(item_events)
            jobs.append(item_job)
        self.insert_dispatcher(events, jobs)

        script_created = NOW - 4 * 86_400
        package_created = NOW - 3 * 86_400
        approval_rows = []
        for index, wait in enumerate((60, 120, 300)):
            short_id = f"Script{index:03d}"
            approval_rows.append(
                (
                    short_id,
                    "script",
                    f"vn-000{index + 1}",
                    "approved",
                    script_created + index * 1_000,
                    script_created + index * 1_000 + wait,
                )
            )
        for index, wait in enumerate((600, 1_200)):
            short_id = f"Package{index:03d}"
            approval_rows.append(
                (
                    short_id,
                    "package",
                    f"vn-000{index + 1}",
                    "approved",
                    package_created + index * 1_000,
                    package_created + index * 1_000 + wait,
                )
            )
        approval_rows.append(
            ("Pending01", "script", "vn-0010", "pending", NOW - 86_400, None)
        )
        approval_rows.append(
            ("Expired01", "package", "vn-0011", "expired", NOW - 2 * 86_400, None)
        )
        self.insert_approvals(approval_rows)

    def fingerprint(self, path):
        data = pathlib.Path(path).read_bytes()
        return hashlib.sha256(data).hexdigest(), pathlib.Path(path).stat().st_mtime_ns

    def test_clear_bottleneck_numbers_come_from_the_fake_databases(self):
        self.build_fixture()

        section = bottleneck_section_from_env(self.env, NOW)

        self.assertIsNotNone(section)
        self.assertEqual(section["version"], 1)
        self.assertEqual(section["generated_at"], NOW)
        self.assertEqual(section["timezone"], "Asia/Saigon")
        self.assertEqual(section["window"]["to"], NOW)
        self.assertEqual(section["window"]["seconds"], WEEKLY_WINDOW_SECONDS)
        self.assertEqual(
            section["window"]["from"], NOW - WEEKLY_WINDOW_SECONDS
        )
        self.assertEqual(section["step_counts"]["new"], 9)
        self.assertEqual(section["step_counts"]["rendering"], 9)
        self.assertEqual(section["step_counts"]["queued"], 3)
        self.assertEqual(section["published"], 3)
        rendered = next(
            step
            for step in section["steps"]
            if (step["from_state"], step["to_state"])
            == (dispatcher.RENDERING, dispatcher.RENDERED)
        )
        self.assertEqual(rendered["count"], 3)
        self.assertEqual(rendered["median_seconds"], 600)
        self.assertEqual(rendered["p90_seconds"], 840)
        self.assertEqual(
            section["problem_step"],
            {"state": "render", "retries": 9, "errors": 4, "total": 13},
        )
        self.assertEqual(len(section["errors"]), 3)
        self.assertEqual(section["errors"][0]["message"], BOTTLENECK_CLEAN_ERROR)
        self.assertEqual(section["errors"][0]["count"], 2)
        self.assertNotIn(
            "Lỗi token hết hạn",
            [item["message"] for item in section["errors"]],
        )
        script = section["approval_waits"]["script"]
        self.assertEqual(script["count"], 3)
        self.assertEqual(script["median_seconds"], 120)
        self.assertEqual(script["p90_seconds"], 264)
        package = section["approval_waits"]["package"]
        self.assertEqual(package["count"], 2)
        self.assertEqual(package["median_seconds"], 900)
        self.assertEqual(package["p90_seconds"], 1140)

    def test_weekly_message_shows_a_short_bottleneck_block_without_secrets(self):
        self.build_fixture()
        section = bottleneck_section_from_env(self.env, NOW)

        message = format_message(
            build_report(ReportKind.WEEKLY, {}, NOW, bottleneck=section)
        )

        self.assertIn("Bottleneck (7 days):", message)
        self.assertIn(
            "rendering → rendered · median 10 minutes · p90 14 minutes (3 runs)",
            message,
        )
        self.assertIn(
            "Most retries/errors: render · 9 retries · 4 errors",
            message,
        )
        self.assertIn("Common errors:", message)
        self.assertIn(BOTTLENECK_CLEAN_ERROR, message)
        self.assertIn(
            "Awaiting approval: script median 2 minutes · p90 4 minutes (3);"
            " package median 15 minutes · p90 19 minutes (2)",
            message,
        )
        self.assertIn("packages approved and handed to publishing 3", message)
        self.assertNotIn("published", message)
        self.assertEqual(
            sum(
                1
                for line in message.splitlines()
                if line.startswith("- ") and " → " in line
            ),
            3,
        )
        self.assertLessEqual(
            len(message.encode("utf-16-le")) // 2, MAX_MESSAGE_LENGTH
        )
        for secret in ("https://", "/srv/", "abcdefghijklmnopqrstuvwxyz0123456789"):
            self.assertNotIn(secret, message)

    def test_singular_bottleneck_counts_read_naturally(self):
        section = {
            "steps": [
                {
                    "from_state": "new",
                    "to_state": "text_done",
                    "median_seconds": 60,
                    "p90_seconds": 60,
                    "count": 1,
                }
            ],
            "problem_step": {"state": "render", "retries": 1, "errors": 1},
        }

        message = format_message(
            build_report(ReportKind.WEEKLY, {}, NOW, bottleneck=section)
        )

        self.assertIn("(1 run)", message)
        self.assertIn("Most retries/errors: render · 1 retry · 1 error", message)

    def test_same_state_retries_come_from_step_attempts(self):
        self.create_schema()
        start = NOW - 3_600
        self.insert_dispatcher(
            [
                ("vn-0100", start, None, dispatcher.NEW, "tạo job"),
                ("vn-0101", start, None, dispatcher.NEW, "tạo job"),
            ],
            [
                (
                    "vn-0100",
                    21,
                    dispatcher.RENDERING,
                    "Lỗi dựng video",
                    start,
                    NOW - 60,
                    4,
                    "render",
                ),
                (
                    "vn-0101",
                    22,
                    dispatcher.RENDERING,
                    None,
                    start,
                    NOW - 60,
                    0,
                    None,
                ),
            ],
        )

        section = bottleneck_section_from_env(self.env, NOW)

        self.assertEqual(
            section["problem_step"],
            {"state": "render", "retries": 4, "errors": 1, "total": 5},
        )

    def test_problem_step_uses_the_step_with_most_attempts(self):
        self.create_schema()
        start = NOW - 3_600
        self.insert_dispatcher(
            [
                ("vn-0200", start, None, dispatcher.NEW, "tạo job"),
                ("vn-0201", start, None, dispatcher.NEW, "tạo job"),
                ("vn-0202", start, None, dispatcher.NEW, "tạo job"),
                ("vn-0202", start + 100, dispatcher.NEW, dispatcher.TEXT_DONE, None),
                (
                    "vn-0202",
                    start + 200,
                    dispatcher.TEXT_DONE,
                    dispatcher.SCRIPT_REVIEW,
                    None,
                ),
                (
                    "vn-0202",
                    start + 300,
                    dispatcher.SCRIPT_REVIEW,
                    dispatcher.RENDERING,
                    None,
                ),
                (
                    "vn-0202",
                    start + 400,
                    dispatcher.RENDERING,
                    dispatcher.TEXT_DONE,
                    None,
                ),
            ],
            [
                (
                    "vn-0200",
                    20,
                    dispatcher.RENDERING,
                    "Lỗi dựng video",
                    start,
                    NOW - 60,
                    2,
                    "render",
                ),
                (
                    "vn-0201",
                    21,
                    dispatcher.SCRIPT_REVIEW,
                    "Lỗi duyệt kịch bản",
                    start,
                    NOW - 60,
                    5,
                    "script:check",
                ),
                ("vn-0202", 22, dispatcher.TEXT_DONE, None, start, NOW - 300, 0, None),
            ],
        )

        section = bottleneck_section_from_env(self.env, NOW)

        self.assertEqual(
            section["problem_step"],
            {"state": "script:check", "retries": 5, "errors": 1, "total": 6},
        )

    def test_backward_transitions_still_count_as_retries(self):
        self.create_schema()
        start = NOW - 3_600
        events, _job = self.timeline(
            "vn-0300",
            30,
            start,
            [
                (dispatcher.TEXT_DONE, 100),
                (dispatcher.SCRIPT_REVIEW, 100),
                (dispatcher.RENDERING, 100),
                (dispatcher.TEXT_DONE, 50),
            ],
        )
        self.insert_dispatcher(events)

        section = bottleneck_section_from_env(self.env, NOW)

        self.assertEqual(
            section["problem_step"],
            {"state": "rendering", "retries": 1, "errors": 0, "total": 1},
        )

    def test_errors_come_from_the_current_snapshot_inside_the_window(self):
        self.create_schema()
        window_start = NOW - WEEKLY_WINDOW_SECONDS
        self.insert_dispatcher(
            [("vn-0400", NOW - 120, None, dispatcher.NEW, "tạo job")],
            [
                ("vn-0400", 40, dispatcher.NEW, None, window_start, NOW - 120, 0, None),
                (
                    "vn-0401",
                    41,
                    dispatcher.RENDERING,
                    "Lỗi cũ ngoài cửa sổ",
                    window_start - 3_600,
                    window_start - 1,
                    5,
                    "render",
                ),
            ],
        )

        section = bottleneck_section_from_env(self.env, NOW)

        self.assertEqual(section["errors"], [])
        self.assertIsNone(section["problem_step"])

    def test_morning_report_does_not_include_the_bottleneck_block(self):
        self.build_fixture()
        section = bottleneck_section_from_env(self.env, NOW)

        report = build_report(ReportKind.MORNING, {}, NOW, bottleneck=section)

        self.assertNotIn("bottleneck", report)
        self.assertNotIn("Bottleneck", format_message(report))

    def test_empty_databases_skip_the_section(self):
        self.create_schema()

        self.assertIsNone(bottleneck_section_from_env(self.env, NOW))
        message = format_message(build_report(ReportKind.WEEKLY, {}, NOW))
        self.assertNotIn("Bottleneck", message)

    def test_missing_tables_are_treated_as_empty_databases(self):
        for path in (self.dispatcher_db, self.approvals_db):
            conn = sqlite3.connect(path)
            try:
                conn.execute("CREATE TABLE unrelated (id INTEGER)")
                conn.commit()
            finally:
                conn.close()

        self.assertIsNone(bottleneck_section_from_env(self.env, NOW))

    def test_missing_databases_skip_the_section_without_a_path_in_the_log(self):
        missing = self.root / "missing"
        env = {
            "DISPATCHER_STATE_DB": str(missing / "dispatcher.db"),
            "APPROVAL_STATE_DB": str(missing / "approvals.db"),
            "REPORT_TIMEZONE": "Asia/Saigon",
        }

        with self.assertLogs("reports", level="DEBUG") as logs:
            section = bottleneck_section_from_env(env, NOW)

        self.assertIsNone(section)
        self.assertEqual(len(logs.records), 1)
        for path in env.values():
            self.assertNotIn(path, str(logs.output))
        self.assertFalse(missing.exists())

    def test_unreadable_database_skips_the_section_without_a_path_in_the_log(self):
        broken = self.root / "broken.db"
        broken.write_bytes(b"not a sqlite database")
        env = dict(self.env, DISPATCHER_STATE_DB=str(broken))

        with self.assertLogs("reports", level="DEBUG") as logs:
            section = bottleneck_section_from_env(env, NOW)

        self.assertIsNone(section)
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn(str(broken), str(logs.output))

    def test_section_can_be_disabled(self):
        self.build_fixture()

        self.assertIsNone(
            bottleneck_section_from_env(
                dict(self.env, REPORT_BOTTLENECK_ENABLED="0"), NOW
            )
        )

    def test_databases_are_unchanged_after_building_the_section(self):
        self.build_fixture()
        paths = (self.dispatcher_db, self.approvals_db)
        before = {path: self.fingerprint(path) for path in paths}

        section = bottleneck_section_from_env(self.env, NOW)
        format_message(build_report(ReportKind.WEEKLY, {}, NOW, bottleneck=section))

        self.assertEqual({path: self.fingerprint(path) for path in paths}, before)

    def test_cli_preview_includes_the_bottleneck_block(self):
        self.build_fixture()
        out, err = io.StringIO(), io.StringIO()

        code = reports_main(
            ["weekly"],
            env=self.env,
            clock=lambda: NOW,
            stdout=out,
            stderr=err,
        )

        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(err.getvalue(), "")
        self.assertIn("Bottleneck (7 days):", out.getvalue())
        self.assertIn("rendering → rendered", out.getvalue())

    def test_window_boundaries_follow_the_report_timezone(self):
        self.create_schema()
        window_start = NOW - WEEKLY_WINDOW_SECONDS
        self.insert_dispatcher(
            [
                ("vn-0001", window_start, None, dispatcher.NEW, "tạo job"),
                ("vn-0002", window_start - 1, None, dispatcher.NEW, "tạo job"),
            ],
            [
                (
                    "vn-0001",
                    1,
                    dispatcher.NEW,
                    None,
                    window_start,
                    window_start,
                    0,
                    None,
                ),
                (
                    "vn-0002",
                    2,
                    dispatcher.NEW,
                    None,
                    window_start,
                    window_start,
                    0,
                    None,
                ),
            ],
        )
        self.insert_approvals(
            [
                (
                    "Inside001",
                    "script",
                    "vn-0001",
                    "approved",
                    window_start - 1_000,
                    window_start,
                ),
                (
                    "Outside01",
                    "script",
                    "vn-0002",
                    "approved",
                    window_start - 1_000,
                    window_start - 1,
                ),
            ]
        )

        section = bottleneck_section_from_env(self.env, NOW)

        self.assertIsNotNone(section)
        self.assertEqual(section["step_counts"], {"new": 1})
        self.assertEqual(section["approval_waits"]["script"]["count"], 1)

    def test_dst_window_uses_the_local_calendar_of_report_timezone(self):
        new_york = ZoneInfo("America/New_York")
        now = dt.datetime(2026, 11, 2, 12, 0, tzinfo=new_york).timestamp()
        window_start = dt.datetime(2026, 10, 26, 12, 0, tzinfo=new_york).timestamp()
        self.create_schema()
        self.insert_dispatcher(
            [
                ("vn-0001", window_start, None, dispatcher.NEW, "tạo job"),
                ("vn-0002", window_start - 1, None, dispatcher.NEW, "tạo job"),
            ]
        )
        env = dict(self.env, REPORT_TIMEZONE="America/New_York")

        section = bottleneck_section_from_env(env, now)

        self.assertIsNotNone(section)
        self.assertEqual(section["window"]["from"], window_start)
        self.assertEqual(
            section["window"]["seconds"], WEEKLY_WINDOW_SECONDS + 3_600
        )
        self.assertEqual(section["step_counts"], {"new": 1})



class BottleneckSnapshotWriterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.path = self.root / "bottleneck.json"

    def section(self):
        return {
            "version": 1,
            "generated_at": NOW,
            "timezone": "Asia/Saigon",
            "steps": [],
            "step_counts": {"new": 1},
            "published": 0,
        }

    def test_writer_writes_atomically_and_throttles_to_15_minutes(self):
        calls = []
        writer = BottleneckSnapshotWriter(
            {},
            path=str(self.path),
            section_source=lambda _env, now: calls.append(now) or self.section(),
        )

        self.assertTrue(writer.tick(NOW))
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), self.section())
        self.assertFalse(writer.tick(NOW + BOTTLENECK_MIN_WRITE_INTERVAL_SECONDS - 1))
        self.assertEqual(calls, [NOW])
        self.assertTrue(writer.tick(NOW + BOTTLENECK_MIN_WRITE_INTERVAL_SECONDS))
        self.assertEqual(calls, [NOW, NOW + BOTTLENECK_MIN_WRITE_INTERVAL_SECONDS])
        self.assertEqual(
            [item.name for item in self.root.iterdir() if item.name.endswith(".tmp")],
            [],
        )

    def test_no_section_keeps_the_old_file_and_does_not_rescan_every_tick(self):
        self.path.write_text('{"version": 1, "old": true}\n', encoding="utf-8")
        calls = []
        writer = BottleneckSnapshotWriter(
            {},
            path=str(self.path),
            section_source=lambda _env, now: calls.append(now),
        )

        self.assertFalse(writer.tick(NOW))
        self.assertFalse(writer.tick(NOW + 1))
        self.assertEqual(calls, [NOW])
        self.assertEqual(
            json.loads(self.path.read_text(encoding="utf-8")), {"version": 1, "old": True}
        )

    def test_failed_write_leaves_the_previous_file_and_no_temp_file(self):
        self.path.write_text('{"version": 1}\n', encoding="utf-8")

        with self.assertRaises(TypeError):
            write_bottleneck_snapshot(str(self.path), {"bad": object()})

        self.assertEqual(
            json.loads(self.path.read_text(encoding="utf-8")), {"version": 1}
        )
        self.assertEqual(
            [item.name for item in self.root.iterdir() if item.name.endswith(".tmp")],
            [],
        )

    def test_path_comes_from_env_with_a_stable_default(self):
        writer = BottleneckSnapshotWriter(
            {"KANBAN_BOTTLENECK_FILE": str(self.path)},
            section_source=lambda _env, _now: None,
        )
        self.assertEqual(writer.path, str(self.path))
        self.assertEqual(
            BottleneckSnapshotWriter(
                {"KANBAN_BOTTLENECK_FILE": "/ops-status/kanban-bottleneck.json"},
                section_source=lambda _env, _now: None,
            ).path,
            "/ops-status/kanban-bottleneck.json",
        )


class AnalystCollectorTest(unittest.TestCase):
    def test_runs_in_background_once_per_interval_and_never_overlaps(self):
        release = threading.Event()
        started = []

        def run():
            started.append(1)
            release.wait(5)

        collector = AnalystCollector(run)
        self.assertTrue(collector.tick(NOW))
        self.assertFalse(collector.tick(NOW + ANALYST_COLLECT_INTERVAL_SECONDS + 1))
        release.set()
        collector.join(5)
        self.assertFalse(collector.tick(NOW + ANALYST_COLLECT_INTERVAL_SECONDS - 1))
        self.assertTrue(collector.tick(NOW + ANALYST_COLLECT_INTERVAL_SECONDS))
        collector.join(5)
        self.assertEqual(len(started), 2)

    def test_failure_logs_one_line_without_details(self):
        def run():
            raise RuntimeError("Bearer ya29.secret-token")

        collector = AnalystCollector(run)
        with self.assertLogs("reports", level="ERROR") as logs:
            collector.tick(NOW)
            collector.join(5)
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn("secret-token", logs.output[0])

    def test_cli_output_goes_to_the_log(self):
        def fake_main(argv, *, env, stdout, stderr):
            self.assertEqual(argv, ["collect"])
            self.assertEqual(env["ANALYST_DB"], "/data/analyst.db")
            print("Đã thu: 6 video, 6 checkpoint.", file=stdout)
            print("Chưa có số liệu kênh", file=stderr)
            return 0

        with mock.patch("analyst.__main__.main", fake_main), \
                self.assertLogs("reports", level="INFO") as logs:
            code = reports._run_analyst_collect({"ANALYST_DB": "/data/analyst.db"})
        self.assertEqual(code, 0)
        self.assertTrue(any("Đã thu: 6 video" in line for line in logs.output))
        self.assertTrue(any(line.startswith("WARNING") for line in logs.output))

    def test_non_zero_exit_is_logged_as_an_error(self):
        def fake_main(argv, *, env, stdout, stderr):
            print("Thiếu YOUTUBE_REFRESH_TOKEN", file=stderr)
            return 2

        with mock.patch("analyst.__main__.main", fake_main), \
                self.assertLogs("reports", level="WARNING") as logs:
            code = reports._run_analyst_collect({})
        self.assertEqual(code, 2)
        self.assertTrue(any(line.startswith("ERROR") and "mã 2" in line for line in logs.output))

    def test_missing_analyst_package_disables_with_one_error(self):
        with mock.patch.dict(sys.modules, {"analyst.__main__": None}), \
                self.assertLogs("reports", level="ERROR") as logs:
            collector = reports._default_analyst_collector({"ANALYST_ENABLED": "1"})
        self.assertIsNone(collector)
        self.assertEqual(len(logs.output), 1)

    def test_default_collector_follows_analyst_enabled(self):
        self.assertIsNone(reports._default_analyst_collector({}))
        self.assertIsNone(reports._default_analyst_collector({"ANALYST_ENABLED": "0"}))
        self.assertIsInstance(
            reports._default_analyst_collector({"ANALYST_ENABLED": "1"}), AnalystCollector
        )

    def test_bottleneck_writer_ticks_the_collector_every_call(self):
        ticks = []

        class Recording(AnalystCollector):
            def tick(self, now):
                ticks.append(now)
                return False

        writer = BottleneckSnapshotWriter(
            {},
            path=str(pathlib.Path(tempfile.gettempdir()) / "unused-bottleneck.json"),
            section_source=lambda _env, _now: None,
            analyst_collector=Recording(lambda: None),
        )
        writer.tick(NOW)
        writer.tick(NOW + 1)
        self.assertEqual(ticks, [NOW, NOW + 1])

    def test_bottleneck_writer_has_no_collector_when_analyst_is_off(self):
        writer = BottleneckSnapshotWriter({}, section_source=lambda _env, _now: None)
        self.assertIsNone(writer._analyst_collector)


class ViewsSectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = pathlib.Path(self.tmp.name) / "analyst.db"
        from analyst.store import AnalystStore  # noqa: F401  (schema only)
        store = AnalystStore(str(self.db))
        store.close()
        conn = sqlite3.connect(self.db)
        rows = [
            # video, published (days ago), {checkpoint: (views, pct, captured days ago)}
            ("a", 1, {"24h": (100, 50.0, 0)}),
            ("b", 3, {"24h": (300, 40.0, 2), "72h": (500, 60.0, 0)}),
            ("c", 2, {}),
            ("old", 10, {"24h": (9999, 99.0, 9)}),
            ("gone", 2, {"24h": (None, None, 1)}),
        ]
        for video, days, snaps in rows:
            conn.execute(
                "INSERT INTO videos (platform, video_id, account, title, published_at)"
                " VALUES ('youtube', ?, 'youtube-main', ?, ?)",
                (video, video, NOW - days * 86400),
            )
            for checkpoint, (views, pct, ago) in snaps.items():
                status = "ok" if views is not None else "unavailable"
                conn.execute(
                    "INSERT INTO snapshots (platform, video_id, checkpoint, captured_at, views,"
                    " avg_view_percentage, statistics_status, analytics_status)"
                    " VALUES ('youtube', ?, ?, ?, ?, ?, ?, ?)",
                    (video, checkpoint, NOW - ago * 86400, views, pct, status, status),
                )
        conn.commit()
        conn.close()
        self.env = {"ANALYST_ENABLED": "1", "ANALYST_DB": str(self.db)}

    def test_three_numbers_cover_videos_published_in_7_days(self):
        # "gone" (chỉ có snapshot unavailable, như video của kênh đã bị đóng) không được tính.
        views = reports.views_section_from_env(self.env, NOW)
        self.assertEqual(views, {
            "published": 3,
            "avg_view_percentage": 55.0,
            "avg_view_percentage_videos": 2,
            "median_views_24h": 200,
            "views_24h_videos": 2,
        })

    def test_off_or_missing_db_gives_none(self):
        self.assertIsNone(reports.views_section_from_env({"ANALYST_DB": str(self.db)}, NOW))
        self.assertIsNone(reports.views_section_from_env(
            {"ANALYST_ENABLED": "1", "ANALYST_DB": str(self.db) + ".missing"}, NOW))

    def test_writer_adds_views_and_writes_them_without_a_bottleneck_section(self):
        path = pathlib.Path(self.tmp.name) / "bottleneck.json"
        writer = BottleneckSnapshotWriter(
            {}, path=str(path), section_source=lambda _env, _now: None,
            views_source=lambda _env, _now: {"published": 2},
        )
        self.assertTrue(writer.tick(NOW))
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["views"], {"published": 2})

        writer = BottleneckSnapshotWriter(
            {}, path=str(path),
            section_source=lambda _env, _now: {"version": 1, "published": 4},
            views_source=lambda _env, _now: None,
        )
        self.assertTrue(writer.tick(NOW))
        self.assertNotIn("views", json.loads(path.read_text(encoding="utf-8")))


class RunnerBottleneckTest(unittest.TestCase):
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
            queues={"telegram": ":memory:"},
        )

    def section(self, now):
        return {
            "version": 1,
            "generated_at": now,
            "timezone": "Asia/Saigon",
            "window": {
                "seconds": WEEKLY_WINDOW_SECONDS,
                "from": now - WEEKLY_WINDOW_SECONDS,
                "to": now,
            },
            "steps": [],
            "problem_step": None,
            "errors": [],
            "approval_waits": {
                "script": {"count": 0, "median_seconds": None, "p90_seconds": None},
                "package": {"count": 0, "median_seconds": None, "p90_seconds": None},
            },
            "step_counts": {},
            "published": 0,
        }

    def test_bottleneck_source_is_used_for_the_weekly_report_only(self):
        calls = []

        def source(now):
            calls.append(now)
            return self.section(now)

        runner = ReportRunner(
            self.settings(
                morning_time=dt.time(7, 30), weekly_day=2, weekly_time=dt.time(7, 30)
            ),
            ReportStateStore(self.path),
            send=self.messages.append,
            source=lambda: {"telegram": []},
            bottleneck_source=source,
        )
        self.addCleanup(runner.close)

        self.assertEqual(runner.tick(NOW), [ReportKind.MORNING, ReportKind.WEEKLY])
        self.assertEqual(calls, [NOW])
        self.assertEqual(len(self.messages), 2)
        self.assertNotIn("Bottleneck", self.messages[0])
        self.assertIn("Bottleneck (7 days):", self.messages[1])
        self.assertIn("Awaiting approval: no data yet", self.messages[1])

    def test_bottleneck_source_failure_does_not_block_the_report(self):
        def broken(_now):
            raise RuntimeError("secret-value-123 in /tmp/private.db")

        runner = ReportRunner(
            self.settings(weekly_day=2, weekly_time=dt.time(7, 30)),
            ReportStateStore(self.path),
            send=self.messages.append,
            source=lambda: {"telegram": []},
            bottleneck_source=broken,
        )
        self.addCleanup(runner.close)

        with self.assertLogs("reports", level="DEBUG") as logs:
            sent = runner.tick(NOW)

        self.assertEqual(sent, [ReportKind.WEEKLY])
        self.assertEqual(len(self.messages), 1)
        self.assertIn("Ops weekly report", self.messages[0])
        self.assertNotIn("Bottleneck", self.messages[0])
        self.assertNotIn("secret-value-123", str(logs.output))
        self.assertNotIn("/tmp/private.db", str(logs.output))


if __name__ == "__main__":
    unittest.main()
