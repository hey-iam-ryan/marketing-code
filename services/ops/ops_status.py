"""Lệnh trạng thái chỉ đọc của Ops cho dry-run T019 (sau này Hermes ``/status``).

Chỉ dùng thư viện chuẩn. Mọi SQLite được mở bằng URI ``file:<path>?mode=ro`` với
``uri=True``; mô-đun **không** dựng ``OpsQueue``/``DispatcherStore``/``ApprovalStore``
(các constructor này migrate và bật WAL), không ghi tệp, không gọi mạng. Biến môi trường
chỉ được đọc **tên** và đường dẫn DB; giá trị bí mật không bao giờ được in. Chi tiết lỗi
đi qua ``dispatcher._sanitize_error_detail`` trước khi ra màn hình/JSON.

Chạy trong thư mục ``services/ops`` (hoặc trong container Ops)::

    python3 -m ops_status
    python3 -m ops_status --json

Mã thoát: ``0`` bình thường; ``1`` khi có job lỗi hoặc đã dừng sau số lần thử tối đa
(dùng cho script); ``2`` khi cấu hình hoặc DB không đọc được.

Tham chiếu: ``docs/dry-run-t019.md`` mục 5.5 và ``services/ops/README.md`` mục
"Trạng thái đường đăng".
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import sqlite3
import sys
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import approvals
import dispatcher
from dispatcher import _sanitize_error_detail
from ops_queue import State, parse_queue_map

USAGE = "Dùng: python3 -m ops_status [--json]"
STATUS_FORMAT_VERSION = 1
QUEUES_ENV = "OPS_REPORT_QUEUES"
DEFAULT_QUEUES = "ops=/data/ops.db"
TIMEZONE_ENV = "REPORT_TIMEZONE"
DEFAULT_TIMEZONE = "Asia/Saigon"
DISPATCHER_DB_ENV = "DISPATCHER_STATE_DB"
APPROVAL_DB_ENV = "APPROVAL_STATE_DB"
MAX_STEP_ATTEMPTS_ENV = dispatcher.MAX_STEP_ATTEMPTS_ENV

_DISPATCHER_COLUMNS = frozenset(
    {"content_id", "card_number", "state", "last_error", "step_attempts", "updated_at"}
)
_APPROVAL_COLUMNS = frozenset(
    {"short_id", "kind", "content_id", "state", "created_at", "decided_at"}
)
_QUEUE_COLUMNS = frozenset(
    {
        "content_id",
        "account",
        "state",
        "attempts",
        "next_attempt_at",
        "last_error",
        "updated_at",
    }
)


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()


def _require_epoch(label: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} phải là số epoch giây")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} phải là số hữu hạn")
    return result


def _timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"{TIMEZONE_ENV} không phải múi giờ IANA hợp lệ: {name!r}") from None


def _day_bounds(now: float, tz: ZoneInfo) -> tuple[float, float]:
    local = dt.datetime.fromtimestamp(now, tz)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=1)
    return start.timestamp(), end.timestamp()


def _max_step_attempts(env: Mapping[str, str]) -> int:
    raw = _env_text(env, MAX_STEP_ATTEMPTS_ENV)
    if not raw:
        return dispatcher.DEFAULT_MAX_STEP_ATTEMPTS
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{MAX_STEP_ATTEMPTS_ENV} phải là số nguyên >= 1") from None
    if value < 1:
        raise ValueError(f"{MAX_STEP_ATTEMPTS_ENV} phải là số nguyên >= 1")
    return value


def configured_queues(env: Mapping[str, str]) -> dict[str, str]:
    """Hàng đợi cần xem: ``OPS_REPORT_QUEUES``, thêm DB chỉ có trong map duyệt.

    ``OPS_REPORT_QUEUES`` (mặc định ``ops=/data/ops.db``) là map hiển thị chính. Nếu
    ``APPROVAL_TARGET_QUEUES`` trỏ tới một DB chưa có trong map đó thì DB ấy cũng được
    hiển thị theo tên tài khoản, để trạng thái không bỏ sót hàng đợi đang đăng. Cùng một
    đường dẫn chỉ hiện một lần.
    """
    raw = _env_text(env, QUEUES_ENV)
    queues = parse_queue_map(QUEUES_ENV, raw or DEFAULT_QUEUES)
    targets_raw = _env_text(env, approvals.TARGET_QUEUES_ENV)
    if targets_raw:
        by_path = {path: name for name, path in queues.items()}
        for account, path in parse_queue_map(
            approvals.TARGET_QUEUES_ENV, targets_raw
        ).items():
            if path not in by_path:
                queues[account] = path
                by_path[path] = account
    return queues


def open_readonly(db_path: str) -> sqlite3.Connection | None:
    """Mở SQLite ở chế độ chỉ đọc; ``None`` khi DB chưa có (không phải lỗi).

    ``:memory:`` không phải tệp nên cũng trả ``None``. URI được quote để đường dẫn có
    dấu cách, ``?`` hoặc ``#`` vẫn mở đúng.
    """
    path = str(db_path).strip()
    if not path or path == ":memory:" or not os.path.exists(path):
        return None
    conn = sqlite3.connect(
        f"file:{quote(path, safe='/')}?mode=ro", uri=True, timeout=5.0
    )
    conn.row_factory = sqlite3.Row
    return conn


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _require_columns(
    conn: sqlite3.Connection, table: str, required: frozenset[str]
) -> bool:
    """Bảng chưa có thì coi như DB rỗng; thiếu cột thì báo lỗi cấu hình."""
    columns = _columns(conn, table)
    if not columns:
        return False
    missing = sorted(required - columns)
    if missing:
        raise ValueError(f"bảng {table} thiếu cột " + ", ".join(missing))
    return True


def _clean_error(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return _sanitize_error_detail(value)


def _age_seconds(now: float, value: object) -> float | None:
    if value is None:
        return None
    try:
        timestamp = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(timestamp) or timestamp <= 0:
        return None
    return max(0.0, now - timestamp)


def _read_dispatcher(
    conn: sqlite3.Connection | None, now: float, max_step_attempts: int
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "present": conn is not None,
        "counts": {state: 0 for state in dispatcher.STATES},
        "jobs": [],
    }
    if conn is None:
        return result
    if not _require_columns(conn, "dispatcher_jobs", _DISPATCHER_COLUMNS):
        return result

    for row in conn.execute(
        "SELECT state, COUNT(*) AS n FROM dispatcher_jobs GROUP BY state"
    ):
        result["counts"][str(row["state"])] = int(row["n"])

    terminal = tuple(sorted(dispatcher.TERMINAL_STATES))
    placeholders = ",".join("?" for _ in terminal)
    rows = conn.execute(
        "SELECT content_id, card_number, state, last_error, step_attempts, updated_at"
        " FROM dispatcher_jobs"
        f" WHERE state NOT IN ({placeholders})"
        " OR (last_error IS NOT NULL AND TRIM(last_error) <> '')"
        " ORDER BY updated_at, content_id",
        terminal,
    ).fetchall()
    for row in rows:
        attempts = int(row["step_attempts"] or 0)
        result["jobs"].append(
            {
                "content_id": str(row["content_id"]),
                "card_number": int(row["card_number"]),
                "state": str(row["state"]),
                "age_seconds": _age_seconds(now, row["updated_at"]),
                "step_attempts": attempts,
                "stopped": attempts >= max_step_attempts,
                "last_error": _clean_error(row["last_error"]),
            }
        )
    return result


def _read_approvals(
    conn: sqlite3.Connection | None, now: float, day_start: float, day_end: float
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "present": conn is not None,
        "pending": [],
        "expired": 0,
        "decided_today": 0,
    }
    if conn is None:
        return result
    if not _require_columns(conn, "approval_requests", _APPROVAL_COLUMNS):
        return result

    rows = conn.execute(
        "SELECT short_id, kind, content_id, created_at FROM approval_requests"
        " WHERE state = 'pending' ORDER BY created_at, short_id"
    ).fetchall()
    for row in rows:
        result["pending"].append(
            {
                "short_id": str(row["short_id"]),
                "kind": str(row["kind"]),
                "content_id": str(row["content_id"]),
                "age_seconds": _age_seconds(now, row["created_at"]),
            }
        )

    # ``expire`` không ghi mốc thời gian (cột decided_at chỉ dành cho ✅/❌), nên số
    # yêu cầu hết hiệu lực là tổng hiện tại; số đã quyết định tính đúng theo ngày.
    result["expired"] = int(
        conn.execute(
            "SELECT COUNT(*) FROM approval_requests WHERE state = 'expired'"
        ).fetchone()[0]
    )
    result["decided_today"] = int(
        conn.execute(
            "SELECT COUNT(*) FROM approval_requests"
            " WHERE state IN ('approved','rejected')"
            " AND decided_at IS NOT NULL AND decided_at >= ? AND decided_at < ?",
            (day_start, day_end),
        ).fetchone()[0]
    )
    return result


def _read_queue(conn: sqlite3.Connection | None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "present": conn is not None,
        "paused": False,
        "counts": {state.value: 0 for state in State},
        "failed": [],
    }
    if conn is None:
        return result

    if _columns(conn, "meta"):
        row = conn.execute(
            "SELECT value FROM meta WHERE key = 'paused'"
        ).fetchone()
        result["paused"] = row is not None and str(row["value"]) == "1"

    if not _require_columns(conn, "jobs", _QUEUE_COLUMNS):
        return result

    for row in conn.execute(
        "SELECT state, COUNT(*) AS n FROM jobs GROUP BY state"
    ):
        result["counts"][str(row["state"])] = int(row["n"])

    rows = conn.execute(
        "SELECT content_id, account, attempts, next_attempt_at, last_error"
        " FROM jobs WHERE state = 'failed'"
        " ORDER BY updated_at, content_id, account"
    ).fetchall()
    for row in rows:
        next_attempt = row["next_attempt_at"]
        result["failed"].append(
            {
                "content_id": str(row["content_id"]),
                "account": str(row["account"]),
                "attempts": int(row["attempts"] or 0),
                "next_attempt_at": (
                    float(next_attempt) if next_attempt is not None else None
                ),
                "last_error": _clean_error(row["last_error"]),
            }
        )
    return result


def collect_status(
    env: Mapping[str, str], now: float
) -> dict[str, Any]:
    """Đọc toàn bộ trạng thái; ném lỗi cấu hình/SQLite để CLI trả mã 2."""
    now = _require_epoch("now", now)
    tz_name = _env_text(env, TIMEZONE_ENV) or DEFAULT_TIMEZONE
    tz = _timezone(tz_name)
    day_start, day_end = _day_bounds(now, tz)
    max_attempts = _max_step_attempts(env)
    queues = configured_queues(env)

    dispatcher_path = (
        _env_text(env, DISPATCHER_DB_ENV) or dispatcher.DEFAULT_STATE_DB
    )
    approval_path = _env_text(env, APPROVAL_DB_ENV) or approvals.DEFAULT_STATE_DB

    conn = open_readonly(dispatcher_path)
    try:
        dispatcher_status = _read_dispatcher(conn, now, max_attempts)
    finally:
        if conn is not None:
            conn.close()

    conn = open_readonly(approval_path)
    try:
        approval_status = _read_approvals(conn, now, day_start, day_end)
    finally:
        if conn is not None:
            conn.close()

    queue_statuses: dict[str, Any] = {}
    for name in sorted(queues):
        conn = open_readonly(queues[name])
        try:
            queue_statuses[name] = _read_queue(conn)
        finally:
            if conn is not None:
                conn.close()

    failing = any(
        job["last_error"] or job["stopped"] for job in dispatcher_status["jobs"]
    ) or any(item["counts"].get("failed", 0) for item in queue_statuses.values())
    return {
        "version": STATUS_FORMAT_VERSION,
        "generated_at": now,
        "timezone": tz_name,
        "failing": failing,
        "dispatcher": dispatcher_status,
        "approvals": approval_status,
        "queues": queue_statuses,
    }


def _format_age(seconds: float | None) -> str:
    if seconds is None:
        return "không rõ"
    total = int(seconds)
    days, remainder = divmod(total, 86_400)
    hours, remainder = divmod(remainder, 3_600)
    minutes, secs = divmod(remainder, 60)
    if days:
        return f"{days} ngày {hours} giờ"
    if hours:
        return f"{hours} giờ {minutes} phút"
    if minutes:
        return f"{minutes} phút"
    return f"{secs} giây"


def _format_time(epoch: float, tz: ZoneInfo) -> str:
    return dt.datetime.fromtimestamp(epoch, tz).strftime("%d/%m/%Y %H:%M")


def _counts_line(counts: Mapping[str, int]) -> str:
    return " · ".join(f"{name}: {value}" for name, value in counts.items())


def format_human(status: Mapping[str, Any]) -> str:
    tz = ZoneInfo(str(status["timezone"]))
    lines = [
        f"Trạng thái Ops — {_format_time(float(status['generated_at']), tz)}"
        f" ({status['timezone']})",
        "",
    ]

    data = status["dispatcher"]
    if not data["present"]:
        lines.append(f"Dispatcher ({DISPATCHER_DB_ENV}): chưa có")
    else:
        total = sum(int(value) for value in data["counts"].values())
        lines.append(f"Dispatcher ({DISPATCHER_DB_ENV}): {total} job")
        lines.append("  Theo trạng thái: " + _counts_line(data["counts"]))
        if data["jobs"]:
            for job in data["jobs"]:
                parts = [
                    str(job["content_id"]),
                    f"thẻ #{job['card_number']}",
                    str(job["state"]),
                    _format_age(job["age_seconds"]),
                ]
                if job["last_error"]:
                    parts.append(f"lỗi: {job['last_error']}")
                if job["stopped"]:
                    parts.append(f"đã dừng sau {job['step_attempts']} lần thử")
                lines.append("  - " + " · ".join(parts))
        else:
            lines.append("  Không có job đang chạy hoặc lỗi.")

    lines.append("")
    data = status["approvals"]
    if not data["present"]:
        lines.append(f"Duyệt ({APPROVAL_DB_ENV}): chưa có")
    else:
        pending = data["pending"]
        if pending:
            lines.append(
                f"Duyệt ({APPROVAL_DB_ENV}): {len(pending)} yêu cầu chờ"
            )
            for request in pending:
                lines.append(
                    "  - "
                    + " · ".join(
                        (
                            str(request["kind"]),
                            str(request["content_id"]),
                            str(request["short_id"]),
                            _format_age(request["age_seconds"]),
                        )
                    )
                )
        else:
            lines.append(f"Duyệt ({APPROVAL_DB_ENV}): không có yêu cầu chờ")
        lines.append(
            f"  Hết hiệu lực: {data['expired']} (tổng)"
            f" · đã quyết định hôm nay: {data['decided_today']}"
        )

    lines.append("")
    lines.append("Hàng đợi đăng:")
    for name, queue in status["queues"].items():
        if not queue["present"]:
            lines.append(f"- {name}: chưa có")
            continue
        state = "đang tạm dừng" if queue["paused"] else "chạy bình thường"
        lines.append(f"- {name}: {state} · {_counts_line(queue['counts'])}")
        for job in queue["failed"]:
            parts = [
                f"lỗi: {job['content_id']}",
                str(job["account"]),
                f"{job['attempts']} lần thử",
            ]
            if job["next_attempt_at"] is not None:
                parts.append(
                    "lần thử kế tiếp: "
                    + _format_time(float(job["next_attempt_at"]), tz)
                )
            if job["last_error"]:
                parts.append(str(job["last_error"]))
            lines.append("  - " + " · ".join(parts))

    if status["failing"]:
        lines.extend(
            [
                "",
                "Có job lỗi hoặc đã dừng sau số lần thử tối đa (mã thoát 1).",
            ]
        )
    return "\n".join(lines)


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.time,
    stdout: Any = None,
    stderr: Any = None,
) -> int:
    """In trạng thái; trả 0 bình thường, 1 có job lỗi/đã dừng, 2 cấu hình sai."""
    args = list(sys.argv[1:] if argv is None else argv)
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    as_json = False
    for arg in args:
        if arg == "--json":
            as_json = True
        elif arg in ("-h", "--help"):
            print(USAGE, file=out)
            return 0
        else:
            print(USAGE, file=err)
            return 2

    environment = dict(os.environ) if env is None else env
    try:
        status = collect_status(environment, float(clock()))
    except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
        print(f"Không đọc được trạng thái Ops: {exc}", file=err)
        return 2

    if as_json:
        print(json.dumps(status, ensure_ascii=False, indent=2), file=out)
    else:
        print(format_human(status), file=out)
    return 1 if status["failing"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
