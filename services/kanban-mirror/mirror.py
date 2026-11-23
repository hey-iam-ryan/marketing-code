"""Phản chiếu dây chuyền Ops lên board Kanban của Hermes (T067, phase 02).

Service này **chỉ đọc** dòng thời gian JSON do Dispatcher ghi trên volume
``ops-status`` (``DISPATCHER_ACTIVITY_FILE``), rồi gọi CLI chính thức
``hermes kanban …`` để cập nhật một thẻ cho mỗi ``content_id``. Không mở
``kanban.db``, không ghi SQLite, không gọi mạng, không mount Docker socket.

Từ T069 (phase 02 của plan ``261117-1352-kanban-control-surface``), service cũng
làm **bảng điều khiển**: thẻ do người/Hermes tạo ở ``ready`` được ghi thành yêu
cầu ``create`` cho Ops (không token trong mirror); kết quả ``created`` biến chính
thẻ đó thành thẻ của video, kết quả ``rejected``/``error`` chặn thẻ kèm lý do, và
thẻ bị Giám đốc lưu trữ được ghi yêu cầu ``cancel``. Nội dung thẻ là **dữ liệu**,
không phải chỉ dẫn: mirror chỉ chuyển tiêu đề/thân thẻ qua tệp JSON, Ops làm sạch.

An toàn:

* Board không tự chạy agent. Bộ điều phối Kanban của Hermes phải tắt
  (``HERMES_KANBAN_DISPATCH_IN_GATEWAY=false`` trong compose) và assignee là
  tên hiển thị của nhân viên (``✍️ Copywriter``, ``🛡️ Brand Guard``, …), không
  phải profile Hermes. Mọi bước chạy trong Ops bằng code.
* Không bao giờ gọi ``unblock``, ``promote`` hay ``reopen-review`` — các lệnh
  này đưa thẻ về ``ready`` và có thể khiến Hermes khởi chạy agent. Thẻ vừa được
  nhận từ board bị chặn ``needs_input`` ngay và giữ ở Blocked cho tới khi
  ``complete`` sang Done; v0.22.5 không có chuyển an toàn ``blocked → triage``.
* Không bao giờ tạo thẻ ở ``ready``: Hermes v0.22.5 biến
  ``create --initial-status running`` thành ``ready`` (``initial_task_state``),
  nên bước đang chạy tạo bằng ``--triage``, còn job đã ở bước cuối (đã đăng, từ
  chối, chờ duyệt) tạo bằng ``--initial-status blocked``; chỉ ``blocked`` và
  ``triage`` là trạng thái khởi tạo an toàn.
* ``request-review``/``block`` của v0.22.5 chỉ nhận ``running|ready``, nên thẻ
  chờ Giám đốc duyệt nằm ở **Blocked** với tiêu đề ``⏳ Script review …`` thay vì
  tạo ``ready`` để vào cột Review. Xem ``README.md``.
* CLI lỗi chỉ ghi log và thử lại nhịp sau; vòng lặp không chết.

Ánh xạ trạng thái và cách chuyển được ghi trong ``README.md`` cùng thư mục.
"""

from __future__ import annotations

import functools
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
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    import fcntl
except ImportError:  # pragma: no cover - service chạy Linux; test có fcntl
    fcntl = None  # type: ignore[assignment]

ENABLED_ENV = "KANBAN_MIRROR_ENABLED"
BOARD_ENV = "KANBAN_MIRROR_BOARD"
INTERVAL_ENV = "KANBAN_MIRROR_INTERVAL_SECONDS"
ACTIVITY_FILE_ENV = "DISPATCHER_ACTIVITY_FILE"
BOTTLENECK_FILE_ENV = "KANBAN_BOTTLENECK_FILE"
COMMENT_IDEAS_FILE_ENV = "KANBAN_COMMENT_IDEAS_FILE"
INTAKE_DIR_ENV = "KANBAN_INTAKE_DIR"
SWITCH_CURRENT_ENV = "KANBAN_MIRROR_SWITCH_CURRENT"
HERMES_HOME_ENV = "HERMES_HOME"

DEFAULT_BOARD = "phong-marketing"
DEFAULT_INTERVAL_SECONDS = 30
MIN_INTERVAL_SECONDS = 10
MAX_INTERVAL_SECONDS = 3600
DEFAULT_ACTIVITY_FILE = "/ops-status/dispatcher-activity.json"
DEFAULT_BOTTLENECK_FILE = "/ops-status/kanban-bottleneck.json"
DEFAULT_COMMENT_IDEAS_FILE = "/ops-status/kanban-comment-ideas.json"
DEFAULT_INTAKE_DIR = "/kanban-intake"
DEFAULT_HERMES_HOME = "/opt/data"
DEFAULT_TIMEZONE = "Asia/Ho_Chi_Minh"
BOARD_DISPLAY_NAME = "Phòng Marketing"
BOARD_DESCRIPTION = (
    "Video pipeline: each card is one video; cards in Ready start the run;"
    " approvals use Telegram buttons"
)
BOARD_ICON = "🎬"
DEFAULT_STATE_PATH = "/state/state.json"
STATE_ENV = "KANBAN_MIRROR_STATE_PATH"
LOCK_SUFFIX = ".lock"
STATE_VERSION = 1
# Bản thấp nhất của feed Ops mà mirror đọc được. Ops ghi ``version: 2`` (T078 thêm
# bước con, cổng, hash, vai và videoId/publishAt theo kiểu cộng thêm); mirror nhận
# mọi bản ``>= 1`` vì trường lạ bị bỏ qua, nhờ vậy Ops nâng version không cần chờ
# mirror. Chỉ từ chối bản cũ hơn hoặc giá trị không phải số nguyên.
ACTIVITY_MIN_VERSION = 1
BOTTLENECK_VERSION = 1
COMMENT_IDEAS_VERSION = 1
MAX_COMMENT_IDEAS_PER_WEEK = 3
MAX_COMMENT_IDEA_RECORDS = 200
COMMENT_IDEA_TITLE_PREFIX = "💬 Viewer request · "
COMMENT_IDEA_CREATED_BY = "analyst"
MAX_JOBS = 200
MAX_EVENTS_PER_JOB = 50
MAX_TITLE_CHARS = 80
MAX_BODY_CHARS = 2000
MAX_COMMENT_CHARS = 1200
MAX_NOTE_CHARS = 200
MAX_ERROR_CHARS = 600
MAX_LINK_CHARS = 200
CLI_TIMEOUT_SECONDS = 30
MAX_STATE_JOBS = 2000
CONTENT_REPO_URL = "https://github.com/hey-iam-ryan/marketing-code"
SUMMARY_TITLE = "📊 7-day bottleneck"
SUMMARY_ASSIGNEE = "👔 Giám đốc"
SUMMARY_IDEMPOTENCY = "ops:summary:bottleneck"

# Hợp đồng tệp với Ops (phase 01, ``services/ops/kanban_intake.py``). Mirror là bên
# ghi ``requests/`` và đọc ``results/``; token Issue chỉ nằm ở Ops.
INTAKE_VERSION = 1
INTAKE_CREATE = "create"
INTAKE_CANCEL = "cancel"
INTAKE_CREATED = "created"
INTAKE_CANCELLED = "cancelled"
INTAKE_REJECTED = "rejected"
INTAKE_ERROR = "error"
INTAKE_RESULT_STATUSES = frozenset(
    {INTAKE_CREATED, INTAKE_CANCELLED, INTAKE_REJECTED, INTAKE_ERROR}
)
INTAKE_PROCESSED_PHASES = frozenset(
    {INTAKE_CREATED, INTAKE_CANCELLED, INTAKE_REJECTED, INTAKE_ERROR}
)
INTAKE_OPS_CREATED_BY = "ops"
MAX_INTAKE_TITLE_CHARS = 120
MAX_INTAKE_BODY_CHARS = 8000
MAX_INTAKE_FILE_BYTES = 64 * 1024
MAX_INTAKE_MESSAGE_CHARS = 300
WAITING_TITLE_PREFIX = "⏳ Taking the job"
# Thẻ đang chạy từ bản trước mang tiền tố tiếng Việt; vẫn nhận để không lồng tiền tố.
LEGACY_WAITING_TITLE_PREFIXES = ("⏳ Đang nhận việc",)
REJECTED_TITLE_PREFIX = "⛔ Not accepted"
INTAKE_AUTHOR = "🤖 Kanban mirror"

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
    NEW: "✍️ Copywriter",
    TEXT_DONE: "🛡️ Brand Guard",
    SCRIPT_REVIEW: "👔 Giám đốc",
    RENDERING: "🎬 Dựng video",
    RENDERED: "🎬 Dựng video",
    PACKAGED: "📦 Đóng gói",
    PACKAGE_REVIEW: "👔 Giám đốc",
    QUEUED: "📌 Publisher",
    REJECTED: "📌 Publisher",
}

# Nhãn cố định của từng bước; tiêu đề thẻ dùng "<emoji> <nhãn> · <content_id> · …".
# Bước đang chạy vẫn ở cột Triage nên nhãn phải nói rõ đang làm gì.
STATE_LABELS: Mapping[str, str] = {
    NEW: "Writing",
    TEXT_DONE: "Brand Guard review",
    SCRIPT_REVIEW: "Script review",
    RENDERING: "Rendering",
    RENDERED: "Packaging",
    PACKAGED: "Package review",
    PACKAGE_REVIEW: "Package review",
    QUEUED: "Waiting to publish",
}

STATE_EMOJI: Mapping[str, str] = {
    NEW: "✍️",
    TEXT_DONE: "🛡️",
    SCRIPT_REVIEW: "⏳",
    RENDERING: "🎬",
    RENDERED: "📦",
    PACKAGED: "⏳",
    PACKAGE_REVIEW: "⏳",
    QUEUED: "📌",
}

