"""Kiểm thử lõi service Ops: hàng đợi SQLite, khóa chống trùng, hash hai lần, backoff, /pause.

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
"""
import pathlib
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


if __name__ == "__main__":
    unittest.main()
