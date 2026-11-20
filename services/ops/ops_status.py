"""Lệnh trạng thái chỉ đọc của Ops cho dry-run T019 (sau này Hermes ``/status``).

Chỉ dùng thư viện chuẩn. Mọi SQLite được mở bằng URI ``file:<path>?mode=ro`` với
``uri=True``; mô-đun **không** dựng ``OpsQueue``/``DispatcherStore``/``ApprovalStore``
(các constructor này migrate và bật WAL), không ghi tệp, không gọi mạng. Riêng
``collect_dispatcher_jobs`` (tool MCP) đọc bản JSON do Dispatcher ghi trên volume
``ops-status``, không mở DB. Biến môi trường chỉ được đọc **tên** và đường dẫn DB; giá trị
bí mật không bao giờ được in. Chi tiết lỗi đi qua ``dispatcher._sanitize_error_detail``
trước khi ra màn hình/JSON.

Chạy trong thư mục ``services/ops`` (hoặc trong container Ops)::

    python3 -m ops_status
    python3 -m ops_status --json
    python3 -m ops_status timeline <content_id> [--json]

``timeline`` dựng lại thời gian từng bước của một video từ bảng append-only
``job_events`` của Dispatcher, hai lần chờ Giám đốc duyệt (``approval_requests``) và
thời gian đăng theo từng nền tảng (``jobs``), rồi cộng theo mã bước của
``skills/truong-phong/nhat-ky-thoi-gian.md`` (T036).

Hàng đợi đăng có dữ liệu T075 (cột ``jobs.publish_at``, bảng ``scheduled_cancellations``)
thì trạng thái in thêm video hẹn giờ còn lên và 7 ngày hủy hẹn gần nhất; DB cũ thiếu
cột/bảng thì phần đó vắng mặt, không phải lỗi.

Mã thoát: ``0`` bình thường (kể cả timeline thiếu số liệu); ``1`` khi có job lỗi hoặc
đã dừng sau số lần thử tối đa (dùng cho script); ``2`` khi cấu hình hoặc DB không đọc
được.

Tham chiếu: ``docs/dry-run-t019.md`` mục 5.5 và ``services/ops/README.md`` mục
"Trạng thái đường đăng".
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import os
import sqlite3
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import approvals
import dispatcher
import kanban_intake
from dispatcher import _sanitize_error_detail
from ops_queue import State, parse_queue_map

USAGE = (
    "Dùng: python3 -m ops_status [--json]"
    " | python3 -m ops_status timeline <content_id> [--json]"
)
STATUS_FORMAT_VERSION = 1
TIMELINE_FORMAT_VERSION = 1
MISSING_DATA = "no data yet"
APPROVAL_WAIT_LABEL = "Waiting for the Director"
_TIMELINE_STEP_CODES = {
    (dispatcher.NEW, dispatcher.TEXT_DONE): "kich-ban",
    (dispatcher.RENDERING, dispatcher.RENDERED): "giong-doc+dung",
    (dispatcher.RENDERED, dispatcher.PACKAGED): "caption",
}
_TIMELINE_CODES = (
    "kich-ban",
    "giong-doc+dung",
    "caption",
    "duyet-sua",
    "dang",
)
QUEUES_ENV = "OPS_REPORT_QUEUES"
DEFAULT_QUEUES = "ops=/data/ops.db"
TIMEZONE_ENV = "REPORT_TIMEZONE"
DEFAULT_TIMEZONE = "Asia/Saigon"
DISPATCHER_DB_ENV = "DISPATCHER_STATE_DB"
APPROVAL_DB_ENV = "APPROVAL_STATE_DB"
INTAKE_DB_ENV = "KANBAN_INTAKE_STATE_DB"
MAX_STEP_ATTEMPTS_ENV = dispatcher.MAX_STEP_ATTEMPTS_ENV
STATUS_FILE_ENV = dispatcher.STATUS_FILE_ENV
DEFAULT_STATUS_FILE = dispatcher.DEFAULT_STATUS_FILE
STATUS_SNAPSHOT_VERSION = dispatcher.STATUS_SNAPSHOT_VERSION
STATUS_SNAPSHOT_MAX_AGE_SECONDS = dispatcher.STATUS_SNAPSHOT_MAX_AGE_SECONDS
_STATUS_SNAPSHOT_MISSING = "status_snapshot_missing"
_STATUS_SNAPSHOT_STALE = "status_snapshot_stale"
_STATUS_SNAPSHOT_UNREADABLE = "status_snapshot_unreadable"
_STATUS_SNAPSHOT_INVALID = "status_snapshot_invalid"
_LOG = logging.getLogger(__name__)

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
_TIMELINE_JOB_COLUMNS = frozenset(
    {
        "content_id",
        "card_number",
        "state",
        "script_request",
        "package_request",
        "created_at",
        "updated_at",
    }
)
_TIMELINE_EVENT_COLUMNS = frozenset(
    {"content_id", "at", "from_state", "to_state", "note"}
)
_TIMELINE_APPROVAL_COLUMNS = frozenset(
    {"short_id", "kind", "content_id", "state", "created_at", "decided_at"}
)
_TIMELINE_QUEUE_COLUMNS = frozenset(
    {"content_id", "account", "state", "run_at", "updated_at", "remote_id"}
)
_INTAKE_COLUMNS = frozenset(
    {"task_id", "issue_number", "content_id", "state", "created_at", "updated_at"}
)
_INTAKE_STATES = ("created", "cancelled", "rejected", "error")
_INTAKE_STATE_LABELS = {
    "created": "created",
    "cancelled": "cancelled",
    "rejected": "rejected",
    "error": "error",
    "other": "other",
}
_INTAKE_RECENT_LIMIT = 10
# Sổ hủy hẹn giờ (T075): chỉ hiện các lần hủy trong 7 ngày gần nhất.
SCHEDULED_CANCELLATION_WINDOW_SECONDS = 7 * 86_400
_SCHEDULED_LEDGER_COLUMNS = frozenset(
    {"id", "content_id", "account", "publish_at", "cancelled_at", "reason"}
)
_SCHEDULED_OUTCOME_LABELS = {
    "cancelled": "cancelled, video did not go live",
    "sent": "current job: sent (uploaded)",
    "queued": "new job queued",
    "sending": "new job sending",
    "failed": "new job failed",
    "missing": "no job left",
}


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


def _state_entered_at(
    conn: sqlite3.Connection,
    content_id: str,
    state: str,
    fallback: object,
) -> object:
    """Mốc vào trạng thái hiện tại từ ``job_events``; DB cũ thì dùng ``updated_at``."""
    try:
        if not _require_columns(conn, "job_events", _TIMELINE_EVENT_COLUMNS):
            return fallback
        row = conn.execute(
            "SELECT at, to_state FROM job_events WHERE content_id = ?"
            " ORDER BY id DESC LIMIT 1",
            (content_id,),
        ).fetchone()
    except sqlite3.Error:
        return fallback
    if row is None or str(row["to_state"]) != state:
        return fallback
    return row["at"]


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
        state = str(row["state"])
        in_state = _age_seconds(
            now,
            _state_entered_at(conn, str(row["content_id"]), state, row["updated_at"]),
        )
        result["jobs"].append(
            {
                "content_id": str(row["content_id"]),
                "card_number": int(row["card_number"]),
                "state": state,
                "active": state not in dispatcher.TERMINAL_STATES,
                "age_seconds": _age_seconds(now, row["updated_at"]),
                "minutes_in_state": None if in_state is None else int(in_state // 60),
                "step_attempts": attempts,
                "stopped": attempts >= max_step_attempts,
                "last_error": _clean_error(row["last_error"]),
            }
        )
    return result


def _read_delegation(
    conn: sqlite3.Connection | None,
    now: float,
    day_start: float,
    day_end: float,
) -> dict[str, Any]:
    """Tình trạng ủy quyền tự duyệt (T058); bảng chưa có thì coi như tắt."""
    result: dict[str, Any] = {
        "present": False,
        "active": None,
        "last": None,
        "videos_today": 0,
        "scripts_today": 0,
        "events": [],
    }
    if conn is None:
        return result
    columns = _columns(conn, "approval_delegations")
    if not columns:
        return result
    result["present"] = True
    row = conn.execute(
        "SELECT * FROM approval_delegations ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is not None:
        last = {
            "id": int(row["id"]),
            "granted_at": float(row["granted_at"]),
            "expires_at": float(row["expires_at"]),
            "max_videos_per_day": int(row["max_videos_per_day"]),
            "granted_by": int(row["granted_by"]),
            "revoked_at": (
                float(row["revoked_at"]) if row["revoked_at"] is not None else None
            ),
            "revoke_reason": row["revoke_reason"],
        }
        result["last"] = last
        activated = (
            "activated_at" not in columns
            or row["activated_at"] is not None
        )
        if (
            last["revoked_at"] is None
            and activated
            and last["expires_at"] > now
        ):
            result["active"] = {
                key: last[key]
                for key in (
                    "id",
                    "granted_at",
                    "expires_at",
                    "max_videos_per_day",
                    "granted_by",
                )
            }

    request_columns = _columns(conn, "approval_requests")
    decision_columns = _columns(conn, "approval_auto_decisions")
    if decision_columns:
        for kind, key in (("package", "videos_today"), ("script", "scripts_today")):
            result[key] = int(
                conn.execute(
                    "SELECT COUNT(*) FROM approval_auto_decisions"
                    " WHERE kind = ? AND decided_at >= ? AND decided_at < ?",
                    (kind, day_start, day_end),
                ).fetchone()[0]
            )
    elif "delegation_id" in request_columns:
        # DB cũ chưa có sổ chỉ-thêm: đọc tạm từ yêu cầu đã duyệt.
        for kind, key in (("package", "videos_today"), ("script", "scripts_today")):
            result[key] = int(
                conn.execute(
                    "SELECT COUNT(*) FROM approval_requests"
                    " WHERE kind = ? AND state = 'approved'"
                    " AND delegation_id IS NOT NULL AND decided_at IS NOT NULL"
                    " AND decided_at >= ? AND decided_at < ?",
                    (kind, day_start, day_end),
                ).fetchone()[0]
            )

    if _columns(conn, "approval_delegation_events"):
        rows = conn.execute(
            "SELECT at, event, content_id, kind, actor_id, detail"
            " FROM approval_delegation_events ORDER BY id DESC LIMIT 5"
        ).fetchall()
        result["events"] = [
            {
                "at": float(event["at"]),
                "event": str(event["event"]),
                "content_id": event["content_id"],
                "kind": event["kind"],
                "actor_id": event["actor_id"],
                "detail": _clean_error(event["detail"]),
            }
            for event in rows
        ]
    return result


def _read_approvals(
    conn: sqlite3.Connection | None, now: float, day_start: float, day_end: float
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "present": conn is not None,
        "pending": [],
        "expired": 0,
        "decided_today": 0,
        "delegation": _read_delegation(conn, now, day_start, day_end),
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


def _cancellation_outcome(
    conn: sqlite3.Connection, content_id: str, account: str
) -> str:
    """Kết quả hiện tại của một lần hủy: trạng thái job cùng content/tài khoản.

    Job đã hủy là ``cancelled``; nếu nội dung được duyệt lại sau đó thì đây là trạng
    thái của lần duyệt mới (``sent``/``queued``/…). Không còn job thì ``missing``.
    """
    row = conn.execute(
        "SELECT state FROM jobs WHERE content_id = ? AND account = ?",
        (content_id, account),
    ).fetchone()
    if row is None:
        return "missing"
    return str(row["state"])


def _read_scheduled(
    conn: sqlite3.Connection, now: float
) -> dict[str, Any] | None:
    """Video hẹn giờ còn lên và sổ hủy hẹn 7 ngày (T075); DB cũ trả ``None``.

    ``upcoming`` đọc ``jobs.publish_at`` còn ở tương lai (bỏ job ``cancelled`` — job đã
    hủy giữ nguyên mốc cũ nhưng sẽ không lên). ``cancellations`` đọc bảng append-only
    ``scheduled_cancellations``, mới nhất trước; ``outcome`` là trạng thái job hiện tại
    của cùng content/tài khoản. Thiếu cột ``publish_at`` hoặc thiếu bảng sổ thì phần đó
    vắng mặt; thiếu cả hai thì cả khóa ``scheduled`` vắng mặt, không phải lỗi.
    """
    scheduled: dict[str, Any] = {}
    if "publish_at" in _columns(conn, "jobs"):
        rows = conn.execute(
            "SELECT content_id, account, state, publish_at FROM jobs"
            " WHERE publish_at IS NOT NULL AND publish_at > ?"
            " AND state <> 'cancelled'"
            " ORDER BY publish_at, content_id, account",
            (now,),
        ).fetchall()
        scheduled["upcoming"] = [
            {
                "content_id": str(row["content_id"]),
                "account": str(row["account"]),
                "state": str(row["state"]),
                "publish_at": float(row["publish_at"]),
            }
            for row in rows
        ]
    if _SCHEDULED_LEDGER_COLUMNS <= _columns(conn, "scheduled_cancellations"):
        rows = conn.execute(
            "SELECT content_id, account, publish_at, cancelled_at, reason"
            " FROM scheduled_cancellations WHERE cancelled_at >= ?"
            " ORDER BY cancelled_at DESC, id DESC",
            (now - SCHEDULED_CANCELLATION_WINDOW_SECONDS,),
        ).fetchall()
        scheduled["cancellations"] = [
            {
                "content_id": str(row["content_id"]),
                "account": str(row["account"]),
                "publish_at": float(row["publish_at"]),
                "cancelled_at": float(row["cancelled_at"]),
                "reason": _clean_error(row["reason"]) or "không rõ",
                "outcome": _cancellation_outcome(
                    conn, str(row["content_id"]), str(row["account"])
                ),
            }
            for row in rows
        ]
    return scheduled or None


def _read_queue(conn: sqlite3.Connection | None, now: float) -> dict[str, Any]:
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
    scheduled = _read_scheduled(conn, now)
    if scheduled is not None:
        result["scheduled"] = scheduled
    return result


def _read_intake(conn: sqlite3.Connection | None) -> dict[str, Any]:
    """Sổ nhận thẻ Kanban: đếm theo trạng thái, 10 bản ghi cuối và trùng lặp.

    Chỉ đọc cột định danh của ``kanban_intake``. Tiêu đề/thân thẻ không nằm trong DB
    này, nên trạng thái không bao giờ chép nội dung thẻ ra ngoài. DB chưa có hoặc
    chưa có bảng được coi là chưa có số liệu, không phải lỗi.
    """
    counts = {state: 0 for state in _INTAKE_STATES}
    counts["other"] = 0
    result: dict[str, Any] = {
        "present": conn is not None,
        "counts": counts,
        "total": 0,
        "recent": [],
        "duplicates": {"issue_numbers": [], "content_ids": []},
        "cancelled": [],
    }
    if conn is None:
        return result
    if not _require_columns(conn, "kanban_intake", _INTAKE_COLUMNS):
        return result

    result["total"] = int(
        conn.execute("SELECT COUNT(*) FROM kanban_intake").fetchone()[0]
    )
    for row in conn.execute(
        "SELECT state, COUNT(*) AS n FROM kanban_intake GROUP BY state"
    ):
        state = str(row["state"])
        result["counts"][state if state in _INTAKE_STATES else "other"] += int(
            row["n"]
        )

    result["recent"] = [
        {
            "task_id": str(row["task_id"]),
            "issue_number": int(row["issue_number"]),
            "content_id": (
                None if row["content_id"] is None else str(row["content_id"])
            ),
            "state": str(row["state"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }
        for row in conn.execute(
            "SELECT task_id, issue_number, content_id, state, created_at,"
            " updated_at FROM kanban_intake"
            " ORDER BY updated_at DESC, task_id LIMIT ?",
            (_INTAKE_RECENT_LIMIT,),
        )
    ]

    by_issue: dict[int, list[str]] = {}
    by_content: dict[str, list[str]] = {}
    for row in conn.execute(
        "SELECT task_id, issue_number, content_id, state FROM kanban_intake"
        " ORDER BY updated_at DESC, task_id"
    ):
        task_id = str(row["task_id"])
        by_issue.setdefault(int(row["issue_number"]), []).append(task_id)
        content_id = row["content_id"]
        if not isinstance(content_id, str) or not content_id:
            continue
        by_content.setdefault(content_id, []).append(task_id)
        if (
            str(row["state"]) == "cancelled"
            and len(result["cancelled"]) < _INTAKE_RECENT_LIMIT
        ):
            result["cancelled"].append(
                {
                    "task_id": task_id,
                    "issue_number": int(row["issue_number"]),
                    "content_id": content_id,
                    "dispatcher_state": None,
                }
            )

    result["duplicates"]["issue_numbers"] = [
        {"issue_number": number, "task_ids": sorted(task_ids)}
        for number, task_ids in sorted(by_issue.items())
        if len(task_ids) > 1
    ]
    result["duplicates"]["content_ids"] = [
        {"content_id": content_id, "task_ids": sorted(task_ids)}
        for content_id, task_ids in sorted(by_content.items())
        if len(task_ids) > 1
    ]
    return result


def _attach_intake_dispatcher_states(
    intake: dict[str, Any], conn: sqlite3.Connection | None
) -> None:
    """Gắn trạng thái job Dispatcher cho thẻ đã hủy có ``content_id``.

    "Lưu trữ thẻ" phải dừng job: trạng thái mong đợi là ``rejected`` (hoặc job không
    còn). Job chưa có trong DB Dispatcher hiện ``null``/``không có job``.
    """
    records = intake.get("cancelled") or []
    if conn is None or not records:
        return
    if not _require_columns(
        conn, "dispatcher_jobs", frozenset({"content_id", "state"})
    ):
        return
    content_ids = sorted({str(record["content_id"]) for record in records})
    placeholders = ",".join("?" for _ in content_ids)
    try:
        rows = conn.execute(
            "SELECT content_id, state FROM dispatcher_jobs"
            f" WHERE content_id IN ({placeholders})",
            content_ids,
        ).fetchall()
    except sqlite3.Error:
        return
    states = {str(row["content_id"]): str(row["state"]) for row in rows}
    for record in records:
        record["dispatcher_state"] = states.get(str(record["content_id"]))


class DispatcherStatusError(Exception):
    """Bản trạng thái không đọc/không hiểu được; ``code`` cho máy đọc.

    Thông điệp luôn là câu tiếng Anh an toàn (không đường dẫn, không nội dung tệp),
    để tool MCP trả lỗi rõ thay vì "Lỗi nội bộ".
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _empty_counts() -> dict[str, int]:
    return {state: 0 for state in dispatcher.STATES}


