"""Phản chiếu dây chuyền Ops lên board Kanban của Hermes (T067, phase 02).

Service này **chỉ đọc** dòng thời gian JSON do Dispatcher ghi trên volume
``ops-status`` (``DISPATCHER_ACTIVITY_FILE``), rồi gọi CLI chính thức
``hermes kanban …`` để cập nhật một thẻ cho mỗi ``content_id``. Không mở
``kanban.db``, không ghi SQLite, không gọi mạng, không mount Docker socket.

An toàn:

* Board chỉ để xem. Bộ điều phối Kanban của Hermes phải tắt
  (``HERMES_KANBAN_DISPATCH_IN_GATEWAY=false`` trong compose) và assignee là
  tên nhân viên (``Copywriter``, ``Brand Guard``, …), không phải profile Hermes.
* Không bao giờ gọi ``unblock``, ``promote`` hay ``reopen-review`` — các lệnh
  này đưa thẻ về ``ready`` và có thể khiến Hermes khởi chạy agent.
* Không bao giờ tạo thẻ ở ``ready``: Hermes v0.22.5 biến
  ``create --initial-status running`` thành ``ready`` (``initial_task_state``),
  nên mọi bước đang chạy đều tạo bằng ``--triage``; chỉ ``blocked`` và ``triage``
  là trạng thái khởi tạo an toàn.
* CLI lỗi chỉ ghi log và thử lại nhịp sau; vòng lặp không chết.

Ánh xạ trạng thái và cách chuyển được ghi trong ``README.md`` cùng thư mục.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - service chạy Linux; test có fcntl
    fcntl = None  # type: ignore[assignment]

ENABLED_ENV = "KANBAN_MIRROR_ENABLED"
BOARD_ENV = "KANBAN_MIRROR_BOARD"
INTERVAL_ENV = "KANBAN_MIRROR_INTERVAL_SECONDS"
ACTIVITY_FILE_ENV = "DISPATCHER_ACTIVITY_FILE"
HERMES_HOME_ENV = "HERMES_HOME"

DEFAULT_BOARD = "phong-marketing"
DEFAULT_INTERVAL_SECONDS = 30
MIN_INTERVAL_SECONDS = 10
MAX_INTERVAL_SECONDS = 3600
DEFAULT_ACTIVITY_FILE = "/ops-status/dispatcher-activity.json"
DEFAULT_HERMES_HOME = "/opt/data"
BOARD_DISPLAY_NAME = "Phòng Marketing"
DEFAULT_STATE_PATH = "/state/state.json"
STATE_ENV = "KANBAN_MIRROR_STATE_PATH"
LOCK_SUFFIX = ".lock"
STATE_VERSION = 1
ACTIVITY_VERSION = 1
MAX_JOBS = 200
MAX_EVENTS_PER_JOB = 50
MAX_TITLE_CHARS = 120
MAX_BODY_CHARS = 4000
MAX_COMMENT_CHARS = 1200
MAX_NOTE_CHARS = 200
MAX_ERROR_CHARS = 600
MAX_LINK_CHARS = 200
CLI_TIMEOUT_SECONDS = 30
MAX_STATE_JOBS = 2000

# Trạng thái Dispatcher (``services/ops/dispatcher.py``).
NEW = "new"
TEXT_DONE = "text_done"
SCRIPT_REVIEW = "script_review"
RENDERING = "rendering"
RENDERED = "rendered"
PACKAGED = "packaged"
PACKAGE_REVIEW = "package_review"
QUEUED = "queued"
REJECTED = "rejected"

OPS_STATES = (
    NEW,
    TEXT_DONE,
    SCRIPT_REVIEW,
    RENDERING,
    RENDERED,
    PACKAGED,
    PACKAGE_REVIEW,
    QUEUED,
    REJECTED,
)

TRIAGE = "triage"
REVIEW = "review"
BLOCKED = "blocked"
DONE = "done"

PERSONA_BY_STATE: Mapping[str, str] = {
    NEW: "Copywriter",
    TEXT_DONE: "Copywriter",
    SCRIPT_REVIEW: "Brand Guard",
    RENDERING: "Dung video",
    RENDERED: "Dung video",
    PACKAGED: "Dong goi",
    PACKAGE_REVIEW: "Publisher",
    QUEUED: "Publisher",
    REJECTED: "Publisher",
}

STATE_LABELS: Mapping[str, str] = {
    NEW: "Mới nhận",
    TEXT_DONE: "Đã viết kịch bản",
    SCRIPT_REVIEW: "Chờ duyệt kịch bản",
    RENDERING: "Đang dựng video",
    RENDERED: "Đã dựng xong",
    PACKAGED: "Đã đóng gói",
    PACKAGE_REVIEW: "Chờ duyệt gói",
    QUEUED: "Đã xếp hàng đăng",
    REJECTED: "Bị từ chối",
}

# Tiền tố tiêu đề thẻ cho từng bước; bước đang chạy vẫn ở cột Triage nên tiêu đề
# phải nói rõ đang làm gì (ví dụ "🎬 Đang dựng · vn-0204 · …").
STEP_PREFIX: Mapping[str, str] = {
    NEW: "🆕 Mới nhận",
    TEXT_DONE: "✍️ Đã viết kịch bản",
    SCRIPT_REVIEW: "🔎 Chờ duyệt kịch bản",
    RENDERING: "🎬 Đang dựng",
    RENDERED: "🎬 Đã dựng xong",
    PACKAGED: "📦 Đã đóng gói",
    PACKAGE_REVIEW: "🔎 Chờ duyệt gói",
    QUEUED: "✅ Đã đăng",
}
BLOCKED_PREFIX = "⛔ Cần người xử lý"

_CONTENT_ID_RE = re.compile(r"^[a-z][a-z0-9]*-[0-9]{1,9}$", re.ASCII)
_BOARD_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$", re.ASCII)
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_PATH_RE = re.compile(r"(?<![\w.])/(?:[^\s/]+/)*[^\s/]*")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_+/=:-]{24,}")
_CHAT_ID_RE = re.compile(r"(?<![\d-])(?:-100\d{6,}|[1-9]\d{7,11})(?!\d)")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_HTML_TAG_RE = re.compile(r"<[^>]{0,300}>")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_SAFE_CHARS = frozenset(" .,:;!?'\"()[]-–—…«»&%+")
_ENABLED_VALUES = frozenset({"1", "true", "yes", "on"})

_LOG = logging.getLogger("kanban-mirror")


@dataclass(frozen=True)
class MirrorSettings:
    """Cấu hình không bí mật của service phản chiếu."""

    enabled: bool = False
    board: str = DEFAULT_BOARD
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    activity_file: str = DEFAULT_ACTIVITY_FILE
    hermes_home: str = DEFAULT_HERMES_HOME
    # State của mirror nằm ngoài HERMES_HOME (volume riêng), không lẫn dữ liệu Hermes.
    state_path: str = DEFAULT_STATE_PATH


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    return value.strip() if isinstance(value, str) else ""


def _enabled(value: object) -> bool:
    return isinstance(value, str) and value.strip().casefold() in _ENABLED_VALUES


def settings_from_env(env: Mapping[str, str]) -> MirrorSettings:
    """Đọc cấu hình; giá trị sai dùng mặc định an toàn thay vì làm chết vòng lặp."""
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    board = _env_text(env, BOARD_ENV) or DEFAULT_BOARD
    if not _BOARD_RE.fullmatch(board):
        _LOG.warning(
            "%s=%r không phải slug hợp lệ; dùng %s", BOARD_ENV, board, DEFAULT_BOARD
        )
        board = DEFAULT_BOARD
    raw_interval = _env_text(env, INTERVAL_ENV)
    interval = DEFAULT_INTERVAL_SECONDS
    if raw_interval:
        try:
            interval = int(raw_interval)
        except ValueError:
            _LOG.warning(
                "%s phải là số nguyên giây; dùng %s",
                INTERVAL_ENV,
                DEFAULT_INTERVAL_SECONDS,
            )
        else:
            interval = max(
                MIN_INTERVAL_SECONDS, min(MAX_INTERVAL_SECONDS, interval)
            )
    home = _env_text(env, HERMES_HOME_ENV) or DEFAULT_HERMES_HOME
    state_path = _env_text(env, STATE_ENV) or DEFAULT_STATE_PATH
    return MirrorSettings(
        enabled=_enabled(env.get(ENABLED_ENV)),
        board=board,
        interval_seconds=interval,
        activity_file=(
            _env_text(env, ACTIVITY_FILE_ENV) or DEFAULT_ACTIVITY_FILE
        ),
        hermes_home=home,
        state_path=state_path,
    )


# ------------------------------------------------------------------ làm sạch


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _sanitize_text(value: object, *, limit: int = MAX_NOTE_CHARS) -> str:
    """Bỏ link, path tuyệt đối, token, chat id và ký tự điều khiển."""
    text = value if isinstance(value, str) else str(value)
    text = unicodedata.normalize("NFC", text)
    text = _CONTROL_RE.sub(" ", text)
    text = _MARKDOWN_LINK_RE.sub(r"\1", text)
    text = _URL_RE.sub("[url]", text)
    text = _PATH_RE.sub("[path]", text)
    text = _TOKEN_RE.sub("[token]", text)
    text = _CHAT_ID_RE.sub("[chat]", text)
    return _truncate(" ".join(text.split()), limit)


def _sanitize_link(value: object, *, limit: int = MAX_LINK_CHARS) -> str:
    """Link/mã đăng: giữ URL công khai, bỏ chat id, path và token."""
    text = value if isinstance(value, str) else str(value)
    text = unicodedata.normalize("NFC", text)
    text = _CONTROL_RE.sub(" ", text)
    if not re.match(r"^https?://", text.strip(), re.IGNORECASE):
        text = _PATH_RE.sub("[path]", text)
    text = _TOKEN_RE.sub("[token]", text)
    text = _CHAT_ID_RE.sub("[chat]", text)
    return _truncate(" ".join(text.split()), limit)


def _plain_title(value: object, *, limit: int = MAX_TITLE_CHARS) -> str:
    text = _sanitize_text(value, limit=limit * 3)
    text = _HTML_TAG_RE.sub(" ", text)
    safe: list[str] = []
    for char in text:
        if char.isprintable() and unicodedata.category(char)[0] != "C":
            safe.append(char if char.isalnum() or char in _SAFE_CHARS else " ")
    return _truncate(" ".join("".join(safe).split()), limit)


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _as_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _format_seconds(value: object) -> str:
    number = _as_float(value)
    if number is None or number < 0:
        return "…"
    seconds = int(round(number))
    if seconds < 60:
        return f"{seconds} giây"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} phút {seconds} giây"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} giờ {minutes} phút"


def _format_time(epoch: object) -> str:
    number = _as_float(epoch)
    if number is None:
        return "…"
    moment = datetime.fromtimestamp(number, tz=timezone.utc)
    return moment.strftime("%d/%m %H:%M UTC")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ dữ liệu vào


def _read_activity(path: str) -> list[dict[str, Any]]:
    """Đọc dòng thời gian; tệp thiếu/hỏng trả danh sách rỗng, không ném."""
    try:
        raw_text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        _LOG.debug("chưa có %s; chờ Ops ghi nhịp đầu", path)
        return []
    except (OSError, UnicodeDecodeError) as exc:
        _LOG.warning("không đọc được dòng thời gian %s (%s)", path, type(exc).__name__)
        return []
    try:
        data = json.loads(raw_text)
    except ValueError:
        _LOG.warning("dòng thời gian %s không phải JSON hợp lệ; bỏ nhịp này", path)
        return []
    if not isinstance(data, Mapping) or data.get("version") != ACTIVITY_VERSION:
        _LOG.warning("dòng thời gian %s sai phiên bản; bỏ nhịp này", path)
        return []
    jobs = data.get("jobs")
    if not isinstance(jobs, list):
        _LOG.warning("dòng thời gian %s thiếu danh sách jobs; bỏ nhịp này", path)
        return []
    return [job for job in jobs[:MAX_JOBS] if isinstance(job, Mapping)]


def _normalize_event(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    event_id = _as_int(raw.get("id"))
    at = _as_float(raw.get("at"))
    to_state = raw.get("to")
    from_state = raw.get("from")
    if event_id is None or event_id < 1 or at is None:
        return None
    if not isinstance(to_state, str) or to_state not in OPS_STATES:
        return None
    if from_state is not None and (
        not isinstance(from_state, str) or from_state not in OPS_STATES
    ):
        return None
    note = raw.get("note")
    seconds = _as_float(raw.get("seconds"))
    return {
        "id": event_id,
        "at": at,
        "from": from_state,
        "to": to_state,
        "note": (
            _sanitize_text(note, limit=MAX_NOTE_CHARS) if isinstance(note, str) else None
        ),
        "seconds": None if seconds is None else max(0.0, seconds),
    }


def _normalize_job(raw: Mapping[str, Any]) -> dict[str, Any] | None:
    content_id = raw.get("content_id")
    if not isinstance(content_id, str) or not _CONTENT_ID_RE.fullmatch(content_id):
        return None
    state = raw.get("state")
    if not isinstance(state, str) or state not in OPS_STATES:
        return None
    card_number = _as_int(raw.get("card_number"))
    if card_number is None or card_number < 1:
        return None
    title = _plain_title(raw.get("title") if isinstance(raw.get("title"), str) else content_id)
    events: list[dict[str, Any]] = []
    raw_events = raw.get("events")
    if isinstance(raw_events, list):
        for item in raw_events:
            event = _normalize_event(item)
            if event is not None:
                events.append(event)
    events.sort(key=lambda item: item["id"])
    events = events[-MAX_EVENTS_PER_JOB:]
    attempts = _as_int(raw.get("step_attempts")) or 0
    last_error = raw.get("last_error")
    brand_guard = raw.get("brand_guard")
    approvals = raw.get("approvals")
    publish_link = raw.get("publish_link")
    return {
        "content_id": content_id,
        "card_number": card_number,
        "title": title or content_id,
        "state": state,
        "active": bool(raw.get("active")),
        "stopped": bool(raw.get("stopped")),
        "step_attempts": max(0, attempts),
        "last_error": (
            _sanitize_text(last_error, limit=MAX_ERROR_CHARS)
            if isinstance(last_error, str) and last_error.strip()
            else None
        ),
        "updated_at": _as_float(raw.get("updated_at")),
        "brand_guard": (
            _normalize_brand_guard(brand_guard)
            if isinstance(brand_guard, Mapping)
            else None
        ),
        "approvals": (
            _normalize_approvals(approvals) if isinstance(approvals, list) else []
        ),
        "publish_link": (
            _sanitize_link(publish_link)
            if isinstance(publish_link, str) and publish_link.strip()
            else None
        ),
        "events": events,
    }


def _normalize_brand_guard(raw: Mapping[str, Any]) -> dict[str, Any] | None:
    score = _as_int(raw.get("score"))
    if score is None or not 1 <= score <= 5:
        score = None
    threshold = _as_int(raw.get("threshold"))
    if threshold is None or not 1 <= threshold <= 5:
        threshold = None
    passed = raw.get("passed")
    if not isinstance(passed, bool):
        passed = None
    if score is None and threshold is None and passed is None:
        return None
    return {"score": score, "threshold": threshold, "passed": passed}


def _normalize_approvals(raw: list[object]) -> list[dict[str, Any]]:
    waits: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        kind = item.get("kind")
        if kind not in ("script", "package"):
            continue
        state = item.get("state")
        waits.append(
            {
                "kind": kind,
                "state": (
                    _sanitize_text(state, limit=40)
                    if isinstance(state, str) and state.strip()
                    else None
                ),
                "sent_at": _as_float(item.get("sent_at")),
                "decided_at": _as_float(item.get("decided_at")),
                "wait_seconds": _as_float(item.get("wait_seconds")),
            }
        )
    return waits


# ------------------------------------------------------------------ CLI Hermes


@dataclass(frozen=True)
class CliResult:
    ok: bool
    stdout: str
    stderr: str


class HermesCli:
    """Gọi ``hermes kanban …`` qua subprocess; không bao giờ dùng shell."""

    def __init__(self, board: str, *, timeout: float = CLI_TIMEOUT_SECONDS) -> None:
        self._board = board
        self._timeout = timeout

    def _run(self, args: Sequence[str]) -> CliResult:
        command = ["hermes", "kanban", "--board", self._board, *args]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            _LOG.warning("hermes kanban %s quá %.0f giây", args[0], self._timeout)
            return CliResult(False, "", "timeout")
        except OSError as exc:
            _LOG.warning("không chạy được hermes kanban %s (%s)", args[0], type(exc).__name__)
            return CliResult(False, "", type(exc).__name__)
        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
        if completed.returncode != 0:
            _LOG.warning(
                "hermes kanban %s lỗi rc=%s: %s",
                args[0],
                completed.returncode,
                _sanitize_text(stderr or stdout, limit=300),
            )
            return CliResult(False, stdout, stderr)
        return CliResult(True, stdout, stderr)

    def board_slugs(self) -> list[str] | None:
        result = self._run(["boards", "list", "--json"])
        if not result.ok:
            return None
        try:
            data = json.loads(result.stdout)
        except ValueError:
            return None
        if isinstance(data, Mapping) and isinstance(data.get("boards"), list):
            data = data["boards"]
        slugs: list[str] = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, Mapping) and isinstance(item.get("slug"), str):
                    slugs.append(item["slug"])
                elif isinstance(item, str):
                    slugs.append(item)
        return slugs

    def create_board(self) -> bool:
        result = self._run(
            ["boards", "create", self._board, "--name", BOARD_DISPLAY_NAME]
        )
        return result.ok

    def create_task(
        self,
        *,
        content_id: str,
        title: str,
        body: str,
        assignee: str,
        cycle: int,
    ) -> dict[str, Any] | None:
        """Tạo thẻ ở Triage; không bao giờ dùng ``--initial-status running``.

        Hermes v0.22.5 ánh xạ ``running`` khi tạo thành ``ready`` — trạng thái mà
        bộ điều phối có thể nhận và khởi chạy agent. Khóa idempotency kèm thế hệ
        ``g<cycle>`` để lần tạo lại sau archive không gặp thẻ đã archive.
        """
        args = [
            "create",
            "--json",
            "--idempotency-key",
            f"ops:{content_id}:g{max(1, int(cycle))}",
            "--created-by",
            "ops",
            "--assignee",
            assignee,
            "--body",
            _truncate(body, MAX_BODY_CHARS),
            "--triage",
            _truncate(title, MAX_TITLE_CHARS),
        ]
        result = self._run(args)
        if not result.ok:
            return None
        try:
            payload = json.loads(result.stdout)
        except ValueError:
            _LOG.warning("create --json trả về không phải JSON")
            return None
        return payload if isinstance(payload, Mapping) else None

    def edit_task(self, task_id: str, *, title: str, body: str) -> bool:
        result = self._run(
            [
                "edit",
                "--title",
                _truncate(title, MAX_TITLE_CHARS),
                "--body",
                _truncate(body, MAX_BODY_CHARS),
                task_id,
            ]
        )
        return result.ok

    def assign_task(self, task_id: str, assignee: str) -> bool:
        return self._run(["assign", task_id, assignee]).ok

    def comment(self, task_id: str, *, author: str, text: str) -> bool:
        result = self._run(
            [
                "comment",
                "--author",
                author,
                "--max-len",
                str(MAX_COMMENT_CHARS),
                task_id,
                _truncate(text, MAX_COMMENT_CHARS),
            ]
        )
        return result.ok

    def request_review(self, task_id: str) -> bool:
        return self._run(["request-review", "--force", task_id]).ok

    def block_task(self, task_id: str, reason: str) -> bool:
        return self._run(
            ["block", "--kind", "capability", task_id, _truncate(reason, 400)]
        ).ok

    def complete_task(self, task_id: str, result: str) -> bool:
        return self._run(
            ["complete", "--result", _truncate(result, 400), task_id]
        ).ok

    def archive_task(self, task_id: str) -> CliResult:
        return self._run(["archive", task_id])


def _archive_ok(result: CliResult) -> bool:
    """Archive thành công hoặc thẻ đã archive từ trước đều coi là xong."""
    if result.ok:
        return True
    message = f"{result.stdout}\n{result.stderr}".casefold()
    return "already archived" in message or "đã archive" in message


def _task_id_of(payload: Mapping[str, Any]) -> str | None:
    for key in ("id", "task_id"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    task = payload.get("task")
    if isinstance(task, Mapping):
        return _task_id_of(task)
    return None


def _last_event_id(job: Mapping[str, Any]) -> int:
    events = job.get("events")
    if not isinstance(events, Sequence):
        return 0
    ids = [
        event["id"]
        for event in events
        if isinstance(event, Mapping) and isinstance(event.get("id"), int)
    ]
    return max(ids, default=0)


# ------------------------------------------------------------------ ánh xạ


def desired_status(job: Mapping[str, Any]) -> str:
    """Cột đích theo trạng thái Ops, chỉ dùng các chuyển an toàn của v0.22.5.

    Mọi bước đang chạy (kể cả mới nhận, đã viết, đang/đã dựng, đang/đã đóng gói)
    đều ở Triage; tên bước nằm ở tiêu đề thẻ. Chỉ hai bước chờ duyệt sang Review,
    job dừng/từ chối sang Blocked và đã đăng sang Done.
    """
    state = job["state"]
    if job.get("stopped") or state == REJECTED:
        return BLOCKED
    if state == QUEUED:
        return DONE
    if state in (SCRIPT_REVIEW, PACKAGE_REVIEW):
        return REVIEW
    return TRIAGE


def persona_for(state: str) -> str:
    return PERSONA_BY_STATE.get(state, "Publisher")


def _task_title(job: Mapping[str, Any]) -> str:
    """Tiêu đề thẻ: bước hiện tại · content_id · tiêu đề đã lọc."""
    if job.get("stopped") or job["state"] == REJECTED:
        prefix = BLOCKED_PREFIX
    else:
        prefix = STEP_PREFIX.get(job["state"], "🔄 Đang xử lý")
    title = _plain_title(job["title"])
    return _truncate(f"{prefix} · {job['content_id']} · {title}", MAX_TITLE_CHARS)


def _approval_line(item: Mapping[str, Any]) -> str:
    kind = "kịch bản" if item.get("kind") == "script" else "gói"
    state = item.get("state")
    if state is None:
        return f"{kind}: chưa gửi"
    if item.get("wait_seconds") is not None and state == "pending":
        return f"{kind}: đang chờ {_format_seconds(item['wait_seconds'])}"
    decision = {
        "approved": "đã duyệt",
        "rejected": "bị từ chối",
        "expired": "hết hiệu lực",
        "pending": "đang chờ",
    }.get(str(state), str(state))
    waited = ""
    if item.get("wait_seconds") is not None:
        waited = f" sau {_format_seconds(item['wait_seconds'])}"
    return f"{kind}: {decision}{waited}"


def build_body(job: Mapping[str, Any]) -> str:
    """Bảng chi tiết ngắn trên thân thẻ; mọi chuỗi đã được làm sạch."""
    lines = [
        f"**Video:** {job['title']}",
        f"**Mã nội dung:** `{job['content_id']}` · thẻ #{job['card_number']}",
        f"**Bước hiện tại:** {STATE_LABELS.get(job['state'], job['state'])}",
        f"**Số lần thử:** {job['step_attempts']}",
    ]
    guard = job.get("brand_guard") or {}
    if guard.get("score") is not None:
        verdict = "đạt" if guard.get("passed") else "chưa đạt"
        threshold = (
            f", ngưỡng {guard['threshold']}" if guard.get("threshold") else ""
        )
        lines.append(
            f"**Brand Guard:** {guard['score']}/5{threshold} ({verdict})"
        )
    else:
        lines.append("**Brand Guard:** chưa có điểm")
    for item in job.get("approvals") or []:
        lines.append(f"**Duyệt:** {_approval_line(item)}")
    lines.append(
        f"**Lỗi cuối:** {job['last_error'] or 'không có'}"
    )
    if job.get("publish_link"):
        lines.append(f"**Link đăng:** {job['publish_link']}")
    lines.append(f"**Cập nhật:** {_format_time(job.get('updated_at'))}")
    steps = [event for event in job.get("events") or [] if event.get("seconds") is not None]
    if steps:
        lines.extend(["", "| Bước | Thời gian |", "| --- | --- |"])
        for event in steps[-10:]:
            start = STATE_LABELS.get(event["from"], event["from"] or "mới")
            end = STATE_LABELS.get(event["to"], event["to"])
            lines.append(f"| {start} → {end} | {_format_seconds(event['seconds'])} |")
    return _truncate("\n".join(lines), MAX_BODY_CHARS)


def build_comment(job: Mapping[str, Any], event: Mapping[str, Any]) -> str:
    start = STATE_LABELS.get(event["from"], event["from"] or "mới")
    end = STATE_LABELS.get(event["to"], event["to"])
    parts = [f"🔄 {start} → {end}"]
    if event.get("seconds") is not None:
        parts.append(f"⏱ {_format_seconds(event['seconds'])}")
    if job.get("step_attempts"):
        parts.append(f"lần thử {job['step_attempts']}")
    parts.append(_format_time(event["at"]))
    line = " · ".join(parts)
    note = event.get("note")
    if note:
        line = f"{line}\n{note}"
    return _truncate(line, MAX_COMMENT_CHARS)


# ------------------------------------------------------------------ trạng thái


def _load_state(path: str, board: str) -> dict[str, Any]:
    empty = {"version": STATE_VERSION, "board": board, "jobs": {}}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return empty
    except (OSError, UnicodeDecodeError):
        _LOG.warning("không đọc được trạng thái mirror; bắt đầu lại")
        return empty
    try:
        data = json.loads(text)
    except ValueError:
        _LOG.warning("trạng thái mirror không phải JSON; bắt đầu lại")
        return empty
    if (
        not isinstance(data, Mapping)
        or data.get("version") != STATE_VERSION
        or not isinstance(data.get("jobs"), Mapping)
    ):
        return empty
    return {"version": STATE_VERSION, "board": board, "jobs": dict(data["jobs"])}


def _write_state(path: str, state: Mapping[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        prefix=".kanban-mirror-", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o644)
        os.replace(temp_path, target)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


# ------------------------------------------------------------------ khóa một tiến trình


def _lock_path(state_path: str) -> str:
    return f"{state_path}{LOCK_SUFFIX}"


def _acquire_lock(state_path: str) -> Any | None:
    """Khóa độc quyền không chờ; ``None`` nghĩa là đã có tiến trình khác giữ."""
    path = Path(_lock_path(state_path))
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+", encoding="utf-8")
    if fcntl is None:
        return handle
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def _release_lock(handle: Any | None) -> None:
    if handle is None:
        return
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        handle.close()


# ------------------------------------------------------------------ mirror


class KanbanMirror:
    """Một nhịp: đọc dòng thời gian → bảo đảm board/thẻ → phản chiếu trạng thái."""

    def __init__(
        self,
        settings: MirrorSettings,
        *,
        cli: HermesCli | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(settings, MirrorSettings):
            raise TypeError("settings phải là MirrorSettings")
        self._settings = settings
        self._cli = cli or HermesCli(settings.board)
        self._clock = clock
        self._sleep = sleep
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> int:
        """Vòng lặp chính; tắt thì thoát 0, lỗi một nhịp chỉ ghi log."""
        if not self._settings.enabled:
            _LOG.info("kanban-mirror tắt: %s chưa bật", ENABLED_ENV)
            return 0
        if shutil.which("hermes") is None:
            _LOG.error("không thấy CLI hermes trên PATH; kanban-mirror dừng")
            return 2
        try:
            lock = _acquire_lock(self._settings.state_path)
        except OSError as exc:
            _LOG.error(
                "không tạo được khóa %s (%s); kanban-mirror dừng",
                _lock_path(self._settings.state_path),
                type(exc).__name__,
            )
            return 2
        if lock is None:
            _LOG.warning(
                "một tiến trình kanban-mirror khác đang giữ %s; thoát",
                _lock_path(self._settings.state_path),
            )
            return 0
        try:
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception as exc:  # noqa: BLE001 - vòng lặp không được chết
                    _LOG.error("nhịp phản chiếu lỗi %s; thử lại", type(exc).__name__)
                if self._stop.wait(self._settings.interval_seconds):
                    break
        finally:
            _release_lock(lock)
        return 0

    def tick(self) -> list[str]:
        """Một nhịp; trả ``content_id`` đã phản chiếu để test/log."""
        if not self._settings.enabled:
            return []
        raw_jobs = _read_activity(self._settings.activity_file)
        if not raw_jobs:
            return []
        jobs = [
            job
            for job in (_normalize_job(raw) for raw in raw_jobs)
            if job is not None
        ]
        if not jobs:
            return []
        if not self._ensure_board():
            return []
        state = _load_state(self._settings.state_path, self._settings.board)
        touched: list[str] = []
        for job in jobs:
            try:
                if self._mirror_job(job, state):
                    touched.append(job["content_id"])
            except Exception as exc:  # noqa: BLE001
                _LOG.error(
                    "job %s lỗi %s; bỏ qua nhịp này",
                    job["content_id"],
                    type(exc).__name__,
                )
        self._prune_state(state, jobs)
        _write_state(self._settings.state_path, state)
        return touched

    def _ensure_board(self) -> bool:
        slugs = self._cli.board_slugs()
        if slugs is not None and self._settings.board in slugs:
            return True
        if self._cli.create_board():
            _LOG.info("đã tạo board %s", self._settings.board)
            return True
        slugs = self._cli.board_slugs()
        return slugs is not None and self._settings.board in slugs

    def _prune_state(
        self, state: dict[str, Any], jobs: Sequence[Mapping[str, Any]]
    ) -> None:
        records = state.get("jobs")
        if not isinstance(records, dict):
            state["jobs"] = {}
            return
        seen = {job["content_id"] for job in jobs}
        for content_id in list(records):
            if content_id not in seen and not isinstance(records[content_id], dict):
                records.pop(content_id, None)
        if len(records) <= MAX_STATE_JOBS:
            return
        ordered = sorted(
            records.items(),
            key=lambda item: float(item[1].get("last_seen_at") or 0.0),
        )
        for content_id, _ in ordered[: len(records) - MAX_STATE_JOBS]:
            records.pop(content_id, None)

    def _mirror_job(self, job: Mapping[str, Any], state: dict[str, Any]) -> bool:
        content_id = job["content_id"]
        records = state["jobs"]
        record = records.get(content_id)
        if not isinstance(record, dict):
            record = {}
            records[content_id] = record
        record["last_seen_at"] = self._clock()

        desired = desired_status(job)
        if not record.get("task_id"):
            if not self._create_task(job, record, state):
                return False
        else:
            current = record.get("status") or TRIAGE
            if current != desired and not self._transition(
                job, desired, current, record, state
            ):
                return False

        persona = persona_for(job["state"])
        if record.get("assignee") != persona:
            if self._cli.assign_task(record["task_id"], persona):
                record["assignee"] = persona
                _write_state(self._settings.state_path, state)
            else:
                return False

        title = _task_title(job)
        body = build_body(job)
        body_hash = _hash(body)
        if record.get("body_hash") != body_hash or record.get("title_hash") != _hash(title):
            if self._cli.edit_task(record["task_id"], title=title, body=body):
                record["title_hash"] = _hash(title)
                record["body_hash"] = body_hash
                _write_state(self._settings.state_path, state)
            else:
                return False

        last_event_id = _as_int(record.get("last_event_id")) or 0
        for event in job["events"]:
            if event["id"] <= last_event_id:
                continue
            author = persona_for(event["to"])
            if not self._cli.comment(
                record["task_id"], author=author, text=build_comment(job, event)
            ):
                return False
            record["last_event_id"] = event["id"]
            _write_state(self._settings.state_path, state)
        return True

    def _create_task(
        self,
        job: Mapping[str, Any],
        record: dict[str, Any],
        state: dict[str, Any],
    ) -> bool:
        """Tạo thẻ Triage rồi áp bước đích nếu cần.

        Luôn ghi trạng thái **mirror muốn** (Triage/Review/Blocked/Done), không lấy
        trạng thái CLI trả về: v0.22.5 có thể trả ``ready`` cho ``running``, và tin
        vào nó sẽ làm mirror archive/tạo lại mỗi nhịp.
        """
        desired = desired_status(job)
        cycle = _as_int(record.get("cycle"))
        if cycle is None or cycle < 1:
            cycle = 1
        record["cycle"] = cycle
        payload = self._cli.create_task(
            content_id=job["content_id"],
            title=_task_title(job),
            body=build_body(job),
            assignee=persona_for(job["state"]),
            cycle=cycle,
        )
        if payload is None:
            return False
        task_id = _task_id_of(payload)
        if task_id is None:
            _LOG.warning("create --json thiếu id task cho %s", job["content_id"])
            return False
        record.update(
            {
                "task_id": task_id,
                "status": TRIAGE,
                "assignee": persona_for(job["state"]),
                "last_event_id": 0,
                "body_hash": _hash(build_body(job)),
                "title_hash": _hash(_task_title(job)),
            }
        )
        _write_state(self._settings.state_path, state)
        if desired == TRIAGE:
            return True
        return self._transition(job, desired, TRIAGE, record, state)

    def _transition(
        self,
        job: Mapping[str, Any],
        desired: str,
        current: str | None,
        record: dict[str, Any],
        state: dict[str, Any],
    ) -> bool:
        task_id = record["task_id"]
        if desired == current:
            return True
        if desired == TRIAGE:
            return self._recreate_guarded(job, record, state)
        if desired == REVIEW:
            if current == TRIAGE:
                if not self._cli.request_review(task_id):
                    return False
                record["status"] = REVIEW
                _write_state(self._settings.state_path, state)
                return True
            return self._recreate_guarded(job, record, state)
        if desired == BLOCKED:
            if current in (TRIAGE, REVIEW):
                reason = job.get("last_error") or "Cần người xử lý"
                if not self._cli.block_task(task_id, reason):
                    return False
                record["status"] = BLOCKED
                _write_state(self._settings.state_path, state)
                return True
            return self._recreate_guarded(job, record, state)
        if desired == DONE:
            if current in (TRIAGE, REVIEW, BLOCKED):
                if not self._cli.complete_task(
                    task_id, "Đã đăng theo dây chuyền Ops"
                ):
                    return False
                record["status"] = DONE
                _write_state(self._settings.state_path, state)
                return True
            return self._recreate_guarded(job, record, state)
        return False

    def _recreate_guarded(
        self,
        job: Mapping[str, Any],
        record: dict[str, Any],
        state: dict[str, Any],
    ) -> bool:
        """Chỉ archive/tạo lại một lần cho mỗi chuyển thật của Dispatcher.

        Không có sự kiện mới thì không có chuyển mới; lặp lại archive/create mỗi
        nhịp chỉ tạo thẻ rác và làm chậm board.
        """
        event_id = _last_event_id(job)
        if record.get("recreate_event") == event_id and record.get("task_id"):
            _LOG.debug(
                "job %s đã tạo lại cho sự kiện %s; bỏ qua",
                job["content_id"],
                event_id,
            )
            return True
        return self._recreate(job, record, state, event_id)

    def _recreate(
        self,
        job: Mapping[str, Any],
        record: dict[str, Any],
        state: dict[str, Any],
        event_id: int,
    ) -> bool:
        """Archive rồi tạo lại khi CLI không có lệnh chuyển an toàn.

        ``unblock``/``promote``/``reopen-review`` đều đưa thẻ về ``ready`` nên không
        dùng. Thẻ cũ được archive và thẻ mới dùng khóa idempotency kèm thế hệ
        ``ops:<content_id>:g<cycle>``; toàn bộ sự kiện được phát lại thành bình luận.
        """
        old_id = record.get("task_id")
        if old_id:
            result = self._cli.archive_task(old_id)
            if not _archive_ok(result):
                return False
        cycle = (_as_int(record.get("cycle")) or 1) + 1
        record.update(
            {
                "task_id": None,
                "status": None,
                "assignee": None,
                "last_event_id": 0,
                "body_hash": None,
                "title_hash": None,
                "cycle": cycle,
            }
        )
        _write_state(self._settings.state_path, state)
        if not self._create_task(job, record, state):
            return False
        record["recreate_event"] = event_id
        return True


# ------------------------------------------------------------------ vào chương trình


def main(env: Mapping[str, str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = settings_from_env(dict(os.environ) if env is None else env)
    mirror = KanbanMirror(settings)

    def stop(signum: int, frame: object) -> None:  # noqa: ARG001
        _LOG.info("nhận tín hiệu %s; dừng kanban-mirror", signum)
        mirror.stop()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    return mirror.run()


if __name__ == "__main__":
    sys.exit(main())
