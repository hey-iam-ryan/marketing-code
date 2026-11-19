"""Kiểm thử lõi service Ops: hàng đợi SQLite, khóa chống trùng, hash hai lần, backoff, /pause.

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
"""
import pathlib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import ops_queue  # noqa: E402
from ops_queue import (  # noqa: E402
    OpsQueue,
    PermanentError,
    State,
    TransientError,
    job_key,
)

CONTENT = "content-1"
ACCOUNT = "youtube-main"
HASH = "hash-approved"


class FakePlatform:
    """Nền tảng giả: ghi lại lời gọi, trả remote_id, có thể ném lỗi theo hàng đợi."""

    def __init__(self):
        self.remote: dict[str, str] = {}
        self.publish_calls = 0
        self.success_count = 0
        self.published = []
        self.errors: list[Exception] = []
        self.on_publish = None

    def find_by_key(self, key):
        return self.remote.get(key)

    def publish(self, key, payload):
        self.publish_calls += 1
        if self.on_publish is not None:
            self.on_publish(key, payload)
        if self.errors:
            raise self.errors.pop(0)
        self.success_count += 1
        remote_id = f"remote-{self.success_count}"
        self.remote[key] = remote_id
        self.published.append((key, payload))
        return remote_id


class BaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(pathlib.Path(self.tmp.name) / "ops.db")
        self.queue = OpsQueue(self.db_path)
        self.platform = FakePlatform()

    def tearDown(self):
        for q in (self.queue, getattr(self, "other_queue", None)):
            if q is not None:
                q.close()
        self.tmp.cleanup()

    def current_hash(self, content_id):
        return HASH


class ApproveTest(BaseTest):
    def test_approve_twice_does_not_create_duplicate(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.assertEqual(len(self.queue.list_jobs()), 1)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.QUEUED)

    def test_approve_after_sent_keeps_one_row_and_does_not_republish(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.publish_due(1, self.platform, self.current_hash)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.SENT)

        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.assertEqual(len(self.queue.list_jobs()), 1)
        self.queue.publish_due(2, self.platform, self.current_hash)
        self.assertEqual(self.platform.publish_calls, 1)

    def test_rejects_empty_identifiers(self):
        with self.assertRaises(ValueError):
            self.queue.approve("", ACCOUNT, HASH, run_at=0)
        with self.assertRaises(ValueError):
            self.queue.approve(CONTENT, "", HASH, run_at=0)
        with self.assertRaises(ValueError):
            self.queue.approve(CONTENT, ACCOUNT, "", run_at=0)


class CrossThreadTest(BaseTest):
    def test_approve_and_get_from_another_thread(self):
        """Luồng đọc nút duyệt dùng OpsQueue mở ở luồng chính."""
        import threading

        errors = []

        def worker():
            try:
                self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
                self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.QUEUED)
                self.queue.cancel(CONTENT, ACCOUNT)
            except Exception as exc:  # pragma: no cover - lỗi được báo bên dưới
                errors.append(exc)

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.CANCELLED)


