"""Báo cáo sáng và báo cáo tuần của Ops (việc định kỳ bằng code, không dùng LLM).

Chỉ dùng thư viện chuẩn. Mô-đun này **không** đọc tệp key và không giữ token: nơi gọi
truyền hàm ``send(text)`` (client Telegram thật nằm ở ``telegram_channel.TelegramSender``)
và nguồn số liệu (các hàng đợi ``OpsQueue``). Ở đây không có client mạng; biến môi trường
chỉ được đọc trong hàm thuần ``report_settings_from_env`` và CLI xem trước ``main``.

Định dạng số liệu đầu ra là dict JSON-able, version 1; hợp đồng được mô tả trong
``services/ops/README.md`` (mục "Báo cáo sáng và báo cáo tuần"). T023 (Analyst) đọc
đúng định dạng này. Phần ``pipeline`` tuỳ chọn đọc trạng thái Dispatcher/duyệt/hàng đợi
qua ``ops_status.collect_status`` (chỉ đọc) và tự bỏ qua khi thiếu DB hoặc đặt
``REPORT_PIPELINE_ENABLED=0``. Phần ``dev_progress`` (chỉ báo cáo sáng) đọc tiến độ
``tasks/*.md`` qua ``dev_progress`` (chỉ đọc, không gọi LLM). Phần ``bottleneck`` (chỉ
báo cáo tuần) tính trung vị/p90 từng bước, lần thử lại, lỗi hay gặp và thời gian chờ
duyệt từ ``job_events`` của Dispatcher và DB duyệt (chỉ đọc, không gọi LLM); hàm
``bottleneck_section_from_env`` trả cùng số liệu dưới dạng dict để phase sau ghi vào
volume trạng thái.

Tham chiếu: ``docs/design-phong-marketing-ai.md`` mục 4.1 (topic ``#báo-cáo``),
mục 4.4 (việc định kỳ do Dispatcher chạy bằng code) và mục 9 Phase 4.

Ví dụ::

    settings = report_settings_from_env(os.environ)
    state = ReportStateStore(settings.state_db)
    runner = ReportRunner(settings, state, send=telegram_send, source=jobs_by_platform)
    runner.tick(time.time())

Xem trước báo cáo mà không gửi Telegram (không cần token, không ghi mốc)::

    python3 -m reports morning
    python3 -m reports weekly

Lệnh xem trước chỉ đọc ``REPORT_TIMEZONE``, ``OPS_REPORT_QUEUES``, ``REPORT_TASKS_DIR``
và các đường dẫn DB của phần đường ống (``DISPATCHER_STATE_DB``/``APPROVAL_STATE_DB``);
mọi tệp mở ở chế độ chỉ đọc và không có đường gửi Telegram.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import math
import os
import re
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import approvals
import dispatcher
import ops_status
import telegram_topics
from dev_progress import dev_progress_section_from_env
from dispatcher import _sanitize_error_detail, _write_json_atomic
from ops_queue import Job, PermanentError, State, TransientError, parse_queue_map

REPORT_FORMAT_VERSION = 1
MORNING_WINDOW_SECONDS = 24 * 3_600
WEEKLY_WINDOW_SECONDS = 7 * 24 * 3_600
DEFAULT_TIMEZONE = "Asia/Saigon"
DEFAULT_STATE_DB = "/data/ops-reports.db"
DEFAULT_QUEUES = "ops=/data/ops.db"
MAX_MESSAGE_LENGTH = 4_096
MAX_ANALYST_LINES = 24
MAX_ANALYST_LINE_CHARS = 400
PIPELINE_ENABLED_ENV = "REPORT_PIPELINE_ENABLED"
MAX_PIPELINE_ITEMS = 5
MAX_PIPELINE_ERROR_CHARS = 160
MAX_PIPELINE_TEXT_CHARS = 80
MAX_DEV_ITEMS = 5
MAX_DEV_TITLE_CHARS = 64
BOTTLENECK_FORMAT_VERSION = 1
BOTTLENECK_ENABLED_ENV = "REPORT_BOTTLENECK_ENABLED"
BOTTLENECK_FILE_ENV = "KANBAN_BOTTLENECK_FILE"
DEFAULT_BOTTLENECK_FILE = "/ops-status/kanban-bottleneck.json"
BOTTLENECK_MIN_WRITE_INTERVAL_SECONDS = 900.0
# Analyst thu checkpoint đến hạn mỗi giờ (mốc 24h/72h/7d/28d sát thời điểm, ít request).
ANALYST_COLLECT_INTERVAL_SECONDS = 3_600.0
MAX_ANALYST_COLLECT_LOG_CHARS = 300
BOTTLENECK_WINDOW_DAYS = 7
MAX_BOTTLENECK_STEPS = 3
MAX_BOTTLENECK_ERRORS = 3
MAX_BOTTLENECK_ERROR_CHARS = 160
MAX_BOTTLENECK_LINES = 14
_BOTTLENECK_CREATE_NOTE = "tạo job"
DEFAULT_BACKOFF_BASE_SECONDS = 30.0
DEFAULT_BACKOFF_MAX_SECONDS = 900.0

_COUNTER_KEYS = ("sent", "failed", "waiting", "in_flight", "cancelled")
_PIPELINE_OFF_VALUES = frozenset({"0", "false", "no", "off"})

_WEEKDAY_NAMES = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class ReportKind(str, Enum):
    """Loại báo cáo định kỳ."""

    MORNING = "morning"
    WEEKLY = "weekly"

    @property
    def window_seconds(self) -> int:
        return (
            MORNING_WINDOW_SECONDS
            if self is ReportKind.MORNING
            else WEEKLY_WINDOW_SECONDS
        )

    @property
    def title(self) -> str:
        return (
            "Ops morning report" if self is ReportKind.MORNING else "Ops weekly report"
        )

    @property
    def window_label(self) -> str:
        return "24 hours" if self is ReportKind.MORNING else "7 days"


# --------------------------------------------------------------------- tổng hợp


def aggregate(
    jobs_by_platform: Mapping[str, Iterable[Job]],
    now: float,
    window_seconds: float,
) -> dict[str, Any]:
    """Tổng hợp job của từng nền tảng trong cửa sổ ``window_seconds`` tính đến ``now``.

    ``sent``/``failed``/``cancelled`` đếm job có lần chuyển trạng thái gần nhất
    (``Job.updated_at``) nằm trong cửa sổ. ``waiting`` (``queued``) và ``in_flight``
    (``sending``) là ảnh chụp hiện tại, không phụ thuộc cửa sổ. Kết quả sắp xếp theo
    tên nền tảng rồi tên tài khoản để ổn định giữa các lần chạy.
    """
    now_value = _require_epoch("now", now)
    window = _require_positive("window_seconds", window_seconds)
    if not isinstance(jobs_by_platform, Mapping):
        raise TypeError("jobs_by_platform phải là mapping nền tảng -> danh sách Job")
    window_start = now_value - window

    totals = _empty_counts()
    platforms: dict[str, Any] = {}
    for platform in sorted(jobs_by_platform):
        if not isinstance(platform, str) or not platform.strip():
            raise ValueError("tên nền tảng phải là chuỗi không rỗng")
        raw_jobs = jobs_by_platform[platform]
        if isinstance(raw_jobs, (str, bytes)):
            raise TypeError(f"jobs của nền tảng {platform!r} phải là danh sách Job")
        try:
            jobs = list(raw_jobs)
        except TypeError as exc:
            raise TypeError(
                f"jobs của nền tảng {platform!r} phải là danh sách Job"
            ) from exc

        counts = _empty_counts()
        accounts: dict[str, dict[str, int]] = {}
        for job in jobs:
            if not isinstance(job, Job):
                raise TypeError(f"phần tử của nền tảng {platform!r} phải là Job")
            if not isinstance(job.account, str) or not job.account.strip():
                raise ValueError("account của job phải là chuỗi không rỗng")
            account_counts = accounts.setdefault(job.account, _empty_counts())
            bucket = _state_bucket(job.state)
            if bucket in ("sent", "failed", "cancelled"):
                if window_start <= job.updated_at <= now_value:
                    counts[bucket] += 1
                    account_counts[bucket] += 1
            else:
                counts[bucket] += 1
                account_counts[bucket] += 1

        for key in _COUNTER_KEYS:
            totals[key] += counts[key]
        platforms[platform] = {
            **counts,
            "accounts": {name: accounts[name] for name in sorted(accounts)},
        }

    return {
        "version": REPORT_FORMAT_VERSION,
        "window": {
            "seconds": int(window),
            "from": window_start,
            "to": now_value,
        },
        "totals": totals,
        "platforms": platforms,
    }


def build_report(
    kind: ReportKind,
    jobs_by_platform: Mapping[str, Iterable[Job]],
    now: float,
    *,
    timezone: str = DEFAULT_TIMEZONE,
    analyst: Mapping[str, Any] | None = None,
    pipeline: Mapping[str, Any] | None = None,
    dev_progress: Mapping[str, Any] | None = None,
    bottleneck: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Dựng dict số liệu version 1 cho một loại báo cáo.

    ``analyst`` là phần tuỳ chọn do T023 cung cấp (số liệu tuần + đề xuất),
    ``pipeline`` là phần tuỳ chọn đọc từ ``ops_status.collect_status``,
    ``dev_progress`` là phần "Việc dev" đọc từ ``tasks/*.md`` (chỉ báo cáo sáng) và
    ``bottleneck`` là phần "Nút thắt" đọc từ DB Dispatcher/duyệt (chỉ báo cáo tuần).
    Chỉ thêm các trường này khi có, nên báo cáo không bật các phần đó giữ nguyên định
    dạng cũ.
    """
    if not isinstance(kind, ReportKind):
        raise TypeError("kind phải là ReportKind")
    _require_timezone(timezone)
    report = aggregate(jobs_by_platform, now, kind.window_seconds)
    result = {
        "version": REPORT_FORMAT_VERSION,
        "kind": kind.value,
        "generated_at": report["window"]["to"],
        "timezone": timezone,
        "window": report["window"],
        "totals": report["totals"],
        "platforms": report["platforms"],
    }
    if analyst is not None:
        if not isinstance(analyst, Mapping):
            raise TypeError("analyst phải là mapping hoặc None")
        result["analyst"] = dict(analyst)
    if pipeline is not None:
        if not isinstance(pipeline, Mapping):
            raise TypeError("pipeline phải là mapping hoặc None")
        result["pipeline"] = dict(pipeline)
    if dev_progress is not None:
        if not isinstance(dev_progress, Mapping):
            raise TypeError("dev_progress phải là mapping hoặc None")
        result["dev_progress"] = dict(dev_progress)
    if bottleneck is not None and kind is ReportKind.WEEKLY:
        if not isinstance(bottleneck, Mapping):
            raise TypeError("bottleneck phải là mapping hoặc None")
        result["bottleneck"] = dict(bottleneck)
    return result