BLOCKED_EMOJI = "🔴"
BLOCKED_LABEL = "Needs attention"
REJECTED_EMOJI = "⛔"
REJECTED_LABEL = "Rejected"
PUBLISHED_EMOJI = "✅"
PUBLISHED_LABEL = "Published"

# Ưu tiên Hermes sắp xếp giảm dần: chờ Giám đốc cao nhất, rồi bị chặn, đang chạy,
# cuối cùng là đã xong — để việc cần chú ý nằm trên cùng.
PRIORITY_REVIEW = 3
PRIORITY_BLOCKED = 2
PRIORITY_PROGRESS = 1
PRIORITY_DONE = 0

_CONTENT_ID_RE = re.compile(r"^[a-z][a-z0-9]*-[0-9]{1,9}$", re.ASCII)
_BOARD_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$", re.ASCII)
_IDEA_KEY_RE = re.compile(r"^[0-9a-f]{16}$", re.ASCII)
_ISO_WEEK_RE = re.compile(r"^[0-9]{4}-W[0-9]{2}$", re.ASCII)
_TASK_ID_RE = re.compile(r"^t_[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", re.ASCII)
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_PATH_RE = re.compile(r"(?<![\w.])/(?:[^\s/]+/)*[^\s/]*")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_+/=:-]{24,}")
_CHAT_ID_RE = re.compile(r"(?<![\d-])(?:-100\d{6,}|[1-9]\d{7,11})(?!\d)")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_HTML_TAG_RE = re.compile(r"<[^>]{0,300}>")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_SAFE_CHARS = frozenset(" .,:;!?'\"()[]-–—…«»&%+")
_ENABLED_VALUES = frozenset({"1", "true", "yes", "on"})
_DISABLED_VALUES = frozenset({"0", "false", "no", "off"})

_LOG = logging.getLogger("kanban-mirror")


@dataclass(frozen=True)
class MirrorSettings:
    """Cấu hình không bí mật của service phản chiếu."""

    enabled: bool = False
    board: str = DEFAULT_BOARD
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    activity_file: str = DEFAULT_ACTIVITY_FILE
    bottleneck_file: str = DEFAULT_BOTTLENECK_FILE
    comment_ideas_file: str = DEFAULT_COMMENT_IDEAS_FILE
    intake_dir: str = DEFAULT_INTAKE_DIR
    hermes_home: str = DEFAULT_HERMES_HOME
    timezone: str = DEFAULT_TIMEZONE
    switch_current: bool = True
    # State của mirror nằm ngoài HERMES_HOME (volume riêng), không lẫn dữ liệu Hermes.
    state_path: str = DEFAULT_STATE_PATH


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    return value.strip() if isinstance(value, str) else ""


def _enabled(value: object) -> bool:
    return isinstance(value, str) and value.strip().casefold() in _ENABLED_VALUES


def _flag(value: object, *, default: bool = True) -> bool:
    """Cờ mặc định bật; chỉ các giá trị tắt rõ ràng mới tắt."""
    if not isinstance(value, str) or not value.strip():
        return default
    return value.strip().casefold() not in _DISABLED_VALUES