class PublishDueTest(BaseTest):
    def test_publishes_once_even_if_publish_due_runs_twice(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.publish_due(1, self.platform, self.current_hash)
        self.queue.publish_due(2, self.platform, self.current_hash)

        self.assertEqual(self.platform.publish_calls, 1)
        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.SENT)
        self.assertEqual(job.remote_id, "remote-1")
        self.assertEqual(job.attempts, 0)

    def test_does_not_publish_before_run_at(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=100)
        self.queue.publish_due(99, self.platform, self.current_hash)
        self.assertEqual(self.platform.publish_calls, 0)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.QUEUED)

        self.queue.publish_due(100, self.platform, self.current_hash)
        self.assertEqual(self.platform.publish_calls, 1)

    def test_second_hash_check_blocks_publish(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.publish_due(1, self.platform, lambda content_id: "hash-da-doi")

        self.assertEqual(self.platform.publish_calls, 0)
        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.FAILED)
        self.assertIsNotNone(job.last_error)
        self.assertIn("không khớp", job.last_error.lower())

    def test_missing_content_counts_as_hash_mismatch(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.publish_due(1, self.platform, lambda content_id: None)
        self.assertEqual(self.platform.publish_calls, 0)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.FAILED)

    def test_marks_sending_before_calling_platform(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        seen_states = []

        def inspect(key, payload):
            seen_states.append(self.queue.get(CONTENT, ACCOUNT).state)

        self.platform.on_publish = inspect
        self.queue.publish_due(1, self.platform, self.current_hash)

        self.assertEqual(seen_states, [State.SENDING])
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.SENT)

    def test_payload_and_key_identify_the_pair(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.publish_due(1, self.platform, self.current_hash)
        key, payload = self.platform.published[0]
        self.assertEqual(key, job_key(CONTENT, ACCOUNT))
        self.assertEqual(payload["content_id"], CONTENT)
        self.assertEqual(payload["account"], ACCOUNT)
        self.assertEqual(payload["approved_hash"], HASH)


class CrashRecoveryTest(BaseTest):
    def _crash_mid_publish(self):
        """Giả lập tắt máy ngay sau khi đã ghi 'sending' nhưng trước khi lưu kết quả."""
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)

        def boom(key, payload):
            raise RuntimeError("mô phỏng tắt máy")

        self.platform.on_publish = boom
        with self.assertRaises(RuntimeError):
            self.queue.publish_due(1, self.platform, self.current_hash)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.SENDING)

        # Tiến trình "khởi động lại": đóng kết nối cũ, mở lại trên cùng file DB.
        self.queue.close()
        self.queue = OpsQueue(self.db_path)
        self.platform.on_publish = None

    def test_restart_with_existing_remote_id_does_not_publish_again(self):
        self._crash_mid_publish()
        self.platform.remote[job_key(CONTENT, ACCOUNT)] = "remote-da-co"
        calls_before = self.platform.publish_calls

        self.queue.publish_due(2, self.platform, self.current_hash)

        self.assertEqual(self.platform.publish_calls, calls_before)
        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.SENT)
        self.assertEqual(job.remote_id, "remote-da-co")

    def test_restart_without_remote_id_retries_exactly_once(self):
        self._crash_mid_publish()
        calls_before = self.platform.publish_calls

        self.queue.publish_due(2, self.platform, self.current_hash)

        self.assertEqual(self.platform.publish_calls, calls_before + 1)
        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.SENT)
        self.assertEqual(job.remote_id, "remote-1")