def build_pipeline_section(status: Mapping[str, Any]) -> dict[str, Any] | None:
    """Chuyển kết quả ``ops_status.collect_status`` thành phần đường ống gọn.

    Chỉ giữ các trường cần cho tin nhắn và bỏ mọi đường dẫn. Trả ``None`` khi cả DB
    Dispatcher và DB duyệt đều chưa có, để báo cáo giữ nguyên định dạng cũ.
    """
    if not isinstance(status, Mapping):
        raise TypeError("status phải là mapping")
    dispatcher_status = status.get("dispatcher")
    approvals_status = status.get("approvals")
    queues_status = status.get("queues")
    for label, value in (
        ("dispatcher", dispatcher_status),
        ("approvals", approvals_status),
        ("queues", queues_status),
    ):
        if not isinstance(value, Mapping):
            raise ValueError(f"status.{label} phải là mapping")
    if not bool(dispatcher_status.get("present")) and not bool(
        approvals_status.get("present")
    ):
        return None

    raw_counts = dispatcher_status.get("counts") or {}
    if not isinstance(raw_counts, Mapping):
        raise ValueError("status.dispatcher.counts phải là mapping")
    counts = {
        _pipeline_text(name, MAX_PIPELINE_TEXT_CHARS): _pipeline_int(value)
        for name, value in raw_counts.items()
    }

    failing: list[dict[str, Any]] = []
    raw_jobs = dispatcher_status.get("jobs") or []
    if not isinstance(raw_jobs, (list, tuple)):
        raise ValueError("status.dispatcher.jobs phải là danh sách")
    for item in raw_jobs:
        if not isinstance(item, Mapping):
            continue
        error = _pipeline_error(item.get("last_error"))
        stopped = bool(item.get("stopped"))
        if error is None and not stopped:
            continue
        failing.append(
            {
                "content_id": _pipeline_text(
                    item.get("content_id"), MAX_PIPELINE_TEXT_CHARS
                ),
                "card_number": _pipeline_int(item.get("card_number")),
                "state": _pipeline_text(item.get("state"), 40),
                "step_attempts": _pipeline_int(item.get("step_attempts")),
                "stopped": stopped,
                "error": error,
            }
        )

    pending: list[dict[str, Any]] = []
    raw_pending = approvals_status.get("pending") or []
    if not isinstance(raw_pending, (list, tuple)):
        raise ValueError("status.approvals.pending phải là danh sách")
    for item in raw_pending:
        if not isinstance(item, Mapping):
            continue
        pending.append(
            {
                "kind": _pipeline_text(item.get("kind"), 40),
                "content_id": _pipeline_text(
                    item.get("content_id"), MAX_PIPELINE_TEXT_CHARS
                ),
                "age_seconds": _pipeline_age(item.get("age_seconds")),
            }
        )

    failed: list[dict[str, Any]] = []
    for platform in sorted(queues_status):
        queue = queues_status[platform]
        if not isinstance(queue, Mapping):
            continue
        raw_failed = queue.get("failed") or []
        if not isinstance(raw_failed, (list, tuple)):
            raise ValueError("status.queues.failed phải là danh sách")
        for item in raw_failed:
            if not isinstance(item, Mapping):
                continue
            failed.append(
                {
                    "platform": _pipeline_text(platform, 40),
                    "content_id": _pipeline_text(
                        item.get("content_id"), MAX_PIPELINE_TEXT_CHARS
                    ),
                    "account": _pipeline_text(item.get("account"), 40),
                    "attempts": _pipeline_int(item.get("attempts")),
                    "error": _pipeline_error(item.get("last_error")),
                }
            )

    section = {
        "counts": counts,
        "failing": failing,
        "pending_approvals": pending,
        "failed_jobs": failed,
    }
    delegation = _pipeline_delegation(approvals_status.get("delegation"))
    if delegation is not None:
        section["delegation"] = delegation
    return section


def _pipeline_delegation(value: object) -> dict[str, Any] | None:
    """Phần ủy quyền tự duyệt gọn cho báo cáo; ``None`` khi chưa từng dùng."""
    if not isinstance(value, Mapping) or not value.get("present"):
        return None
    last = value.get("last")
    active = value.get("active")
    videos = _pipeline_int(value.get("videos_today"))
    scripts = _pipeline_int(value.get("scripts_today"))
    if not isinstance(active, Mapping) and not isinstance(last, Mapping):
        return None
    if not isinstance(active, Mapping) and not videos and not scripts:
        return None
    result: dict[str, Any] = {
        "active": isinstance(active, Mapping),
        "max_videos_per_day": 0,
        "videos_today": videos,
        "scripts_today": scripts,
        "last_reason": None,
    }
    if isinstance(active, Mapping):
        result["expires_at"] = _pipeline_age_or_time(active.get("expires_at"))
        result["max_videos_per_day"] = _pipeline_int(
            active.get("max_videos_per_day")
        )
    if isinstance(last, Mapping):
        reason = last.get("revoke_reason")
        if isinstance(reason, str) and reason.strip():
            result["last_reason"] = _pipeline_text(reason, 40)
    return result


def _pipeline_age_or_time(value: object) -> float | None:
    """Mốc epoch hợp lệ để báo cáo; giá trị lạ trả ``None`` thay vì làm hỏng tin."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) and result > 0 else None


def pipeline_section_from_env(
    env: Mapping[str, str], now: float
) -> dict[str, Any] | None:
    """Đọc phần đường ống từ biến môi trường; lỗi/thiếu DB thì bỏ qua an toàn.

    Dùng đúng ``ops_status.collect_status`` (chỉ đọc SQLite) nên không lặp lại truy
    vấn và không bao giờ ghi vào DB của Dispatcher/duyệt/hàng đợi. Không nối thông
    điệp ngoại lệ vào log vì chúng có thể chứa đường dẫn nội bộ.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    if not _pipeline_enabled(env):
        return None
    if not _env_text(env, ops_status.DISPATCHER_DB_ENV) and not _env_text(
        env, ops_status.APPROVAL_DB_ENV
    ):
        logging.getLogger(__name__).debug(
            "Bỏ phần đường ống của báo cáo Ops; chưa cấu hình DB Dispatcher hoặc duyệt"
        )
        return None
    try:
        status = ops_status.collect_status(env, now)
    except Exception:
        logging.getLogger(__name__).debug(
            "Bỏ phần đường ống của báo cáo Ops; không đọc được DB trạng thái"
        )
        return None
    try:
        section = build_pipeline_section(status)
    except (TypeError, ValueError):
        logging.getLogger(__name__).debug(
            "Bỏ phần đường ống của báo cáo Ops; dữ liệu trạng thái không hợp lệ"
        )
        return None
    if section is None:
        logging.getLogger(__name__).debug(
            "Bỏ phần đường ống của báo cáo Ops; chưa có DB Dispatcher hoặc duyệt"
        )
    return section


def build_bottleneck_section(
    events: Iterable[Mapping[str, Any]],
    jobs: Iterable[Mapping[str, Any]],
    approvals_data: Iterable[Mapping[str, Any]],
    now: float,
    *,
    timezone: str = DEFAULT_TIMEZONE,
) -> dict[str, Any] | None:
    """Tính phần "Nút thắt" từ dữ liệu Ops đã đọc; ``None`` khi không có số liệu.

    Cửa sổ là 7 ngày theo lịch địa phương của ``timezone`` tính đến ``now`` (qua DST
    vẫn đúng ngày trên lịch). Đầu vào là các mapping thô:

    - ``events``: ``content_id``, ``at``, ``from_state``, ``to_state`` (``note`` tuỳ chọn)
      từ ``job_events`` của Dispatcher.
    - ``jobs``: ``state``, ``last_error``, ``updated_at``, ``step_attempts``, ``step_key``
      từ ``dispatcher_jobs``; đây là ảnh chụp hiện tại của các job cập nhật trong cửa sổ.
    - ``approvals_data``: ``kind``, ``state``, ``created_at``, ``decided_at`` từ
      ``approval_requests``.

    Thời gian mỗi bước chỉ tính khi cả sự kiện trước và sự kiện chuyển tiếp đều nằm
    trong cửa sổ và nối tiếp trạng thái (``previous.to_state == event.from_state``),
    nên số liệu không bị kéo dài bởi job cũ. ``problem_step`` chọn bước có nhiều lần
    thử nhất từ ``step_attempts``/``step_key`` (lần thử lại cùng trạng thái không ghi
    ``job_events``) cộng số lần chuyển lùi; lỗi lấy từ ảnh chụp ``last_error`` hiện tại.
    Trả dict JSON-able gồm ``steps`` (trung vị và p90 từng cặp ``from_state → to_state``),
    ``problem_step`` (bước nhiều lần thử/lỗi nhất), ``errors`` (tối đa 3 lỗi đã làm sạch),
    ``approval_waits`` (script và package riêng), ``step_counts`` (số video phân biệt qua
    mỗi bước) và ``published`` (số video đã sang ``queued``, tức đã duyệt gói và bàn giao
    đăng, không phải xác nhận đã đăng trên nền tảng).
    """
    now_value = _require_epoch("now", now)
    tz = _require_timezone(timezone)
    window_start = _bottleneck_window_start(now_value, tz)

    by_content: dict[str, list[dict[str, Any]]] = {}
    for order, raw in enumerate(events):
        row = _bottleneck_event(raw)
        if row is not None:
            by_content.setdefault(row["content_id"], []).append(
                {**row, "_order": order}
            )

    step_samples: dict[tuple[str, str], list[float]] = {}
    step_counts: dict[str, set[str]] = {}
    retries: dict[str, int] = {}
    error_counts: dict[str, int] = {}
    messages: dict[str, int] = {}

    for content_id, rows in by_content.items():
        rows.sort(key=lambda row: (row["at"], row["_order"]))
        for index, row in enumerate(rows):
            if not window_start <= row["at"] <= now_value:
                continue
            step_counts.setdefault(row["to_state"], set()).add(content_id)
            if _is_bottleneck_retry(row["from_state"], row["to_state"]):
                assert row["from_state"] is not None
                retries[row["from_state"]] = retries.get(row["from_state"], 0) + 1
            note = row["note"]
            if note and note != _BOTTLENECK_CREATE_NOTE:
                _count_bottleneck_error(messages, note)
            if index == 0:
                continue
            previous = rows[index - 1]
            if previous["to_state"] != row["from_state"]:
                continue
            if not window_start <= previous["at"] <= now_value:
                continue
            step_samples.setdefault(
                (str(row["from_state"]), row["to_state"]), []
            ).append(max(0.0, row["at"] - previous["at"]))

    for raw in jobs:
        row = _bottleneck_job(raw)
        if row is None or not window_start <= row["updated_at"] <= now_value:
            continue
        step = row["step_key"] or row["state"]
        if row["step_attempts"]:
            retries[step] = retries.get(step, 0) + row["step_attempts"]
        if row["last_error"]:
            error_counts[step] = error_counts.get(step, 0) + 1
            _count_bottleneck_error(messages, row["last_error"])

    waits: dict[str, list[float]] = {}
    for raw in approvals_data:
        row = _bottleneck_approval(raw)
        if row is None or row["state"] not in ("approved", "rejected"):
            continue
        if row["decided_at"] is None or row["created_at"] is None:
            continue
        if not window_start <= row["decided_at"] <= now_value:
            continue
        waits.setdefault(row["kind"], []).append(
            max(0.0, row["decided_at"] - row["created_at"])
        )

    approval_waits = {
        kind: _duration_stats(waits.get(kind, []))
        for kind in (approvals.KIND_SCRIPT, approvals.KIND_PACKAGE)
    }
    if (
        not step_counts
        and not messages
        and not any(data["count"] for data in approval_waits.values())
    ):
        return None

    steps = [
        {
            "from_state": from_state,
            "to_state": to_state,
            "count": len(values),
            "median_seconds": _rounded_seconds(_percentile(values, 0.5)),
            "p90_seconds": _rounded_seconds(_percentile(values, 0.9)),
        }
        for (from_state, to_state), values in step_samples.items()
    ]
    steps.sort(
        key=lambda item: (
            -item["median_seconds"],
            -item["p90_seconds"],
            item["from_state"],
            item["to_state"],
        )
    )

    problem_step = _bottleneck_problem_step(retries, error_counts)
    top_errors = [
        {"message": message, "count": count}
        for message, count in sorted(
            messages.items(), key=lambda item: (-item[1], item[0])
        )[:MAX_BOTTLENECK_ERRORS]
    ]
    counts = {
        state: len(step_counts[state])
        for state in sorted(step_counts, key=_bottleneck_state_key)
    }
    return {
        "version": BOTTLENECK_FORMAT_VERSION,
        "generated_at": now_value,
        "timezone": timezone,
        "window": {
            "seconds": int(round(now_value - window_start)),
            "from": window_start,
            "to": now_value,
        },
        "steps": steps,
        "problem_step": problem_step,
        "errors": top_errors,
        "approval_waits": approval_waits,
        "step_counts": counts,
        "published": len(step_counts.get(dispatcher.QUEUED, ())),
    }