def _status_payload(
    *,
    ok: bool,
    present: bool,
    stale: bool,
    generated_at: float | None,
    age_seconds: float | None,
    counts: Mapping[str, Any] | None = None,
    jobs: list[Any] | None = None,
    code: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "version": STATUS_SNAPSHOT_VERSION,
        "ok": ok,
        "present": present,
        "stale": stale,
        "generated_at": generated_at,
        "age_seconds": age_seconds,
        "max_age_seconds": STATUS_SNAPSHOT_MAX_AGE_SECONDS,
        "counts": dict(counts) if counts is not None else _empty_counts(),
        "jobs": list(jobs or []),
    }
    if code is not None:
        payload["code"] = code
    if error is not None:
        payload["error"] = error
    return payload


def _snapshot_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} phải là số")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} phải là số hữu hạn")
    return result


def _snapshot_jobs(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError("jobs phải là danh sách")
    jobs: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise ValueError("job phải là object")
        content_id = item.get("content_id")
        state = item.get("state")
        if not isinstance(content_id, str) or not content_id:
            raise ValueError("job thiếu content_id")
        if not isinstance(state, str) or state not in dispatcher.STATES:
            raise ValueError("job có state không hợp lệ")
        card_number = item.get("card_number")
        if (
            isinstance(card_number, bool)
            or not isinstance(card_number, int)
            or card_number < 1
        ):
            raise ValueError("job có card_number không hợp lệ")
        minutes = item.get("minutes_in_state")
        if minutes is not None and (
            isinstance(minutes, bool)
            or not isinstance(minutes, int)
            or minutes < 0
        ):
            raise ValueError("job có minutes_in_state không hợp lệ")
        attempts = item.get("step_attempts")
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
            raise ValueError("job có step_attempts không hợp lệ")
        stopped = item.get("stopped")
        if not isinstance(stopped, bool):
            raise ValueError("job có stopped không hợp lệ")
        active = item.get("active")
        if not isinstance(active, bool):
            raise ValueError("job có active không hợp lệ")
        last_error = item.get("last_error")
        if last_error is not None and not isinstance(last_error, str):
            raise ValueError("job có last_error không hợp lệ")
        jobs.append(
            {
                "content_id": content_id,
                "card_number": card_number,
                "state": state,
                "active": active,
                "minutes_in_state": minutes,
                "step_attempts": attempts,
                "stopped": stopped,
                "last_error": _clean_error(last_error),
                "updated_at": _snapshot_number(
                    item.get("updated_at"), "updated_at"
                ),
            }
        )
    return jobs


def _snapshot_counts(value: object) -> dict[str, int]:
    counts = _empty_counts()
    if not isinstance(value, Mapping):
        return counts
    for state, count in value.items():
        if isinstance(state, str) and isinstance(count, int) and not isinstance(
            count, bool
        ):
            counts[state] = max(0, count)
    return counts


def _parse_status_snapshot(
    payload: object,
) -> tuple[float, dict[str, int], list[dict[str, Any]]]:
    if not isinstance(payload, Mapping):
        raise ValueError("bản trạng thái phải là object")
    if payload.get("version") != STATUS_SNAPSHOT_VERSION:
        raise ValueError("phiên bản bản trạng thái không hỗ trợ")
    generated_at = _snapshot_number(payload.get("generated_at"), "generated_at")
    counts = _snapshot_counts(payload.get("counts"))
    jobs = _snapshot_jobs(payload.get("jobs"))
    return generated_at, counts, jobs


def collect_dispatcher_jobs(
    env: Mapping[str, str], now: float
) -> dict[str, Any]:
    """Trạng thái job Dispatcher cho tool MCP chỉ đọc của Hermes.

    Đọc **bản JSON** do Dispatcher ghi nguyên tử vào volume ``ops-status``; không mở
    DB, không đọc DB duyệt/hàng đợi và không ghi tệp. Thiếu bản trạng thái hoặc bản
    cũ quá ``STATUS_SNAPSHOT_MAX_AGE_SECONDS`` trả ``ok: false`` kèm ``code`` và câu
    giải thích, không phải lỗi nội bộ.
    """
    now = _require_epoch("now", now)
    path = _env_text(env, STATUS_FILE_ENV) or DEFAULT_STATUS_FILE
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        _LOG.warning("ops_status: chưa có bản trạng thái Dispatcher; có thể Ops đang dừng")
        return _status_payload(
            ok=False,
            present=False,
            stale=False,
            generated_at=None,
            age_seconds=None,
            code=_STATUS_SNAPSHOT_MISSING,
            error=(
                "Ops has not updated its status yet; no status snapshot,"
                " Ops may be stopped"
            ),
        )
    except OSError:
        _LOG.warning("ops_status: không đọc được bản trạng thái Dispatcher")
        raise DispatcherStatusError(
            _STATUS_SNAPSHOT_UNREADABLE,
            "Cannot read the Ops status snapshot; Ops may be stopped",
        ) from None
    try:
        generated_at, counts, jobs = _parse_status_snapshot(json.loads(raw))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        _LOG.warning("ops_status: bản trạng thái Dispatcher không hợp lệ")
        raise DispatcherStatusError(
            _STATUS_SNAPSHOT_INVALID,
            "The Ops status snapshot is invalid; wait for Ops to update it",
        ) from None

    age = max(0.0, now - generated_at)
    if age > STATUS_SNAPSHOT_MAX_AGE_SECONDS:
        minutes = int(age // 60)
        _LOG.warning(
            "ops_status: bản trạng thái Dispatcher cũ %s phút; có thể Ops đang dừng",
            minutes,
        )
        return _status_payload(
            ok=False,
            present=True,
            stale=True,
            generated_at=generated_at,
            age_seconds=age,
            counts=counts,
            jobs=jobs,
            code=_STATUS_SNAPSHOT_STALE,
            error=(
                f"Ops has not updated its status for {minutes} minutes;"
                " Ops may be stopped"
            ),
        )
    return _status_payload(
        ok=True,
        present=True,
        stale=False,
        generated_at=generated_at,
        age_seconds=age,
        counts=counts,
        jobs=jobs,
    )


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
    intake_path = (
        _env_text(env, INTAKE_DB_ENV) or kanban_intake.DEFAULT_STATE_DB
    )

    # Sổ intake chỉ là phần phụ: DB hỏng hay không đọc được không được làm mất cả
    # trạng thái Dispatcher/duyệt mà báo cáo sáng và Hermes cần.
    conn = None
    try:
        conn = open_readonly(intake_path)
        intake_status = _read_intake(conn)
    except sqlite3.Error:
        intake_status = _read_intake(None)
        intake_status["present"] = True
        intake_status["error"] = "unreadable"
    finally:
        if conn is not None:
            conn.close()

    conn = open_readonly(dispatcher_path)
    try:
        dispatcher_status = _read_dispatcher(conn, now, max_attempts)
        _attach_intake_dispatcher_states(intake_status, conn)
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
            queue_statuses[name] = _read_queue(conn, now)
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
        "intake": intake_status,
        "approvals": approval_status,
        "queues": queue_statuses,
    }


# ---------------------------------------------------------------------- dòng thời gian


def _read_timeline_job(
    conn: sqlite3.Connection | None, content_id: str
) -> dict[str, Any]:
    """Job hiện tại và sự kiện bước của nó; bảng sự kiện thiếu thì coi như rỗng."""
    result: dict[str, Any] = {
        "present": False,
        "state": None,
        "card_number": None,
        "created_at": None,
        "updated_at": None,
        "script_request": None,
        "package_request": None,
        "events": [],
    }
    if conn is None:
        return result
    if not _require_columns(conn, "dispatcher_jobs", _TIMELINE_JOB_COLUMNS):
        return result

    row = conn.execute(
        "SELECT content_id, card_number, state, script_request, package_request,"
        " created_at, updated_at FROM dispatcher_jobs WHERE content_id = ?",
        (content_id,),
    ).fetchone()
    if row is None:
        return result
    result.update(
        present=True,
        state=str(row["state"]),
        card_number=int(row["card_number"]),
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        script_request=row["script_request"],
        package_request=row["package_request"],
    )

    if not _require_columns(conn, "job_events", _TIMELINE_EVENT_COLUMNS):
        return result
    rows = conn.execute(
        "SELECT at, from_state, to_state, note FROM job_events"
        " WHERE content_id = ? ORDER BY id",
        (content_id,),
    ).fetchall()
    result["events"] = [
        {
            "at": float(event["at"]),
            "from_state": event["from_state"],
            "to_state": str(event["to_state"]),
            "note": _clean_error(event["note"]),
        }
        for event in rows
    ]
    return result


def _read_timeline_approvals(
    conn: sqlite3.Connection | None,
    content_id: str,
    script_request: str | None,
    package_request: str | None,
) -> list[dict[str, Any]]:
    """Hai lần chờ duyệt (script, package): yêu cầu ghim trên job, không có thì mới nhất.

    Thời gian chờ là ``created_at → decided_at`` của đúng yêu cầu đó. Yêu cầu còn
    ``pending``/``expired`` không có ``decided_at`` nên thời gian là ``None``.
    """
    rows: list[sqlite3.Row] = []
    if conn is not None and _require_columns(
        conn, "approval_requests", _TIMELINE_APPROVAL_COLUMNS
    ):
        rows = conn.execute(
            "SELECT short_id, kind, state, created_at, decided_at"
            " FROM approval_requests WHERE content_id = ?"
            " ORDER BY created_at, rowid",
            (content_id,),
        ).fetchall()

    waits: list[dict[str, Any]] = []
    for kind, pinned in (
        (approvals.KIND_SCRIPT, script_request),
        (approvals.KIND_PACKAGE, package_request),
    ):
        chosen = None
        if isinstance(pinned, str) and pinned:
            chosen = next(
                (
                    row
                    for row in rows
                    if row["short_id"] == pinned and row["kind"] == kind
                ),
                None,
            )
        if chosen is None:
            same_kind = [row for row in rows if row["kind"] == kind]
            chosen = same_kind[-1] if same_kind else None
        created_at = None if chosen is None else float(chosen["created_at"])
        decided_at = None
        if chosen is not None and chosen["decided_at"] is not None:
            decided_at = float(chosen["decided_at"])
        waits.append(
            {
                "kind": kind,
                "label": APPROVAL_WAIT_LABEL,
                "short_id": None if chosen is None else str(chosen["short_id"]),
                "state": None if chosen is None else str(chosen["state"]),
                "created_at": created_at,
                "decided_at": decided_at,
                "duration_seconds": (
                    None
                    if created_at is None or decided_at is None
                    else max(0.0, decided_at - created_at)
                ),
            }
        )
    return waits


def _read_timeline_publishes(
    conn: sqlite3.Connection | None, content_id: str, queue: str
) -> list[dict[str, Any]]:
    """Job đăng của nội dung trong một hàng đợi, kèm thời gian đăng khi đã ``sent``."""
    if conn is None or not _require_columns(
        conn, "jobs", _TIMELINE_QUEUE_COLUMNS
    ):
        return []
    rows = conn.execute(
        "SELECT account, state, run_at, updated_at, remote_id FROM jobs"
        " WHERE content_id = ? ORDER BY account",
        (content_id,),
    ).fetchall()
    publishes: list[dict[str, Any]] = []
    for row in rows:
        state = str(row["state"])
        run_at = float(row["run_at"])
        sent_at = float(row["updated_at"]) if state == "sent" else None
        publishes.append(
            {
                "queue": queue,
                "account": str(row["account"]),
                "state": state,
                "run_at": run_at,
                "sent_at": sent_at,
                "duration_seconds": (
                    None if sent_at is None else max(0.0, sent_at - run_at)
                ),
                "remote_id": _clean_error(row["remote_id"]),
            }
        )
    return publishes


def _timeline_steps(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mỗi bước là một chuyển trạng thái, từ lúc vào trạng thái trước đến lúc chuyển.

    Chỉ sự kiện tạo job (``from_state`` là ``None``) mới là mốc bắt đầu: bước
    ``new → text_done`` tính từ mốc tạo job, nên thời gian viết kịch bản không bị
    thiếu một nhịp. Job đã chạy trước khi có ``job_events`` (hoặc do Ops cũ tạo
    trong lúc deploy) không có sự kiện tạo, nên chuyển tiếp đầu tiên vẫn là một
    bước nhưng mốc bắt đầu không rõ. Sự kiện không nối tiếp trạng thái trước cũng
    vậy: không lấy mốc của sự kiện trước làm mốc bắt đầu để người đọc không chép
    nhầm. Trạng thái cuối chưa có chuyển tiếp thì không có bước; thời gian chờ sau
    đó (nếu có) nằm ở mục đăng và tổng.
    """
    steps: list[dict[str, Any]] = []
    start_index = 1
    if events and events[0]["from_state"] is not None:
        first = events[0]
        steps.append(
            {
                "from_state": first["from_state"],
                "to_state": first["to_state"],
                "start_at": None,
                "end_at": float(first["at"]),
                "duration_seconds": None,
                "code": None,
                "note": first["note"],
            }
        )
    for index in range(start_index, len(events)):
        event = events[index]
        previous = events[index - 1]
        contiguous = previous["to_state"] == event["from_state"]
        end_at = float(event["at"])
        steps.append(
            {
                "from_state": event["from_state"],
                "to_state": event["to_state"],
                "start_at": float(previous["at"]) if contiguous else None,
                "end_at": end_at,
                "duration_seconds": (
                    max(0.0, end_at - float(previous["at"]))
                    if contiguous
                    else None
                ),
                "code": (
                    _TIMELINE_STEP_CODES.get(
                        (event["from_state"], event["to_state"])
                    )
                    if contiguous
                    else None
                ),
                "note": event["note"],
            }
        )
    return steps


def _timeline_codes(
    steps: list[dict[str, Any]],
    waits: list[dict[str, Any]],
    publishes: list[dict[str, Any]],
) -> dict[str, float | None]:
    """Tổng theo mã bước của ``nhat-ky-thoi-gian.md``; ``None`` khi chưa có số liệu."""
    codes: dict[str, float | None] = {code: None for code in _TIMELINE_CODES}
    for step in steps:
        code = step["code"]
        if code is None or step["duration_seconds"] is None:
            continue
        codes[code] = (codes[code] or 0.0) + step["duration_seconds"]

    waits_total = [
        wait["duration_seconds"]
        for wait in waits
        if wait["duration_seconds"] is not None
    ]
    if waits_total:
        codes["duyet-sua"] = sum(waits_total)

    sent_total = [
        publish["duration_seconds"]
        for publish in publishes
        if publish["state"] == "sent" and publish["duration_seconds"] is not None
    ]
    if sent_total:
        codes["dang"] = sum(sent_total)
    return codes


def _timeline_total(
    events: list[dict[str, Any]],
    waits: list[dict[str, Any]],
    publishes: list[dict[str, Any]],
) -> tuple[float | None, float | None, float | None]:
    """Tổng thời gian thực từ sự kiện đầu tiên đến mốc cuối cùng có số liệu."""
    if not events:
        return None, None, None
    # Chỉ tính từ chuỗi sự kiện liền mạch cuối cùng: chỗ đứt (job tạo trước
    # migration hoặc Ops cũ ghi trong lúc deploy) không được cộng vào tổng.
    chain_start = 0
    for index in range(1, len(events)):
        if events[index]["from_state"] != events[index - 1]["to_state"]:
            chain_start = index
    start = float(events[chain_start]["at"])
    end = max(float(event["at"]) for event in events)
    for wait in waits:
        if wait["decided_at"] is not None:
            end = max(end, float(wait["decided_at"]))
    for publish in publishes:
        if publish["sent_at"] is not None:
            end = max(end, float(publish["sent_at"]))
    return max(0.0, end - start), start, end


def collect_timeline(
    env: Mapping[str, str], content_id: str, now: float
) -> dict[str, Any]:
    """Đọc dòng thời gian một video; DB/bảng thiếu là ``chưa có số liệu``, không lỗi."""
    now = _require_epoch("now", now)
    if not isinstance(content_id, str) or not content_id.strip():
        raise ValueError("content_id phải là chuỗi không rỗng")
    content_id = content_id.strip()
    tz_name = _env_text(env, TIMEZONE_ENV) or DEFAULT_TIMEZONE
    _timezone(tz_name)
    queues = configured_queues(env)

    dispatcher_path = (
        _env_text(env, DISPATCHER_DB_ENV) or dispatcher.DEFAULT_STATE_DB
    )
    approval_path = _env_text(env, APPROVAL_DB_ENV) or approvals.DEFAULT_STATE_DB

    conn = open_readonly(dispatcher_path)
    try:
        job = _read_timeline_job(conn, content_id)
    finally:
        if conn is not None:
            conn.close()

    conn = open_readonly(approval_path)
    try:
        waits = _read_timeline_approvals(
            conn,
            content_id,
            job["script_request"],
            job["package_request"],
        )
    finally:
        if conn is not None:
            conn.close()

    publishes: list[dict[str, Any]] = []
    for name in sorted(queues):
        conn = open_readonly(queues[name])
        try:
            publishes.extend(
                _read_timeline_publishes(conn, content_id, name)
            )
        finally:
            if conn is not None:
                conn.close()

    steps = _timeline_steps(job["events"])
    total, total_start, total_end = _timeline_total(job["events"], waits, publishes)
    return {
        "version": TIMELINE_FORMAT_VERSION,
        "content_id": content_id,
        "generated_at": now,
        "timezone": tz_name,
        "present": job["present"],
        "state": job["state"],
        "card_number": job["card_number"],
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
        "steps": steps,
        "approval_waits": waits,
        "publishes": publishes,
        "codes": _timeline_codes(steps, waits, publishes),
        "total_seconds": total,
        "total_start": total_start,
        "total_end": total_end,
    }


def _format_age(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    total = int(seconds)
    days, remainder = divmod(total, 86_400)
    hours, remainder = divmod(remainder, 3_600)
    minutes, secs = divmod(remainder, 60)
    if days:
        return f"{_plural(days, 'day')} {_plural(hours, 'hour')}"
    if hours:
        return f"{_plural(hours, 'hour')} {_plural(minutes, 'minute')}"
    if minutes:
        return _plural(minutes, "minute")
    return _plural(secs, "second")


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _format_time(epoch: float, tz: ZoneInfo) -> str:
    return dt.datetime.fromtimestamp(epoch, tz).strftime("%d/%m/%Y %H:%M")


def _counts_line(counts: Mapping[str, int]) -> str:
    return " · ".join(f"{name}: {value}" for name, value in counts.items())


def _timeline_duration(seconds: float | None) -> str:
    return MISSING_DATA if seconds is None else _format_age(seconds)


def _timeline_start(epoch: float | None, tz: ZoneInfo) -> str:
    return MISSING_DATA if epoch is None else _format_time(epoch, tz)


def format_timeline(timeline: Mapping[str, Any]) -> str:
    """Văn bản dễ dán vào comment "Nhật ký thời gian" của Issue T036."""
    tz = ZoneInfo(str(timeline["timezone"]))
    lines = [
        f"Timeline {timeline['content_id']} —"
        f" {_format_time(float(timeline['generated_at']), tz)}"
        f" ({timeline['timezone']})"
    ]
    if timeline["present"]:
        parts = [f"state: {timeline['state']}"]
        if timeline["card_number"] is not None:
            parts.append(f"card #{timeline['card_number']}")
        if timeline["created_at"] is not None:
            parts.append(
                "job created " + _format_time(float(timeline["created_at"]), tz)
            )
        lines.append(" · ".join(parts))
    else:
        lines.append(f"Dispatcher: {MISSING_DATA}")

    lines.extend(["", "Steps:"])
    if timeline["steps"]:
        for step in timeline["steps"]:
            line = (
                f"- {step['from_state'] or 'job created'} → {step['to_state']}"
                f" · start {_timeline_start(step['start_at'], tz)}"
                f" · {_timeline_duration(step['duration_seconds'])}"
            )
            if step["code"]:
                line += f" · {step['code']}"
            lines.append(line)
    else:
        lines.append(f"- {MISSING_DATA}")

    lines.extend(["", "Approval waits:"])
    for wait in timeline["approval_waits"]:
        if wait["short_id"] is None:
            lines.append(f"- {wait['label']} · {wait['kind']}: {MISSING_DATA}")
            continue
        line = (
            f"- {wait['label']} · {wait['kind']} ({wait['short_id']}):"
            f" sent {_format_time(float(wait['created_at']), tz)}"
        )
        if wait["decided_at"] is not None:
            line += (
                f" → approved {_format_time(float(wait['decided_at']), tz)}"
                f" · {_timeline_duration(wait['duration_seconds'])}"
            )
        else:
            line += f" · {MISSING_DATA}"
        if wait["state"]:
            line += f" · {wait['state']}"
        lines.append(line)

    lines.extend(["", "Publishing:"])
    if timeline["publishes"]:
        for publish in timeline["publishes"]:
            line = f"- {publish['queue']} · {publish['account']}:"
            if publish["sent_at"] is not None:
                line += (
                    f" published {_format_time(float(publish['sent_at']), tz)}"
                    f" · {_timeline_duration(publish['duration_seconds'])}"
                )
                if publish["remote_id"]:
                    line += f" · {publish['remote_id']}"
            else:
                line += f" {publish['state']} · {MISSING_DATA}"
            lines.append(line)
    else:
        lines.append(f"- {MISSING_DATA}")

    lines.extend(["", "Time log:"])
    for code, seconds in timeline["codes"].items():
        lines.append(f"- {code}: {_timeline_duration(seconds)}")
    lines.append(f"Total: {_timeline_duration(timeline['total_seconds'])}")
    return "\n".join(lines)


def _format_intake_block(data: Mapping[str, Any], tz: ZoneInfo) -> list[str]:
    """Khối ngắn "Board cards" của sổ nhận thẻ Kanban, nhãn tiếng Anh."""
    if not data.get("present"):
        return [f"Board cards (Kanban intake, {INTAKE_DB_ENV}): none yet"]
    if data.get("error"):
        return [
            f"Board cards (Kanban intake, {INTAKE_DB_ENV}):"
            " ❌ cannot read the ledger"
        ]
    counts = data.get("counts") or {}
    lines = [
        f"Board cards (Kanban intake, {INTAKE_DB_ENV}):"
        f" {_plural(int(data.get('total', 0)), 'card')}",
        "  By state: "
        + _counts_line(
            {
                label: int(counts.get(state, 0))
                for state, label in _INTAKE_STATE_LABELS.items()
            }
        ),
    ]
    recent = data.get("recent") or []
    if recent:
        lines.append("  Latest:")
        for record in recent:
            lines.append(
                "  - "
                + " · ".join(
                    (
                        str(record["task_id"]),
                        f"Issue #{record['issue_number']}",
                        str(record["content_id"] or "no content_id"),
                        str(record["state"]),
                        "created at " + _format_time(float(record["created_at"]), tz),
                        "updated at "
                        + _format_time(float(record["updated_at"]), tz),
                    )
                )
            )
    else:
        lines.append("  No cards yet.")

    for record in data.get("cancelled") or []:
        state = record.get("dispatcher_state") or "no job"
        lines.append(
            f"  Cancelled: {record['task_id']} · {record['content_id']}"
            f" · Dispatcher: {state}"
        )

    duplicates = data.get("duplicates") or {}
    duplicate_lines = [
        f"  Duplicate issue #{item['issue_number']}: "
        + ", ".join(str(task_id) for task_id in item["task_ids"])
        for item in duplicates.get("issue_numbers") or []
    ]
    duplicate_lines.extend(
        f"  Duplicate content_id {item['content_id']}: "
        + ", ".join(str(task_id) for task_id in item["task_ids"])
        for item in duplicates.get("content_ids") or []
    )
    lines.extend(duplicate_lines or ["  Duplicate issue/content_id: none"])
    return lines


def format_human(status: Mapping[str, Any]) -> str:
    tz = ZoneInfo(str(status["timezone"]))
    lines = [
        f"Ops status — {_format_time(float(status['generated_at']), tz)}"
        f" ({status['timezone']})",
        "",
    ]

    data = status["dispatcher"]
    if not data["present"]:
        lines.append(f"Dispatcher ({DISPATCHER_DB_ENV}): none yet")
    else:
        total = sum(int(value) for value in data["counts"].values())
        lines.append(
            f"Dispatcher ({DISPATCHER_DB_ENV}): {_plural(total, 'job')}"
        )
        lines.append("  By state: " + _counts_line(data["counts"]))
        if data["jobs"]:
            for job in data["jobs"]:
                parts = [
                    str(job["content_id"]),
                    f"card #{job['card_number']}",
                    str(job["state"]),
                    _format_age(job["age_seconds"]),
                ]
                if job["last_error"]:
                    parts.append(f"error: {job['last_error']}")
                if job["stopped"]:
                    parts.append(
                        f"stopped after {_plural(job['step_attempts'], 'attempt')}"
                    )
                lines.append("  - " + " · ".join(parts))
        else:
            lines.append("  No running or failed jobs.")

    lines.append("")
    data = status["approvals"]
    if not data["present"]:
        lines.append(f"Approvals ({APPROVAL_DB_ENV}): none yet")
    else:
        pending = data["pending"]
        if pending:
            lines.append(
                f"Approvals ({APPROVAL_DB_ENV}):"
                f" {_plural(len(pending), 'pending request')}"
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
            lines.append(f"Approvals ({APPROVAL_DB_ENV}): no pending requests")
        lines.append(
            f"  Expired: {data['expired']} (total)"
            f" · decided today: {data['decided_today']}"
        )
        delegation = data.get("delegation") or {}
        if (
            isinstance(delegation, Mapping)
            and delegation.get("present")
            and delegation.get("last")
        ):
            active = delegation.get("active")
            if isinstance(active, Mapping):
                videos = delegation.get("videos_today", 0)
                scripts = delegation.get("scripts_today", 0)
                lines.append(
                    "  Auto-approval delegation: until "
                    + _format_time(float(active["expires_at"]), tz)
                    + " · up to "
                    + _plural(int(active["max_videos_per_day"]), "video")
                    + "/day"
                    + f" · today: {_plural(videos, 'video')},"
                    f" {_plural(scripts, 'script')}"
                )
            else:
                lines.append("  Auto-approval delegation: off")

    lines.append("")
    lines.append("Publish queues:")
    for name, queue in status["queues"].items():
        if not queue["present"]:
            lines.append(f"- {name}: none yet")
            continue
        state = "paused" if queue["paused"] else "running normally"
        lines.append(f"- {name}: {state} · {_counts_line(queue['counts'])}")
        for job in queue["failed"]:
            parts = [
                f"error: {job['content_id']}",
                str(job["account"]),
                _plural(job["attempts"], "attempt"),
            ]
            if job["next_attempt_at"] is not None:
                parts.append(
                    "next attempt: "
                    + _format_time(float(job["next_attempt_at"]), tz)
                )
            if job["last_error"]:
                parts.append(str(job["last_error"]))
            lines.append("  - " + " · ".join(parts))
        scheduled = queue.get("scheduled")
        if isinstance(scheduled, Mapping):
            upcoming = scheduled.get("upcoming") or []
            if upcoming:
                lines.append(
                    f"  Scheduled: {_plural(len(upcoming), 'video')}"
                )
                for item in upcoming:
                    lines.append(
                        "  - "
                        + " · ".join(
                            (
                                str(item["content_id"]),
                                str(item["account"]),
                                "goes live "
                                + _format_time(float(item["publish_at"]), tz),
                                str(item["state"]),
                            )
                        )
                    )
            else:
                lines.append("  Scheduled: no videos")
            cancellations = scheduled.get("cancellations") or []
            if cancellations:
                lines.append(
                    "  Scheduled cancellations (7 days):"
                    f" {len(cancellations)}"
                )
                for item in cancellations:
                    outcome = str(item["outcome"])
                    lines.append(
                        "  - "
                        + " · ".join(
                            (
                                str(item["content_id"]),
                                "cancelled "
                                + _format_time(float(item["cancelled_at"]), tz),
                                "reason: " + str(item["reason"]),
                                "outcome: "
                                + _SCHEDULED_OUTCOME_LABELS.get(outcome, outcome),
                            )
                        )
                    )
            else:
                lines.append("  Scheduled cancellations (7 days): none")

    lines.append("")
    lines.extend(_format_intake_block(status.get("intake") or {}, tz))

    if status["failing"]:
        lines.extend(
            [
                "",
                "There are failed jobs or jobs stopped after the maximum"
                " attempts (exit code 1).",
            ]
        )
    return "\n".join(lines)


def _parse_args(
    args: list[str], out: Any, err: Any
) -> tuple[str, str | None, bool] | None:
    """Trả ``(chế độ, content_id, --json)``; ``None`` khi đã in lỗi/trợ giúp."""
    if args and args[0] == "timeline":
        rest = args[1:]
        if any(arg in ("-h", "--help") for arg in rest):
            print(USAGE, file=out)
            return "help", None, False
        positional = [arg for arg in rest if not arg.startswith("-")]
        flags = [arg for arg in rest if arg.startswith("-")]
        if len(positional) != 1 or any(flag != "--json" for flag in flags):
            print(USAGE, file=err)
            return None
        return "timeline", positional[0], "--json" in flags

    as_json = False
    for arg in args:
        if arg == "--json":
            as_json = True
        elif arg in ("-h", "--help"):
            print(USAGE, file=out)
            return "help", None, False
        else:
            print(USAGE, file=err)
            return None
    return "status", None, as_json


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.time,
    stdout: Any = None,
    stderr: Any = None,
) -> int:
    """In trạng thái hoặc dòng thời gian; trả 0 bình thường, 1 có job lỗi, 2 lỗi cấu hình.

    ``timeline`` luôn trả 0 khi đọc được DB, kể cả job cũ chưa có ``job_events``:
    phần thiếu hiện ``chưa có số liệu``.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    parsed = _parse_args(args, out, err)
    if parsed is None:
        return 2
    mode, content_id, as_json = parsed
    if mode == "help":
        return 0

    environment = dict(os.environ) if env is None else env
    try:
        if mode == "timeline":
            assert content_id is not None
            timeline = collect_timeline(
                environment, content_id, float(clock())
            )
        else:
            status = collect_status(environment, float(clock()))
    except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
        label = "dòng thời gian" if mode == "timeline" else "trạng thái Ops"
        print(f"Không đọc được {label}: {exc}", file=err)
        return 2

    if mode == "timeline":
        if as_json:
            print(json.dumps(timeline, ensure_ascii=False, indent=2), file=out)
        else:
            print(format_timeline(timeline), file=out)
        return 0

    if as_json:
        print(json.dumps(status, ensure_ascii=False, indent=2), file=out)
    else:
        print(format_human(status), file=out)
    return 1 if status["failing"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