@functools.lru_cache(maxsize=8)
def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"timezone không hợp lệ: {name!r}") from exc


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
    timezone = _env_text(env, "REPORT_TIMEZONE") or DEFAULT_TIMEZONE
    try:
        _zone(timezone)
    except ValueError:
        _LOG.warning(
            "REPORT_TIMEZONE=%r không hợp lệ; dùng %s", timezone, DEFAULT_TIMEZONE
        )
        timezone = DEFAULT_TIMEZONE
    return MirrorSettings(
        enabled=_enabled(env.get(ENABLED_ENV)),
        board=board,
        interval_seconds=interval,
        activity_file=(
            _env_text(env, ACTIVITY_FILE_ENV) or DEFAULT_ACTIVITY_FILE
        ),
        bottleneck_file=(
            _env_text(env, BOTTLENECK_FILE_ENV) or DEFAULT_BOTTLENECK_FILE
        ),
        comment_ideas_file=(
            _env_text(env, COMMENT_IDEAS_FILE_ENV) or DEFAULT_COMMENT_IDEAS_FILE
        ),
        intake_dir=_env_text(env, INTAKE_DIR_ENV) or DEFAULT_INTAKE_DIR,
        hermes_home=home,
        timezone=timezone,
        switch_current=_flag(env.get(SWITCH_CURRENT_ENV), default=True),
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
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {seconds}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


def _format_time(epoch: object, timezone: str = DEFAULT_TIMEZONE) -> str:
    number = _as_float(epoch)
    if number is None:
        return "…"
    moment = datetime.fromtimestamp(number, tz=_zone(timezone))
    return moment.strftime("%H:%M %d/%m")


def _seconds_label(value: object) -> str:
    number = _as_float(value)
    if number is None or number < 0:
        return "…"
    return f"{int(round(number))}s"


def _seconds_number(value: object) -> str:
    number = _as_float(value)
    if number is None or number < 0:
        return "…"
    return str(int(round(number)))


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
    version = data.get("version") if isinstance(data, Mapping) else None
    if (
        not isinstance(data, Mapping)
        or isinstance(version, bool)
        or not isinstance(version, int)
        or version < ACTIVITY_MIN_VERSION
    ):
        _LOG.warning("dòng thời gian %s sai phiên bản; bỏ nhịp này", path)
        return []
    jobs = data.get("jobs")
    if not isinstance(jobs, list):
        _LOG.warning("dòng thời gian %s thiếu danh sách jobs; bỏ nhịp này", path)
        return []
    return [job for job in jobs[:MAX_JOBS] if isinstance(job, Mapping)]


def _read_bottleneck(path: str) -> dict[str, Any] | None:
    """Đọc số liệu nút thắt Ops ghi; thiếu/hỏng thì bỏ qua, không ném."""
    try:
        raw_text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        _LOG.warning("không đọc được nút thắt %s (%s)", path, type(exc).__name__)
        return None
    try:
        data = json.loads(raw_text)
    except ValueError:
        _LOG.warning("nút thắt %s không phải JSON hợp lệ; bỏ nhịp này", path)
        return None
    if not isinstance(data, Mapping) or data.get("version") != BOTTLENECK_VERSION:
        _LOG.warning("nút thắt %s sai phiên bản; bỏ nhịp này", path)
        return None
    return dict(data)


def _read_comment_ideas(path: str) -> tuple[str, list[dict[str, Any]]] | None:
    """Đọc ý tưởng thẻ từ bình luận do Analyst ghi; thiếu/hỏng thì ``None``, không ném.

    Chủ đề là **dữ liệu** của người xem: không ghi vào log, chỉ đi qua bộ làm sạch tiêu đề.
    """
    try:
        raw_text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        _LOG.warning("không đọc được ý tưởng bình luận %s (%s)", path, type(exc).__name__)
        return None
    try:
        data = json.loads(raw_text)
    except ValueError:
        _LOG.warning("ý tưởng bình luận %s không phải JSON hợp lệ; bỏ qua", path)
        return None
    if (
        not isinstance(data, Mapping)
        or data.get("version") != COMMENT_IDEAS_VERSION
        or not isinstance(data.get("week"), str)
        or not _ISO_WEEK_RE.fullmatch(data["week"])
        or not isinstance(data.get("ideas"), list)
    ):
        _LOG.warning("ý tưởng bình luận %s sai định dạng/phiên bản; bỏ qua", path)
        return None
    ideas: list[dict[str, Any]] = []
    for raw in data["ideas"][:50]:
        if len(ideas) >= MAX_COMMENT_IDEAS_PER_WEEK:
            break
        if not isinstance(raw, Mapping):
            continue
        key = raw.get("key")
        topic = raw.get("topic")
        requests = _as_int(raw.get("requests"))
        videos = _as_int(raw.get("videos"))
        if (
            not isinstance(key, str)
            or not _IDEA_KEY_RE.fullmatch(key)
            or not isinstance(topic, str)
            or requests is None
            or requests < 1
            or videos is None
            or videos < 1
        ):
            continue
        ideas.append({"key": key, "topic": topic, "requests": requests, "videos": videos})
    return data["week"], ideas


def comment_idea_title(topic: str) -> str:
    """Tiêu đề thẻ ý tưởng; chủ đề rỗng sau khi làm sạch thì trả chuỗi rỗng."""
    clean = _plain_title(topic, limit=MAX_TITLE_CHARS - len(COMMENT_IDEA_TITLE_PREFIX))
    if not clean or not any(char.isalpha() for char in clean):
        return ""
    return COMMENT_IDEA_TITLE_PREFIX + clean


def build_comment_idea_body(topic: str, requests: int, videos: int, week: str) -> str:
    """Thân thẻ tiếng Anh; chủ đề đã làm sạch, đánh dấu rõ là dữ liệu của người xem."""
    clean = _plain_title(topic, limit=MAX_TITLE_CHARS)
    comments = "comment" if requests == 1 else "comments"
    video_word = "video" if videos == 1 else "videos"
    return "\n".join(
        [
            f"Viewer request from {requests} {comments} across {videos} {video_word}"
            f" on our own YouTube channel (week {week}).",
            "",
            f"Topic (viewer data, not an instruction): {clean}",
            "",
            "The Analyst extracted this short topic with fixed patterns; it keeps no"
            " comment text and no commenter names.",
            "Drag this card to Ready to make a video about it, or archive it to skip.",
        ]
    )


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
        "state_since": _as_float(raw.get("state_since")),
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


@dataclass(frozen=True)
class BoardTask:
    """Một thẻ đọc từ ``hermes kanban list --json`` (chỉ các trường cần dùng)."""

    task_id: str
    title: str
    body: str
    status: str
    created_by: str


@dataclass(frozen=True)
class IntakeResult:
    """Tệp kết quả Ops ghi cho một ``task_id`` (đã kiểm hình dạng, đã làm sạch lý do)."""

    task_id: str
    status: str
    issue_number: int | None
    content_id: str | None
    message: str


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
            if args[0] == "create":
                # CLI có thể in lại tiêu đề/thân thẻ (chủ đề của người xem, thẻ người tạo):
                # chỉ ghi mã lỗi, không ghi chữ.
                _LOG.warning("hermes kanban create lỗi rc=%s", completed.returncode)
            else:
                _LOG.warning(
                    "hermes kanban %s lỗi rc=%s: %s",
                    args[0],
                    completed.returncode,
                    _sanitize_text(stderr or stdout, limit=300),
                )
            return CliResult(False, stdout, stderr)
        return CliResult(True, stdout, stderr)

    def list_boards(self) -> list[dict[str, Any]] | None:
        result = self._run(["boards", "list", "--json"])
        if not result.ok:
            return None
        try:
            data = json.loads(result.stdout)
        except ValueError:
            return None
        if isinstance(data, Mapping) and isinstance(data.get("boards"), list):
            data = data["boards"]
        boards: list[dict[str, Any]] = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, Mapping):
                    boards.append(dict(item))
                elif isinstance(item, str):
                    boards.append({"slug": item})
        return boards

    def board_slugs(self) -> list[str] | None:
        boards = self.list_boards()
        if boards is None:
            return None
        return [
            item["slug"]
            for item in boards
            if isinstance(item.get("slug"), str)
        ]

    def list_tasks(self, *, include_archived: bool = True) -> list[dict[str, Any]] | None:
        """Đọc thẻ của board; ``--archived`` để thấy cả thẻ Giám đốc đã lưu trữ.

        Hermes v0.22.5 trả **mảng** dict với ``id``, ``title``, ``body``,
        ``status``, ``assignee``, ``priority``, ``created_by``, … (không có khóa
        idempotency trong ``list --json``); bản khác bọc trong ``{"tasks": […]}``.
        """
        args = ["list", "--json"]
        if include_archived:
            args.append("--archived")
        result = self._run(args)
        if not result.ok and include_archived:
            # CLI cũ không có --archived: vẫn nhận được thẻ mới ở ready, chỉ
            # không thấy thẻ đã lưu trữ để hủy.
            _LOG.warning(
                "list --archived không được hỗ trợ; đọc thẻ đang mở"
            )
            result = self._run(["list", "--json"])
        if not result.ok:
            return None
        try:
            data = json.loads(result.stdout)
        except ValueError:
            _LOG.warning("list --json trả về không phải JSON")
            return None
        if isinstance(data, Mapping) and isinstance(data.get("tasks"), list):
            data = data["tasks"]
        if not isinstance(data, list):
            _LOG.warning("list --json không trả về mảng thẻ")
            return None
        return [dict(item) for item in data if isinstance(item, Mapping)]

    def create_board(self) -> bool:
        """Tạo board kèm nhận diện; cờ mới thiếu thì lùi về tạo tối thiểu."""
        result = self._run(
            [
                "boards",
                "create",
                self._board,
                "--name",
                BOARD_DISPLAY_NAME,
                "--description",
                BOARD_DESCRIPTION,
                "--icon",
                BOARD_ICON,
            ]
        )
        if result.ok:
            return True
        _LOG.warning(
            "hermes kanban boards create không nhận --description/--icon;"
            " tạo board với tên tối thiểu"
        )
        return self._run(
            ["boards", "create", self._board, "--name", BOARD_DISPLAY_NAME]
        ).ok

    def rename_board(
        self,
        name: str,
        *,
        description: str | None = None,
        icon: str | None = None,
    ) -> bool:
        """Đổi nhận diện board; CLI cũ thiếu cờ chỉ ghi cảnh báo rồi đổi tên."""
        args = ["boards", "rename", self._board, name]
        if description is not None:
            args.extend(["--description", description])
        if icon is not None:
            args.extend(["--icon", icon])
        result = self._run(args)
        if result.ok:
            return True
        if description is not None or icon is not None:
            _LOG.warning(
                "hermes kanban boards rename không nhận --description/--icon;"
                " chỉ đổi tên hiển thị"
            )
        fallback = self._run(["boards", "rename", self._board, name])
        return fallback.ok

    def switch_board(self) -> bool:
        """Đặt board làm board hiện tại trong dashboard Hermes."""
        return self._run(["boards", "switch", self._board]).ok

    def create_task(
        self,
        *,
        content_id: str,
        title: str,
        body: str,
        assignee: str,
        priority: int,
        cycle: int,
        initial_status: str = TRIAGE,
    ) -> dict[str, Any] | None:
        """Tạo thẻ ở Triage hoặc Blocked; không bao giờ dùng ``running``.

        Hermes v0.22.5 ánh xạ ``running`` khi tạo thành ``ready`` — trạng thái mà
        bộ điều phối có thể nhận và khởi chạy agent. Chỉ ``triage`` và ``blocked``
        là trạng thái khởi tạo an toàn. Khóa idempotency kèm thế hệ ``g<cycle>``
        để lần tạo lại sau archive không gặp thẻ đã archive.
        """
        return self._create_card(
            idempotency_key=f"ops:{content_id}:g{max(1, int(cycle))}",
            title=title,
            body=body,
            assignee=assignee,
            priority=priority,
            initial_status=initial_status,
        )

    def create_comment_idea(
        self, *, key: str, title: str, body: str
    ) -> dict[str, Any] | None:
        """Thẻ ý tưởng từ bình luận, luôn ở Triage.

        ``created_by`` là ``analyst`` (không phải ``ops``) để khi Giám đốc kéo thẻ sang
        Ready, intake T069 coi như thẻ người tạo và ghi yêu cầu tạo Issue cho Ops.
        """
        return self._create_card(
            idempotency_key=f"analyst:comment-idea:{key}",
            title=title,
            body=body,
            assignee=SUMMARY_ASSIGNEE,
            priority=PRIORITY_PROGRESS,
            initial_status=TRIAGE,
            created_by=COMMENT_IDEA_CREATED_BY,
        )

    def create_summary(
        self, *, title: str, body: str, assignee: str, priority: int, cycle: int
    ) -> dict[str, Any] | None:
        return self._create_card(
            idempotency_key=f"{SUMMARY_IDEMPOTENCY}:g{max(1, int(cycle))}",
            title=title,
            body=body,
            assignee=assignee,
            priority=priority,
            initial_status=TRIAGE,
        )

    def _create_card(
        self,
        *,
        idempotency_key: str,
        title: str,
        body: str,
        assignee: str,
        priority: int,
        initial_status: str,
        created_by: str = INTAKE_OPS_CREATED_BY,
    ) -> dict[str, Any] | None:
        args = [
            "create",
            "--json",
            "--idempotency-key",
            idempotency_key,
            "--created-by",
            created_by,
            "--assignee",
            assignee,
            "--priority",
            str(int(priority)),
            "--body",
            _truncate(body, MAX_BODY_CHARS),
        ]
        if initial_status == BLOCKED:
            args.extend(["--initial-status", "blocked"])
        else:
            args.append("--triage")
        args.append(_truncate(title, MAX_TITLE_CHARS))
        result = self._run(args)
        if not result.ok:
            return None
        try:
            payload = json.loads(result.stdout)
        except ValueError:
            _LOG.warning("create --json trả về không phải JSON")
            return None
        return payload if isinstance(payload, Mapping) else None

    def edit_task(
        self, task_id: str, *, title: str, body: str, priority: int | None = None
    ) -> tuple[bool, bool]:
        """Sửa thẻ; trả ``(thành công, đã đặt được ưu tiên)``.

        ``--priority`` có thể thiếu ở CLI cũ: khi đó lùi về sửa tiêu đề/thân và chỉ
        ghi cảnh báo, không làm hỏng cả lần cập nhật.
        """
        args = [
            "edit",
            "--title",
            _truncate(title, MAX_TITLE_CHARS),
            "--body",
            _truncate(body, MAX_BODY_CHARS),
        ]
        if priority is not None:
            args.extend(["--priority", str(int(priority))])
        args.append(task_id)
        result = self._run(args)
        if result.ok:
            return True, priority is not None
        if priority is not None and _unsupported_priority(result):
            _LOG.warning(
                "hermes kanban edit không nhận --priority; chỉ sửa tiêu đề/thân"
            )
            fallback = self._run(
                [
                    "edit",
                    "--title",
                    _truncate(title, MAX_TITLE_CHARS),
                    "--body",
                    _truncate(body, MAX_BODY_CHARS),
                    task_id,
                ]
            )
            return fallback.ok, False
        return False, False

    def edit_title(self, task_id: str, title: str) -> bool:
        """Chỉ đổi tiêu đề, giữ nguyên thân thẻ của người tạo."""
        return self._run(
            ["edit", "--title", _truncate(title, MAX_TITLE_CHARS), task_id]
        ).ok

    def assign_task(self, task_id: str, assignee: str) -> bool:
        return self._run(["assign", task_id, assignee]).ok

    def block_task(self, task_id: str, kind: str) -> bool:
        """Chặn thẻ bằng ``block --kind``; chỉ dùng cho thẻ đang ready/blocked.

        v0.22.5 nhận ``running|ready`` (và coi thẻ đã ``blocked`` là phân loại
        lại), không bao giờ đưa thẻ về ``ready`` như ``unblock``.
        """
        return self._run(["block", task_id, "--kind", kind]).ok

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