def bottleneck_section_from_env(
    env: Mapping[str, str], now: float
) -> dict[str, Any] | None:
    """Đọc DB Dispatcher/duyệt ở chế độ chỉ đọc và trả phần "Nút thắt" cho báo cáo tuần.

    Cùng số liệu với phần hiển thị trên Telegram, dưới dạng dict JSON-able để phase sau
    ghi vào volume trạng thái (hàm này **không** ghi tệp). Chỉ đọc
    ``DISPATCHER_STATE_DB``/``APPROVAL_STATE_DB``/``REPORT_TIMEZONE``; thiếu cấu hình,
    DB/bảng chưa có, DB rỗng hoặc đọc lỗi thì trả ``None`` và log DEBUG một dòng không
    chứa đường dẫn. ``REPORT_BOTTLENECK_ENABLED=0`` tắt hẳn phần này.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    if not _bottleneck_enabled(env):
        return None
    if not _env_text(env, ops_status.DISPATCHER_DB_ENV) and not _env_text(
        env, ops_status.APPROVAL_DB_ENV
    ):
        logging.getLogger(__name__).debug(
            "Bỏ phần Nút thắt của báo cáo tuần;"
            " chưa cấu hình DB Dispatcher hoặc duyệt"
        )
        return None

    now_value = _require_epoch("now", now)
    timezone = _env_text(env, ops_status.TIMEZONE_ENV) or DEFAULT_TIMEZONE
    try:
        tz = _require_timezone(timezone)
        window_start = _bottleneck_window_start(now_value, tz)
        events, jobs, approval_rows = _read_bottleneck_sources(
            env, window_start, now_value
        )
    except Exception:
        logging.getLogger(__name__).debug(
            "Bỏ phần Nút thắt của báo cáo tuần; không đọc được DB trạng thái"
        )
        return None
    try:
        section = build_bottleneck_section(
            events,
            jobs,
            approval_rows,
            now_value,
            timezone=timezone,
        )
    except (TypeError, ValueError):
        logging.getLogger(__name__).debug(
            "Bỏ phần Nút thắt của báo cáo tuần; dữ liệu không hợp lệ"
        )
        return None
    if section is None:
        logging.getLogger(__name__).debug(
            "Bỏ phần Nút thắt của báo cáo tuần; chưa có số liệu trong 7 ngày"
        )
    return section


def views_section_from_env(
    env: Mapping[str, str], now: float
) -> dict[str, Any] | None:
    """Số liệu view 7 ngày cho thẻ ghim, đọc ``ANALYST_DB`` ở chế độ chỉ đọc.

    Chỉ tính video YouTube đăng trong cửa sổ 7 ngày (cùng cửa sổ phần "Nút thắt"):
    ``published`` là số video (bỏ video đã có snapshot mà chưa lần nào đọc được thống kê,
    tức YouTube không còn phục vụ); ``avg_view_percentage`` là trung bình tỉ lệ xem của snapshot
    mới nhất từng video (bỏ video chưa có số); ``median_views_24h`` là trung vị views ở mốc
    24h (Analyst không có mốc 48h). ``None`` khi Analyst tắt, chưa có DB hoặc đọc lỗi.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    if _env_text(env, "ANALYST_ENABLED").casefold() not in {"1", "true", "yes", "on"}:
        return None
    db_path = _env_text(env, "ANALYST_DB")
    if not db_path or not os.path.isfile(db_path):
        return None
    now_value = _require_epoch("now", now)
    timezone = _env_text(env, ops_status.TIMEZONE_ENV) or DEFAULT_TIMEZONE
    try:
        window_start = _bottleneck_window_start(now_value, _require_timezone(timezone))
        conn = sqlite3.connect(f"file:{quote(db_path)}?mode=ro", uri=True, timeout=5)
        try:
            # Bỏ video YouTube không còn phục vụ: đã có snapshot nhưng chưa lần nào đọc được
            # thống kê (vd. kênh cũ bị đóng ngày 2026-11-19). Video mới chưa tới mốc 24h (chưa
            # có snapshot) vẫn được tính.
            videos = conn.execute(
                "SELECT v.video_id FROM videos v WHERE v.platform = 'youtube'"
                " AND v.published_at >= ? AND v.published_at <= ?"
                " AND (NOT EXISTS (SELECT 1 FROM snapshots s WHERE s.platform = v.platform"
                " AND s.video_id = v.video_id)"
                " OR EXISTS (SELECT 1 FROM snapshots s WHERE s.platform = v.platform"
                " AND s.video_id = v.video_id AND s.statistics_status = 'ok'))",
                (window_start, now_value),
            ).fetchall()
            percentages: list[float] = []
            views_24h: list[float] = []
            for (video_id,) in videos:
                latest = conn.execute(
                    "SELECT avg_view_percentage FROM snapshots WHERE platform = 'youtube'"
                    " AND video_id = ? AND avg_view_percentage IS NOT NULL"
                    " ORDER BY captured_at DESC LIMIT 1",
                    (video_id,),
                ).fetchone()
                if latest is not None:
                    percentages.append(float(latest[0]))
                day = conn.execute(
                    "SELECT views FROM snapshots WHERE platform = 'youtube'"
                    " AND video_id = ? AND checkpoint = '24h' AND views IS NOT NULL",
                    (video_id,),
                ).fetchone()
                if day is not None:
                    views_24h.append(float(day[0]))
        finally:
            conn.close()
    except (sqlite3.Error, ValueError):
        logging.getLogger(__name__).debug("Bỏ số liệu view; không đọc được DB Analyst")
        return None
    return {
        "published": len(videos),
        "avg_view_percentage": (
            round(sum(percentages) / len(percentages), 1) if percentages else None
        ),
        "avg_view_percentage_videos": len(percentages),
        "median_views_24h": (
            round(_percentile(views_24h, 0.5)) if views_24h else None
        ),
        "views_24h_videos": len(views_24h),
    }


def write_bottleneck_snapshot(path: str, payload: Mapping[str, Any]) -> None:
    """Ghi số liệu nút thắt nguyên tử cho kanban-mirror (Ops là người ghi duy nhất).

    Dùng cùng kiểu ghi tệp tạm + ``os.replace`` như bản trạng thái Dispatcher, nên
    mirror không bao giờ đọc phải JSON dở dang.
    """
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path phải là chuỗi không rỗng")
    if not isinstance(payload, Mapping):
        raise TypeError("payload phải là mapping")
    _write_json_atomic(path.strip(), dict(payload), prefix=".kanban-bottleneck-")


class BottleneckSnapshotWriter:
    """Ghi phần "Nút thắt" xuống volume ops-status, tối đa 15 phút một lần.

    Đọc DB qua ``bottleneck_section_from_env`` (chỉ đọc) và chỉ ghi khi có số liệu;
    lần đọc lỗi/chưa có dữ liệu cũng được hoãn 15 phút để không quét SQLite mỗi
    nhịp Ops. Không ghi đè tệp cũ khi chưa có số liệu mới.
    """

    def __init__(
        self,
        env: Mapping[str, str],
        *,
        path: str | None = None,
        interval_seconds: float = BOTTLENECK_MIN_WRITE_INTERVAL_SECONDS,
        section_source: Callable[
            [Mapping[str, str], float], Mapping[str, Any] | None
        ]
        | None = None,
        analyst_collector: "AnalystCollector | None" = None,
        analyst_auto: bool = True,
        views_source: Callable[[Mapping[str, str], float], Mapping[str, Any] | None]
        | None = None,
    ) -> None:
        if not isinstance(env, Mapping):
            raise TypeError("env phải là mapping")
        if analyst_collector is not None and not isinstance(analyst_collector, AnalystCollector):
            raise TypeError("analyst_collector phải là AnalystCollector hoặc None")
        interval = _require_positive("interval_seconds", interval_seconds)
        target = path if path is not None else (
            _env_text(env, BOTTLENECK_FILE_ENV) or DEFAULT_BOTTLENECK_FILE
        )
        if not isinstance(target, str) or not target.strip():
            raise ValueError("đường dẫn nút thắt phải là chuỗi không rỗng")
        self._env = env
        self._path = target.strip()
        self._interval = interval
        self._section_source = section_source or bottleneck_section_from_env
        self._views_source = views_source or views_section_from_env
        self._last_attempt_at: float | None = None
        # Ops gọi tick của bộ ghi này mỗi nhịp; Analyst đi cùng để số liệu view trên thẻ ghim
        # luôn mới mà không cần thêm vòng lặp. Tắt khi ANALYST_ENABLED không bật.
        self._analyst_collector = (
            analyst_collector
            if analyst_collector is not None
            else (_default_analyst_collector(env) if analyst_auto else None)
        )

    @property
    def path(self) -> str:
        return self._path

    def tick(self, now: float) -> bool:
        """Ghi nếu đã quá 15 phút; trả ``True`` khi tệp được ghi."""
        moment = _require_epoch("now", now)
        if self._analyst_collector is not None:
            self._analyst_collector.tick(moment)
        if (
            self._last_attempt_at is not None
            and 0 <= moment - self._last_attempt_at < self._interval
        ):
            return False
        self._last_attempt_at = moment
        section = self._section_source(self._env, moment)
        views = self._views_source(self._env, moment)
        if section is None and views is None:
            return False
        payload = dict(section) if section is not None else {
            "version": BOTTLENECK_FORMAT_VERSION,
            "generated_at": moment,
            "timezone": _env_text(self._env, ops_status.TIMEZONE_ENV) or DEFAULT_TIMEZONE,
        }
        if views is not None:
            payload["views"] = dict(views)
        write_bottleneck_snapshot(self._path, payload)
        return True


class AnalystCollector:
    """Chạy ``python3 -m analyst collect`` trong thread nền, tối đa mỗi giờ một lần.

    Lời gọi API YouTube có thể chậm nên không chạy trong vòng đăng bài. Mỗi lúc chỉ một
    lượt; lượt trước chưa xong thì bỏ qua nhịp này. Lỗi chỉ ghi một dòng log và lượt sau
    (sau ``interval_seconds``) thử lại; ``collect`` tự chỉ gọi checkpoint đã đến hạn.
    """

    def __init__(
        self,
        run: Callable[[], object],
        *,
        interval_seconds: float = ANALYST_COLLECT_INTERVAL_SECONDS,
    ) -> None:
        if not callable(run):
            raise TypeError("run phải là hàm gọi được")
        self._run = run
        self._interval = _require_positive("interval_seconds", interval_seconds)
        self._last_start: float | None = None
        self._thread: threading.Thread | None = None

    def tick(self, now: float) -> bool:
        """Bắt đầu một lượt thu nếu đến hạn; trả ``True`` khi đã khởi động thread."""
        moment = _require_epoch("now", now)
        if self._thread is not None and self._thread.is_alive():
            return False
        if self._last_start is not None and 0 <= moment - self._last_start < self._interval:
            return False
        self._last_start = moment
        self._thread = threading.Thread(
            target=self._safe_run, name="analyst-collect", daemon=True
        )
        self._thread.start()
        return True

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _safe_run(self) -> None:
        try:
            self._run()
        except Exception:
            # Không ghi chi tiết: lỗi mạng/OAuth có thể chứa URL hoặc token.
            logging.getLogger(__name__).error(
                "Lượt thu số liệu Analyst thất bại; thử lại sau một giờ"
            )


