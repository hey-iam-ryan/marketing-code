"""Lõi service Ops: hàng đợi SQLite, khóa chống trùng, kiểm tra hash hai lần, backoff, /pause.

Chỉ dùng thư viện chuẩn. Không có mạng, không đọc bí mật, không gọi LLM.
Giao diện nền tảng (``Platform``) do T014–T016 cài đặt; ở đây chỉ có phần lõi.
"""
from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Iterator, Mapping, Protocol


class State(str, Enum):
    """Trạng thái của một job trong hàng đợi."""

    QUEUED = "queued"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TransientError(Exception):
    """Lỗi tạm thời (mạng, 5xx, rate limit): được thử lại theo backoff.

    ``retry_after`` là số giây nền tảng yêu cầu chờ (thường gặp ở HTTP 429), nếu có.
    """

    def __init__(self, *args: object, retry_after: float | None = None) -> None:
        super().__init__(*args)
        self.retry_after = retry_after


class PermanentError(Exception):
    """Lỗi hẳn (sai quyền, nội dung bị từ chối): dừng job, giữ nguyên gói."""


class Platform(Protocol):
    """Giao diện tối thiểu của một nền tảng đăng bài.

    ``key`` là khóa chống trùng của cặp (nội dung, tài khoản), xem ``job_key``.
    ``payload`` chứa content_id, account và approved_hash.
    """

    def find_by_key(self, key: str) -> str | None:
        """Trả remote_id nếu nền tảng đã có bài cho khóa này, ngược lại None."""

    def publish(self, key: str, payload: Mapping[str, str]) -> str:
        """Đăng bài và trả remote_id; ném TransientError/PermanentError khi lỗi."""


def job_key(content_id: str, account: str) -> str:
    """Khóa chống trùng ổn định cho cặp (nội dung, tài khoản)."""
    return f"{account}::{content_id}"


def parse_queue_map(label: str, value: str) -> dict[str, str]:
    """Đọc danh sách ``tên=đường_dẫn`` cách nhau bằng dấu phẩy (như ``OPS_REPORT_QUEUES``)."""
    if not isinstance(label, str) or not label.strip():
        raise ValueError("label phải là chuỗi không rỗng")
    if not isinstance(value, str):
        raise TypeError(f"{label} phải là chuỗi tên=đường_dẫn")
    queues: dict[str, str] = {}
    for item in value.split(","):
        part = item.strip()
        if not part:
            continue
        name, separator, path = part.partition("=")
        name, path = name.strip(), path.strip()
        if not separator or not name or not path:
            raise ValueError(
                f"{label} phải có dạng tên=đường_dẫn, cách nhau bằng dấu phẩy"
            )
        if name in queues:
            raise ValueError(f"{label} bị trùng tên nền tảng: {name!r}")
        queues[name] = path
    if not queues:
        raise ValueError(f"{label} không có mục nào hợp lệ")
    return queues


@dataclass(frozen=True)
class Job:
    content_id: str
    account: str
    approved_hash: str
    state: State
    remote_id: str | None
    attempts: int
    next_attempt_at: float
    run_at: float
    last_error: str | None
    # Mốc chuyển trạng thái gần nhất; báo cáo định kỳ dùng để lọc theo cửa sổ thời gian.
    updated_at: float = 0.0


_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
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