class RetryTest(BaseTest):
    def test_transient_error_backoff_and_max_retries(self):
        queue = OpsQueue(
            self.db_path,
            backoff_base_seconds=10,
            backoff_factor=2,
            max_retries=5,
        )
        self.queue.close()
        self.queue = queue
        self.platform.errors = [TransientError("mạng lỗi")] * 6

        queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)

        queue.publish_due(0, self.platform, self.current_hash)
        job = queue.get(CONTENT, ACCOUNT)
        self.assertEqual((job.state, job.attempts, job.next_attempt_at), (State.QUEUED, 1, 10.0))

        # Chưa đến hạn thì không thử lại.
        queue.publish_due(9, self.platform, self.current_hash)
        self.assertEqual(self.platform.publish_calls, 1)

        queue.publish_due(10, self.platform, self.current_hash)
        job = queue.get(CONTENT, ACCOUNT)
        self.assertEqual((job.attempts, job.next_attempt_at), (2, 30.0))

        queue.publish_due(30, self.platform, self.current_hash)
        job = queue.get(CONTENT, ACCOUNT)
        self.assertEqual((job.attempts, job.next_attempt_at), (3, 70.0))

        queue.publish_due(70, self.platform, self.current_hash)
        job = queue.get(CONTENT, ACCOUNT)
        self.assertEqual((job.attempts, job.next_attempt_at), (4, 150.0))

        # Thử lại lần thứ 5 (lần gọi thứ 5) vẫn còn trong hạn mức 5 lần thử lại.
        queue.publish_due(150, self.platform, self.current_hash)
        job = queue.get(CONTENT, ACCOUNT)
        self.assertEqual((job.state, job.attempts, job.next_attempt_at), (State.QUEUED, 5, 310.0))

        # Lần gọi thứ 6 (sau 5 lần thử lại) vẫn lỗi tạm thời -> dừng hẳn.
        queue.publish_due(310, self.platform, self.current_hash)
        job = queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.FAILED)
        self.assertEqual(job.attempts, 6)
        self.assertEqual(self.platform.publish_calls, 6)

        queue.publish_due(10000, self.platform, self.current_hash)
        self.assertEqual(self.platform.publish_calls, 6)

    def test_permanent_error_fails_immediately(self):
        self.platform.errors = [PermanentError("tài khoản bị khóa")]
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)

        self.queue.publish_due(0, self.platform, self.current_hash)
        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.FAILED)
        self.assertIn("bị khóa", job.last_error)
        self.assertEqual(self.platform.publish_calls, 1)

        self.queue.publish_due(10_000, self.platform, self.current_hash)
        self.assertEqual(self.platform.publish_calls, 1)

    def test_lost_response_is_checked_before_retry(self):
        """Nền tảng đã nhận bài nhưng phản hồi mất: lần thử lại phải hỏi khóa trước."""
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)

        def publish_then_fail(key, payload):
            self.platform.remote[key] = "remote-da-tao"
            raise TransientError("timeout sau khi tạo bài")

        self.platform.on_publish = publish_then_fail
        self.queue.publish_due(0, self.platform, self.current_hash)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.QUEUED)

        self.platform.on_publish = None
        calls_before = self.platform.publish_calls
        self.queue.publish_due(30, self.platform, self.current_hash)

        self.assertEqual(self.platform.publish_calls, calls_before)
        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.SENT)
        self.assertEqual(job.remote_id, "remote-da-tao")

    def test_success_after_transient_error(self):
        self.platform.errors = [TransientError("mạng lỗi")]
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.publish_due(0, self.platform, self.current_hash)
        self.queue.publish_due(30, self.platform, self.current_hash)

        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.SENT)
        self.assertEqual(job.attempts, 1)
        self.assertEqual(self.platform.publish_calls, 2)


class CancelTest(BaseTest):
    def test_cancel_moves_queued_job_to_cancelled_and_blocks_publish(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)

        job = self.queue.cancel(CONTENT, ACCOUNT)

        self.assertIsNotNone(job)
        self.assertEqual(job.state, State.CANCELLED)
        self.queue.publish_due(1, self.platform, self.current_hash)
        self.assertEqual(self.platform.publish_calls, 0)

    def test_cancel_moves_failed_job_to_cancelled(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.publish_due(1, self.platform, lambda content_id: "hash-da-doi")
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.FAILED)

        job = self.queue.cancel(CONTENT, ACCOUNT)

        self.assertIsNotNone(job)
        self.assertEqual(job.state, State.CANCELLED)

    def test_cancel_never_changes_a_sent_job(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.publish_due(1, self.platform, self.current_hash)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.SENT)

        self.assertIsNone(self.queue.cancel(CONTENT, ACCOUNT))

        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.SENT)
        self.assertEqual(job.remote_id, "remote-1")

    def test_cancel_missing_job_returns_none(self):
        self.assertIsNone(self.queue.cancel(CONTENT, ACCOUNT))