def _run_analyst_command(env: Mapping[str, str], command: str) -> int:
    """Một lượt CLI Analyst dùng đúng code của CLI; ghi tóm tắt vào log."""
    from analyst.__main__ import main as analyst_main

    out, err = io.StringIO(), io.StringIO()
    code = analyst_main([command], env=dict(env), stdout=out, stderr=err)
    logger = logging.getLogger(__name__)
    for line in out.getvalue().splitlines():
        if line.strip():
            logger.info("Analyst: %s", line.strip()[:MAX_ANALYST_COLLECT_LOG_CHARS])
    for line in err.getvalue().splitlines():
        if line.strip():
            logger.warning("Analyst: %s", line.strip()[:MAX_ANALYST_COLLECT_LOG_CHARS])
    if code != 0:
        logger.error(
            "Analyst %s kết thúc với mã %s; xem các dòng Analyst ở trên", command, code
        )
    return code


def _run_analyst_collect(
    env: Mapping[str, str], *, clock: Callable[[], float] = time.time
) -> int:
    """Một lượt ``analyst collect``; sau đó ý tưởng bình luận nếu bật và đến hạn tuần."""
    code = _run_analyst_command(env, "collect")
    _run_analyst_comment_ideas(env, clock())
    return code


def _run_analyst_comment_ideas(env: Mapping[str, str], now: float) -> int | None:
    """Chạy ``analyst comment-ideas`` tối đa một lần mỗi tuần ISO (T074).

    Tắt mặc định (``ANALYST_COMMENT_IDEAS_ENABLED``), nên rollback chỉ là đổi Variable.
    "Đã chạy tuần này" đọc từ chính tệp kết quả, nên restart không gọi lại API; lỗi tạm thời
    không ghi tệp và nhịp giờ sau thử lại. Trả ``None`` khi không chạy.
    """
    if _env_text(env, "ANALYST_COMMENT_IDEAS_ENABLED").casefold() not in {
        "1", "true", "yes", "on"
    }:
        return None
    logger = logging.getLogger(__name__)
    try:
        from analyst.comments import comment_ideas_due, comment_settings_from_env

        settings = comment_settings_from_env(env)
        timezone = _env_text(env, "REPORT_TIMEZONE") or "Asia/Saigon"
        due = comment_ideas_due(settings.path, now, timezone)
    except Exception as exc:  # noqa: BLE001 - lỗi cấu hình không được làm chết thread
        logger.error("Analyst comment-ideas không chạy được (%s)", type(exc).__name__)
        return None
    if not due:
        return None
    return _run_analyst_command(env, "comment-ideas")


def _default_analyst_collector(env: Mapping[str, str]) -> AnalystCollector | None:
    """``AnalystCollector`` khi ``ANALYST_ENABLED`` bật và image có gói analyst."""
    enabled = _env_text(env, "ANALYST_ENABLED").casefold()
    if enabled not in {"1", "true", "yes", "on"}:
        return None
    try:
        import analyst.__main__  # noqa: F401
    except Exception:
        logging.getLogger(__name__).error(
            "ANALYST_ENABLED bật nhưng image Ops thiếu gói analyst; không thu số liệu"
        )
        return None
    snapshot = dict(env)
    return AnalystCollector(lambda: _run_analyst_collect(snapshot))


