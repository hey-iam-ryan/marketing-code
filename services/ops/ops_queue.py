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

from publish_slots import (
    MIN_GAP_SECONDS,
    MIN_LEAD_SECONDS,
    PublishSchedule,
    format_rfc3339_utc,
)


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


# Gần giờ đăng hơn mức này thì không xóa video đã hẹn nữa: YouTube có thể đã cho lên.
PUBLISH_CANCEL_GUARD_SECONDS = 300.0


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
    # Giờ đăng theo lịch (T075): job vẫn tải lên ngay, YouTube giữ video riêng tư tới mốc này.
    publish_at: float | None = None


@dataclass(frozen=True)
class ScheduledCancellation:
    """Một dòng sổ hủy video đã hẹn giờ (append-only)."""

    content_id: str
    account: str
    remote_id: str
    publish_at: float
    cancelled_at: float
    reason: str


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
    publish_at      REAL,
    PRIMARY KEY (content_id, account)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_jobs_due ON jobs(state, next_attempt_at);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scheduled_cancellations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id  TEXT NOT NULL,
    account     TEXT NOT NULL,
    remote_id   TEXT NOT NULL,
    publish_at  REAL NOT NULL,
    cancelled_at REAL NOT NULL,
    reason      TEXT NOT NULL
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
        # Lịch đăng (T075) và nền tảng gắn sau khi dựng (đường hủy cần gọi xóa video).
        self._schedule: PublishSchedule | None = None
        self._platform: Platform | None = None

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
        self._migrate()

    def _migrate(self) -> None:
        """Thêm cột ``publish_at`` cho DB tạo trước T075 (SQLite không có IF NOT EXISTS)."""
        columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(jobs)")
        }
        if "publish_at" not in columns:
            self._conn.execute("ALTER TABLE jobs ADD COLUMN publish_at REAL")

    # ------------------------------------------------------------------ lịch đăng

    def set_publish_schedule(self, schedule: PublishSchedule | None) -> None:
        """Gắn lịch đăng để job lỡ giờ được dời sang khung kế tiếp thay vì đăng ngay."""
        if schedule is not None and not isinstance(schedule, PublishSchedule):
            raise TypeError("schedule phải là PublishSchedule hoặc None")
        self._schedule = schedule

    def attach_platform(self, platform: Platform) -> None:
        """Gắn nền tảng của hàng đợi để đường hủy xóa được video đã hẹn (T075).

        ``run_loop`` vẫn truyền nền tảng cho từng lượt đăng; đây chỉ là tham chiếu cho
        thao tác hủy chạy từ thread duyệt, nơi không có lượt đăng nào.
        """
        self._platform = platform

    @property
    def can_publish_scheduled(self) -> bool:
        """Nền tảng đã gắn có hỗ trợ hẹn giờ và xóa video đã hẹn hay chưa."""
        return callable(getattr(self._platform, "cancel_scheduled", None))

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
        publish_at: float | None = None,
    ) -> Job:
        """Ghi nhận duyệt và xếp lịch; giữ khóa chống trùng theo (content_id, account).

        - Chưa có job: tạo mới ở trạng thái ``queued``.
        - Đã ``sent``/``sending``: giữ nguyên, không tạo bản trùng và không đăng lại.
        - ``queued``/``failed``/``cancelled``: cập nhật hash, xếp lại từ đầu.

        ``publish_at`` (T075) là giờ đăng theo lịch: job vẫn tải lên ngay khi đến
        ``run_at``, còn YouTube giữ video riêng tư tới mốc đó. ``None`` giữ nguyên hành vi
        đăng ngay.
        """
        self._require_text("content_id", content_id)
        self._require_text("account", account)
        self._require_text("content_hash", content_hash)
        run_at = float(run_at)
        if publish_at is not None:
            if isinstance(publish_at, bool) or not isinstance(publish_at, (int, float)):
                raise ValueError("publish_at phải là mốc epoch hoặc None")
            publish_at = float(publish_at)
            if publish_at <= 0:
                raise ValueError("publish_at phải > 0")
        now = time.time()

        with self._lock, self._tx() as conn:
            row = self._row(conn, content_id, account)
            if row is None:
                conn.execute(
                    "INSERT INTO jobs (content_id, account, approved_hash, state, remote_id,"
                    " attempts, next_attempt_at, run_at, last_error, updated_at, publish_at)"
                    " VALUES (?, ?, ?, 'queued', NULL, 0, ?, ?, NULL, ?, ?)",
                    (content_id, account, content_hash, run_at, run_at, now, publish_at),
                )
            elif State(row["state"]) not in (State.SENT, State.SENDING):
                conn.execute(
                    "UPDATE jobs SET approved_hash = ?, state = 'queued', remote_id = NULL,"
                    " attempts = 0, run_at = ?, next_attempt_at = ?, last_error = NULL,"
                    " updated_at = ?, publish_at = ? WHERE content_id = ? AND account = ?",
                    (content_hash, run_at, run_at, now, publish_at, content_id, account),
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

    def cancel_scheduled(
        self,
        content_id: str,
        account: str,
        now: float,
        reason: str = "cancel",
    ) -> Job | None:
        """Hủy một job đã tải lên và đang hẹn giờ: xóa video trên nền tảng rồi ghi sổ.

        Chỉ áp dụng cho job ``sent`` có ``remote_id`` và ``publish_at`` còn cách ``now``
        ít nhất :data:`PUBLISH_CANCEL_GUARD_SECONDS`; sát giờ hơn thì trả ``None`` để nơi
        gọi coi như video đã lên. Nền tảng phải được gắn bằng ``attach_platform`` và có
        ``cancel_scheduled(remote_id)``; lỗi tạm thời/hẳn được ném nguyên cho nơi gọi và
        job **giữ nguyên** ``sent`` — không bao giờ đánh dấu đã hủy khi video còn trên
        kênh. Lần hủy thành công ghi một dòng vào ``scheduled_cancellations``.
        """
        self._require_text("content_id", content_id)
        self._require_text("account", account)
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("reason phải là chuỗi không rỗng")
        now = float(now)
        with self._lock:
            row = self._row(self._conn, content_id, account)
            if row is None:
                return None
            job = self._to_job(row)
            if (
                job.state is not State.SENT
                or not job.remote_id
                or job.publish_at is None
            ):
                return None
            if job.publish_at - now < PUBLISH_CANCEL_GUARD_SECONDS:
                # Đã lên hoặc sắp lên: xóa lúc này có thể gỡ một video đã công khai.
                return None
            platform = self._platform

        canceller = getattr(platform, "cancel_scheduled", None) if platform else None
        if not callable(canceller):
            return None
        # Gọi mạng **ngoài** mọi khóa của hàng đợi: thao tác xóa chậm không được chặn
        # publish_due hay đường duyệt. Video đã xóa xong thì phần ghi DB dưới đây ngắn.
        canceller(job.remote_id)

        with self._lock, self._tx() as conn:
            current_row = self._row(conn, content_id, account)
            if current_row is None:
                # Job biến mất trong lúc xóa: video đã xóa, chỉ còn ghi sổ.
                self._record_cancellation(
                    conn, content_id, account, job.remote_id, job.publish_at, now,
                    reason,
                )
                return None
            current = self._to_job(current_row)
            if current.state is not State.SENT:
                # Một đường khác đã đổi job trong lúc xóa (ví dụ bấm hủy hai lần):
                # video đã xóa thật, nên ghi sổ và trả trạng thái huỷ hiện tại thay vì
                # báo nhầm là "đã đăng".
                self._record_cancellation(
                    conn, content_id, account, job.remote_id, job.publish_at, now,
                    reason,
                )
                if current.state is State.CANCELLED:
                    return current
                return None
            conn.execute(
                "UPDATE jobs SET state = 'cancelled', updated_at = ?"
                " WHERE content_id = ? AND account = ? AND state = 'sent'"
                " AND remote_id = ?",
                (time.time(), content_id, account, job.remote_id),
            )
            self._record_cancellation(
                conn, content_id, account, job.remote_id,
                current.publish_at if current.publish_at is not None else job.publish_at,
                now, reason,
            )
            row = self._row(conn, content_id, account)
        assert row is not None
        return self._to_job(row)

    @staticmethod
    def _record_cancellation(
        conn: sqlite3.Connection,
        content_id: str,
        account: str,
        remote_id: str,
        publish_at: float,
        now: float,
        reason: str,
    ) -> None:
        """Ghi sổ đúng một dòng cho mỗi video đã xóa (bấm hủy hai lần không nhân đôi)."""
        conn.execute(
            "INSERT INTO scheduled_cancellations"
            " (content_id, account, remote_id, publish_at, cancelled_at, reason)"
            " SELECT ?, ?, ?, ?, ?, ? WHERE NOT EXISTS ("
            "  SELECT 1 FROM scheduled_cancellations"
            "  WHERE content_id = ? AND account = ? AND remote_id = ?)",
            (
                content_id,
                account,
                remote_id,
                float(publish_at),
                float(now),
                reason.strip(),
                content_id,
                account,
                remote_id,
            ),
        )

    def scheduled_cancellations(self) -> list[ScheduledCancellation]:
        """Sổ hủy video đã hẹn, cũ nhất trước; chỉ đọc."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM scheduled_cancellations ORDER BY id"
            ).fetchall()
        return [
            ScheduledCancellation(
                content_id=row["content_id"],
                account=row["account"],
                remote_id=row["remote_id"],
                publish_at=float(row["publish_at"]),
                cancelled_at=float(row["cancelled_at"]),
                reason=row["reason"],
            )
            for row in rows
        ]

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
        try:
            publish_at = self._publish_at_for_delivery(job, now)
        except TransientError as exc:
            return self._handle_transient(job, str(exc), now)
        payload = {
            "content_id": job.content_id,
            "account": job.account,
            "approved_hash": job.approved_hash,
        }
        if publish_at is not None:
            # RFC 3339 UTC; client YouTube chuyển thẳng vào status.publishAt.
            payload["publish_at"] = format_rfc3339_utc(publish_at)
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

    def _publish_at_for_delivery(self, job: Job, now: float) -> float | None:
        """Giờ đăng còn dùng được; lỡ khung thì dời sang khung trống kế tiếp (T075).

        Job đã hẹn giờ có thể tới lượt tải lên sau khi khung đã qua (Ops tắt giữa chừng,
        lỗi tạm thời được thử lại muộn). Đăng với ``publishAt`` đã qua thì YouTube từ
        chối, còn đăng ngay thì phá lịch đã hứa — nên dời sang khung kế tiếp và ghi lại
        mốc mới trước khi tải lên. Không có lịch thì giữ nguyên mốc cũ.
        """
        publish_at = job.publish_at
        if publish_at is None:
            return None
        if publish_at > now + MIN_LEAD_SECONDS:
            return publish_at
        schedule = self._schedule
        if schedule is None:
            return publish_at
        replacement = schedule.next_slot(
            now, self._future_publish_times(exclude=job, now=now)
        )
        if replacement is None:
            raise TransientError(
                "không còn khung giờ đăng trống trong lịch; giữ job, lần sau thử lại"
            )
        if not self._update_publish_at(job, replacement):
            raise TransientError(
                "job đã đổi trạng thái trước khi dời khung giờ; lần sau thử lại"
            )
        return replacement

    def _future_publish_times(self, *, exclude: Job, now: float) -> list[float]:
        """Các mốc đăng đã chiếm còn hiệu lực, trừ chính job đang xét.

        Gồm cả job **đăng ngay** (không có ``publish_at``) vừa lên trong 3 giờ qua:
        khoảng cách tối thiểu áp cho mọi video, không chỉ video hẹn giờ.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT publish_at, updated_at FROM jobs WHERE ("
                " (publish_at IS NOT NULL AND state IN ('queued','sending','sent'))"
                " OR (publish_at IS NULL AND state = 'sent')"
                " ) AND NOT (content_id = ? AND account = ?)",
                (exclude.content_id, exclude.account),
            ).fetchall()
        moments: list[float] = []
        for row in rows:
            if row["publish_at"] is not None:
                moments.append(float(row["publish_at"]))
                continue
            published_at = float(row["updated_at"])
            if now - published_at < MIN_GAP_SECONDS:
                moments.append(published_at)
        return moments

    def _update_publish_at(self, job: Job, publish_at: float) -> bool:
        with self._lock, self._tx() as conn:
            cur = conn.execute(
                "UPDATE jobs SET publish_at = ?, updated_at = ?"
                " WHERE content_id = ? AND account = ? AND state = 'sending'",
                (publish_at, time.time(), job.content_id, job.account),
            )
            return cur.rowcount == 1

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
        publish_at = row["publish_at"]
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
            publish_at=float(publish_at) if publish_at is not None else None,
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