class PauseTest(BaseTest):
    def test_pause_cancels_queued_jobs_and_blocks_publishing(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.approve("content-2", ACCOUNT, HASH, run_at=1000)  # chưa đến hạn vẫn bị hủy

        self.assertEqual(self.queue.pause(), 2)
        self.assertTrue(self.queue.is_paused())
        self.assertEqual(
            {job.state for job in self.queue.list_jobs()},
            {State.CANCELLED},
        )

        self.queue.publish_due(1, self.platform, self.current_hash)
        self.assertEqual(self.platform.publish_calls, 0)

    def test_resume_does_not_restore_cancelled_jobs_but_allows_reapprove(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.pause()
        self.queue.resume()
        self.assertFalse(self.queue.is_paused())

        self.queue.publish_due(1, self.platform, self.current_hash)
        self.assertEqual(self.platform.publish_calls, 0)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.CANCELLED)

        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.QUEUED)
        self.queue.publish_due(1, self.platform, self.current_hash)
        self.assertEqual(self.platform.publish_calls, 1)

    def test_pause_state_persists_across_reopen(self):
        self.queue.pause()
        self.queue.close()
        self.queue = OpsQueue(self.db_path)
        self.assertTrue(self.queue.is_paused())
        self.queue.resume()
        self.assertFalse(self.queue.is_paused())


class PublishAtTest(BaseTest):
    """T075: job mang ``publish_at`` gửi kèm RFC 3339 UTC; không có thì như cũ."""

    SLOT = 1_800_000_000.0  # đủ xa để không bị coi là đã qua trong các test này

    def test_payload_carries_rfc3339_utc_publish_at(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0, publish_at=self.SLOT)
        self.queue.publish_due(1, self.platform, self.current_hash)

        key, payload = self.platform.published[0]
        self.assertEqual(payload["publish_at"], "2027-01-15T08:00:00Z")
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).publish_at, self.SLOT)

    def test_payload_without_publish_at_is_unchanged(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0)
        self.queue.publish_due(1, self.platform, self.current_hash)

        _, payload = self.platform.published[0]
        self.assertNotIn("publish_at", payload)

    def test_approve_validates_publish_at(self):
        for value in (True, 0, -1.0, "1800000000"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.queue.approve(
                        CONTENT, ACCOUNT, HASH, run_at=0, publish_at=value
                    )

    def test_reapprove_replaces_publish_at(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0, publish_at=self.SLOT)
        self.queue.approve(
            CONTENT, ACCOUNT, HASH, run_at=0, publish_at=self.SLOT + 3600
        )
        self.assertEqual(
            self.queue.get(CONTENT, ACCOUNT).publish_at, self.SLOT + 3600
        )

    def test_slot_already_passed_moves_to_next_slot_at_delivery(self):
        import publish_slots

        schedule = publish_slots.parse_schedule("mon-sun:11:30,19:30")
        self.queue.set_publish_schedule(schedule)
        # 20:00 giờ VN: cả 11:30 lẫn 19:30 của hôm nay đều đã qua.
        now = 1_800_000_000.0
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0, publish_at=now - 60)
        self.queue.publish_due(now, self.platform, self.current_hash)

        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertIsNone(job.last_error)
        self.assertEqual(job.state, State.SENT)
        self.assertGreater(job.publish_at, now)
        _, payload = self.platform.published[0]
        self.assertEqual(
            payload["publish_at"], publish_slots.format_rfc3339_utc(job.publish_at)
        )

    def test_slot_inside_lead_time_is_moved_at_delivery(self):
        import publish_slots

        schedule = publish_slots.parse_schedule("mon-sun:11:30,19:30")
        self.queue.set_publish_schedule(schedule)
        # 10:00 giờ VN, publishAt chỉ còn 5 phút nữa: YouTube sẽ từ chối mốc quá sát.
        now = 1_795_057_200.0  # 2026-11-19 10:00 ICT
        self.queue.approve(
            CONTENT, ACCOUNT, HASH, run_at=0, publish_at=now + 300
        )
        self.queue.publish_due(now, self.platform, self.current_hash)

        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.SENT)
        self.assertGreaterEqual(job.publish_at, now + publish_slots.MIN_LEAD_SECONDS)
        _, payload = self.platform.published[0]
        self.assertEqual(
            payload["publish_at"], publish_slots.format_rfc3339_utc(job.publish_at)
        )

    def test_retry_keeps_future_publish_at(self):
        future = self.SLOT
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0, publish_at=future)
        self.platform.errors.append(TransientError("mạng"))
        self.queue.publish_due(1, self.platform, self.current_hash)

        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.publish_at, future)
        self.assertEqual(job.state, State.QUEUED)

    def test_youtube_rejecting_publish_at_fails_the_job_without_retry(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0, publish_at=self.SLOT)
        self.platform.errors.append(PermanentError("publishAt không hợp lệ"))

        self.queue.publish_due(1, self.platform, self.current_hash)

        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.FAILED)
        self.assertEqual(self.platform.publish_calls, 1)
        self.assertIn("publishAt", job.last_error)