def format_message(report: Mapping[str, Any]) -> str:
    """Soạn tin nhắn tiếng Anh ngắn cho topic ``#báo-cáo`` từ dict số liệu.

    Chỉ có số tổng và số theo nền tảng (chi tiết theo tài khoản nằm trong dict số
    liệu). Không chứa token hay nội dung bài. Tin nhắn được cắt an toàn theo giới hạn
    4096 ký tự của Telegram.
    """
    if not isinstance(report, Mapping):
        raise TypeError("report phải là mapping")
    if report.get("version") != REPORT_FORMAT_VERSION:
        raise ValueError("version của report không hỗ trợ")
    try:
        kind = ReportKind(report["kind"])
        totals = report["totals"]
        platforms = report["platforms"]
        window = report["window"]
        generated = float(report["generated_at"])
        timezone = str(report["timezone"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("report thiếu trường hoặc sai kiểu") from exc
    if not isinstance(totals, Mapping) or not isinstance(platforms, Mapping):
        raise TypeError("totals và platforms phải là mapping")
    if not isinstance(window, Mapping):
        raise TypeError("window phải là mapping")

    tz = _require_timezone(timezone)
    lines = [
        kind.title + f" ({kind.window_label})",
        f"{_format_local(float(window['from']), tz)} → {_format_local(generated, tz)}"
        f" ({timezone})",
        f"Sent: {_count(totals, 'sent')} · Failed: {_count(totals, 'failed')}"
        f" · Queued: {_count(totals, 'waiting')}",
    ]
    analyst = report.get("analyst")
    if analyst is not None:
        if not isinstance(analyst, Mapping):
            raise TypeError("analyst trong report phải là mapping")
        lines.extend(_analyst_lines(analyst))
    dev_progress = report.get("dev_progress")
    if dev_progress is not None and kind is ReportKind.MORNING:
        if not isinstance(dev_progress, Mapping):
            raise TypeError("dev_progress trong report phải là mapping")
        lines.extend(_dev_progress_lines(dev_progress))
    if platforms:
        lines.append("By platform:")
        for name in sorted(platforms):
            data = platforms[name]
            if not isinstance(data, Mapping):
                raise TypeError(f"số liệu nền tảng {name!r} phải là mapping")
            extra = []
            in_flight = _count(data, "in_flight")
            cancelled = _count(data, "cancelled")
            if in_flight:
                extra.append(f"sending {in_flight}")
            if cancelled:
                extra.append(f"cancelled {cancelled}")
            suffix = f" · {' · '.join(extra)}" if extra else ""
            lines.append(
                f"- {name}: sent {_count(data, 'sent')},"
                f" failed {_count(data, 'failed')},"
                f" queued {_count(data, 'waiting')}{suffix}"
            )
    else:
        lines.append("No platforms configured yet.")
    pipeline = report.get("pipeline")
    if pipeline is not None:
        if not isinstance(pipeline, Mapping):
            raise TypeError("pipeline trong report phải là mapping")
        lines.extend(_pipeline_lines(pipeline))
    bottleneck = report.get("bottleneck")
    if bottleneck is not None and kind is ReportKind.WEEKLY:
        if not isinstance(bottleneck, Mapping):
            raise TypeError("bottleneck trong report phải là mapping")
        lines.extend(_bottleneck_lines(bottleneck))
    return _fit_message(lines)


# --------------------------------------------------------------------- dry-run


def read_queue_jobs(db_path: str) -> list[Job]:
    """Đọc job ở chế độ chỉ đọc, sau khi kiểm tra bảng ``jobs`` khớp schema ``Job``.

    DB/bảng chưa có thì trả danh sách rỗng; bảng thiếu hoặc thừa cột thì ném
    ``ValueError`` để CLI báo lỗi cấu hình thay vì đọc sai cột (đặc biệt không mặc
    định ``updated_at`` thành 0.0 và in báo cáo rỗng).
    """
    path = db_path.strip()
    if path == ":memory:":
        return []
    if not os.path.exists(path):
        raise FileNotFoundError(f"không tìm thấy DB hàng đợi: {path}")
    conn = sqlite3.connect(
        f"file:{quote(path, safe='/')}?mode=ro", uri=True, timeout=5.0
    )
    conn.row_factory = sqlite3.Row
    try:
        columns = {
            str(row["name"]) for row in conn.execute("PRAGMA table_info(jobs)")
        }
        if not columns:  # DB mới, Ops chưa từng đăng bài
            return []
        missing = set(Job.__dataclass_fields__) - columns
        extra = columns - set(Job.__dataclass_fields__)
        if missing or extra:
            problems = []
            if missing:
                problems.append("thiếu cột " + ", ".join(sorted(missing)))
            if extra:
                problems.append("thừa cột " + ", ".join(sorted(extra)))
            raise ValueError(
                "bảng jobs không khớp schema Job ("
                + "; ".join(problems)
                + "); kiểm tra DB hàng đợi và phiên bản Ops"
            )
        rows = conn.execute("SELECT * FROM jobs").fetchall()
    finally:
        conn.close()
    return [Job(**{**row, "state": State(row["state"])}) for row in rows]


# --------------------------------------------------------------------- lịch chạy


@dataclass(frozen=True)
class ReportSchedule:
    """Giờ gửi theo giờ địa phương; loại nào không đặt thì không chạy."""

    morning_time: dt.time | None = None
    weekly_day: int | None = None
    weekly_time: dt.time | None = None
    timezone: str = DEFAULT_TIMEZONE

    def __post_init__(self) -> None:
        _require_timezone(self.timezone)
        if (self.weekly_day is None) != (self.weekly_time is None):
            raise ValueError("REPORT_WEEKLY_DAY và REPORT_WEEKLY_TIME phải đi cùng nhau")
        if self.weekly_day is not None and not 0 <= self.weekly_day <= 6:
            raise ValueError("weekly_day phải trong khoảng 0..6")
        for value in (self.morning_time, self.weekly_time):
            if value is not None and not isinstance(value, dt.time):
                raise TypeError("giờ báo cáo phải là datetime.time")

    def kinds(self) -> tuple[ReportKind, ...]:
        found: list[ReportKind] = []
        if self.morning_time is not None:
            found.append(ReportKind.MORNING)
        if self.weekly_day is not None and self.weekly_time is not None:
            found.append(ReportKind.WEEKLY)
        return tuple(found)

    def day_start_slot(self, now: float) -> float:
        """Mốc đầu ngày địa phương trừ 1 giây; dùng làm mốc gốc khi chưa gửi lần nào.

        Nhờ vậy lần chạy đầu tiên không gửi bù báo cáo của ngày hôm trước, nhưng vẫn
        gửi báo cáo của mốc trong ngày hiện tại nếu tiến trình khởi động muộn.
        """
        now_value = _require_epoch("now", now)
        tz = _require_timezone(self.timezone)
        local = dt.datetime.fromtimestamp(now_value, tz)
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        return float(midnight.timestamp()) - 1.0

    def latest_slot(self, kind: ReportKind, now: float) -> float | None:
        """Mốc gần nhất (epoch giây) đã đến hạn của ``kind``, hoặc ``None`` nếu tắt.

        Chỉ trả mốc đã qua, nên tiến trình khởi động lại sau giờ hẹn vẫn gửi bù đúng
        một lần cho mốc gần nhất; các mốc cũ hơn bị bỏ qua (không gửi dồn).
        """
        if not isinstance(kind, ReportKind):
            raise TypeError("kind phải là ReportKind")
        now_value = _require_epoch("now", now)
        tz = _require_timezone(self.timezone)
        local = dt.datetime.fromtimestamp(now_value, tz)

        if kind is ReportKind.MORNING:
            if self.morning_time is None:
                return None
            slot = local.replace(
                hour=self.morning_time.hour,
                minute=self.morning_time.minute,
                second=0,
                microsecond=0,
            )
            if slot > local:
                slot -= dt.timedelta(days=1)
            return float(slot.timestamp())

        if self.weekly_day is None or self.weekly_time is None:
            return None
        offset = (local.weekday() - self.weekly_day) % 7
        slot = (local - dt.timedelta(days=offset)).replace(
            hour=self.weekly_time.hour,
            minute=self.weekly_time.minute,
            second=0,
            microsecond=0,
        )
        if slot > local:
            slot -= dt.timedelta(days=7)
        return float(slot.timestamp())


@dataclass(frozen=True)
class ReportSettings:
    """Cấu hình đọc từ biến môi trường; không chứa token."""

    schedule: ReportSchedule
    chat_id: str
    message_thread_id: int | None
    state_db: str
    queues: Mapping[str, str]


def report_settings_from_env(
    env: Mapping[str, str],
) -> ReportSettings | None:
    """Đọc cấu hình báo cáo; trả ``None`` khi không đặt giờ nào (báo cáo tắt).

    Tên biến: ``REPORT_MORNING_TIME``, ``REPORT_WEEKLY_DAY``, ``REPORT_WEEKLY_TIME``,
    ``REPORT_TIMEZONE``, ``REPORT_TELEGRAM_CHAT_ID``, ``REPORT_TELEGRAM_THREAD_ID``,
    ``REPORT_STATE_DB``, ``OPS_REPORT_QUEUES``. ``REPORT_PIPELINE_ENABLED`` được đọc
    riêng khi dựng phần đường ống. Token bot do nơi gọi đọc riêng.

    T055: đặt ``TELEGRAM_SINGLE_TOPIC_THREAD_ID`` (tùy chọn
    ``TELEGRAM_SINGLE_TOPIC_CHAT_ID``) thì báo cáo đi vào topic chung thay cho cặp
    ``REPORT_TELEGRAM_*``; cặp cũ được phép để trống.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    schedule = _schedule_from_env(env)
    if schedule is None:
        return None

    single = telegram_topics.single_topic_from_env(env)
    chat_id = telegram_topics.resolved_chat(
        env, "REPORT_TELEGRAM_CHAT_ID", single
    )
    if not chat_id:
        raise ValueError(
            "REPORT_TELEGRAM_CHAT_ID hoặc"
            f" {telegram_topics.SINGLE_TOPIC_CHAT_ID_ENV}"
            " phải được đặt khi bật báo cáo định kỳ"
        )

    if single is not None:
        message_thread_id: int | None = single.thread_id
    else:
        thread_raw = _env_text(env, "REPORT_TELEGRAM_THREAD_ID")
        if not thread_raw:
            raise ValueError(
                "REPORT_TELEGRAM_THREAD_ID phải được đặt khi bật báo cáo định kỳ"
                " (topic #báo-cáo); báo cáo tắt nếu thiếu"
            )
        if not thread_raw.isdigit() or int(thread_raw) <= 0:
            raise ValueError("REPORT_TELEGRAM_THREAD_ID phải là số nguyên > 0")
        message_thread_id = int(thread_raw)

    state_db = _env_text(env, "REPORT_STATE_DB") or DEFAULT_STATE_DB
    queues_raw = _env_text(env, "OPS_REPORT_QUEUES") or DEFAULT_QUEUES
    return ReportSettings(
        schedule=schedule,
        chat_id=chat_id,
        message_thread_id=message_thread_id,
        state_db=state_db,
        queues=_parse_queues(queues_raw),
    )


def _schedule_from_env(env: Mapping[str, str]) -> ReportSchedule | None:
    morning_raw = _env_text(env, "REPORT_MORNING_TIME")
    weekly_day_raw = _env_text(env, "REPORT_WEEKLY_DAY")
    weekly_time_raw = _env_text(env, "REPORT_WEEKLY_TIME")
    if not morning_raw and not weekly_day_raw and not weekly_time_raw:
        return None
    if bool(weekly_day_raw) != bool(weekly_time_raw):
        raise ValueError("REPORT_WEEKLY_DAY và REPORT_WEEKLY_TIME phải đi cùng nhau")
    timezone = _env_text(env, "REPORT_TIMEZONE") or DEFAULT_TIMEZONE
    return ReportSchedule(
        morning_time=parse_time_of_day("REPORT_MORNING_TIME", morning_raw)
        if morning_raw
        else None,
        weekly_day=parse_weekday(weekly_day_raw) if weekly_day_raw else None,
        weekly_time=parse_time_of_day("REPORT_WEEKLY_TIME", weekly_time_raw)
        if weekly_time_raw
        else None,
        timezone=timezone,
    )


def parse_time_of_day(label: str, value: str) -> dt.time:
    """Đọc ``HH:MM`` (24 giờ); sai định dạng thì ném ``ValueError`` nêu tên biến."""
    if not isinstance(value, str):
        raise TypeError(f"{label} phải là chuỗi HH:MM")
    match = _TIME_RE.fullmatch(value.strip())
    if match is None:
        raise ValueError(f"{label} phải có dạng HH:MM (24 giờ), ví dụ 07:30")
    return dt.time(int(match.group(1)), int(match.group(2)))


def parse_weekday(value: str) -> int:
    """Đọc thứ trong tuần: ``mon``..``sun`` (không phân biệt hoa thường) hoặc ``0``..``6``."""
    if not isinstance(value, str):
        raise TypeError("REPORT_WEEKLY_DAY phải là chuỗi")
    text = value.strip().lower()
    if text in _WEEKDAY_NAMES:
        return _WEEKDAY_NAMES[text]
    if text.isdigit() and 0 <= int(text) <= 6:
        return int(text)
    raise ValueError("REPORT_WEEKLY_DAY phải là mon..sun hoặc 0..6")


def _parse_queues(value: str) -> dict[str, str]:
    return parse_queue_map("OPS_REPORT_QUEUES", value)


# --------------------------------------------------------------------- trạng thái


_STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS report_state (
    kind    TEXT PRIMARY KEY,
    slot    REAL NOT NULL,
    sent_at REAL NOT NULL
);
"""


class ReportStateStore:
    """Bảng nhỏ trong SQLite (/data) ghi mốc báo cáo đã gửi, bền qua khởi động lại."""

    def __init__(self, db_path: str) -> None:
        if not isinstance(db_path, str) or not db_path.strip():
            raise ValueError("db_path phải là chuỗi không rỗng")
        self._path = db_path
        self._conn = sqlite3.connect(db_path, isolation_level=None)
        self._conn.execute("PRAGMA busy_timeout = 5000")
        try:
            self._conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            pass
        self._conn.executescript(_STATE_SCHEMA)

    def __repr__(self) -> str:
        return f"ReportStateStore(path={self._path!r})"

    def last_slot(self, kind: str) -> float | None:
        """Mốc đã gửi gần nhất của ``kind``; ``None`` nếu chưa gửi lần nào."""
        name = _state_kind(kind)
        row = self._conn.execute(
            "SELECT slot FROM report_state WHERE kind = ?", (name,)
        ).fetchone()
        return None if row is None else float(row[0])

    def mark_sent(self, kind: str, slot: float, sent_at: float) -> None:
        """Ghi đè mốc đã gửi sau khi gửi thành công."""
        name = _state_kind(kind)
        slot_value = _require_epoch("slot", slot)
        sent_value = _require_epoch("sent_at", sent_at)
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                "INSERT INTO report_state (kind, slot, sent_at) VALUES (?, ?, ?)"
                " ON CONFLICT(kind) DO UPDATE SET"
                " slot = excluded.slot, sent_at = excluded.sent_at",
                (name, slot_value, sent_value),
            )
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def close(self) -> None:
        self._conn.close()


# --------------------------------------------------------------------- vòng chạy


class ReportRunner:
    """Gửi báo cáo đến hạn, mỗi mốc đúng một lần, dựa trên trạng thái đã lưu.

    Lỗi tạm thời/429 được thử lại theo backoff mũ (tôn trọng ``retry_after`` của
    Telegram). Lỗi hẳn (``PermanentError``) dừng loại báo cáo đó đến khi khởi động lại
    hoặc đổi cấu hình. Nếu gửi thành công nhưng không ghi được mốc, mốc được giữ trong
    bộ nhớ để không gửi lặp mỗi lượt và sẽ thử ghi lại sau.
    """

    def __init__(
        self,
        settings: ReportSettings,
        state: ReportStateStore,
        send: Callable[[str], object],
        source: Callable[[], Mapping[str, Iterable[Job]]],
        *,
        clock: Callable[[], float] = time.time,
        backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS,
        backoff_max_seconds: float = DEFAULT_BACKOFF_MAX_SECONDS,
        analyst_source: Callable[[float, float], Mapping[str, Any] | None] | None = None,
        analyst_auto: bool = True,
        pipeline_source: Callable[[float], Mapping[str, Any] | None] | None = None,
        dev_progress_source: Callable[[], Mapping[str, Any] | None] | None = None,
        bottleneck_source: Callable[[float], Mapping[str, Any] | None] | None = None,
    ) -> None:
        if not isinstance(settings, ReportSettings):
            raise TypeError("settings phải là ReportSettings")
        if not isinstance(state, ReportStateStore):
            raise TypeError("state phải là ReportStateStore")
        if not callable(send):
            raise TypeError("send phải là hàm gọi được")
        if not callable(source):
            raise TypeError("source phải là hàm gọi được")
        if not callable(clock):
            raise TypeError("clock phải là hàm gọi được")
        if analyst_source is not None and not callable(analyst_source):
            raise TypeError("analyst_source phải là hàm gọi được hoặc None")
        if pipeline_source is not None and not callable(pipeline_source):
            raise TypeError("pipeline_source phải là hàm gọi được hoặc None")
        if dev_progress_source is not None and not callable(dev_progress_source):
            raise TypeError("dev_progress_source phải là hàm gọi được hoặc None")
        if bottleneck_source is not None and not callable(bottleneck_source):
            raise TypeError("bottleneck_source phải là hàm gọi được hoặc None")
        base = _require_positive("backoff_base_seconds", backoff_base_seconds)
        cap = _require_positive("backoff_max_seconds", backoff_max_seconds)
        if cap < base:
            raise ValueError("backoff_max_seconds phải >= backoff_base_seconds")

        self._settings = settings
        self._state = state
        self._send = send
        self._source = source
        self._clock = clock
        self._backoff_base = base
        self._backoff_max = cap
        # Phần Analyst chỉ có ở báo cáo tuần; mặc định tự dò ANALYST_ENABLED, tắt im lặng
        # khi chưa cấu hình hoặc gói analyst không có trong image.
        self._analyst_source = (
            analyst_source
            if analyst_source is not None
            else (_default_analyst_source() if analyst_auto else None)
        )
        self._analyst_logged = False
        self._pipeline_source = pipeline_source
        self._pipeline_logged = False
        self._dev_progress_source = dev_progress_source
        self._dev_progress_logged = False
        self._bottleneck_source = bottleneck_source
        self._bottleneck_logged = False
        # Trạng thái chỉ trong bộ nhớ, mất khi khởi động lại (đúng ý "đến khi restart").
        self._failures: dict[ReportKind, int] = {}
        self._retry_at: dict[ReportKind, float] = {}
        self._permanent_failed: set[ReportKind] = set()
        self._memory_sent: dict[ReportKind, float] = {}
        self._pending_persist: dict[ReportKind, tuple[float, float]] = {}
        self._persist_logged: set[ReportKind] = set()

    def tick(self, now: float | None = None) -> list[ReportKind]:
        """Gửi các báo cáo đã đến mốc mới; trả danh sách loại đã gửi thành công.

        Ghi mốc sau khi gửi nên tiến trình chết đúng giữa hai bước có thể gửi lặp một
        lần (at-least-once). Gửi lỗi tạm thời thì không ghi mốc và bị hoãn theo backoff;
        gửi lỗi hẳn thì loại đó không được thử lại trong tiến trình này.
        """
        now_value = self._clock() if now is None else _require_epoch("now", now)
        jobs_by_platform: Mapping[str, Iterable[Job]] | None = None
        pipeline_loaded = False
        pipeline_section: Mapping[str, Any] | None = None
        dev_loaded = False
        dev_section: Mapping[str, Any] | None = None
        sent: list[ReportKind] = []

        for kind in self._settings.schedule.kinds():
            if kind in self._permanent_failed:
                continue
            self._retry_persist(kind)
            slot = self._settings.schedule.latest_slot(kind, now_value)
            if slot is None:
                continue
            last = self._last_slot(kind, now_value)
            if slot <= last:
                continue
            retry_at = self._retry_at.get(kind)
            if retry_at is not None and now_value < retry_at:
                continue
            if jobs_by_platform is None:
                jobs_by_platform = self._source()
            analyst_section = (
                self._analyst(now_value, slot) if kind is ReportKind.WEEKLY else None
            )
            if not pipeline_loaded:
                pipeline_section = self._pipeline(now_value)
                pipeline_loaded = True
            if kind is ReportKind.MORNING and not dev_loaded:
                dev_section = self._dev_progress()
                dev_loaded = True
            bottleneck_section = (
                self._bottleneck(now_value) if kind is ReportKind.WEEKLY else None
            )
            report = build_report(
                kind,
                jobs_by_platform,
                now_value,
                timezone=self._settings.schedule.timezone,
                analyst=analyst_section,
                pipeline=pipeline_section,
                dev_progress=dev_section if kind is ReportKind.MORNING else None,
                bottleneck=bottleneck_section,
            )
            message = format_message(report)
            try:
                self._send(message)
            except PermanentError:
                self._permanent_failed.add(kind)
                logging.getLogger(__name__).error(
                    "Ngừng gửi báo cáo %s do lỗi hẳn; cần khởi động lại hoặc đổi cấu hình",
                    kind.value,
                )
                continue
            except Exception as exc:
                self._defer(kind, now_value, exc)
                continue

            self._failures.pop(kind, None)
            self._retry_at.pop(kind, None)
            self._memory_sent[kind] = max(slot, self._memory_sent.get(kind, slot))
            try:
                self._state.mark_sent(kind.value, slot, now_value)
            except Exception:
                # Gửi đã thành công: giữ mốc trong bộ nhớ để không gửi lặp mỗi lượt và
                # thử ghi lại ở các lượt sau. Chỉ ghi log một lần cho mỗi loại.
                self._pending_persist[kind] = (slot, now_value)
                if kind not in self._persist_logged:
                    self._persist_logged.add(kind)
                    logging.getLogger(__name__).error(
                        "Không ghi được mốc báo cáo %s; giữ mốc trong bộ nhớ", kind.value
                    )
            sent.append(kind)
        return sent

    def _analyst(self, now: float, slot: float) -> Mapping[str, Any] | None:
        """Dựng phần Analyst một lần cho báo cáo tuần; lỗi thì bỏ phần này.

        ``slot`` là mốc báo cáo đã đến hạn, được truyền xuống Analyst để tuần đề xuất
        không bị dịch khi báo cáo chạy muộn.

        Không nối thông điệp ngoại lệ vào log: nguồn dữ liệu có thể chứa đường dẫn nội
        bộ hoặc chi tiết cấu hình. Báo cáo T022 vẫn gửi bình thường.
        """
        if self._analyst_source is None:
            return None
        try:
            section = self._analyst_source(now, slot)
        except Exception:
            if not self._analyst_logged:
                self._analyst_logged = True
                logging.getLogger(__name__).warning(
                    "Bỏ phần Analyst của báo cáo tuần; báo cáo Ops vẫn gửi"
                )
            return None
        if section is None:
            return None
        if not isinstance(section, Mapping):
            if not self._analyst_logged:
                self._analyst_logged = True
                logging.getLogger(__name__).warning(
                    "Phần Analyst không phải mapping; bỏ phần này"
                )
            return None
        return dict(section)

    def _pipeline(self, now: float) -> Mapping[str, Any] | None:
        """Dựng phần đường ống; lỗi thì bỏ phần này và vẫn gửi báo cáo.

        Không nối thông điệp ngoại lệ vào log: nguồn dữ liệu có thể chứa đường dẫn
        nội bộ. Chỉ log một lần cho mỗi tiến trình.
        """
        if self._pipeline_source is None:
            return None
        try:
            section = self._pipeline_source(now)
        except Exception:
            if not self._pipeline_logged:
                self._pipeline_logged = True
                logging.getLogger(__name__).debug(
                    "Bỏ phần đường ống của báo cáo Ops; không đọc được trạng thái"
                )
            return None
        if section is None:
            return None
        if not isinstance(section, Mapping):
            if not self._pipeline_logged:
                self._pipeline_logged = True
                logging.getLogger(__name__).debug(
                    "Phần đường ống không phải mapping; bỏ phần này"
                )
            return None
        return dict(section)

    def _dev_progress(self) -> Mapping[str, Any] | None:
        """Dựng phần "Việc dev" của báo cáo sáng; lỗi thì bỏ phần này.

        Không nối thông điệp ngoại lệ vào log vì nguồn dữ liệu có thể chứa đường dẫn
        nội bộ; chỉ log DEBUG một lần cho mỗi tiến trình.
        """
        if self._dev_progress_source is None:
            return None
        try:
            section = self._dev_progress_source()
        except Exception:
            if not self._dev_progress_logged:
                self._dev_progress_logged = True
                logging.getLogger(__name__).debug(
                    "Bỏ phần Việc dev của báo cáo Ops; không đọc được tasks/"
                )
            return None
        if section is None:
            return None
        if not isinstance(section, Mapping):
            if not self._dev_progress_logged:
                self._dev_progress_logged = True
                logging.getLogger(__name__).debug(
                    "Phần Việc dev không phải mapping; bỏ phần này"
                )
            return None
        return dict(section)

    def _bottleneck(self, now: float) -> Mapping[str, Any] | None:
        """Dựng phần "Nút thắt" của báo cáo tuần; lỗi thì bỏ phần này.

        Không nối thông điệp ngoại lệ vào log vì nguồn dữ liệu có thể chứa đường dẫn
        nội bộ; chỉ log DEBUG một lần cho mỗi tiến trình.
        """
        if self._bottleneck_source is None:
            return None
        try:
            section = self._bottleneck_source(now)
        except Exception:
            if not self._bottleneck_logged:
                self._bottleneck_logged = True
                logging.getLogger(__name__).debug(
                    "Bỏ phần Nút thắt của báo cáo tuần; không đọc được số liệu"
                )
            return None
        if section is None:
            return None
        if not isinstance(section, Mapping):
            if not self._bottleneck_logged:
                self._bottleneck_logged = True
                logging.getLogger(__name__).debug(
                    "Phần Nút thắt không phải mapping; bỏ phần này"
                )
            return None
        return dict(section)

    def _last_slot(self, kind: ReportKind, now: float) -> float:
        stored = self._state.last_slot(kind.value)
        remembered = self._memory_sent.get(kind)
        if remembered is not None and (stored is None or remembered > stored):
            stored = remembered
        if stored is None:
            # Chưa gửi lần nào: bỏ qua mốc trước ngày hiện tại để không gửi bù báo cáo
            # cũ ngay khi bật service.
            return self._settings.schedule.day_start_slot(now)
        return stored

    def _defer(self, kind: ReportKind, now: float, exc: Exception) -> None:
        """Hoãn loại báo cáo theo backoff mũ; 429/retry_after được tôn trọng."""
        failures = self._failures.get(kind, 0) + 1
        self._failures[kind] = failures
        delay = min(self._backoff_base * (2 ** (failures - 1)), self._backoff_max)
        retry_after = getattr(exc, "retry_after", None)
        if (
            retry_after is not None
            and not isinstance(retry_after, bool)
            and isinstance(retry_after, (int, float))
            and math.isfinite(float(retry_after))
            and float(retry_after) >= 0
        ):
            delay = max(delay, float(retry_after))
        self._retry_at[kind] = now + delay
        logging.getLogger(__name__).warning(
            "Gửi báo cáo %s thất bại; thử lại sau %.0f giây", kind.value, delay
        )

    def _retry_persist(self, kind: ReportKind) -> None:
        """Thử ghi lại mốc còn kẹt trong bộ nhớ; không gửi lại báo cáo."""
        pending = self._pending_persist.get(kind)
        if pending is None:
            return
        try:
            self._state.mark_sent(kind.value, pending[0], pending[1])
        except Exception:
            if kind not in self._persist_logged:
                self._persist_logged.add(kind)
                logging.getLogger(__name__).error(
                    "Không ghi được mốc báo cáo %s; giữ mốc trong bộ nhớ", kind.value
                )
            return
        self._pending_persist.pop(kind, None)
        self._persist_logged.discard(kind)

    def close(self) -> None:
        self._state.close()


# --------------------------------------------------------------------- nội bộ


def _pipeline_enabled(env: Mapping[str, str]) -> bool:
    value = _env_text(env, PIPELINE_ENABLED_ENV).casefold()
    return value not in _PIPELINE_OFF_VALUES


def _pipeline_text(value: object, limit: int = MAX_PIPELINE_TEXT_CHARS) -> str:
    if value is None:
        return ""
    text = " ".join(str(value).split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _pipeline_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _plural(count: int, word: str) -> str:
    if count == 1:
        return f"{count} {word}"
    if word.endswith("y") and len(word) > 1 and word[-2] not in "aeiou":
        return f"{count} {word[:-1]}ies"
    return f"{count} {word}s"


def _pipeline_age(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    if not math.isfinite(result) or result < 0:
        return None
    return result


def _pipeline_error(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return _sanitize_error_detail(value, limit=MAX_PIPELINE_ERROR_CHARS)


def _pipeline_lines(pipeline: Mapping[str, Any]) -> list[str]:
    """Các dòng tiếng Anh của phần đường ống, mỗi danh sách tối đa 5 mục.

    Giá trị đến từ DB nên được làm phẳng và cắt độ dài; lỗi đã qua sanitizer của
    Dispatcher. Phần này không làm hỏng tin nhắn khi dữ liệu lạ.
    """
    lines = ["Content pipeline:"]

    counts = pipeline.get("counts")
    if isinstance(counts, Mapping):
        parts = []
        for name, value in counts.items():
            count = _pipeline_int(value)
            if count:
                parts.append(f"{_pipeline_text(name, 40)}: {count}")
        if parts:
            lines.append("- By state: " + " · ".join(parts))

    failing = pipeline.get("failing")
    if isinstance(failing, (list, tuple)) and failing:
        lines.append("- Failed/stopped:")
        _append_pipeline_items(lines, failing, _pipeline_failing_line)

    pending = pipeline.get("pending_approvals")
    if isinstance(pending, (list, tuple)) and pending:
        lines.append("- Awaiting approval:")
        _append_pipeline_items(lines, pending, _pipeline_pending_line)

    failed = pipeline.get("failed_jobs")
    if isinstance(failed, (list, tuple)) and failed:
        lines.append("- Publish errors:")
        _append_pipeline_items(lines, failed, _pipeline_failed_line)

    delegation = pipeline.get("delegation")
    if isinstance(delegation, Mapping):
        if delegation.get("active"):
            limit = _pipeline_int(delegation.get("max_videos_per_day"))
            videos = _pipeline_int(delegation.get("videos_today"))
            scripts = _pipeline_int(delegation.get("scripts_today"))
            lines.append(
                "- Auto-approval delegation: on · up to "
                f"{_plural(limit, 'video')}/day · today "
                f"{_plural(videos, 'video')}, {_plural(scripts, 'script')}"
            )
        else:
            lines.append("- Auto-approval delegation: off")

    if len(lines) == 1:
        lines.append("- Nothing needs attention.")
    return lines


def _append_pipeline_items(
    lines: list[str],
    items: Sequence[Any],
    render: Callable[[Mapping[str, Any]], str],
) -> None:
    shown = 0
    for item in items:
        if shown >= MAX_PIPELINE_ITEMS:
            break
        if not isinstance(item, Mapping):
            continue
        text = render(item)
        if not text:
            continue
        lines.append("  - " + text)
        shown += 1
    remaining = len(items) - shown
    if remaining > 0:
        lines.append(f"  - and {remaining} more")


def _pipeline_failing_line(item: Mapping[str, Any]) -> str:
    content_id = _pipeline_text(
        item.get("content_id"), MAX_PIPELINE_TEXT_CHARS
    )
    if not content_id:
        return ""
    parts = [content_id]
    card_number = _pipeline_int(item.get("card_number"))
    if card_number:
        parts.append(f"card #{card_number}")
    state = _pipeline_text(item.get("state"), 40)
    if state:
        parts.append(state)
    error = _pipeline_error(item.get("error"))
    if error:
        parts.append(f"error: {error}")
    if item.get("stopped"):
        attempts = _pipeline_int(item.get("step_attempts"))
        parts.append(
            f"stopped after {_plural(attempts, 'attempt')}"
            if attempts
            else "stopped"
        )
    return " · ".join(parts)


def _pipeline_pending_line(item: Mapping[str, Any]) -> str:
    kind = _pipeline_text(item.get("kind"), 40) or "?"
    content_id = _pipeline_text(
        item.get("content_id"), MAX_PIPELINE_TEXT_CHARS
    ) or "?"
    age = ops_status._format_age(_pipeline_age(item.get("age_seconds")))
    return f"{kind} · {content_id} · {age}"


def _pipeline_failed_line(item: Mapping[str, Any]) -> str:
    platform = _pipeline_text(item.get("platform"), 40) or "?"
    content_id = _pipeline_text(
        item.get("content_id"), MAX_PIPELINE_TEXT_CHARS
    ) or "?"
    parts = [platform, content_id]
    account = _pipeline_text(item.get("account"), 40)
    if account:
        parts.append(account)
    attempts = _pipeline_int(item.get("attempts"))
    if attempts:
        parts.append(_plural(attempts, "attempt"))
    error = _pipeline_error(item.get("error"))
    if error:
        parts.append(f"error: {error}")
    return " · ".join(parts)


_BOTTLENECK_STATE_ORDER = {
    state: index for index, state in enumerate(dispatcher.STATES)
}
_BOTTLENECK_EVENT_COLUMNS = frozenset(
    {"content_id", "at", "from_state", "to_state", "note"}
)
_BOTTLENECK_JOB_COLUMNS = frozenset(
    {"state", "last_error", "updated_at", "step_attempts", "step_key"}
)
_BOTTLENECK_APPROVAL_COLUMNS = frozenset(
    {"kind", "state", "created_at", "decided_at"}
)


def _bottleneck_enabled(env: Mapping[str, str]) -> bool:
    value = _env_text(env, BOTTLENECK_ENABLED_ENV).casefold()
    return value not in _PIPELINE_OFF_VALUES


def _bottleneck_window_start(now: float, tz: ZoneInfo) -> float:
    """Mốc đầu cửa sổ 7 ngày theo lịch địa phương (đúng qua DST)."""
    local = dt.datetime.fromtimestamp(now, tz)
    return (local - dt.timedelta(days=BOTTLENECK_WINDOW_DAYS)).timestamp()


def _bottleneck_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _bottleneck_event(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    content_id = raw.get("content_id")
    at = _bottleneck_number(raw.get("at"))
    to_state = raw.get("to_state")
    if not isinstance(content_id, str) or not content_id:
        return None
    if at is None or not isinstance(to_state, str) or not to_state:
        return None
    from_state = raw.get("from_state")
    if from_state is not None and not isinstance(from_state, str):
        from_state = None
    note = raw.get("note")
    return {
        "content_id": content_id,
        "at": at,
        "from_state": from_state,
        "to_state": to_state,
        "note": note if isinstance(note, str) else None,
    }


def _bottleneck_job(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    state = raw.get("state")
    updated_at = _bottleneck_number(raw.get("updated_at"))
    if not isinstance(state, str) or not state or updated_at is None:
        return None
    last_error = raw.get("last_error")
    attempts = raw.get("step_attempts")
    if isinstance(attempts, bool) or not isinstance(attempts, (int, float)):
        attempts = 0
    step_key = raw.get("step_key")
    return {
        "state": state,
        "last_error": last_error if isinstance(last_error, str) else None,
        "updated_at": updated_at,
        "step_attempts": max(0, int(attempts)),
        "step_key": step_key if isinstance(step_key, str) and step_key else None,
    }


def _bottleneck_approval(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    kind = raw.get("kind")
    state = raw.get("state")
    if not isinstance(kind, str) or not kind or not isinstance(state, str):
        return None
    return {
        "kind": kind,
        "state": state,
        "created_at": _bottleneck_number(raw.get("created_at")),
        "decided_at": _bottleneck_number(raw.get("decided_at")),
    }


def _is_bottleneck_retry(from_state: object, to_state: object) -> bool:
    """Chuyển lùi trong dây chuyền (không tính ``rejected``) là một lần thử lại."""
    if not isinstance(from_state, str) or not isinstance(to_state, str):
        return False
    if to_state == dispatcher.REJECTED:
        return False
    source = _BOTTLENECK_STATE_ORDER.get(from_state)
    target = _BOTTLENECK_STATE_ORDER.get(to_state)
    return source is not None and target is not None and target < source


def _bottleneck_state_key(state: str) -> tuple[int, str]:
    return (
        _BOTTLENECK_STATE_ORDER.get(state, len(_BOTTLENECK_STATE_ORDER)),
        state,
    )


def _count_bottleneck_error(messages: dict[str, int], text: str) -> None:
    sanitized = _sanitize_error_detail(text, limit=MAX_BOTTLENECK_ERROR_CHARS)
    if sanitized:
        messages[sanitized] = messages.get(sanitized, 0) + 1


def _bottleneck_problem_step(
    retries: Mapping[str, int], errors: Mapping[str, int]
) -> dict[str, Any] | None:
    """Bước có nhiều lần thử nhất; hoà thì xét số lỗi rồi thứ tự trạng thái."""
    candidates = []
    for state in set(retries) | set(errors):
        retry_count = retries.get(state, 0)
        error_count = errors.get(state, 0)
        if retry_count or error_count:
            candidates.append((retry_count, error_count, state))
    if not candidates:
        return None
    retry_count, error_count, state = max(
        candidates,
        key=lambda item: (
            item[0],
            item[1],
            -_bottleneck_state_key(item[2])[0],
            item[2],
        ),
    )
    return {
        "state": state,
        "retries": retry_count,
        "errors": error_count,
        "total": retry_count + error_count,
    }


def _percentile(values: Sequence[float], fraction: float) -> float:
    """Phân vị nội suy tuyến tính; danh sách một phần tử trả chính giá trị đó."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError("không tính được phân vị của danh sách rỗng")
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * weight


def _rounded_seconds(value: float) -> int:
    return int(round(value))


def _duration_stats(values: Sequence[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "median_seconds": None, "p90_seconds": None}
    return {
        "count": len(values),
        "median_seconds": _rounded_seconds(_percentile(values, 0.5)),
        "p90_seconds": _rounded_seconds(_percentile(values, 0.9)),
    }


def _read_bottleneck_sources(
    env: Mapping[str, str], window_start: float, now: float
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Đọc job_events, ảnh chụp job (lỗi, số lần thử bước) và duyệt trong cửa sổ.

    DB/bảng chưa có thì trả danh sách rỗng; thiếu cột thì ``_require_columns`` ném
    ``ValueError`` để nơi gọi bỏ phần này. Không ghi, không migrate, không gọi mạng.
    """
    dispatcher_path = (
        _env_text(env, ops_status.DISPATCHER_DB_ENV) or dispatcher.DEFAULT_STATE_DB
    )
    approval_path = (
        _env_text(env, ops_status.APPROVAL_DB_ENV) or approvals.DEFAULT_STATE_DB
    )

    events: list[dict[str, Any]] = []
    jobs: list[dict[str, Any]] = []
    conn = ops_status.open_readonly(dispatcher_path)
    if conn is not None:
        try:
            if ops_status._require_columns(
                conn, "job_events", _BOTTLENECK_EVENT_COLUMNS
            ):
                events = [
                    {
                        "content_id": str(row["content_id"]),
                        "at": float(row["at"]),
                        "from_state": row["from_state"],
                        "to_state": str(row["to_state"]),
                        "note": row["note"],
                    }
                    for row in conn.execute(
                        "SELECT content_id, at, from_state, to_state, note"
                        " FROM job_events WHERE at >= ? AND at <= ?"
                        " ORDER BY content_id, id",
                        (window_start, now),
                    )
                ]
            if ops_status._require_columns(
                conn, "dispatcher_jobs", _BOTTLENECK_JOB_COLUMNS
            ):
                jobs = [
                    {
                        "state": str(row["state"]),
                        "last_error": row["last_error"],
                        "updated_at": float(row["updated_at"]),
                        "step_attempts": row["step_attempts"],
                        "step_key": row["step_key"],
                    }
                    for row in conn.execute(
                        "SELECT state, last_error, updated_at, step_attempts, step_key"
                        " FROM dispatcher_jobs"
                        " WHERE updated_at >= ? AND updated_at <= ?",
                        (window_start, now),
                    )
                ]
        finally:
            conn.close()

    approval_rows: list[dict[str, Any]] = []
    conn = ops_status.open_readonly(approval_path)
    if conn is not None:
        try:
            if ops_status._require_columns(
                conn, "approval_requests", _BOTTLENECK_APPROVAL_COLUMNS
            ):
                approval_rows = [
                    {
                        "kind": str(row["kind"]),
                        "state": str(row["state"]),
                        "created_at": row["created_at"],
                        "decided_at": row["decided_at"],
                    }
                    for row in conn.execute(
                        "SELECT kind, state, created_at, decided_at"
                        " FROM approval_requests"
                        " WHERE decided_at IS NOT NULL"
                        " AND decided_at >= ? AND decided_at <= ?",
                        (window_start, now),
                    )
                ]
        finally:
            conn.close()
    return events, jobs, approval_rows


def _bottleneck_lines(section: Mapping[str, Any]) -> list[str]:
    """Các dòng "Bottleneck" ngắn: tối đa 3 bước chậm, 3 lỗi và 14 dòng.

    Dữ liệu đến từ DB nên được làm phẳng và cắt độ dài; lỗi đã qua sanitizer của
    Dispatcher. Bước không có đủ trung vị/p90 bị bỏ qua thay vì làm hỏng tin nhắn.
    """
    lines = ["Bottleneck (7 days):"]

    steps = section.get("steps")
    if isinstance(steps, (list, tuple)):
        shown = 0
        for item in steps:
            if shown >= MAX_BOTTLENECK_STEPS:
                break
            if not isinstance(item, Mapping):
                continue
            from_state = _pipeline_text(item.get("from_state"), 40) or "create"
            to_state = _pipeline_text(item.get("to_state"), 40)
            median = _pipeline_age(item.get("median_seconds"))
            p90 = _pipeline_age(item.get("p90_seconds"))
            count = _pipeline_int(item.get("count"))
            if not to_state or median is None or p90 is None:
                continue
            lines.append(
                f"- {from_state} → {to_state} · median"
                f" {ops_status._format_age(median)} ·"
                f" p90 {ops_status._format_age(p90)} ({_plural(count, 'run')})"
            )
            shown += 1

    problem = section.get("problem_step")
    if isinstance(problem, Mapping):
        state = _pipeline_text(problem.get("state"), 40)
        retry_count = _pipeline_int(problem.get("retries"))
        error_count = _pipeline_int(problem.get("errors"))
        parts = []
        if retry_count:
            parts.append(_plural(retry_count, "retry"))
        if error_count:
            parts.append(_plural(error_count, "error"))
        if state and parts:
            lines.append(
                f"- Most retries/errors: {state} · " + " · ".join(parts)
            )

    errors = section.get("errors")
    if isinstance(errors, (list, tuple)) and errors:
        error_lines: list[str] = []
        for item in errors:
            if len(error_lines) >= MAX_BOTTLENECK_ERRORS:
                break
            if not isinstance(item, Mapping):
                continue
            message = _pipeline_error(item.get("message"))
            if not message:
                continue
            count = _pipeline_int(item.get("count"))
            error_lines.append(f"  - {message}" + (f" ({count})" if count else ""))
        if error_lines:
            lines.append("- Common errors:")
            lines.extend(error_lines)

    waits = section.get("approval_waits")
    if isinstance(waits, Mapping):
        parts = []
        for kind, label in (("script", "script"), ("package", "package")):
            data = waits.get(kind)
            if not isinstance(data, Mapping):
                continue
            count = _pipeline_int(data.get("count"))
            median = _pipeline_age(data.get("median_seconds"))
            p90 = _pipeline_age(data.get("p90_seconds"))
            if not count or median is None or p90 is None:
                continue
            parts.append(
                f"{label} median {ops_status._format_age(median)}"
                f" · p90 {ops_status._format_age(p90)} ({count})"
            )
        lines.append(
            "- Awaiting approval: " + ("; ".join(parts) if parts else "no data yet")
        )

    counts = section.get("step_counts")
    if isinstance(counts, Mapping):
        parts = []
        known = [
            state for state in dispatcher.STATES if state != dispatcher.QUEUED
        ]
        unknown = sorted(
            name
            for name in counts
            if isinstance(name, str) and name not in _BOTTLENECK_STATE_ORDER
        )
        for state in known + unknown:
            count = _pipeline_int(counts.get(state))
            if count:
                parts.append(f"{_pipeline_text(state, 40)} {count}")
        published = _pipeline_int(section.get("published"))
        lines.append(
            "- Videos through steps: "
            + (" · ".join(parts) if parts else "none")
            + f" · packages approved and handed to publishing {published}"
        )

    return lines[:MAX_BOTTLENECK_LINES]


def _dev_progress_lines(section: Mapping[str, Any]) -> list[str]:
    """Các dòng "Dev work": số xong/tổng, tối đa 5 việc mở và việc chờ Giám đốc.

    Phần này không có thì báo "no data yet"; dữ liệu lạ được làm phẳng, cắt ngắn
    và bỏ qua thay vì làm hỏng tin nhắn. Chỉ là chữ thuần (Telegram không bật
    ``parse_mode``), cùng cách xử lý với phần đường ống.
    """
    if not section.get("available"):
        return ["Dev work: no data yet"]
    done = _pipeline_int(section.get("done"))
    total = _pipeline_int(section.get("total"))
    lines = [f"Dev work: {done}/{total} done"]

    items = section.get("items")
    if isinstance(items, (list, tuple)):
        shown = 0
        for item in items:
            if shown >= MAX_DEV_ITEMS:
                break
            if not isinstance(item, Mapping):
                continue
            task_id = _pipeline_text(item.get("id"), 20)
            title = _pipeline_text(item.get("title"), MAX_DEV_TITLE_CHARS)
            status = _pipeline_text(item.get("status"), 20)
            if not task_id or not title or not status:
                continue
            lines.append(f"- {task_id} · {title} · {status}")
            shown += 1
        remaining = _pipeline_int(section.get("remaining"))
        if remaining:
            lines.append(f"- and {_plural(remaining, 'more task')}")

    waiting_parts: list[str] = []
    waiting = section.get("waiting")
    if isinstance(waiting, (list, tuple)):
        for item in waiting:
            if len(waiting_parts) >= MAX_DEV_ITEMS:
                break
            if not isinstance(item, Mapping):
                continue
            task_id = _pipeline_text(item.get("id"), 20)
            title = _pipeline_text(item.get("title"), MAX_DEV_TITLE_CHARS)
            if not task_id:
                continue
            waiting_parts.append(f"{task_id} · {title}" if title else task_id)
    waiting_remaining = _pipeline_int(section.get("waiting_remaining"))
    if waiting_remaining:
        waiting_parts.append(f"and {_plural(waiting_remaining, 'more task')}")
    lines.append(
        "Waiting for the Director: "
        + ("; ".join(waiting_parts) if waiting_parts else "none")
    )
    return lines


def _analyst_lines(analyst: Mapping[str, Any]) -> list[str]:
    """Các dòng tiếng Việt của phần Analyst, đã chuẩn hoá và cắt độ dài.

    Tiêu đề video là dữ liệu bên ngoài; mỗi dòng được làm phẳng xuống dòng để không phá
    bố cục tin nhắn. ``lines`` không có thì phần Analyst bị bỏ qua an toàn.
    """
    raw = analyst.get("lines")
    if not isinstance(raw, (list, tuple)):
        return []
    lines: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        text = " ".join(item.split())
        if not text:
            continue
        if len(text) > MAX_ANALYST_LINE_CHARS:
            text = text[: MAX_ANALYST_LINE_CHARS - 1].rstrip() + "…"
        lines.append(text)
        if len(lines) >= MAX_ANALYST_LINES:
            break
    return lines


def _default_analyst_source() -> Callable[[float, float], Mapping[str, Any] | None] | None:
    """Tự dò cấu hình Analyst; ``None`` khi tắt, thiếu gói hoặc cấu hình sai.

    Chỉ đọc tên biến môi trường. Gói ``analyst`` có thể không được copy vào image Ops
    (Dockerfile/compose ngoài phạm vi T023), khi đó phần Analyst tự tắt.
    """
    enabled = os.environ.get("ANALYST_ENABLED", "").strip().casefold()
    if enabled not in {"1", "true", "yes", "on"}:
        return None
    try:
        from analyst.settings import analyst_settings_from_env
        from analyst.weekly import section_source_from_env
    except Exception:
        return None
    try:
        settings = analyst_settings_from_env(os.environ)
    except Exception:
        logging.getLogger(__name__).error(
            "Cấu hình Analyst không hợp lệ; tắt phần Analyst của báo cáo tuần"
        )
        return None
    if settings is None:
        return None
    try:
        return section_source_from_env(settings, env=os.environ)
    except Exception:
        logging.getLogger(__name__).error(
            "Không dựng được phần Analyst; tắt phần này"
        )
        return None


def _empty_counts() -> dict[str, int]:
    return {key: 0 for key in _COUNTER_KEYS}


def _state_bucket(state: State) -> str:
    return {
        State.SENT: "sent",
        State.FAILED: "failed",
        State.QUEUED: "waiting",
        State.SENDING: "in_flight",
        State.CANCELLED: "cancelled",
    }[state]


def _count(data: Mapping[str, Any], key: str) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"số liệu {key!r} phải là số nguyên không âm")
    return value


def _format_local(epoch: float, tz: ZoneInfo) -> str:
    return dt.datetime.fromtimestamp(_require_epoch("epoch", epoch), tz).strftime(
        "%d/%m %H:%M"
    )


def _utf16_units(text: str) -> int:
    """Độ dài theo đơn vị mã UTF-16 — đơn vị Telegram dùng cho giới hạn 4096."""
    return len(text.encode("utf-16-le")) // 2


def _fit_message(lines: list[str]) -> str:
    """Cắt bớt dòng chi tiết nếu tin nhắn vượt giới hạn Telegram (UTF-16)."""
    while _utf16_units("\n".join(lines)) > MAX_MESSAGE_LENGTH and len(lines) > 1:
        lines.pop()
    text = "\n".join(lines)
    while _utf16_units(text) > MAX_MESSAGE_LENGTH:
        text = text[:-1]
    return text


def _require_timezone(value: str) -> ZoneInfo:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timezone phải là chuỗi IANA không rỗng")
    try:
        return ZoneInfo(value.strip())
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"timezone không hợp lệ: {value!r}") from exc


def _state_kind(kind: str) -> str:
    if isinstance(kind, ReportKind):
        return kind.value
    if not isinstance(kind, str) or not kind.strip():
        raise ValueError("kind phải là chuỗi không rỗng")
    return kind


def _require_epoch(label: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} phải là số epoch giây")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} phải là số hữu hạn")
    return result


def _require_positive(label: str, value: object) -> float:
    result = _require_epoch(label, value)
    if result <= 0:
        raise ValueError(f"{label} phải > 0")
    return result


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()


# --------------------------------------------------------------------- CLI xem trước


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.time,
    stdout: Any = None,
    stderr: Any = None,
) -> int:
    """In thử báo cáo ``morning``/``weekly``; trả 0 hoặc 2.

    Không đọc token, không mở ``REPORT_STATE_DB`` và không có đường gửi Telegram.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    kind = args[0].strip().lower() if args else ReportKind.MORNING.value
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    if kind not in {value.value for value in ReportKind}:
        print("Dùng: python3 -m reports [morning|weekly]", file=err)
        return 2

    environment = dict(os.environ) if env is None else env
    try:
        queues = _parse_queues(
            _env_text(environment, "OPS_REPORT_QUEUES") or DEFAULT_QUEUES
        )
        jobs = {name: read_queue_jobs(path) for name, path in queues.items()}
        now = float(clock())
        dev_section = (
            dev_progress_section_from_env(environment)
            if kind == ReportKind.MORNING.value
            else None
        )
        bottleneck_section = (
            bottleneck_section_from_env(environment, now)
            if kind == ReportKind.WEEKLY.value
            else None
        )
        message = format_message(
            build_report(
                ReportKind(kind),
                jobs,
                now,
                timezone=_env_text(environment, "REPORT_TIMEZONE") or DEFAULT_TIMEZONE,
                pipeline=pipeline_section_from_env(environment, now),
                dev_progress=dev_section,
                bottleneck=bottleneck_section,
            )
        )
    except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
        print(f"Không dựng được báo cáo: {exc}", file=err)
        return 2

    print(message, file=out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