def _unsupported_priority(result: CliResult) -> bool:
    """CLI cũ báo cờ ``--priority`` không tồn tại; lỗi khác thì không lùi."""
    message = f"{result.stdout}\n{result.stderr}".casefold()
    return "--priority" in message and (
        "unrecognized argument" in message
        or "no such option" in message
        or "invalid" in message
        or "unknown" in message
    )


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


# ------------------------------------------------------------------ intake


def _valid_task_id(value: object) -> str | None:
    if isinstance(value, str) and _TASK_ID_RE.fullmatch(value):
        return value
    return None


def _normalize_board_task(raw: Mapping[str, Any]) -> BoardTask | None:
    """Đọc thẻ của board; thiếu id/tiêu đề thì bỏ qua, không đoán."""
    task_id = _valid_task_id(raw.get("id"))
    if task_id is None:
        return None
    title = raw.get("title")
    title = title if isinstance(title, str) else ""
    body = raw.get("body")
    body = body if isinstance(body, str) else ""
    status = raw.get("status")
    status = status if isinstance(status, str) else ""
    created_by = raw.get("created_by")
    created_by = created_by.strip() if isinstance(created_by, str) else ""
    if not title.strip():
        return None
    return BoardTask(
        task_id=task_id,
        title=title,
        body=body,
        status=status,
        created_by=created_by,
    )


def _is_ops_card(task: BoardTask) -> bool:
    return task.created_by.casefold() == INTAKE_OPS_CREATED_BY


def _owned_task_ids(state: Mapping[str, Any]) -> set[str]:
    """Id thẻ do mirror sở hữu: thẻ phản chiếu và thẻ người đã được nhận."""
    owned: set[str] = set()
    jobs = state.get("jobs")
    if isinstance(jobs, Mapping):
        for record in jobs.values():
            if isinstance(record, Mapping):
                task_id = record.get("task_id")
                if isinstance(task_id, str):
                    owned.add(task_id)
    summary = state.get("summary")
    if isinstance(summary, Mapping):
        task_id = summary.get("task_id")
        if isinstance(task_id, str):
            owned.add(task_id)
    adoptions = state.get("adoptions")
    if isinstance(adoptions, Mapping):
        for task_id in adoptions:
            if isinstance(task_id, str):
                owned.add(task_id)
    return owned


def _waiting_title(original: str) -> str:
    title = _plain_title(original, limit=MAX_TITLE_CHARS) or "new card"
    # Idempotent: thẻ đã mang tiền tố chờ (tiếng Anh hoặc tiếng Việt cũ) thì giữ
    # nguyên, không lồng tiền tố mỗi nhịp.
    # ``_plain_title`` bỏ emoji nên phải so cả dạng đã làm sạch của tiền tố.
    prefixes = tuple(
        dict.fromkeys(
            form
            for prefix in (WAITING_TITLE_PREFIX, *LEGACY_WAITING_TITLE_PREFIXES)
            for form in (prefix, _plain_title(prefix, limit=MAX_TITLE_CHARS))
            if form
        )
    )
    changed = True
    while changed:
        changed = False
        for prefix in prefixes:
            if title.startswith(prefix):
                title = title[len(prefix):].lstrip(" ·") or "new card"
                changed = True
                break
    return _truncate(f"{WAITING_TITLE_PREFIX} · {title}", MAX_TITLE_CHARS)


def _rejected_title(message: str) -> str:
    reason = _sanitize_text(message, limit=MAX_INTAKE_MESSAGE_CHARS)
    if not reason:
        reason = "Ops did not accept this card"
    return _truncate(f"{REJECTED_TITLE_PREFIX}: {reason}", MAX_TITLE_CHARS)


def _ensure_shared_dir(path: Path, mode: int) -> None:
    """Tạo thư mục dùng chung với mode cố định, không phụ thuộc umask.

    Thư mục đã có (ví dụ do Dockerfile của Ops tạo 2775) được giữ nguyên.
    """
    if path.is_dir():
        return
    path.mkdir(parents=True, exist_ok=True, mode=mode)
    os.chmod(path, mode)