class MigrationTest(unittest.TestCase):
    def test_old_database_gets_publish_at_column(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = str(pathlib.Path(tmp.name) / "old.db")
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE jobs (
                content_id      TEXT NOT NULL,
                account         TEXT NOT NULL,
                approved_hash   TEXT NOT NULL,
                state           TEXT NOT NULL CHECK (state IN ('queued','sending','sent','failed','cancelled')),
                remote_id       TEXT,
                attempts        INTEGER NOT NULL DEFAULT 0,
                next_attempt_at REAL NOT NULL,
                run_at          REAL NOT NULL,
                last_error      TEXT,
                updated_at      REAL NOT NULL,
                PRIMARY KEY (content_id, account)
            ) WITHOUT ROWID;
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO jobs VALUES ('c-1', 'a-1', 'h', 'queued', NULL, 0, 0, 0, NULL, 0);
            """
        )
        conn.commit()
        conn.close()

        queue = OpsQueue(path)
        self.addCleanup(queue.close)
        job = queue.get("c-1", "a-1")
        self.assertIsNone(job.publish_at)
        queue.approve("c-1", "a-1", "h", run_at=0, publish_at=1_800_000_000.0)
        self.assertEqual(queue.get("c-1", "a-1").publish_at, 1_800_000_000.0)


class ScheduledCancelTest(BaseTest):
    """T075: hủy trước giờ đăng xóa video đã hẹn và ghi sổ."""

    NOW = 1_700_000_000.0
    SLOT = NOW + 8 * 3600

    class CancellingPlatform(FakePlatform):
        def __init__(self):
            super().__init__()
            self.cancelled = []
            self.cancel_error = None

        def cancel_scheduled(self, remote_id):
            if self.cancel_error is not None:
                raise self.cancel_error
            self.cancelled.append(remote_id)

    def sent_scheduled_job(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0, publish_at=self.SLOT)
        self.queue.publish_due(1, self.platform, self.current_hash)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.SENT)

    def test_deletes_remote_video_and_records_ledger(self):
        platform = self.CancellingPlatform()
        self.platform = platform
        self.queue.attach_platform(platform)
        self.sent_scheduled_job()

        job = self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.NOW, "reject")

        self.assertIsNotNone(job)
        self.assertEqual(job.state, State.CANCELLED)
        self.assertEqual(platform.cancelled, ["remote-1"])
        (entry,) = self.queue.scheduled_cancellations()
        self.assertEqual(entry.content_id, CONTENT)
        self.assertEqual(entry.account, ACCOUNT)
        self.assertEqual(entry.remote_id, "remote-1")
        self.assertEqual(entry.publish_at, self.SLOT)
        self.assertEqual(entry.reason, "reject")
        self.assertEqual(entry.cancelled_at, self.NOW)

    def test_cancelled_job_never_publishes_again(self):
        platform = self.CancellingPlatform()
        self.platform = platform
        self.queue.attach_platform(platform)
        self.sent_scheduled_job()

        self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.NOW)
        self.queue.publish_due(self.NOW + 10, platform, self.current_hash)

        self.assertEqual(platform.publish_calls, 1)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.CANCELLED)

    def test_refuses_when_publish_time_is_too_close(self):
        platform = self.CancellingPlatform()
        self.platform = platform
        self.queue.attach_platform(platform)
        self.sent_scheduled_job()

        job = self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.SLOT - 5)

        self.assertIsNone(job)
        self.assertEqual(platform.cancelled, [])
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.SENT)
        self.assertEqual(self.queue.scheduled_cancellations(), [])

    def test_guard_is_five_minutes(self):
        platform = self.CancellingPlatform()
        self.platform = platform
        self.queue.attach_platform(platform)
        self.sent_scheduled_job()

        # 4 phút trước giờ đăng: vẫn trong vùng bảo vệ 5 phút.
        self.assertIsNone(
            self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.SLOT - 240)
        )
        self.assertEqual(platform.cancelled, [])

        # 6 phút trước giờ đăng: đã ngoài vùng bảo vệ, xóa được.
        job = self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.SLOT - 360)
        self.assertIsNotNone(job)
        self.assertEqual(job.state, State.CANCELLED)
        self.assertEqual(platform.cancelled, ["remote-1"])

    def test_concurrent_cancel_still_records_and_returns_cancelled(self):
        import sqlite3

        class RacingPlatform(self.CancellingPlatform):
            """Job bị một đường khác hủy ngay trong lúc lời gọi xóa đang chạy."""

            def cancel_scheduled(self, remote_id):
                conn = sqlite3.connect(self._db_path)
                try:
                    conn.execute(
                        "UPDATE jobs SET state = 'cancelled'"
                        " WHERE content_id = ? AND account = ?",
                        (CONTENT, ACCOUNT),
                    )
                    conn.commit()
                finally:
                    conn.close()
                super().cancel_scheduled(remote_id)

        platform = RacingPlatform()
        platform._db_path = self.db_path
        self.platform = platform
        self.queue.attach_platform(platform)
        self.sent_scheduled_job()

        job = self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.NOW)

        self.assertIsNotNone(job)
        self.assertEqual(job.state, State.CANCELLED)
        # Video đã xóa thật nên sổ phải có đúng một dòng, không báo nhầm "đã đăng".
        (entry,) = self.queue.scheduled_cancellations()
        self.assertEqual(entry.remote_id, "remote-1")

    def test_refuses_when_publish_time_already_passed(self):
        platform = self.CancellingPlatform()
        self.platform = platform
        self.queue.attach_platform(platform)
        self.sent_scheduled_job()

        self.assertIsNone(
            self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.SLOT + 1)
        )
        self.assertEqual(platform.cancelled, [])

    def test_refuses_queued_job_and_missing_job(self):
        self.queue.approve(CONTENT, ACCOUNT, HASH, run_at=0, publish_at=self.SLOT)
        self.assertIsNone(self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.NOW))
        self.assertIsNone(
            self.queue.cancel_scheduled("khong-co", ACCOUNT, self.NOW)
        )

    def test_refuses_when_platform_cannot_delete(self):
        self.queue.attach_platform(self.platform)
        self.sent_scheduled_job()
        self.assertIsNone(self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.NOW))
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.SENT)

    def test_transient_error_keeps_job_sent(self):
        platform = self.CancellingPlatform()
        platform.cancel_error = TransientError("mạng")
        self.platform = platform
        self.queue.attach_platform(platform)
        self.sent_scheduled_job()

        with self.assertRaises(TransientError):
            self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.NOW)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.SENT)
        self.assertEqual(self.queue.scheduled_cancellations(), [])

    def test_permanent_error_keeps_job_sent(self):
        platform = self.CancellingPlatform()
        platform.cancel_error = PermanentError("không có quyền")
        self.platform = platform
        self.queue.attach_platform(platform)
        self.sent_scheduled_job()

        with self.assertRaises(PermanentError):
            self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.NOW)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.SENT)
        self.assertEqual(self.queue.scheduled_cancellations(), [])

    def test_ledger_is_append_only_across_reopen(self):
        platform = self.CancellingPlatform()
        self.platform = platform
        self.queue.attach_platform(platform)
        self.sent_scheduled_job()
        self.queue.cancel_scheduled(CONTENT, ACCOUNT, self.NOW)
        self.queue.close()

        self.queue = OpsQueue(self.db_path)
        (entry,) = self.queue.scheduled_cancellations()
        self.assertEqual(entry.remote_id, "remote-1")


if __name__ == "__main__":
    unittest.main()