CREATE INDEX IF NOT EXISTS idx_jobs_due ON jobs(state, next_attempt_at);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class OpsQueue:
    """Hàng đợi đăng bài bền vững trên SQLite.

    Một tiến trình ghi (single-writer) là giả định của Phase 3; khóa trong bộ nhớ
    và ``BEGIN IMMEDIATE`` bảo vệ các thao tác trong cùng tiến trình.
    """

    def __init__(
        self,
        db_path: str,
        *,
        backoff_base_seconds: float = 30.0,
        backoff_factor: float = 2.0,
        max_retries: int = 5,
    ) -> None:
        if backoff_base_seconds < 0:
            raise ValueError("backoff_base_seconds phải >= 0")
        if backoff_factor < 1:
            raise ValueError("backoff_factor phải >= 1")
        if max_retries < 0:
            raise ValueError("max_retries phải >= 0")

        self._base = float(backoff_base_seconds)
        self._factor = float(backoff_factor)
        # Design 4.4: thử lại tối đa 5 lần sau lần gọi đầu, tức tối đa 1 + max_retries lần gọi.
        self._max_retries = int(max_retries)
        self._lock = threading.RLock()
        # Tách khỏi _lock để /pause chen vào được giữa hai lần gửi (không giữ khóa
        # trong lúc gọi mạng). Chỉ một lượt publish_due chạy tại một thời điểm.
        self._publish_lock = threading.RLock()
        self._closed = False

        # Luồng đọc nút duyệt (approvals) gọi approve/get/cancel từ luồng riêng; mọi truy cập
        # _conn đều nằm trong _lock nên dùng chung kết nối giữa các luồng là an toàn.
        self._conn = sqlite3.connect(
            db_path, isolation_level=None, check_same_thread=False
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout = 5000")
        try:
            self._conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            # :memory: và một số hệ tệp không hỗ trợ WAL; không bắt buộc.
            pass
        self._conn.executescript(_SCHEMA)

    # ------------------------------------------------------------------ vòng đời

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True

    # ------------------------------------------------------------------ duyệt bài

    def approve(
        self,
        content_id: str,
        account: str,
        content_hash: str,
        run_at: float,
    ) -> Job:
        """Ghi nhận duyệt và xếp lịch; giữ khóa chống trùng theo (content_id, account).

        - Chưa có job: tạo mới ở trạng thái ``queued``.
        - Đã ``sent``/``sending``: giữ nguyên, không tạo bản trùng và không đăng lại.
        - ``queued``/``failed``/``cancelled``: cập nhật hash, xếp lại từ đầu.
        """
        self._require_text("content_id", content_id)
        self._require_text("account", account)
        self._require_text("content_hash", content_hash)
        run_at = float(run_at)
        now = time.time()

        with self._lock, self._tx() as conn:
            row = self._row(conn, content_id, account)
            if row is None:
                conn.execute(
                    "INSERT INTO jobs (content_id, account, approved_hash, state, remote_id,"
                    " attempts, next_attempt_at, run_at, last_error, updated_at)"
                    " VALUES (?, ?, ?, 'queued', NULL, 0, ?, ?, NULL, ?)",
                    (content_id, account, content_hash, run_at, run_at, now),
                )
            elif State(row["state"]) not in (State.SENT, State.SENDING):
                conn.execute(
                    "UPDATE jobs SET approved_hash = ?, state = 'queued', remote_id = NULL,"
                    " attempts = 0, run_at = ?, next_attempt_at = ?, last_error = NULL,"
                    " updated_at = ? WHERE content_id = ? AND account = ?",
                    (content_hash, run_at, run_at, now, content_id, account),
                )
            row = self._row(conn, content_id, account)

        assert row is not None
        return self._to_job(row)

    def cancel(self, content_id: str, account: str) -> Job | None:
        """Hủy một job chưa gửi; trả ``None`` nếu không có gì để hủy.

        Chỉ chuyển ``queued``/``failed`` sang ``cancelled``: job ``sending`` có thể đã
        được nền tảng nhận và job ``sent`` đã đăng, nên không bao giờ bị đổi trạng thái.
        Dùng khi ❌ hoặc khi xếp hàng lỗi giữa lượt duyệt nhiều tài khoản.
        """
        self._require_text("content_id", content_id)
        self._require_text("account", account)
        with self._lock, self._tx() as conn:
            cur = conn.execute(
                "UPDATE jobs SET state = 'cancelled', updated_at = ?"
                " WHERE content_id = ? AND account = ? AND state IN ('queued','failed')",
                (time.time(), content_id, account),
            )
            if cur.rowcount != 1:
                return None
            row = self._row(conn, content_id, account)
        assert row is not None
        return self._to_job(row)

    # ------------------------------------------------------------------ gửi bài

    def publish_due(
        self,
        now: float,
        platform: Platform,
        current_hash_of: Callable[[str], str | None],
    ) -> list[Job]:
        """Đăng mọi job ``queued`` đã đến hạn. Trả các job đã xử lý trong lượt này.

        ``now`` là mốc thời gian (giây) để xét lịch và tính backoff.
        ``current_hash_of`` đọc hash hiện tại của nội dung để kiểm tra lần hai.
        """
        now = float(now)
        processed: list[Job] = []
        with self._publish_lock:
            if self.is_paused():
                return processed
            # Trước hết xử lý job mồ côi ở 'sending' do lần chạy trước bị tắt giữa chừng.
            self.recover_inflight(platform)
            for job in self._due_jobs(now):
                # /pause có thể chen vào giữa hai lần gửi vì không giữ khóa khi gọi mạng.
                if self.is_paused():
                    break
                current = self.get(job.content_id, job.account)
                if current is None or current.state is not State.QUEUED:
                    continue

                # Đã từng lỗi tạm thời: hỏi nền tảng trước khi thử lại, tránh đăng trùng
                # khi lần trước nền tảng đã nhận bài nhưng phản hồi bị mất.
                if current.attempts > 0:
                    checked = self._check_existing_before_retry(current, platform)
                    if checked is not None:
                        # sent (đã có bài) hoặc failed (lỗi hẳn khi kiểm tra): không gửi.
                        processed.append(checked)
                        continue

                actual_hash = current_hash_of(current.content_id)
                if actual_hash != current.approved_hash:
                    processed.append(self._fail_hash_mismatch(current, actual_hash))
                    continue

                claimed = self._claim(current)
                if claimed is None:
                    continue
                processed.append(self._deliver(claimed, platform, now))
        return processed

    def _check_existing_before_retry(self, job: Job, platform: Platform) -> Job | None:
        """Hỏi nền tảng theo khóa trước khi thử lại một job đã từng lỗi tạm thời.

        Trả Job nếu đã xử lý xong (sent/failed), None nếu nền tảng báo chưa có bài
        hoặc chưa kiểm tra được (để lần chạy sau hỏi lại).
        """
        key = job_key(job.content_id, job.account)
        try:
            remote_id = platform.find_by_key(key)
        except TransientError:
            return job  # giữ nguyên 'queued', lần sau hỏi lại trước khi gửi
        except PermanentError as exc:
            return self._update_failed(
                job,
                f"Không kiểm tra được trạng thái bài trên nền tảng: {exc}",
                add_attempt=False,
            )
        if remote_id:
            return self._update_sent(job, remote_id)
        return None

    def recover_inflight(self, platform: Platform) -> list[Job]:
        """Hỏi nền tảng về các job còn ``sending``; không đăng lại mù quáng.

        Có remote_id -> ``sent``. Chưa có -> xếp lại ``queued`` (hoặc ``cancelled``
        nếu đang tạm dừng) để lần chạy sau thử lại.
        """
        recovered: list[Job] = []
        with self._publish_lock, self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs WHERE state = 'sending' ORDER BY updated_at"
            ).fetchall()
            for row in rows:
                job = self._to_job(row)
                key = job_key(job.content_id, job.account)
                try:
                    remote_id = platform.find_by_key(key)
                except TransientError:
                    # Chưa biết nền tảng có bài hay không: giữ 'sending', lần sau hỏi lại.
                    continue
                except PermanentError as exc:
                    recovered.append(
                        self._update_failed(
                            job,
                            f"Không kiểm tra được trạng thái bài trên nền tảng: {exc}",
                            add_attempt=False,
                        )
                    )
                    continue

                if remote_id:
                    recovered.append(self._update_sent(job, remote_id))
                elif self._is_paused_locked():
                    recovered.append(self._update_cancelled(job))
                else:
                    recovered.append(
                        self._update_retry(
                            job, None, next_attempt_at=0.0, attempts=job.attempts
                        )
                    )
        return recovered

    def _deliver(self, job: Job, platform: Platform, now: float) -> Job:
        key = job_key(job.content_id, job.account)
        payload = {
            "content_id": job.content_id,
            "account": job.account,
            "approved_hash": job.approved_hash,
        }
        try:
            remote_id = platform.publish(key, payload)
        except TransientError as exc:
            return self._handle_transient(job, str(exc), now)
        except PermanentError as exc:
            return self._update_failed(job, str(exc), add_attempt=True)

        if not isinstance(remote_id, str) or not remote_id.strip():
            return self._update_failed(
                job, "Nền tảng trả về remote_id rỗng sau khi đăng", add_attempt=True
            )
        return self._update_sent(job, remote_id)

    def _handle_transient(self, job: Job, message: str, now: float) -> Job:
        attempts = job.attempts + 1  # số lần gọi đã lỗi tạm thời, kể cả lần này
        if attempts > self._max_retries:
            return self._update_failed(
                job,
                f"Đã gọi {attempts} lần (1 lần đầu + {self._max_retries} lần thử lại), lỗi tạm thời vẫn còn: {message}",
                add_attempt=True,
            )
        delay = self._base * (self._factor ** (attempts - 1))
        return self._update_retry(job, message, next_attempt_at=now + delay, attempts=attempts)

    def _fail_hash_mismatch(self, job: Job, actual_hash: str | None) -> Job:
        approved = _short_hash(job.approved_hash)
        actual = _short_hash(actual_hash)
        return self._update_failed(
            job,
            f"Hash nội dung không khớp lúc gửi: đã duyệt {approved}, hiện tại {actual};"
            " không gửi",
            add_attempt=False,
        )

    # ------------------------------------------------------------------ tạm dừng

    def pause(self) -> int:
        """Đặt cờ tạm dừng và hủy mọi job ``queued`` chưa chạy. Trả số job đã hủy."""
        with self._lock, self._tx() as conn:
            self._set_meta(conn, "paused", "1")
            cur = conn.execute(
                "UPDATE jobs SET state = 'cancelled', updated_at = ? WHERE state = 'queued'",
                (time.time(),),
            )
            return cur.rowcount

    def resume(self) -> None:
        """Bỏ tạm dừng. Không tự khôi phục job đã hủy; phải duyệt lại."""
        with self._lock, self._tx() as conn:
            self._set_meta(conn, "paused", "0")

    def is_paused(self) -> bool:
        with self._lock:
            return self._is_paused_locked()

    # ------------------------------------------------------------------ truy vấn

    def get(self, content_id: str, account: str) -> Job | None:
        with self._lock:
            row = self._row(self._conn, content_id, account)
        return None if row is None else self._to_job(row)

    def list_jobs(self, state: State | str | None = None) -> list[Job]:
        with self._lock:
            if state is None:
                rows = self._conn.execute(
                    "SELECT * FROM jobs ORDER BY run_at, content_id, account"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM jobs WHERE state = ? ORDER BY run_at, content_id, account",
                    (State(state).value,),
                ).fetchall()
        return [self._to_job(row) for row in rows]

    # ------------------------------------------------------------------ nội bộ

    def _due_jobs(self, now: float) -> list[Job]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs WHERE state = 'queued' AND run_at <= ?"
                " AND next_attempt_at <= ? ORDER BY run_at, content_id, account",
                (now, now),
            ).fetchall()
        return [self._to_job(row) for row in rows]

    def _claim(self, job: Job) -> Job | None:
        """Chuyển ``queued`` -> ``sending`` nguyên tử; None nếu job đã đổi trạng thái."""
        with self._lock, self._tx() as conn:
            cur = conn.execute(
                "UPDATE jobs SET state = 'sending', last_error = NULL, updated_at = ?"
                " WHERE content_id = ? AND account = ? AND state = 'queued'",
                (time.time(), job.content_id, job.account),
            )
            if cur.rowcount != 1:
                return None
            row = self._row(conn, job.content_id, job.account)
        assert row is not None
        return self._to_job(row)

    def _update_sent(self, job: Job, remote_id: str) -> Job:
        with self._lock, self._tx() as conn:
            conn.execute(
                "UPDATE jobs SET state = 'sent', remote_id = ?, last_error = NULL,"
                " updated_at = ? WHERE content_id = ? AND account = ?",
                (remote_id, time.time(), job.content_id, job.account),
            )
            row = self._row(conn, job.content_id, job.account)
        assert row is not None
        return self._to_job(row)

    def _update_failed(self, job: Job, message: str, *, add_attempt: bool) -> Job:
        attempts = job.attempts + (1 if add_attempt else 0)
        with self._lock, self._tx() as conn:
            conn.execute(
                "UPDATE jobs SET state = 'failed', attempts = ?, last_error = ?, updated_at = ?"
                " WHERE content_id = ? AND account = ?",
                (attempts, message, time.time(), job.content_id, job.account),
            )
            row = self._row(conn, job.content_id, job.account)
        assert row is not None
        return self._to_job(row)

    def _update_retry(
        self,
        job: Job,
        message: str | None,
        *,
        next_attempt_at: float,
        attempts: int | None = None,
    ) -> Job:
        new_attempts = job.attempts + 1 if attempts is None else attempts
        with self._lock, self._tx() as conn:
            conn.execute(
                "UPDATE jobs SET state = 'queued', attempts = ?, next_attempt_at = ?,"
                " last_error = ?, updated_at = ? WHERE content_id = ? AND account = ?",
                (new_attempts, next_attempt_at, message, time.time(),
                 job.content_id, job.account),
            )
            row = self._row(conn, job.content_id, job.account)
        assert row is not None
        return self._to_job(row)

    def _update_cancelled(self, job: Job) -> Job:
        with self._lock, self._tx() as conn:
            conn.execute(
                "UPDATE jobs SET state = 'cancelled', updated_at = ?"
                " WHERE content_id = ? AND account = ?",
                (time.time(), job.content_id, job.account),
            )
            row = self._row(conn, job.content_id, job.account)
        assert row is not None
        return self._to_job(row)

    def _is_paused_locked(self) -> bool:
        row = self._conn.execute("SELECT value FROM meta WHERE key = 'paused'").fetchone()
        return row is not None and row["value"] == "1"

    @staticmethod
    def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    @staticmethod
    def _row(conn: sqlite3.Connection, content_id: str, account: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM jobs WHERE content_id = ? AND account = ?",
            (content_id, account),
        ).fetchone()

    @staticmethod
    def _to_job(row: sqlite3.Row) -> Job:
        return Job(
            content_id=row["content_id"],
            account=row["account"],
            approved_hash=row["approved_hash"],
            state=State(row["state"]),
            remote_id=row["remote_id"],
            attempts=int(row["attempts"]),
            next_attempt_at=float(row["next_attempt_at"]),
            run_at=float(row["run_at"]),
            last_error=row["last_error"],
            updated_at=float(row["updated_at"]),
        )

    @staticmethod
    def _require_text(name: str, value: object) -> None:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} phải là chuỗi không rỗng")

    @contextlib.contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """Giao dịch ghi tuần tự; rollback khi có ngoại lệ."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")


def _short_hash(value: str | None) -> str:
    if not value:
        return "không có"
    return value if len(value) <= 12 else f"{value[:12]}…"