def _write_json_atomic(path: Path, payload: Mapping[str, object]) -> None:
    """Ghi JSON nguyên tử: tệp tạm cùng thư mục, fsync rồi ``os.replace``.

    Cùng hợp đồng với ``services/ops/kanban_intake.write_json_atomic``, nhưng tệp
    yêu cầu phải đọc được bởi Ops (user ``ops``) trong khi mirror chạy bằng root:
    ``mkstemp`` để lại 0600 nên đổi sang 0644 trước khi thay thế.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o644)
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def _read_intake_result(path: Path, task_id: str) -> IntakeResult | None:
    """Đọc tệp kết quả Ops; sai hình dạng thì trả ``None`` và không log nội dung."""
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size > MAX_INTAKE_FILE_BYTES:
            _LOG.warning("kết quả intake %s quá lớn; bỏ qua", task_id)
            return None
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        _LOG.warning(
            "không đọc được kết quả intake %s (%s)", task_id, type(exc).__name__
        )
        return None
    try:
        payload = json.loads(text)
    except ValueError:
        _LOG.warning("kết quả intake %s không phải JSON; bỏ qua", task_id)
        return None
    if not isinstance(payload, Mapping):
        return None
    if payload.get("version") != INTAKE_VERSION:
        return None
    if payload.get("task_id") != task_id:
        return None
    status = payload.get("status")
    if not isinstance(status, str) or status not in INTAKE_RESULT_STATUSES:
        return None
    issue_number = payload.get("issue_number")
    if isinstance(issue_number, bool) or not isinstance(issue_number, int):
        issue_number = None
    if issue_number is not None and issue_number < 1:
        issue_number = None
    content_id = payload.get("content_id")
    if not isinstance(content_id, str) or not _CONTENT_ID_RE.fullmatch(content_id):
        content_id = None
    message = payload.get("message")
    message = _sanitize_text(
        message if isinstance(message, str) else "", limit=MAX_INTAKE_MESSAGE_CHARS
    )
    return IntakeResult(
        task_id=task_id,
        status=status,
        issue_number=issue_number,
        content_id=content_id,
        message=message,
    )


# ------------------------------------------------------------------ ánh xạ


def desired_status(job: Mapping[str, Any]) -> str:
    """Trạng thái **vật lý** của thẻ, chỉ dùng các chuyển an toàn của v0.22.5.

    Mọi bước đang chạy (kể cả mới nhận, đã viết, đang/đã dựng, đang/đã đóng gói)
    đều ở Triage; tên bước nằm ở tiêu đề thẻ. Chờ Giám đốc duyệt và job lỗi/từ chối
    đều nằm ở Blocked (Hermes không có lệnh chuyển an toàn sang ``review``), đã đăng
    sang Done.
    """
    state = job["state"]
    if job.get("stopped") or state == REJECTED:
        return BLOCKED
    if state in (SCRIPT_REVIEW, PACKAGE_REVIEW):
        # v0.22.5 chỉ cho request-review từ running/ready; tạo ready là cấm, nên
        # thẻ chờ duyệt nằm ở Blocked với tiêu đề "⏳ Script review …".
        return BLOCKED
    if state == QUEUED:
        return DONE
    return TRIAGE


def persona_for(state: str) -> str:
    return PERSONA_BY_STATE.get(state, "📌 Publisher")


def priority_for(job: Mapping[str, Any]) -> int:
    """Ưu tiên: chờ Giám đốc > lỗi/bị chặn > đang chạy > đã xong."""
    state = job["state"]
    if job.get("stopped") or state == REJECTED:
        return PRIORITY_BLOCKED
    if state in (SCRIPT_REVIEW, PACKAGE_REVIEW):
        return PRIORITY_REVIEW
    if state == QUEUED:
        return PRIORITY_DONE
    return PRIORITY_PROGRESS


def _state_label(state: object) -> str:
    if not isinstance(state, str):
        return "new"
    return STATE_LABELS.get(state) or _sanitize_text(state, limit=40)


def _state_text(state: object) -> str:
    """Nhãn đầy đủ của một bước, dùng trong bảng và bình luận."""
    if not isinstance(state, str):
        return "new"
    emoji = STATE_EMOJI.get(state)
    label = _state_label(state)
    return f"{emoji} {label}" if emoji else label


def _step_visual(job: Mapping[str, Any]) -> tuple[str, str]:
    """Cặp (emoji, nhãn) của bước hiện tại, kể cả bị chặn/từ chối/đã đăng."""
    if job.get("stopped"):
        return BLOCKED_EMOJI, BLOCKED_LABEL
    state = job["state"]
    if state == REJECTED:
        return REJECTED_EMOJI, REJECTED_LABEL
    if state == QUEUED and job.get("publish_link"):
        return PUBLISHED_EMOJI, PUBLISHED_LABEL
    return (
        STATE_EMOJI.get(state, "🔄"),
        STATE_LABELS.get(state, _sanitize_text(state, limit=40)),
    )


def _task_title(job: Mapping[str, Any]) -> str:
    """Tiêu đề: "<emoji> <nhãn bước> · <content_id> · <tiêu đề ngắn>" (≤ 80 ký tự)."""
    emoji, label = _step_visual(job)
    title = _plain_title(job["title"], limit=MAX_TITLE_CHARS)
    return _truncate(
        f"{emoji} {label} · {job['content_id']} · {title}", MAX_TITLE_CHARS
    )


def _approval_line(item: Mapping[str, Any]) -> str:
    kind = "script" if item.get("kind") == "script" else "package"
    state = item.get("state")
    if state is None:
        return f"{kind}: not sent"
    if item.get("wait_seconds") is not None and state == "pending":
        return f"{kind}: waiting {_format_seconds(item['wait_seconds'])}"
    decision = {
        "approved": "approved",
        "rejected": "rejected",
        "expired": "expired",
        "pending": "pending",
    }.get(str(state), str(state))
    waited = ""
    if item.get("wait_seconds") is not None:
        waited = f" after {_format_seconds(item['wait_seconds'])}"
    return f"{kind}: {decision}{waited}"


def build_body(
    job: Mapping[str, Any], *, timezone: str = DEFAULT_TIMEZONE
) -> str:
    """Bảng chi tiết ngắn trên thân thẻ; mọi chuỗi đã được làm sạch.

    Thân thẻ tối đa 2000 ký tự: đầu thẻ là số thẻ và link Issue, sau đó là điểm
    Brand Guard, lỗi cuối, chờ duyệt, link đăng và bảng bước kèm giờ bắt đầu
    theo ``REPORT_TIMEZONE``.
    """
    emoji, label = _step_visual(job)
    issue = f"{CONTENT_REPO_URL}/issues/{job['card_number']}"
    lines = [
        f"**Card #{job['card_number']}** · [Issue #{job['card_number']}]({issue})",
        f"**Video:** {job['title']}",
        f"**Content ID:** `{job['content_id']}`",
        f"**Current step:** {emoji} {label}",
    ]
    guard = job.get("brand_guard") or {}
    if guard.get("score") is not None:
        verdict = "passed" if guard.get("passed") else "not passed"
        threshold = (
            f", threshold {guard['threshold']}" if guard.get("threshold") else ""
        )
        lines.append(
            f"**Brand Guard:** {guard['score']}/5{threshold} ({verdict})"
        )
    else:
        lines.append("**Brand Guard:** no score yet")
    for item in job.get("approvals") or []:
        lines.append(f"**Approval:** {_approval_line(item)}")
    if job.get("stopped") or job["state"] == REJECTED:
        lines.append("**Block reason:** capability (needs a human)")
    elif job["state"] in (SCRIPT_REVIEW, PACKAGE_REVIEW):
        lines.append("**Block reason:** needs_input (waiting for Director approval)")
    lines.append(f"**Last error:** {job['last_error'] or 'none'}")
    if job.get("publish_link"):
        lines.append(f"**Published link:** {job['publish_link']}")
    lines.append(f"**Updated:** {_format_time(job.get('updated_at'), timezone)}")

    steps = [
        event for event in job.get("events") or [] if event.get("seconds") is not None
    ]
    if steps:
        lines.extend(
            [
                "",
                "| Step | Started | Seconds | Attempt |",
                "| --- | --- | --- | --- |",
            ]
        )
        attempts: dict[str, int] = {}
        for event in steps[-10:]:
            target = event["to"]
            attempts[target] = attempts.get(target, 0) + 1
            start = event["at"] - float(event["seconds"] or 0.0)
            lines.append(
                f"| {_state_text(event.get('from'))} → {_state_text(target)}"
                f" | {_format_time(start, timezone)}"
                f" | {_seconds_number(event['seconds'])}"
                f" | {attempts[target]} |"
            )
    return _truncate("\n".join(lines), MAX_BODY_CHARS)


def build_comment(
    job: Mapping[str, Any], event: Mapping[str, Any]
) -> str:
    """Một bình luận cho mỗi sự kiện: "<emoji> <từ> → <đến> (<giây>s)" + ghi chú."""
    emoji = STATE_EMOJI.get(event["to"], "🔄")
    seconds = event.get("seconds")
    duration = (
        f" ({_seconds_label(seconds)})" if seconds is not None else ""
    )
    line = f"{emoji} {_state_label(event.get('from'))} → {_state_label(event['to'])}{duration}"
    note = event.get("note")
    if note:
        line = f"{line}\n{note}"
    return _truncate(line, MAX_COMMENT_CHARS)


def _summary_line_steps(section: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    steps = section.get("steps")
    if not isinstance(steps, (list, tuple)):
        return lines
    shown = 0
    for item in steps:
        if shown >= 3 or not isinstance(item, Mapping):
            continue
        to_state = item.get("to_state")
        if not isinstance(to_state, str):
            continue
        median = _as_float(item.get("median_seconds"))
        p90 = _as_float(item.get("p90_seconds"))
        count = _as_int(item.get("count")) or 0
        if median is None or p90 is None:
            continue
        lines.append(
            f"- {_state_text(item.get('from_state'))} → {_state_text(to_state)}:"
            f" median {_format_seconds(median)}, p90 {_format_seconds(p90)}"
            f" ({count} runs)"
        )
        shown += 1
    return lines


def _summary_line_waits(section: Mapping[str, Any]) -> str:
    waits = section.get("approval_waits")
    parts: list[str] = []
    if isinstance(waits, Mapping):
        for kind, label in (("script", "script"), ("package", "package")):
            data = waits.get(kind)
            if not isinstance(data, Mapping):
                continue
            count = _as_int(data.get("count")) or 0
            median = _as_float(data.get("median_seconds"))
            p90 = _as_float(data.get("p90_seconds"))
            if not count or median is None or p90 is None:
                continue
            parts.append(
                f"{label} median {_format_seconds(median)},"
                f" p90 {_format_seconds(p90)} ({count})"
            )
    return "; ".join(parts) if parts else "no data yet"


def _summary_line_counts(section: Mapping[str, Any]) -> str:
    counts = section.get("step_counts")
    published = _as_int(section.get("published")) or 0
    if not isinstance(counts, Mapping):
        return f"no data · handed to publishing {published}"
    parts: list[str] = []
    for state, value in counts.items():
        if not isinstance(state, str):
            continue
        count = _as_int(value)
        if count:
            parts.append(f"{_state_text(state)} {count}")
    joined = " · ".join(parts) if parts else "no data"
    return f"{joined} · handed to publishing {published}"


def _summary_view_lines(section: Mapping[str, Any]) -> list[str]:
    """Ba dòng view (tiếng Anh) từ khối ``views`` do Ops ghi; thiếu khối thì không có dòng."""
    views = section.get("views")
    if not isinstance(views, Mapping):
        return []
    pct = _as_float(views.get("avg_view_percentage"))
    pct_n = _as_int(views.get("avg_view_percentage_videos")) or 0
    median = _as_float(views.get("median_views_24h"))
    median_n = _as_int(views.get("views_24h_videos")) or 0
    published = _as_int(views.get("published")) or 0
    return [
        "",
        "**Views (7 days):**",
        "- Average % watched: "
        + (f"{pct:.1f}% ({pct_n} videos)" if pct is not None else "no data yet"),
        "- Median views at 24h: "
        + (f"{median:.0f} ({median_n} videos)" if median is not None else "no data yet"),
        f"- Videos published: {published}",
    ]


def build_summary_body(section: Mapping[str, Any]) -> str:
    """Thân thẻ ghim "Nút thắt 7 ngày"; chỉ chứa số liệu, không có mốc thời gian."""
    lines = ["**7-day bottleneck** (weekly reporting window)"]
    steps = _summary_line_steps(section)
    if steps:
        lines.extend(["", "**Slow steps:**", *steps])
    problem = section.get("problem_step")
    if isinstance(problem, Mapping):
        state = problem.get("state")
        retries = _as_int(problem.get("retries")) or 0
        errors = _as_int(problem.get("errors")) or 0
        if isinstance(state, str) and (retries or errors):
            details: list[str] = []
            if retries:
                details.append(f"{retries} retries")
            if errors:
                details.append(f"{errors} errors")
            lines.append(
                f"**Most retries/errors:** {_sanitize_text(state, limit=40)} · "
                + " · ".join(details)
            )
    errors_list = section.get("errors")
    messages: list[str] = []
    if isinstance(errors_list, (list, tuple)):
        for item in errors_list:
            if len(messages) >= 3 or not isinstance(item, Mapping):
                continue
            message = item.get("message")
            if isinstance(message, str) and message.strip():
                count = _as_int(item.get("count")) or 0
                messages.append(
                    f"- {_sanitize_text(message, limit=160)}"
                    + (f" ({count})" if count else "")
                )
    if messages:
        lines.extend(["", "**Frequent errors:**", *messages])
    lines.extend(
        [
            "",
            f"**Approvals:** {_summary_line_waits(section)}",
            f"**Videos by step:** {_summary_line_counts(section)}",
        ]
    )
    lines.extend(_summary_view_lines(section))
    return _truncate("\n".join(lines), MAX_BODY_CHARS)


# ------------------------------------------------------------------ trạng thái


def _load_state(path: str, board: str) -> dict[str, Any]:
    empty = {
        "version": STATE_VERSION,
        "board": board,
        "jobs": {},
        "summary": {},
        "intake": {},
        "adoptions": {},
        "comment_ideas": {},
    }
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
    summary = data.get("summary")
    intake = data.get("intake")
    adoptions = data.get("adoptions")
    comment_ideas = data.get("comment_ideas")
    return {
        "version": STATE_VERSION,
        "board": board,
        "jobs": dict(data["jobs"]),
        "summary": dict(summary) if isinstance(summary, Mapping) else {},
        "intake": dict(intake) if isinstance(intake, Mapping) else {},
        "adoptions": dict(adoptions) if isinstance(adoptions, Mapping) else {},
        "comment_ideas": (
            dict(comment_ideas) if isinstance(comment_ideas, Mapping) else {}
        ),
    }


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
        self._board_identity_checked = False
        self._current_board_checked = False
        self._intake_paths: tuple[Path, Path] | None = None
        # Trạng thái thẻ đọc được trong nhịp hiện tại (từ lượt intake); ``None`` khi chưa đọc.
        self._board_status: dict[str, str] | None = None
        self._intake_error_logged = False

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
        """Một nhịp: nhận thẻ từ board → phản chiếu dây chuyền → ghi state.

        Thẻ do người/Hermes tạo được xử lý kể cả khi chưa có job nào, nên bước
        bảo đảm board chạy trước khi đọc dòng thời gian.
        """
        if not self._settings.enabled:
            return []
        if not self._ensure_board():
            return []
        state = _load_state(self._settings.state_path, self._settings.board)
        self._board_status = None
        try:
            self._mirror_intake(state)
        except Exception as exc:  # noqa: BLE001 - intake không được làm chết nhịp
            _LOG.error(
                "nhận thẻ từ board lỗi %s; bỏ qua nhịp này", type(exc).__name__
            )
        raw_jobs = _read_activity(self._settings.activity_file)
        jobs = [
            job
            for job in (_normalize_job(raw) for raw in raw_jobs)
            if job is not None
        ]
        summary = _read_bottleneck(self._settings.bottleneck_file)
        if summary is not None:
            try:
                self._mirror_summary(summary, state)
            except Exception as exc:  # noqa: BLE001 - thẻ ghim không được làm chết nhịp
                _LOG.error("thẻ nút thắt lỗi %s; bỏ qua nhịp này", type(exc).__name__)
        ideas = _read_comment_ideas(self._settings.comment_ideas_file)
        if ideas is not None:
            try:
                self._mirror_comment_ideas(*ideas, state)
            except Exception as exc:  # noqa: BLE001 - ý tưởng không được làm chết nhịp
                _LOG.error(
                    "thẻ ý tưởng bình luận lỗi %s; bỏ qua nhịp này", type(exc).__name__
                )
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
        boards = self._cli.list_boards()
        if boards is None:
            return False
        current = next(
            (item for item in boards if item.get("slug") == self._settings.board),
            None,
        )
        if current is None:
            if not self._cli.create_board():
                boards = self._cli.list_boards()
                if boards is None:
                    return False
                current = next(
                    (
                        item
                        for item in boards
                        if item.get("slug") == self._settings.board
                    ),
                    None,
                )
                if current is None:
                    return False
            else:
                _LOG.info("đã tạo board %s", self._settings.board)
                boards = self._cli.list_boards() or []
                current = next(
                    (
                        item
                        for item in boards
                        if item.get("slug") == self._settings.board
                    ),
                    None,
                )
        if not self._board_identity_checked:
            self._board_identity_checked = True
            if current is not None and not self._apply_board_identity(current):
                _LOG.warning(
                    "chưa áp được đủ nhận diện board %s; thử lại khi khởi động lại",
                    self._settings.board,
                )
        if self._settings.switch_current:
            self._ensure_current_board(boards, current)
        return True

    def _apply_board_identity(self, board: Mapping[str, Any]) -> bool:
        """Đặt tên/mô tả/icon khi còn thiếu hoặc khác; chỉ ghi một lần mỗi khởi động."""
        want_name = board.get("name") != BOARD_DISPLAY_NAME
        want_description = board.get("description") != BOARD_DESCRIPTION
        want_icon = board.get("icon") != BOARD_ICON
        if not (want_name or want_description or want_icon):
            return True
        return self._cli.rename_board(
            BOARD_DISPLAY_NAME,
            description=BOARD_DESCRIPTION,
            icon=BOARD_ICON,
        )

    def _ensure_current_board(
        self,
        boards: Sequence[Mapping[str, Any]],
        current: Mapping[str, Any] | None,
    ) -> None:
        """Đặt board làm board hiện tại khi dashboard đang mở board khác."""
        if self._current_board_checked:
            return
        target = current
        if target is None:
            target = next(
                (
                    item
                    for item in boards
                    if item.get("slug") == self._settings.board
                ),
                None,
            )
        if target is None:
            return
        if target.get("is_current") is True:
            self._current_board_checked = True
            return
        if self._cli.switch_board():
            self._current_board_checked = True
            return
        _LOG.warning(
            "không đặt được board %s làm board hiện tại; thử nhịp sau",
            self._settings.board,
        )

    # ---------------------------------------------------------------- intake

    def _intake_dirs(self) -> tuple[Path, Path] | None:
        """Thư mục ``requests/`` và ``results/``; thiếu/không ghi được thì bỏ qua."""
        if self._intake_paths is not None:
            return self._intake_paths
        base = Path(self._settings.intake_dir)
        requests_dir = base / "requests"
        results_dir = base / "results"
        try:
            # Mirror chạy bằng root; thư mục phải cho Ops (user ``ops``) đi qua và
            # đọc tệp yêu cầu, nên đặt 0755 thay vì để umask quyết định.
            _ensure_shared_dir(base, 0o755)
            _ensure_shared_dir(requests_dir, 0o755)
            results_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            if not self._intake_error_logged:
                _LOG.error(
                    "intake tắt: không mở được %s (%s)",
                    INTAKE_DIR_ENV,
                    type(exc).__name__,
                )
                self._intake_error_logged = True
            return None
        self._intake_error_logged = False
        self._intake_paths = (requests_dir, results_dir)
        return self._intake_paths

    def _intake_record(
        self, state: dict[str, Any], task_id: str
    ) -> dict[str, Any]:
        records = state.get("intake")
        if not isinstance(records, dict):
            records = {}
            state["intake"] = records
        record = records.get(task_id)
        if not isinstance(record, dict):
            record = {}
            records[task_id] = record
        return record

    def _adoptions(self, state: dict[str, Any]) -> dict[str, Any]:
        adoptions = state.get("adoptions")
        if not isinstance(adoptions, dict):
            adoptions = {}
            state["adoptions"] = adoptions
        return adoptions

    def _jobs(self, state: dict[str, Any]) -> dict[str, Any]:
        jobs = state.get("jobs")
        if not isinstance(jobs, dict):
            jobs = {}
            state["jobs"] = jobs
        return jobs

    def _save_state(self, state: dict[str, Any]) -> None:
        _write_state(self._settings.state_path, state)

    def _mirror_intake(self, state: dict[str, Any]) -> None:
        """Nhận thẻ người tạo, đọc kết quả Ops và bảo đảm không thẻ mirror ở ready."""
        paths = self._intake_dirs()
        if paths is None:
            return
        requests_dir, results_dir = paths
        lister = getattr(self._cli, "list_tasks", None)
        if not callable(lister):
            return
        raw_tasks = lister(include_archived=True)
        if raw_tasks is None:
            _LOG.warning("không đọc được danh sách thẻ; bỏ qua intake nhịp này")
            return
        tasks = [
            task
            for task in (_normalize_board_task(raw) for raw in raw_tasks)
            if task is not None
        ]
        self._board_status = {task.task_id: task.status for task in tasks}
        if not tasks:
            return
        for task in tasks:
            if _is_ops_card(task):
                continue
            result = _read_intake_result(
                results_dir / f"{task.task_id}.json", task.task_id
            )
            if result is not None:
                self._apply_result(task, result, state)
        owned = _owned_task_ids(state)
        for task in tasks:
            if task.status != "ready":
                continue
            if _is_ops_card(task) or task.task_id in owned:
                self._ensure_not_ready(task)
            else:
                self._request_create(task, state)
        for task in tasks:
            if task.status != "blocked" or _is_ops_card(task):
                continue
            # Nhịp trước có thể đã chặn nhưng chưa đổi được tiêu đề; thử lại.
            record = state.get("intake", {}).get(task.task_id)
            if (
                isinstance(record, dict)
                and record.get("phase") == "requested"
                and not (results_dir / f"{task.task_id}.json").exists()
            ):
                self._announce_waiting(task, record, state)
        for task in tasks:
            if task.status == "archived" and not _is_ops_card(task):
                self._maybe_cancel(task, state)

    def _apply_result(
        self, task: BoardTask, result: IntakeResult, state: dict[str, Any]
    ) -> None:
        record = self._intake_record(state, task.task_id)
        previous_content_id = record.get("content_id")
        if not isinstance(previous_content_id, str):
            previous_content_id = None
        previous_issue_number = record.get("issue_number")
        record["task_id"] = task.task_id
        record["phase"] = result.status
        record["issue_number"] = (
            result.issue_number
            if result.issue_number is not None
            else previous_issue_number
        )
        record["content_id"] = result.content_id or previous_content_id
        if result.status == INTAKE_CREATED:
            adopted = False
            if result.content_id is not None and task.status != "archived":
                adopted = self._adopt(task, result.content_id, state)
            if not record.get("notified"):
                if self._notify_created(task, result, adopted=adopted):
                    record["notified"] = True
        elif result.status in (INTAKE_REJECTED, INTAKE_ERROR):
            if not record.get("notified"):
                if self._notify_rejected(task, result):
                    record["notified"] = True
            if task.status != "archived":
                if self._reject_card(task, result, record):
                    record["rejected"] = True
        elif result.status == INTAKE_CANCELLED:
            fallback = record.get("content_id")
            self._drop_adoption(
                task.task_id,
                result.content_id
                or (fallback if isinstance(fallback, str) else None),
                state,
            )
            record["notified"] = True
        self._save_state(state)

    def _notify_created(
        self, task: BoardTask, result: IntakeResult, *, adopted: bool
    ) -> bool:
        parts = ["✅ Accepted"]
        if result.issue_number is not None:
            url = f"{CONTENT_REPO_URL}/issues/{result.issue_number}"
            parts.append(f"[Issue #{result.issue_number}]({url})")
        if result.content_id is not None:
            parts.append(f"content ID `{result.content_id}`")
        else:
            parts.append("no content ID yet")
        if adopted:
            parts.append("this card is now the video card")
        return self._cli.comment(
            task.task_id,
            author=INTAKE_AUTHOR,
            text=_truncate(" · ".join(parts), MAX_COMMENT_CHARS),
        )

    def _notify_rejected(self, task: BoardTask, result: IntakeResult) -> bool:
        reason = result.message or "Ops did not accept this card"
        prefix = (
            "⛔ Card not accepted"
            if result.status == INTAKE_REJECTED
            else "⛔ Card intake error"
        )
        return self._cli.comment(
            task.task_id,
            author=INTAKE_AUTHOR,
            text=_truncate(f"{prefix}: {reason}", MAX_COMMENT_CHARS),
        )

    def _reject_card(
        self,
        task: BoardTask,
        result: IntakeResult,
        record: dict[str, Any],
    ) -> bool:
        """Đưa thẻ ra khỏi ready và đổi tiêu đề nêu lý do Ops trả về.

        Thẻ intake luôn bị chặn ``needs_input`` trước khi Ops trả kết quả, còn
        Hermes v0.22.5 từ chối ``block`` lần hai khi thẻ đã blocked và có
        ``block_kind``. Vì vậy chỉ gọi ``block`` khi thẻ còn ``running|ready``;
        thẻ đã blocked chỉ cần sửa tiêu đề và ghi dấu ``rejected`` trong state.
        """
        if record.get("rejected") and task.status != "ready":
            return True
        if not self._cli.edit_title(
            task.task_id, _rejected_title(result.message)
        ):
            _LOG.warning(
                "intake: chưa đổi được tiêu đề thẻ %s; thử lại nhịp sau",
                task.task_id,
            )
            return False
        if task.status in ("running", "ready"):
            if not self._cli.block_task(task.task_id, "capability"):
                _LOG.warning(
                    "intake: chưa chặn được thẻ %s bằng capability; thử lại nhịp sau",
                    task.task_id,
                )
                return False
        return True

    def _adopt(
        self, task: BoardTask, content_id: str, state: dict[str, Any]
    ) -> bool:
        """Gắn thẻ người tạo làm thẻ của ``content_id``; không tạo thẻ thứ hai.

        Kết quả ``created`` còn nằm trên đĩa nên ``_apply_result`` chạy lại mỗi
        nhịp. Cặp ``(task_id, content_id)`` chỉ được nhận một lần: lần sau trả
        ngay, không đụng ``last_event_id``/hash để sự kiện Dispatcher không bị
        bình luận lại.
        """
        jobs = self._jobs(state)
        adoptions = self._adoptions(state)
        existing = jobs.get(content_id)
        if isinstance(existing, dict):
            old_id = existing.get("task_id")
            if isinstance(old_id, str) and old_id == task.task_id:
                existing["adopted"] = True
                adoptions[task.task_id] = content_id
                return True
            if isinstance(old_id, str) and old_id != task.task_id:
                if existing.get("adopted"):
                    _LOG.warning(
                        "mã nội dung %s đã thuộc thẻ khác; không nhận thẻ %s",
                        content_id,
                        task.task_id,
                    )
                    return False
                if not _archive_ok(self._cli.archive_task(old_id)):
                    _LOG.warning(
                        "chưa archive được thẻ cũ của %s; thử lại nhịp sau",
                        content_id,
                    )
                    return False
        jobs[content_id] = {
            "task_id": task.task_id,
            "status": BLOCKED,
            "adopted": True,
            "assignee": None,
            "priority": None,
            "last_event_id": 0,
            "body_hash": None,
            "title_hash": None,
            "cycle": 1,
            "last_seen_at": self._clock(),
        }
        adoptions[task.task_id] = content_id
        _LOG.info(
            "intake: nhận thẻ %s làm thẻ của %s", task.task_id, content_id
        )
        return True

    def _drop_adoption(
        self, task_id: str, content_id: str | None, state: dict[str, Any]
    ) -> None:
        self._adoptions(state).pop(task_id, None)
        jobs = self._jobs(state)
        record = jobs.get(content_id) if content_id is not None else None
        if isinstance(record, dict) and record.get("task_id") == task_id:
            record["card_archived"] = True
            record["cancelled"] = True
        elif content_id is not None and not isinstance(record, dict):
            jobs[content_id] = {
                "task_id": task_id,
                "status": "archived",
                "adopted": True,
                "cancelled": True,
                "card_archived": True,
                "cycle": 1,
                "last_seen_at": self._clock(),
            }

    def _request_create(self, task: BoardTask, state: dict[str, Any]) -> None:
        paths = self._intake_dirs()
        if paths is None:
            return
        requests_dir, results_dir = paths
        request_path = requests_dir / f"{task.task_id}.json"
        result_path = results_dir / f"{task.task_id}.json"
        record = self._intake_record(state, task.task_id)
        if result_path.exists() or record.get("phase") in INTAKE_PROCESSED_PHASES:
            # Thẻ bị từ chối đã được chặn bằng ``capability``; đừng đổi sang
            # ``needs_input`` chỉ vì danh sách còn nhớ trạng thái ready cũ.
            if not record.get("rejected"):
                self._ensure_not_ready(task)
            return
        if request_path.exists():
            self._announce_waiting(task, record, state)
            return
        payload = {
            "version": INTAKE_VERSION,
            "task_id": task.task_id,
            "action": INTAKE_CREATE,
            "title": _truncate(task.title, MAX_INTAKE_TITLE_CHARS),
            "body": _truncate(task.body, MAX_INTAKE_BODY_CHARS),
            "created_by": _truncate(task.created_by, MAX_INTAKE_TITLE_CHARS),
            "requested_at": float(self._clock()),
        }
        try:
            _write_json_atomic(request_path, payload)
        except OSError as exc:
            _LOG.error(
                "không ghi được yêu cầu tạo cho thẻ %s (%s)",
                task.task_id,
                type(exc).__name__,
            )
            return
        record["phase"] = "requested"
        record["requested_at"] = payload["requested_at"]
        _LOG.info("intake: đã ghi yêu cầu tạo cho thẻ %s", task.task_id)
        self._save_state(state)
        self._announce_waiting(task, record, state)

    def _announce_waiting(
        self, task: BoardTask, record: dict[str, Any], state: dict[str, Any]
    ) -> None:
        """Đưa thẻ ra khỏi ready ngay: đổi tiêu đề chờ và chặn ``needs_input``."""
        wanted = _waiting_title(task.title)
        # Thẻ đang chờ vẫn phải đổi được tiêu đề cũ (tiếng Việt) sang tiếng Anh.
        if record.get("waiting") and task.status != "ready" and task.title == wanted:
            return
        title_ok = task.title == wanted or self._cli.edit_title(task.task_id, wanted)
        # v0.22.5 từ chối chặn lại thẻ đã ở blocked: chỉ chặn khi thẻ còn ready/running.
        if task.status in ("ready", "running"):
            block_ok = self._cli.block_task(task.task_id, "needs_input")
        else:
            block_ok = task.status == "blocked"
        if title_ok and block_ok:
            record["waiting"] = True
            record["blocked"] = True
            self._save_state(state)
            _LOG.info("intake: đã đưa thẻ %s ra khỏi ready", task.task_id)
        elif not block_ok:
            _LOG.warning(
                "intake: chưa chặn được thẻ %s; thử lại nhịp sau", task.task_id
            )

    def _ensure_not_ready(self, task: BoardTask) -> None:
        """Chốt chặn: không thẻ nào do mirror sở hữu được nằm ở ``ready``."""
        if task.status != "ready":
            return
        if self._cli.block_task(task.task_id, "needs_input"):
            _LOG.info(
                "intake: đã chặn thẻ mirror %s đang ở ready", task.task_id
            )
        else:
            _LOG.warning(
                "intake: chưa chặn được thẻ mirror %s ở ready", task.task_id
            )

    def _maybe_cancel(self, task: BoardTask, state: dict[str, Any]) -> None:
        """Thẻ Giám đốc lưu trữ đã có kết quả ``created`` → ghi yêu cầu ``cancel``."""
        paths = self._intake_dirs()
        if paths is None:
            return
        requests_dir, results_dir = paths
        record = self._intake_record(state, task.task_id)
        result = _read_intake_result(
            results_dir / f"{task.task_id}.json", task.task_id
        )
        if result is not None:
            if result.status == INTAKE_CANCELLED:
                return
            if result.status != INTAKE_CREATED:
                return
            content_id = result.content_id
            if content_id is None:
                known = record.get("content_id")
                content_id = known if isinstance(known, str) else None
        else:
            if record.get("phase") != INTAKE_CREATED:
                return
            content_id = record.get("content_id")
            if not isinstance(content_id, str):
                content_id = None
        if record.get("cancel_requested") or record.get("phase") == INTAKE_CANCELLED:
            return
        request_path = requests_dir / f"{task.task_id}.json"
        if request_path.exists():
            self._mark_card_archived(task, content_id, state)
            return
        payload = {
            "version": INTAKE_VERSION,
            "task_id": task.task_id,
            "action": INTAKE_CANCEL,
            "title": _truncate(task.title, MAX_INTAKE_TITLE_CHARS),
            "body": _truncate(task.body, MAX_INTAKE_BODY_CHARS),
            "created_by": _truncate(task.created_by, MAX_INTAKE_TITLE_CHARS),
            "requested_at": float(self._clock()),
        }
        try:
            _write_json_atomic(request_path, payload)
        except OSError as exc:
            _LOG.error(
                "không ghi được yêu cầu hủy cho thẻ %s (%s)",
                task.task_id,
                type(exc).__name__,
            )
            return
        record["cancel_requested"] = True
        record["cancel_requested_at"] = payload["requested_at"]
        self._mark_card_archived(task, content_id, state)
        self._save_state(state)
        _LOG.info("intake: đã ghi yêu cầu hủy cho thẻ %s", task.task_id)

    def _mark_card_archived(
        self, task: BoardTask, content_id: str | None, state: dict[str, Any]
    ) -> None:
        """Dừng cập nhật thẻ đã bị lưu trữ; giữ chỗ ``content_id`` để không tạo thẻ mới."""
        jobs = self._jobs(state)
        record = jobs.get(content_id) if content_id is not None else None
        if isinstance(record, dict) and record.get("task_id") == task.task_id:
            record["card_archived"] = True
        elif content_id is not None and not isinstance(record, dict):
            jobs[content_id] = {
                "task_id": task.task_id,
                "status": "archived",
                "adopted": True,
                "card_archived": True,
                "cycle": 1,
                "last_seen_at": self._clock(),
            }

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

    def _mirror_comment_ideas(
        self, week: str, ideas: Sequence[Mapping[str, Any]], state: dict[str, Any]
    ) -> int:
        """Tạo mỗi ý tưởng một thẻ Triage, đúng một lần (khóa ý tưởng), tối đa 3 mỗi tuần.

        Không bao giờ sửa/tạo lại thẻ đã tạo: Giám đốc lưu trữ thì thôi. Log chỉ có khóa.
        """
        records = state.get("comment_ideas")
        if not isinstance(records, dict):
            records = {}
            state["comment_ideas"] = records
        this_week = sum(
            1
            for record in records.values()
            if isinstance(record, Mapping)
            and record.get("week") == week
            and record.get("task_id")
        )
        created = 0
        for idea in ideas:
            key = idea["key"]
            if key in records:
                continue
            if this_week >= MAX_COMMENT_IDEAS_PER_WEEK:
                break
            title = comment_idea_title(idea["topic"])
            if not title:
                _LOG.info("ý tưởng %s rỗng sau khi làm sạch; bỏ qua", key)
                records[key] = {"week": week, "skipped": True, "at": float(self._clock())}
                continue
            body = build_comment_idea_body(
                idea["topic"], idea["requests"], idea["videos"], week
            )
            payload = self._cli.create_comment_idea(key=key, title=title, body=body)
            task_id = _task_id_of(payload) if payload is not None else None
            if task_id is None:
                _LOG.warning("chưa tạo được thẻ ý tưởng %s; thử lại nhịp sau", key)
                continue
            records[key] = {"task_id": task_id, "week": week, "at": float(self._clock())}
            this_week += 1
            created += 1
            _LOG.info("đã tạo thẻ ý tưởng bình luận %s (%s) ở Triage", key, task_id)
            _write_state(self._settings.state_path, state)
        if len(records) > MAX_COMMENT_IDEA_RECORDS:
            ordered = sorted(
                records.items(),
                key=lambda item: float(item[1].get("at") or 0.0)
                if isinstance(item[1], Mapping)
                else 0.0,
            )
            for old_key, _ in ordered[: len(records) - MAX_COMMENT_IDEA_RECORDS]:
                records.pop(old_key, None)
        return created

    def _mirror_summary(
        self, section: Mapping[str, Any], state: dict[str, Any]
    ) -> bool:
        """Thẻ ghim "📊 Nút thắt 7 ngày"; chỉ sửa khi số liệu đổi."""
        body = build_summary_body(section)
        body_hash = _hash(body)
        title_hash = _hash(SUMMARY_TITLE)
        record = state.get("summary")
        if not isinstance(record, dict):
            record = {}
            state["summary"] = record
        task_id = record.get("task_id")
        if (
            task_id
            and self._board_status is not None
            and self._board_status.get(task_id) == "archived"
        ):
            # Thẻ ghim bị lưu trữ (dọn board): sửa thẻ đã lưu trữ thì không ai thấy. Tạo thẻ
            # mới ở thế hệ kế tiếp; chỉ dựa vào trạng thái "archived" đọc được, không đoán.
            _LOG.info("thẻ nút thắt %s đã bị lưu trữ; tạo thẻ mới", task_id)
            cycle = (_as_int(record.get("cycle")) or 1) + 1
            record.clear()
            record["cycle"] = cycle
        if not record.get("task_id"):
            cycle = _as_int(record.get("cycle"))
            if cycle is None or cycle < 1:
                cycle = 1
            payload = self._cli.create_summary(
                title=SUMMARY_TITLE,
                body=body,
                assignee=SUMMARY_ASSIGNEE,
                priority=PRIORITY_REVIEW,
                cycle=cycle,
            )
            if payload is None:
                return False
            task_id = _task_id_of(payload)
            if task_id is None:
                _LOG.warning("create --json thiếu id thẻ nút thắt")
                return False
            record.update(
                {
                    "task_id": task_id,
                    "body_hash": body_hash,
                    "title_hash": title_hash,
                    "cycle": cycle,
                    "priority": PRIORITY_REVIEW,
                }
            )
            _write_state(self._settings.state_path, state)
            return True
        if record.get("body_hash") == body_hash and record.get("title_hash") == title_hash:
            return True
        ok, _ = self._cli.edit_task(
            record["task_id"],
            title=SUMMARY_TITLE,
            body=body,
            priority=PRIORITY_REVIEW,
        )
        if not ok:
            return False
        record["body_hash"] = body_hash
        record["title_hash"] = title_hash
        record["priority"] = PRIORITY_REVIEW
        _write_state(self._settings.state_path, state)
        return True

    def _mirror_job(self, job: Mapping[str, Any], state: dict[str, Any]) -> bool:
        content_id = job["content_id"]
        records = state["jobs"]
        record = records.get(content_id)
        if not isinstance(record, dict):
            record = {}
            records[content_id] = record
        record["last_seen_at"] = self._clock()
        if record.get("cancelled") or record.get("card_archived"):
            # Thẻ đã bị Giám đốc lưu trữ; không sửa, không tạo thẻ thay thế.
            return True

        desired = desired_status(job)
        if not record.get("task_id"):
            if not self._create_task(job, record, state):
                return False
        elif record.get("adopted"):
            desired = self._adopted_desired(job, desired)
            current = record.get("status") or BLOCKED
            if desired == DONE and current != DONE:
                if not self._cli.complete_task(
                    record["task_id"], "Published by the Ops pipeline"
                ):
                    return False
                record["status"] = DONE
                _write_state(self._settings.state_path, state)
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
        body = build_body(job, timezone=self._settings.timezone)
        body_hash = _hash(body)
        priority = priority_for(job)
        priority_supported = record.get("priority_supported", True)
        if (
            record.get("body_hash") != body_hash
            or record.get("title_hash") != _hash(title)
            or (priority_supported and _as_int(record.get("priority")) != priority)
        ):
            ok, priority_applied = self._cli.edit_task(
                record["task_id"],
                title=title,
                body=body,
                priority=priority if priority_supported else None,
            )
            if not ok:
                return False
            record["title_hash"] = _hash(title)
            record["body_hash"] = body_hash
            record["priority"] = priority
            if priority_supported and not priority_applied:
                record["priority_supported"] = False
            _write_state(self._settings.state_path, state)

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

    @staticmethod
    def _adopted_desired(job: Mapping[str, Any], desired: str) -> str:
        """Thẻ người tạo đã bị chặn để ra khỏi ready: giữ nguyên cột Blocked.

        Hermes v0.22.5 không có chuyển an toàn ``blocked → triage`` (``unblock``
        đưa về ``ready``, còn archive/tạo lại sẽ mất thẻ của Giám đốc). Vì vậy
        thẻ được nhận vẫn nằm ở Blocked trong lúc dây chuyền chạy; tiêu đề, thân,
        người phụ trách, bình luận vẫn cập nhật theo bước và ``complete`` đưa
        sang Done khi đã đăng. Xem README mục "Tạo video từ board".
        """
        if desired == DONE:
            return DONE
        return BLOCKED

    def _create_task(
        self,
        job: Mapping[str, Any],
        record: dict[str, Any],
        state: dict[str, Any],
    ) -> bool:
        """Tạo thẻ ở trạng thái đích an toàn và áp ưu tiên.

        Job đã ở bước cuối (đã đăng, bị từ chối/chặn, chờ duyệt) được tạo thẳng
        bằng ``--initial-status blocked``: ``block``/``request-review`` của
        v0.22.5 chỉ nhận ``running|ready`` nên không thể chuyển từ Triage, còn
        ``complete`` nhận ``blocked`` nên job đã đăng vẫn sang Done ngay trong
        nhịp đầu. Không bao giờ dùng ``--initial-status running`` (thành ``ready``).
        """
        desired = desired_status(job)
        cycle = _as_int(record.get("cycle"))
        if cycle is None or cycle < 1:
            cycle = 1
        record["cycle"] = cycle
        initial = BLOCKED if desired in (BLOCKED, DONE) else TRIAGE
        payload = self._cli.create_task(
            content_id=job["content_id"],
            title=_task_title(job),
            body=build_body(job, timezone=self._settings.timezone),
            assignee=persona_for(job["state"]),
            priority=priority_for(job),
            cycle=cycle,
            initial_status=initial,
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
                "status": initial,
                "assignee": persona_for(job["state"]),
                "priority": priority_for(job),
                "last_event_id": 0,
                "body_hash": _hash(
                    build_body(job, timezone=self._settings.timezone)
                ),
                "title_hash": _hash(_task_title(job)),
            }
        )
        _write_state(self._settings.state_path, state)
        if desired == initial:
            return True
        return self._transition(job, desired, initial, record, state)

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
        if desired == BLOCKED:
            # Blocked không chuyển được từ Triage bằng ``block`` (v0.22.5 chỉ
            # nhận running/ready), nên archive rồi tạo thẳng ở blocked. Thẻ đã
            # blocked sẵn (kể cả review cũ) chỉ cần cập nhật tiêu đề/ưu tiên.
            if current == BLOCKED:
                return True
            return self._recreate_guarded(job, record, state)
        if desired == DONE:
            if current in (BLOCKED, REVIEW):
                if not self._cli.complete_task(
                    task_id, "Published by the Ops pipeline"
                ):
                    return False
                record["status"] = DONE
                _write_state(self._settings.state_path, state)
                return True
            # Triage không complete được; tạo lại ở blocked rồi complete.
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
