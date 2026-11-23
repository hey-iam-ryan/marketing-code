"""Người kể chuyện phòng ban (T054): sự kiện Dispatcher → lời nhân viên phụ trách.

Mô-đun **chỉ đọc** DB Dispatcher và các DB hàng đợi đăng (mở ``mode=ro``), không sửa
schema hay trạng thái của chúng. Mỗi sự kiện bước được kể đúng một lần, tin đầu tiên
của một ``content_id`` là tin gốc và các tin sau trả lời vào tin gốc. Trạng thái của
người kể chuyện (sự kiện đã gửi, tin gốc) nằm trong SQLite riêng trên volume ops-data.

Mẫu câu tiếng Việt cố định theo sự kiện, số liệu lấy từ job/gói (số cảnh, số giây,
điểm Brand Guard, số file, link đăng); **không gọi LLM**. Tiêu đề chuyện lấy từ
``script.yaml`` đã lọc (bỏ điều khiển, link, markdown) và cắt ngắn trước khi gửi.

Gửi lỗi được ghi nhận và thử lại có giới hạn với backoff; lỗi không bao giờ ném ra khỏi
``tick``/thread nên không chặn Dispatcher hay vòng đăng bài. Chỉ dùng thư viện chuẩn
(PyYAML đọc ``script.yaml`` như Dispatcher, nạp muộn và bỏ qua khi thiếu).
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

from dispatcher import _sanitize_error_detail
from ops_queue import parse_queue_map
import telegram_topics

ENABLED_ENV = "DEPARTMENT_CHAT_ENABLED"
CHAT_ID_ENV = "DEPARTMENT_CHAT_TELEGRAM_CHAT_ID"
THREAD_ID_ENV = "DEPARTMENT_CHAT_TELEGRAM_THREAD_ID"
STATE_DB_ENV = "DEPARTMENT_CHAT_STATE_DB"
BACKFILL_WINDOW_ENV = "DEPARTMENT_CHAT_BACKFILL_WINDOW_SECONDS"
DEFAULT_STATE_DB = "/data/ops-department-narrator.db"
DISPATCHER_DB_ENV = "DISPATCHER_STATE_DB"
DEFAULT_DISPATCHER_DB = "/data/ops-dispatcher.db"
PACKAGES_ROOT_ENV = "PACKAGES_ROOT"
TELEGRAM_CHAT_ID_ENV = "TELEGRAM_CHANNEL_CHAT_ID"
QUEUES_ENV = "OPS_REPORT_QUEUES"
TARGET_QUEUES_ENV = "APPROVAL_TARGET_QUEUES"
DEFAULT_QUEUES = "ops=/data/ops.db"

# Nhịp riêng của thread kể chuyện; không đụng nhịp 10 giây của vòng đăng bài.
DEPARTMENT_CHAT_INTERVAL_SECONDS = 15.0
DEFAULT_MAX_ATTEMPTS = 4
DEFAULT_BACKOFF_BASE_SECONDS = 30.0
DEFAULT_BACKOFF_MAX_SECONDS = 900.0
# Bật lại sau thời gian dài: bỏ qua sự kiện cũ hơn cửa sổ này, chỉ kể một dòng tổng.
DEFAULT_BACKFILL_WINDOW_SECONDS = 2 * 60 * 60.0
# Số sự kiện tối đa xử lý mỗi lượt để một DB lớn không giữ thread quá lâu.
EVENT_BATCH = 50
MAX_TITLE_CHARS = 80
# T063 slice 3: câu tóm tắt review frame thêm vào tin `packaged`.
MAX_FRAME_REVIEW_SCENES = 3
MAX_FRAME_REVIEW_SCENE_CHARS = 24
MAX_FRAME_REVIEW_LABELS = 2
MAX_FRAME_REVIEW_REASON_CHARS = 40
# Cửa sổ để nhận một hàng review là của **chính lần đóng gói này**: review được ghi đồng
# bộ trong ``PackagePipelineStep.run`` trước khi Dispatcher ghi sự kiện ``packaged``, nên
# ``created_at`` thường <= ``event.at``. Ngân sách review tối đa là 600 giây (trần
# ``FRAME_REVIEW_BUDGET_SECONDS``) cộng thời gian QA/đóng gói, nên 900 giây phủ đủ; 60
# giây phía sau cho lệch đồng hồ giữa tiến trình review và Dispatcher. Hàng cũ hơn cửa sổ
# là của lần đóng gói trước và không được gắn vào gói mới.
FRAME_REVIEW_MATCH_WINDOW_SECONDS = 900.0
FRAME_REVIEW_MATCH_SKEW_SECONDS = 60.0

_ENABLED_VALUES = frozenset({"1", "true", "yes", "on"})
_CONTENT_ID_RE = re.compile(r"^[a-z][a-z0-9]*-[a-z0-9][a-z0-9-]*$")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_HTML_TAG_RE = re.compile(r"<[^>]{0,300}>")
_SAFE_CHARS = frozenset(" .,:;!?'\"()[]-–—…«»&%+")
_CAPTION_PLATFORMS = ("youtube", "telegram", "x")
_FRAME_REVIEW_STATUSES = frozenset({"reviewed", "partial", "review_skipped"})
# Ánh xạ nhãn lỗi cố định sang câu tiếng Anh. Nhãn lạ bị bỏ, nên chữ do model viết
# không bao giờ vào Telegram.
_FRAME_REVIEW_LABELS: Mapping[str, str] = {
    "text_overflow": "text overflow",
    "text_overlap": "text overlap",
    "text_hard_to_read": "hard to read",
    "ai_artifact": "AI artifact",
    "distorted_image": "distorted image",
    "off_brand": "off brand",
    "empty_scene": "empty scene",
    "real_person_likeness": "real person likeness",
    "low_contrast": "low contrast",
    "other": "other",
}

_ROLE_BY_STATE: Mapping[str, tuple[str, str]] = {
    "new": ("", "Head of Department"),
    "text_done": ("✍️", "Copywriter"),
    "script_review": ("🛡️", "Brand Guard"),
    "rendering": ("🎬", "Video Editor"),
    "rendered": ("🎬", "Video Editor"),
    "packaged": ("📦", "Packaging"),
    "package_review": ("📌", "Publisher"),
    "queued": ("📌", "Publisher"),
    "rejected": ("⚠️", "Head of Department"),
}
_STEP_LABELS = {
    "new": "writing step",
    "text_done": "writing step",
    "script_review": "script review",
    "render": "video render",
    "rendering": "video render",
    "rendered": "packaging",
    "packaged": "package approval",
    "package_review": "package review",
}


class NarratorError(ValueError):
    """Lỗi cấu hình của người kể chuyện; nơi gọi tắt phần này và giữ Ops chạy."""


def _enabled(value: object) -> bool:
    return isinstance(value, str) and value.strip().casefold() in _ENABLED_VALUES


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()


def _optional_seconds(
    env: Mapping[str, str], name: str, default: float
) -> float:
    raw = _env_text(env, name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise NarratorError(f"{name} phải là số giây >= 0") from exc
    if not math.isfinite(value) or value < 0:
        raise NarratorError(f"{name} phải là số giây >= 0")
    return value


def _queue_map(env: Mapping[str, str]) -> dict[str, str]:
    raw = _env_text(env, QUEUES_ENV)
    queues = parse_queue_map(QUEUES_ENV, raw or DEFAULT_QUEUES)
    targets = _env_text(env, TARGET_QUEUES_ENV)
    if targets:
        parsed = parse_queue_map(TARGET_QUEUES_ENV, targets)
        by_path = {path: name for name, path in queues.items()}
        for account, path in parsed.items():
            if path not in by_path:
                queues[account] = path
                by_path[path] = account
    return queues


@dataclass(frozen=True)
class NarratorSettings:
    """Cấu hình không bí mật; token Telegram do nơi gọi đọc riêng."""

    chat_id: str
    thread_id: int
    state_db: str = DEFAULT_STATE_DB
    dispatcher_db: str = DEFAULT_DISPATCHER_DB
    packages_root: str | None = None
    queues: Mapping[str, str] = field(default_factory=dict)
    telegram_chat_id: str = ""
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS
    backoff_max_seconds: float = DEFAULT_BACKOFF_MAX_SECONDS
    backfill_window_seconds: float = DEFAULT_BACKFILL_WINDOW_SECONDS
    # T055: bật khi topic phòng ban chính là topic chung.
    single_topic: bool = False
    # Hàng narrator_roots cũ (NULL chat/thread) có thuộc topic hiện tại không: đúng ở
    # chế độ hai topic, và ở chế độ một topic khi topic chung trùng đúng topic cũ.
    legacy_roots_current_topic: bool = True


def department_narrator_settings_from_env(
    env: Mapping[str, str],
) -> NarratorSettings | None:
    """Đọc cấu hình; ``None`` khi ``DEPARTMENT_CHAT_ENABLED`` tắt (mặc định).

    Khi bật, bắt buộc chat id và thread id của topic phòng ban; thiếu/sai ném
    ``ValueError`` để runner ghi một dòng log và tắt phần này, Ops vẫn chạy.
    T055: đặt ``TELEGRAM_SINGLE_TOPIC_THREAD_ID`` (tùy chọn
    ``TELEGRAM_SINGLE_TOPIC_CHAT_ID``) thì lời nhân viên đi vào topic chung; cặp
    ``DEPARTMENT_CHAT_TELEGRAM_*`` được phép để trống.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    if not _enabled(env.get(ENABLED_ENV)):
        return None

    single = telegram_topics.single_topic_from_env(env)
    chat_id = telegram_topics.resolved_chat(env, CHAT_ID_ENV, single)
    if not chat_id:
        raise NarratorError(
            f"thiếu {CHAT_ID_ENV} hoặc {telegram_topics.SINGLE_TOPIC_CHAT_ID_ENV}"
        )
    if single is not None:
        thread_id = single.thread_id
    else:
        raw_thread = _env_text(env, THREAD_ID_ENV)
        if not raw_thread:
            raise NarratorError(f"thiếu {THREAD_ID_ENV}")
        try:
            thread_id = int(raw_thread)
        except ValueError as exc:
            raise NarratorError(f"{THREAD_ID_ENV} phải là số nguyên > 0") from exc
        if thread_id <= 0:
            raise NarratorError(f"{THREAD_ID_ENV} phải là số nguyên > 0")

    # T055: hàng tin gốc cũ (không có chat/thread) thuộc topic hiện tại khi vẫn ở chế
    # độ hai topic, hoặc khi topic chung trùng đúng topic phòng ban cũ. Khác topic thì
    # bỏ qua để không trả lời chéo topic.
    legacy_roots_current_topic = single is None
    if single is not None:
        legacy_chat = _env_text(env, CHAT_ID_ENV)
        raw_legacy_thread = _env_text(env, THREAD_ID_ENV)
        legacy_thread = (
            int(raw_legacy_thread) if raw_legacy_thread.isdigit() else None
        )
        legacy_roots_current_topic = bool(
            legacy_chat
            and legacy_thread is not None
            and legacy_thread == thread_id
            and legacy_chat == chat_id
        )

    return NarratorSettings(
        chat_id=chat_id,
        thread_id=thread_id,
        state_db=_env_text(env, STATE_DB_ENV) or DEFAULT_STATE_DB,
        dispatcher_db=_env_text(env, DISPATCHER_DB_ENV) or DEFAULT_DISPATCHER_DB,
        packages_root=_env_text(env, PACKAGES_ROOT_ENV) or None,
        queues=_queue_map(env),
        telegram_chat_id=_env_text(env, TELEGRAM_CHAT_ID_ENV),
        backfill_window_seconds=_optional_seconds(
            env, BACKFILL_WINDOW_ENV, DEFAULT_BACKFILL_WINDOW_SECONDS
        ),
        single_topic=single is not None,
        legacy_roots_current_topic=legacy_roots_current_topic,
    )


# ------------------------------------------------------------------ lọc nội dung


def _plain_text(value: object, *, limit: int) -> str:
    """Bỏ điều khiển/markdown/HTML, giữ chữ số và dấu tiếng Việt, cắt ``limit``."""
    text = "" if value is None else str(value)
    text = unicodedata.normalize("NFC", text)
    text = _MARKDOWN_LINK_RE.sub(r"\1", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = _URL_RE.sub(" ", text)
    safe: list[str] = []
    for char in text:
        if char.isprintable() and unicodedata.category(char)[0] != "C":
            safe.append(char if char.isalnum() or char in _SAFE_CHARS else " ")
    cleaned = " ".join("".join(safe).split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def filter_title(value: object) -> str:
    """Tiêu đề chuyện an toàn để gửi: không link, không markdown, tối đa 80 ký tự."""
    return _plain_text(value, limit=MAX_TITLE_CHARS)


def _seconds(value: object) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(number) or number <= 0:
        return ""
    if abs(number - round(number)) < 0.05:
        return f"{int(round(number))}"
    return f"{number:.1f}"


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _seconds_label(seconds: str) -> str:
    return f"{seconds} second" if seconds == "1" else f"{seconds} seconds"


def _persona(state: str) -> str:
    emoji, role = _ROLE_BY_STATE.get(state, ("📌", "Publisher"))
    return f"{emoji} {role}".strip()


# ------------------------------------------------------------------ bot nhân viên (T057)

# Vai trò có thể có bot riêng → tên **biến** chứa token (Secret tùy chọn trong ops.env).
# Bot nhân viên chỉ gửi ``sendMessage``; duyệt, đăng và ``getUpdates`` vẫn là bot Ops.
STAFF_BOT_TOKEN_ENVS: Mapping[str, str] = {
    "Copywriter": "DEPARTMENT_BOT_TOKEN_COPYWRITER",
    "Brand Guard": "DEPARTMENT_BOT_TOKEN_BRAND_GUARD",
    "Video Editor": "DEPARTMENT_BOT_TOKEN_VIDEO_EDITOR",
}
# Tiền tố "emoji Vai trò: " mà mẫu câu dùng cho từng vai trò có bot riêng.
_STAFF_PREFIXES: Mapping[str, str] = {
    f"{emoji} {role}: ": role
    for emoji, role in _ROLE_BY_STATE.values()
    if role in STAFF_BOT_TOKEN_ENVS
}


def _staff_message(text: str) -> tuple[str, str] | None:
    """Trả ``(vai trò, phần sau tiền tố)`` khi tin thuộc một vai trò có thể có bot riêng."""
    for prefix, role in _STAFF_PREFIXES.items():
        if text.startswith(prefix):
            body = text[len(prefix):]
            return (role, body) if body.strip() else None
    return None


class MessageSender(Protocol):
    """Giao diện tối thiểu của ``telegram_channel.TelegramSender`` mà người kể chuyện dùng."""

    def send(
        self, text: str, *, reply_to_message_id: int | str | None = None
    ) -> str: ...


class PersonaSend:
    """Hàm ``send(text, reply_to)`` chọn bot theo vai trò của tin.

    Vai trò có bot riêng: bot đó gửi phần sau tiền tố "emoji Vai trò: " (tên và ảnh của
    bot đã cho biết ai nói), cùng chat/topic và cùng ``reply_to`` để chuỗi vẫn nối vào
    tin gốc. Vai trò không có bot, hoặc bot nhân viên gửi lỗi: bot Publisher gửi nguyên
    tin kèm tiền tố. Lỗi của bot Publisher ném ra để ``DepartmentNarrator`` thử lại như
    cũ. Log chỉ ghi vai trò và tên lớp lỗi, không ghi token, chat id hay nội dung tin.
    """

    def __init__(
        self,
        publisher: MessageSender,
        staff: Mapping[str, MessageSender] | None = None,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        self._publisher = publisher
        self._staff = dict(staff or {})
        self._log = logger or logging.getLogger(__name__)

    def __repr__(self) -> str:
        return f"PersonaSend(staff_roles={sorted(self._staff)!r})"

    @property
    def staff_roles(self) -> tuple[str, ...]:
        return tuple(sorted(self._staff))

    def __call__(self, text: str, reply_to: str | None) -> str:
        parsed = _staff_message(text)
        if parsed is not None and parsed[0] in self._staff:
            role, body = parsed
            try:
                message_id = self._staff[role].send(body, reply_to_message_id=reply_to)
            except Exception as exc:  # bot chưa vào group (400/403), mạng lỗi, …
                self._log.warning(
                    "Bot nhân viên %s gửi lỗi (%s); Publisher gửi thay",
                    role,
                    type(exc).__name__,
                )
            else:
                if isinstance(message_id, str) and message_id.strip():
                    return message_id
                self._log.warning(
                    "Bot nhân viên %s không trả message_id; Publisher gửi thay", role
                )
        return self._publisher.send(text, reply_to_message_id=reply_to)


def persona_send_from_env(
    env: Mapping[str, str],
    *,
    publisher: MessageSender,
    make_sender: Callable[[str], MessageSender],
    logger: logging.Logger | None = None,
) -> PersonaSend:
    """Dựng ``PersonaSend`` từ token tùy chọn ``DEPARTMENT_BOT_TOKEN_*``.

    Chỉ đọc tên biến trong ``STAFF_BOT_TOKEN_ENVS``; token trống bị bỏ qua (Publisher nói
    thay). ``make_sender`` nhận token và trả một sender chỉ gọi ``sendMessage``.
    """
    log = logger or logging.getLogger(__name__)
    staff: dict[str, MessageSender] = {}
    for role, name in STAFF_BOT_TOKEN_ENVS.items():
        token = env.get(name, "")
        if not isinstance(token, str) or not token.strip():
            continue
        try:
            staff[role] = make_sender(token.strip())
        except (TypeError, ValueError) as exc:
            log.warning(
                "Bot nhân viên %s tắt (%s); Publisher nói thay", role, type(exc).__name__
            )
    return PersonaSend(publisher, staff, logger=log)


# ------------------------------------------------------------------ dữ liệu job/gói


@dataclass(frozen=True)
class DispatcherEvent:
    event_id: int
    content_id: str
    at: float
    from_state: str | None
    to_state: str


@dataclass(frozen=True)
class JobView:
    content_id: str
    card_number: int | None
    state: str
    reason: str | None
    last_error: str | None
    step_key: str | None


@dataclass(frozen=True)
class FrameReviewFacts:
    """Tóm tắt review frame của chính gói (T063) để ghép vào tin ``packaged``.

    Đã lọc ở chỗ đọc: mã cảnh qua ``_plain_text`` và cắt độ dài, nhãn chỉ giữ nhãn có
    trong :data:`_FRAME_REVIEW_LABELS`, lý do bỏ qua qua ``_sanitize_error_detail``.
    Không chứa câu gợi ý do model viết.
    """

    status: str
    avg_score: float | None = None
    frames_reviewed: int | None = None
    low_scenes: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    skip_reason: str = ""


@dataclass(frozen=True)
class PackageFacts:
    title: str = ""
    scene_count: int | None = None
    script_seconds: float | None = None
    rendered_seconds: float | None = None
    score: int | None = None
    threshold: int | None = None
    passed: bool | None = None
    guard_reason: str = ""
    file_count: int | None = None
    caption_platforms: int | None = None
    targets: tuple[str, ...] = ()
    music_mood: str = ""
    frame_review: FrameReviewFacts | None = None


def _open_readonly(path: str) -> sqlite3.Connection | None:
    """Mở SQLite chỉ đọc; ``None`` khi tệp chưa có hoặc đường dẫn không dùng được."""
    text = str(path).strip()
    if not text or text == ":memory:":
        return None
    if not Path(text).exists():
        return None
    try:
        conn = sqlite3.connect(
            f"file:{quote(text, safe='/')}?mode=ro", uri=True, timeout=5.0
        )
    except sqlite3.Error:
        return None
    conn.row_factory = sqlite3.Row
    return conn


def _db_identity(path: str) -> str:
    """Danh tính tệp DB để phát hiện bản sao/khôi phục đè lên đường dẫn cũ."""
    try:
        stat = os.stat(str(path).strip())
    except (OSError, ValueError):
        return ""
    return f"{stat.st_dev}:{stat.st_ino}"


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
    except sqlite3.Error:
        return False
    return row is not None


def _read_json(path: Path) -> Mapping[str, Any]:
    try:
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, Mapping) else {}


def _read_yaml(path: Path) -> Mapping[str, Any]:
    try:
        import yaml

        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, Mapping) else {}


def _scene_totals(document: Mapping[str, Any]) -> tuple[int | None, float | None]:
    scenes = document.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        return None, None
    total = 0.0
    counted = 0
    for scene in scenes:
        if not isinstance(scene, Mapping):
            continue
        duration = scene.get("duration_s")
        if isinstance(duration, bool):
            continue
        try:
            seconds = float(duration)
        except (TypeError, ValueError):
            continue
        if math.isfinite(seconds) and seconds > 0:
            total += seconds
            counted += 1
    if not counted:
        return len(scenes), None
    return counted, total


def _frame_review_facts(content_id: str, *, event_at: float) -> FrameReviewFacts | None:
    """Tóm tắt review frame của gói (T063) đọc read-only; thiếu module/DB/lỗi thì bỏ.

    Nạp muộn ``video_reviews`` để người kể chuyện vẫn chạy khi mô-đun review không có
    trong ảnh Ops. Không có công tắc riêng: review chỉ ghi hàng khi
    ``FRAME_REVIEW_ENABLED`` bật, nên không có hàng thì tin giữ nguyên từng byte.
    DB lấy theo ``VIDEO_REVIEW_STATE_DB`` của tiến trình (cùng biến với bước review).

    Chỉ hàng có ``created_at`` trong cửa sổ quanh ``event_at`` (thời điểm Dispatcher ghi
    sự kiện ``packaged``) mới là của lần đóng gói này; nhờ vậy một hàng của lần đóng gói
    trước không bị gắn vào gói mới khi lần này không ghi hàng nào. Đọc ``mode=ro`` trên DB
    WAL vẫn có thể tạo ``-wal``/``-shm`` cạnh file; nếu ``/data`` không cho phép hai file
    sidecar đó thì lần đọc lỗi và câu tóm tắt im lặng tắt.
    """
    try:
        from video_reviews import latest_review_summary  # noqa: PLC0415
    except Exception:
        return None
    try:
        summary = latest_review_summary(
            content_id,
            created_after=event_at - FRAME_REVIEW_MATCH_WINDOW_SECONDS,
            created_before=event_at + FRAME_REVIEW_MATCH_SKEW_SECONDS,
        )
    except Exception:
        return None
    if not isinstance(summary, Mapping):
        return None
    status = summary.get("status")
    if status not in _FRAME_REVIEW_STATUSES:
        return None
    raw_reason = summary.get("skip_reason")
    reason = _plain_text(
        _sanitize_error_detail(
            "" if raw_reason is None else raw_reason,
            limit=MAX_FRAME_REVIEW_REASON_CHARS,
        ),
        limit=MAX_FRAME_REVIEW_REASON_CHARS,
    )
    return FrameReviewFacts(
        status=str(status),
        avg_score=_frame_review_score(summary.get("avg_score")),
        frames_reviewed=_frame_review_count(summary.get("frames_reviewed")),
        low_scenes=_frame_review_scenes(summary.get("low_score_scenes")),
        labels=_frame_review_labels(summary.get("issues")),
        skip_reason=reason,
    )


def _frame_review_score(value: object) -> float | None:
    """Điểm trung bình hợp lệ trong 0–5; ``None`` cho giá trị lạ."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 5.0:
        return None
    return number


def _frame_review_count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _frame_review_scenes(value: object) -> tuple[str, ...]:
    """Mã cảnh đã lọc/cắt độ dài, tối đa :data:`MAX_FRAME_REVIEW_SCENES`, không trùng."""
    items = value if isinstance(value, (list, tuple)) else ()
    scenes: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        scene = _plain_text(item, limit=MAX_FRAME_REVIEW_SCENE_CHARS)
        if scene and scene not in scenes:
            scenes.append(scene)
        if len(scenes) >= MAX_FRAME_REVIEW_SCENES:
            break
    return tuple(scenes)


def _frame_review_labels(value: object) -> tuple[str, ...]:
    """Chỉ giữ nhãn có trong ánh xạ cố định; nhãn do model bịa bị bỏ."""
    items = value if isinstance(value, (list, tuple)) else ()
    labels: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        label = item.strip()
        if label in _FRAME_REVIEW_LABELS and label not in labels:
            labels.append(label)
        if len(labels) >= MAX_FRAME_REVIEW_LABELS:
            break
    return tuple(labels)


def _read_facts(packages_root: str | None, content_id: str) -> PackageFacts:
    if not _CONTENT_ID_RE.fullmatch(content_id):
        return PackageFacts()
    root = Path(packages_root) if packages_root else Path("/packages")
    directory = root / content_id
    manifest = _read_json(directory / "manifest.json")
    script = _read_yaml(directory / "script.yaml")
    report = _read_json(directory / "report.json")

    video = script.get("video")
    video = video if isinstance(video, Mapping) else {}
    raw_title = video.get("title")
    title = filter_title(raw_title) if isinstance(raw_title, str) else ""
    scene_count, script_seconds = _scene_totals(script)
    _, rendered_seconds = _scene_totals(report)
    if rendered_seconds is None:
        rendered_seconds = script_seconds

    guard = manifest.get("brand_guard")
    guard = guard if isinstance(guard, Mapping) else {}
    score = guard.get("score")
    score = score if isinstance(score, int) and not isinstance(score, bool) else None
    if score is not None and not 1 <= score <= 5:
        score = None
    threshold = guard.get("threshold")
    threshold = (
        threshold
        if isinstance(threshold, int) and not isinstance(threshold, bool)
        else None
    )
    passed = guard.get("passed")
    passed = passed if isinstance(passed, bool) else None
    guard_reason = ""
    reasons = guard.get("reasons")
    if isinstance(reasons, list):
        for reason in reasons:
            if isinstance(reason, Mapping) and reason.get("ok") is False:
                guard_reason = _plain_text(reason.get("note"), limit=70)
                if guard_reason:
                    break

    files = manifest.get("files")
    file_count = len(files) if isinstance(files, Mapping) else None
    caption_platforms = None
    if isinstance(files, Mapping):
        seen = set()
        for name in files:
            if not isinstance(name, str) or not name.startswith("captions/"):
                continue
            stem = Path(name).stem.casefold()
            if stem in _CAPTION_PLATFORMS:
                seen.add(stem)
        caption_platforms = len(seen)

    targets: list[str] = []
    raw_targets = manifest.get("targets")
    if isinstance(raw_targets, list):
        for target in raw_targets:
            if isinstance(target, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", target):
                targets.append(target)

    music_mood = ""
    audio = report.get("audio")
    audio_files = audio.get("files") if isinstance(audio, Mapping) else None
    if isinstance(audio_files, list):
        for item in audio_files:
            if not isinstance(item, Mapping):
                continue
            kind = str(item.get("kind", "")).casefold()
            relative = str(item.get("file", ""))
            if kind == "music" or relative.startswith("music/"):
                mood = str(item.get("mood", ""))
                if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,19}", mood):
                    music_mood = mood
                break

    return PackageFacts(
        title=title,
        scene_count=scene_count,
        script_seconds=script_seconds,
        rendered_seconds=rendered_seconds,
        score=score,
        threshold=threshold,
        passed=passed,
        guard_reason=guard_reason,
        file_count=file_count,
        caption_platforms=caption_platforms,
        targets=tuple(targets),
        music_mood=music_mood,
    )


def _read_job(conn: sqlite3.Connection | None, content_id: str) -> JobView | None:
    if conn is None or not _table_exists(conn, "dispatcher_jobs"):
        return None
    try:
        row = conn.execute(
            "SELECT content_id, card_number, state, reason, last_error, step_key"
            " FROM dispatcher_jobs WHERE content_id = ?",
            (content_id,),
        ).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    card = row["card_number"]
    return JobView(
        content_id=str(row["content_id"]),
        card_number=card if isinstance(card, int) else None,
        state=str(row["state"]),
        reason=row["reason"],
        last_error=row["last_error"],
        step_key=row["step_key"],
    )


# ------------------------------------------------------------------ mẫu câu


def _frame_review_sentence(facts: FrameReviewFacts | None) -> str:
    """Câu thêm cho tin ``packaged``; rỗng khi chưa có review hoặc chưa có điểm.

    Mẫu cố định, không gọi LLM: nhãn lỗi qua ánh xạ tiếng Anh, không kèm câu gợi ý.
    """
    if facts is None:
        return ""
    if facts.status == "review_skipped":
        suffix = f" ({facts.skip_reason})" if facts.skip_reason else ""
        return f"🖼️ Frame check: skipped{suffix}."
    if facts.avg_score is None:
        return ""
    frames = facts.frames_reviewed or 0
    frame_word = "frame" if frames == 1 else "frames"
    line = (
        f"🖼️ Frame check: avg {facts.avg_score:.1f}/5 across"
        f" {frames} {frame_word}"
    )
    if facts.low_scenes:
        line += "; check scenes " + ", ".join(facts.low_scenes)
    if facts.labels:
        rendered = ", ".join(_FRAME_REVIEW_LABELS[label] for label in facts.labels)
        line += f" ({rendered})"
    return line + "."


def _render_event(
    event: DispatcherEvent, job: JobView | None, facts: PackageFacts
) -> str:
    """Mẫu câu cố định cho một lần chuyển bước; không dùng LLM, không đọc DB."""
    content_id = _plain_text(event.content_id, limit=48) or "(unknown id)"
    card = f"#{job.card_number}" if job is not None and job.card_number else ""
    title = facts.title
    titled = f"“{title}”" if title else content_id
    target = event.to_state
    source = event.from_state or ""

    if event.from_state is None and target == "new":
        prefix = f"New card {card} · " if card else "New card · "
        return f"Head of Department: {prefix}{content_id}, assigned to Copywriter."

    if target == "text_done":
        if source and source != "new":
            return (
                "🛡️ Brand Guard: Script changed after approval;"
                " sending it back to the Copywriter to fix and re-review."
            )
        line = f"✍️ Copywriter: Script ready for {titled}"
        parts = []
        if facts.scene_count:
            parts.append(_plural(facts.scene_count, "scene"))
        seconds = _seconds(facts.script_seconds)
        if seconds:
            parts.append(_seconds_label(seconds))
        if parts:
            line += ", " + ", ".join(parts)
        return line + ". Sent to Brand Guard for scoring."

    if target == "script_review":
        if facts.score is None:
            return (
                "🛡️ Brand Guard: no score yet —"
                " sent to the Director for script approval."
            )
        verdict = "failed" if facts.passed is False else "passed"
        line = f"🛡️ Brand Guard: {facts.score}/5, {verdict}"
        if facts.threshold is not None:
            line += f" (threshold {facts.threshold})"
        if facts.passed is False:
            if facts.guard_reason:
                line += f" because {facts.guard_reason}"
            return line + "; sending it back to the Copywriter."
        return line + " — sent to the Director for script approval."

    if target == "rendering":
        return f"🎬 Video Editor: Starting the render for {titled}…"

    if target == "rendered":
        seconds = _seconds(facts.rendered_seconds or facts.script_seconds)
        line = (
            f"🎬 Video Editor: Done: {_seconds_label(seconds)}"
            if seconds
            else "🎬 Video Editor: Done."
        )
        if facts.music_mood:
            line = line.rstrip(".") + f", music {facts.music_mood}."
        return line

    if target == "packaged":
        if source == "package_review":
            return "📦 Packaging: Package changed; sent for re-approval."
        if facts.file_count is not None:
            line = (
                "📦 Packaging: Package ready with "
                f"{_plural(facts.file_count, 'file')}"
            )
            if facts.caption_platforms is not None:
                line += (
                    ", captions for "
                    f"{_plural(facts.caption_platforms, 'platform')}"
                )
            text = line + "."
        else:
            text = "📦 Packaging: Package is complete."
        review = _frame_review_sentence(facts.frame_review)
        if not review:
            return text
        return f"{text} {review}"

    if target == "package_review":
        return (
            f"📌 Publisher: Package {titled} is waiting for the"
            " Director's approval."
        )

    if target == "queued":
        if facts.targets:
            return (
                "📌 Publisher: Queued for publishing: "
                + ", ".join(facts.targets)
                + "."
            )
        return "📌 Publisher: Queued for publishing."

    if target == "rejected":
        # "Người phụ trách bước": thẻ mới/bước chữ thuộc Copywriter, không phải Trưởng phòng.
        role_state = "text_done" if source in ("", "new") else source
        persona = _persona(role_state) if source else _persona("rejected")
        raw_reason = None if job is None else job.reason
        reason = _plain_text(
            _sanitize_error_detail(
                "" if raw_reason is None else raw_reason, limit=120
            ),
            limit=120,
        ) or "unknown reason"
        return (
            f"{persona}: ❌ Blocked — {reason};"
            " the Head of Department has been notified."
        )

    persona = _persona(source or target)
    return (
        f"{persona}: {content_id} moved"
        f" {source or 'new'} → {target}."
    )


def _render_error(job: JobView) -> str:
    step = job.step_key or job.state
    role_state = job.step_key if job.step_key in _ROLE_BY_STATE else job.state
    reason = _plain_text(
        _sanitize_error_detail(job.last_error, limit=160), limit=160
    )
    label = _STEP_LABELS.get(step, "processing")
    # Dispatcher đã ghi sẵn "<bước>: <lỗi>"; dùng nhãn đó thay vì lặp lại.
    head, separator, tail = reason.partition(": ")
    if separator and tail and len(head) <= 40:
        label = _plain_text(head, limit=40) or label
        reason = tail
    reason = reason or "unknown reason"
    return (
        f"{_persona(role_state)}: ⚠️ Stuck at {label}: {reason};"
        " the Head of Department has been notified."
    )


def _published_link(
    account: str, remote_id: str, telegram_chat_id: str
) -> tuple[str, str]:
    """Trả (tên nền tảng, link) từ ``remote_id``; không bao giờ chèn chuỗi thô."""
    name = "YouTube" if "youtube" in account.casefold() else (
        "Telegram" if "telegram" in account.casefold() else _plain_text(account, limit=40)
    )
    token = str(remote_id).strip()
    if "youtube" in account.casefold() and re.fullmatch(r"[A-Za-z0-9_-]{11}", token):
        return "YouTube", f"https://youtu.be/{token}"
    if "telegram" in account.casefold():
        # Không dựng link từ chat id số (lộ id kênh); chỉ link công khai theo @username.
        chat = telegram_chat_id.strip()
        if re.fullmatch(r"\d{1,20}", token) and re.fullmatch(
            r"@[A-Za-z][A-Za-z0-9_]{3,}", chat
        ):
            return "Telegram", f"https://t.me/{chat[1:]}/{token}"
        return "Telegram", ""
    if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", token):
        return name, f"id {token}"
    return name, ""


# ------------------------------------------------------------------ trạng thái riêng


_STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS narrator_events (
    key            TEXT PRIMARY KEY,
    content_id     TEXT NOT NULL,
    attempts       INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL DEFAULT 0,
    sent_at        REAL,
    skipped_at     REAL
);

CREATE TABLE IF NOT EXISTS narrator_roots (
    content_id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    chat_id    TEXT,
    thread_id  INTEGER
);

CREATE TABLE IF NOT EXISTS narrator_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class _Attempt:
    attempts: int
    next_attempt_at: float
    sent_at: float | None
    skipped_at: float | None

    @property
    def done(self) -> bool:
        return self.sent_at is not None or self.skipped_at is not None


class NarratorStore:
    """SQLite nhỏ: sự kiện đã kể và tin gốc theo ``content_id``; bền qua khởi động lại."""

    def __init__(self, db_path: str) -> None:
        if not isinstance(db_path, str) or not db_path.strip():
            raise ValueError("db_path phải là chuỗi không rỗng")
        self._path = db_path
        self._closed = False
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            db_path, isolation_level=None, check_same_thread=False
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout = 5000")
        try:
            self._conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            pass
        self._roots_topic_columns = False
        self._conn.executescript(_STATE_SCHEMA)
        self._migrate_roots_table()

    def _migrate_roots_table(self) -> None:
        """Thêm chat/thread vào ``narrator_roots`` cho DB tạo trước T055.

        Hàng cũ (NULL chat/thread) vẫn được coi là của topic hiện tại khi **tắt** chế
        độ một topic (xem ``root_message_for_topic``), nên video đang dở không bị tạo
        tin gốc thứ hai sau khi nâng cấp. Nếu ALTER lỗi (bảng bị khóa), cờ
        ``_roots_topic_columns`` tắt: đọc/ghi dùng đúng ba cột cũ để ``mark_sent`` vẫn
        chạy và không gửi lặp mỗi nhịp; lần khởi động sau thử lại.
        """
        try:
            columns = {
                str(row[1])
                for row in self._conn.execute("PRAGMA table_info(narrator_roots)")
            }
        except sqlite3.Error:
            self._roots_topic_columns = False
            return
        for name, decl in (("chat_id", "TEXT"), ("thread_id", "INTEGER")):
            if name in columns:
                continue
            try:
                self._add_root_column(name, decl)
            except sqlite3.Error:
                self._roots_topic_columns = False
                return
        self._roots_topic_columns = True

    def _add_root_column(self, name: str, decl: str) -> None:
        """Tách riêng để test mô phỏng ALTER lỗi; không dùng tên từ bên ngoài."""
        self._conn.execute(f"ALTER TABLE narrator_roots ADD COLUMN {name} {decl}")

    def __repr__(self) -> str:
        return f"NarratorStore(path={self._path!r})"

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True

    def attempt(self, key: str) -> _Attempt | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT attempts, next_attempt_at, sent_at, skipped_at"
                " FROM narrator_events WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        return _Attempt(
            attempts=int(row["attempts"]),
            next_attempt_at=float(row["next_attempt_at"]),
            sent_at=None if row["sent_at"] is None else float(row["sent_at"]),
            skipped_at=None if row["skipped_at"] is None else float(row["skipped_at"]),
        )

    def record_failure(
        self, key: str, content_id: str, attempts: int, next_attempt_at: float
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO narrator_events"
                " (key, content_id, attempts, next_attempt_at)"
                " VALUES (?, ?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET attempts = excluded.attempts,"
                " next_attempt_at = excluded.next_attempt_at",
                (key, content_id, int(attempts), float(next_attempt_at)),
            )

    def mark_sent(self, key: str, content_id: str, sent_at: float) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO narrator_events"
                " (key, content_id, attempts, next_attempt_at, sent_at)"
                " VALUES (?, ?, 0, 0, ?)"
                " ON CONFLICT(key) DO UPDATE SET sent_at = excluded.sent_at",
                (key, content_id, float(sent_at)),
            )

    def mark_skipped(self, key: str, content_id: str, skipped_at: float) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO narrator_events"
                " (key, content_id, attempts, next_attempt_at, skipped_at)"
                " VALUES (?, ?, 0, 0, ?)"
                " ON CONFLICT(key) DO UPDATE SET skipped_at = excluded.skipped_at",
                (key, content_id, float(skipped_at)),
            )

    def clear_events(self, prefix: str) -> None:
        """Xóa trạng thái sự kiện theo tiền tố khi DB nguồn bị tạo lại/khôi phục."""
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM narrator_events WHERE substr(key, 1, ?) = ?",
                (len(prefix), prefix),
            )

    def root_message_for_topic(
        self,
        content_id: str,
        chat_id: str,
        thread_id: int,
        *,
        accept_legacy: bool = False,
    ) -> str | None:
        """Tin gốc của ``content_id`` trong đúng chat/topic hiện tại; ``None`` nếu khác.

        Hàng cũ (tạo trước T055) có NULL chat/thread: khi ``accept_legacy`` (chế độ
        **hai topic** — topic phòng ban là topic cũ, chưa đổi) thì coi là của chính
        topic hiện tại để video đang dở không bị tạo tin gốc thứ hai; khi bật một topic
        thì bỏ qua vì không biết hàng đó thuộc topic nào.

        Lỗi SQLite tạm thời **được ném lại** để ``_deliver`` bỏ cả lượt: gửi tin rồi
        mới phát hiện không đọc được tin gốc sẽ làm tin bị gửi lặp mỗi nhịp.
        """
        with self._lock:
            if self._roots_topic_columns:
                row = self._conn.execute(
                    "SELECT message_id, chat_id, thread_id FROM narrator_roots"
                    " WHERE content_id = ?",
                    (content_id,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT message_id, NULL AS chat_id, NULL AS thread_id"
                    " FROM narrator_roots WHERE content_id = ?",
                    (content_id,),
                ).fetchone()
        if row is None:
            return None
        if row["chat_id"] is None or row["thread_id"] is None:
            return str(row["message_id"]) if accept_legacy else None
        if row["chat_id"] != str(chat_id):
            return None
        if int(row["thread_id"]) != int(thread_id):
            return None
        return str(row["message_id"])

    def set_root_message_id(
        self,
        content_id: str,
        message_id: str,
        created_at: float,
        *,
        chat_id: str | None = None,
        thread_id: int | None = None,
    ) -> None:
        """Ghi tin gốc kèm chat/thread; chỉ thay hàng cũ khi khác topic hiện tại.

        Cùng topic thì giữ tin gốc đầu tiên (chuỗi không đổi). Khác topic — kể cả hàng
        cũ chưa có chat/thread — thì thay bằng tin gốc mới để chuỗi tiếp tục ở topic
        đang dùng. Nếu DB chưa có cột chat/thread (ALTER lỗi lúc mở), ghi theo dạng cũ
        để trạng thái đã gửi vẫn được lưu.
        """
        with self._lock, self._conn:
            if not self._roots_topic_columns:
                # ALTER lỗi lúc mở DB: ghi đúng ba cột cũ để mark_sent vẫn chạy và
                # tin không bị gửi lặp mỗi nhịp. Chuỗi vẫn dùng được ở chế độ hai topic.
                self._conn.execute(
                    "INSERT INTO narrator_roots (content_id, message_id, created_at)"
                    " VALUES (?, ?, ?) ON CONFLICT(content_id) DO NOTHING",
                    (content_id, str(message_id), float(created_at)),
                )
                return
            self._conn.execute(
                "INSERT INTO narrator_roots"
                " (content_id, message_id, created_at, chat_id, thread_id)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(content_id) DO UPDATE SET"
                " message_id = excluded.message_id,"
                " created_at = excluded.created_at,"
                " chat_id = excluded.chat_id,"
                " thread_id = excluded.thread_id"
                " WHERE narrator_roots.chat_id IS NOT excluded.chat_id"
                " OR narrator_roots.thread_id IS NOT excluded.thread_id",
                (
                    content_id,
                    str(message_id),
                    float(created_at),
                    None if chat_id is None else str(chat_id),
                    None if thread_id is None else int(thread_id),
                ),
            )

    def meta(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM narrator_meta WHERE key = ?", (key,)
            ).fetchone()
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO narrator_meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )


def _encode_cursor(value: tuple[float, str, str]) -> str:
    updated_at, content_id, account = value
    return f"{updated_at!r}\x1f{content_id}\x1f{account}"


def _decode_cursor(raw: str | None) -> tuple[float, str, str]:
    if not raw:
        return (0.0, "", "")
    parts = raw.split("\x1f", 2)
    if len(parts) != 3:
        return (0.0, "", "")
    try:
        updated_at = float(parts[0])
    except ValueError:
        return (0.0, "", "")
    if not math.isfinite(updated_at):
        return (0.0, "", "")
    return (updated_at, parts[1], parts[2])


# ------------------------------------------------------------------ người kể chuyện


class DepartmentNarrator:
    """Đọc sự kiện mới và gửi tin kể chuyện; chạy được bằng ``tick`` hoặc thread riêng."""

    def __init__(
        self,
        settings: NarratorSettings,
        *,
        store: NarratorStore,
        send: Callable[[str, str | None], str],
        clock: Callable[[], float] = time.time,
        logger: logging.Logger | None = None,
    ) -> None:
        if not callable(send):
            raise TypeError("send phải là hàm gọi được")
        self.settings = settings
        self._store = store
        self._send = send
        self._clock = clock
        self._log = logger or logging.getLogger(__name__)
        self._thread: threading.Thread | None = None
        self._stop: threading.Event | None = None
        self._facts_cache: dict[str, PackageFacts] = {}
        # content_id đang chờ một tin bước phía trước: chưa kể lỗi/đã đăng của nó.
        self._blocked_content: set[str] = set()

    def __repr__(self) -> str:
        return f"DepartmentNarrator(chat_id={self.settings.chat_id!r})"

    # ---------------------------------------------------------------- thread

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, interval: float = DEPARTMENT_CHAT_INTERVAL_SECONDS) -> None:
        """Chạy nhịp riêng để lời gọi Telegram không giữ vòng đăng bài."""
        if self.is_running:
            return
        if isinstance(interval, bool) or not isinstance(interval, (int, float)):
            raise TypeError("interval phải là số giây")
        if interval <= 0:
            raise ValueError("interval phải > 0")
        # Gieo mốc chạy trong thread: mở/đọc DB nguồn chậm không giữ Ops lúc khởi động.
        stop = threading.Event()
        thread = threading.Thread(
            target=self._loop,
            args=(stop, float(interval)),
            name="department-narrator",
            daemon=True,
        )
        self._stop = stop
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        thread = self._thread
        stop = self._stop
        if stop is not None:
            stop.set()
        if thread is not None:
            thread.join(timeout=10.0)
            if thread.is_alive():
                self._log.warning(
                    "Thread kể chuyện phòng ban chưa dừng hẳn; bỏ qua khi tắt"
                )
        self._thread = None
        self._stop = None

    def close(self) -> None:
        self.stop()
        self._store.close()

    def _loop(self, stop: threading.Event, interval: float) -> None:
        while not stop.is_set():
            try:
                self.tick(self._clock())
            except Exception:
                # Không ghi chi tiết: lỗi có thể chứa đường dẫn DB nội bộ.
                self._log.error("Lượt kể chuyện phòng ban thất bại; sẽ thử lại")
            if stop.wait(interval):
                return

    # ---------------------------------------------------------------- tick

    def tick(self, now: float) -> None:
        """Kể các sự kiện mới; nuốt mọi lỗi đọc/gửi để không ảnh hưởng Dispatcher."""
        self._facts_cache = {}
        self._blocked_content = set()
        try:
            self._seed(now)
        except Exception:
            self._log.error("Không đọc được dữ liệu để kể chuyện; thử lượt sau")
            return
        # Mỗi luồng tự giữ thứ tự theo content_id; content đang chờ tin trước được đánh
        # dấu để lỗi/tin đã đăng của nó không vượt lên trước.
        self._narrate_dispatcher(now)
        self._narrate_errors(now)
        self._narrate_published(now)

    def _seed(self, now: float) -> None:
        """Lần chạy đầu: bỏ qua lịch sử cũ; DB nguồn tạo lại thì gieo lại mốc."""
        seeded = self._store.meta("seeded") == "1"
        conn = _open_readonly(self.settings.dispatcher_db)
        try:
            max_id = self._dispatcher_max_id(conn)
            identity = _db_identity(self.settings.dispatcher_db)
            if seeded:
                cursor = self._cursor("dispatcher_cursor")
                stored_identity = self._store.meta("dispatcher_identity")
                replaced = (max_id is not None and cursor > max_id) or (
                    bool(stored_identity)
                    and bool(identity)
                    and stored_identity != identity
                )
                if not replaced:
                    if self._store.meta("error_cursor") is None:
                        # Nâng cấp từ bản chưa có con trỏ lỗi: không kể lại lỗi cũ.
                        self._store.set_meta(
                            "error_cursor", self._error_cursor_of(conn)
                        )
                    if self._store.meta("dispatcher_identity") is None and identity:
                        self._store.set_meta("dispatcher_identity", identity)
                    return
                self._store.clear_events("dispatcher:")
                self._store.clear_events("error:")
                self._store.clear_events("backlog:")
            self._store.set_meta(
                "dispatcher_cursor", str(0 if max_id is None else max_id)
            )
            if identity:
                self._store.set_meta("dispatcher_identity", identity)
            self._store.set_meta("error_cursor", self._error_cursor_of(conn))
            if conn is not None and _table_exists(conn, "dispatcher_jobs"):
                for row in conn.execute(
                    "SELECT content_id, last_error, step_key, updated_at"
                    " FROM dispatcher_jobs"
                    " WHERE last_error IS NOT NULL AND TRIM(last_error) <> ''"
                ):
                    content_id = str(row["content_id"])
                    key = self._error_key(
                        content_id,
                        row["last_error"],
                        step_key=row["step_key"],
                        updated_at=row["updated_at"],
                    )
                    if self._store.attempt(key) is None:
                        self._store.mark_skipped(key, content_id, now)
        finally:
            if conn is not None:
                conn.close()
        for name, path in self.settings.queues.items():
            self._seed_queue(name, path)
        self._store.set_meta("seeded", "1")

    @staticmethod
    def _dispatcher_max_id(conn: sqlite3.Connection | None) -> int | None:
        """``None`` khi chưa đọc được DB nguồn (không coi là DB bị tạo lại)."""
        if conn is None:
            return None
        if not _table_exists(conn, "job_events"):
            return 0
        try:
            row = conn.execute("SELECT MAX(id) AS max_id FROM job_events").fetchone()
        except sqlite3.Error:
            return None
        return 0 if row is None else int(row["max_id"] or 0)

    @staticmethod
    def _error_cursor_of(conn: sqlite3.Connection | None) -> str:
        """Mốc (updated_at, content_id) của lỗi mới nhất đã có khi gieo."""
        if conn is None or not _table_exists(conn, "dispatcher_jobs"):
            return ""
        try:
            row = conn.execute(
                "SELECT updated_at, content_id FROM dispatcher_jobs"
                " WHERE last_error IS NOT NULL AND TRIM(last_error) <> ''"
                " ORDER BY updated_at DESC, content_id DESC LIMIT 1"
            ).fetchone()
        except sqlite3.Error:
            return ""
        if row is None:
            return ""
        return _encode_cursor(
            (float(row["updated_at"]), str(row["content_id"]), "")
        )

    def _seed_queue(self, name: str, path: str) -> None:
        if self._store.meta(f"queue_cursor:{name}") is not None:
            return
        cursor = (0.0, "", "")
        conn = _open_readonly(path)
        try:
            if conn is not None and _table_exists(conn, "jobs"):
                row = conn.execute(
                    "SELECT updated_at, content_id, account FROM jobs"
                    " WHERE state = 'sent'"
                    " ORDER BY updated_at DESC, content_id DESC, account DESC LIMIT 1"
                ).fetchone()
                if row is not None:
                    cursor = (
                        float(row["updated_at"]),
                        str(row["content_id"]),
                        str(row["account"]),
                    )
        except sqlite3.Error:
            cursor = (0.0, "", "")
        finally:
            if conn is not None:
                conn.close()
        self._store.set_meta(f"queue_cursor:{name}", _encode_cursor(cursor))

    def _cursor(self, key: str) -> float:
        raw = self._store.meta(key)
        if raw is None:
            return 0.0
        try:
            return float(raw)
        except ValueError:
            return 0.0

    def _queue_cursor(self, key: str) -> tuple[float, str, str]:
        return _decode_cursor(self._store.meta(key))

    # ---------------------------------------------------------------- nguồn sự kiện

    def _facts(self, content_id: str) -> PackageFacts:
        """Số liệu gói, cache theo ``content_id`` trong một lượt kể chuyện.

        **Không** kèm review frame: review thuộc đúng **một** sự kiện ``packaged`` (cửa sổ
        thời gian quanh ``event.at``), nên :meth:`_packaged_facts` gắn nó cho sự kiện đó
        thay vì để cache rò một câu tóm tắt sang sự kiện khác của cùng ``content_id``.
        """
        facts = self._facts_cache.get(content_id)
        if facts is None:
            facts = _read_facts(self.settings.packages_root, content_id)
            self._facts_cache[content_id] = facts
        return facts

    def _packaged_facts(self, event: DispatcherEvent) -> PackageFacts:
        """Số liệu gói kèm review frame **của chính sự kiện ``packaged`` này**.

        Nhánh "Package changed; sent for re-approval" (nguồn ``package_review``) không hiện câu tóm
        tắt, nên không đọc DB review cho nhánh đó.
        """
        facts = self._facts(event.content_id)
        if event.to_state != "packaged" or event.from_state == "package_review":
            return facts
        review = _frame_review_facts(event.content_id, event_at=event.at)
        if review is None:
            return facts
        return replace(facts, frame_review=review)

    def _narrate_dispatcher(self, now: float) -> bool:
        conn = _open_readonly(self.settings.dispatcher_db)
        if conn is None or not _table_exists(conn, "job_events"):
            if conn is not None:
                conn.close()
            return True
        cursor = self._cursor("dispatcher_cursor")
        try:
            skipped = self._skip_stale_events(conn, int(cursor), now)
            if skipped is None:
                return False
            cursor = float(skipped)
            rows = conn.execute(
                "SELECT id, content_id, at, from_state, to_state FROM job_events"
                " WHERE id > ? ORDER BY id LIMIT ?",
                (int(cursor), EVENT_BATCH),
            ).fetchall()
            for row in rows:
                event = DispatcherEvent(
                    event_id=int(row["id"]),
                    content_id=str(row["content_id"]),
                    at=float(row["at"]),
                    from_state=row["from_state"],
                    to_state=str(row["to_state"]),
                )
                key = f"dispatcher:{event.event_id}"
                state = self._store.attempt(key)
                if state is not None and state.done:
                    self._store.set_meta("dispatcher_cursor", str(event.event_id))
                    continue
                if event.content_id in self._blocked_content:
                    break
                if state is not None and state.next_attempt_at > now:
                    self._blocked_content.add(event.content_id)
                    break
                job = _read_job(conn, event.content_id)
                text = _render_event(event, job, self._packaged_facts(event))
                if not self._deliver(key, event.content_id, text, now):
                    self._blocked_content.add(event.content_id)
                    return False
                self._store.set_meta("dispatcher_cursor", str(event.event_id))
        except sqlite3.Error:
            self._log.error("Không đọc được sự kiện Dispatcher; thử lượt sau")
        finally:
            conn.close()
        return True

    def _skip_stale_events(
        self, conn: sqlite3.Connection, cursor: int, now: float
    ) -> int | None:
        """Bỏ qua tồn đọng cũ hơn cửa sổ backfill và kể tối đa một dòng tổng.

        Trả mốc id mới sau khi bỏ qua; ``None`` nghĩa là dòng tổng chưa gửi được và
        lượt này nên dừng để thử lại, không kể thêm sự kiện.
        """
        cutoff = now - self.settings.backfill_window_seconds
        row = conn.execute(
            "SELECT COUNT(*) AS total, MAX(id) AS last_id FROM job_events"
            " WHERE id > ? AND at < ?",
            (cursor, cutoff),
        ).fetchone()
        if row is None or row["last_id"] is None:
            return cursor
        last_id = int(row["last_id"])
        key = f"backlog:{last_id}"
        state = self._store.attempt(key)
        if state is None or not state.done:
            if state is not None and state.next_attempt_at > now:
                return None
            text = self._backfill_text(int(row["total"] or 0))
            if not self._deliver(key, "", text, now):
                return None
        self._store.set_meta("dispatcher_cursor", str(last_id))
        return last_id

    def _backfill_text(self, count: int) -> str:
        hours = self.settings.backfill_window_seconds / 3600.0
        window = str(int(hours)) if hours.is_integer() else f"{hours:.1f}"
        return (
            f"Head of Department: Skipped {_plural(count, 'step')} older than"
            f" {window} hours"
            " to avoid flooding the topic; narrating from now on."
        )

    def _narrate_errors(self, now: float) -> bool:
        conn = _open_readonly(self.settings.dispatcher_db)
        if conn is None or not _table_exists(conn, "dispatcher_jobs"):
            if conn is not None:
                conn.close()
            return True
        updated_at, last_content, _ = _decode_cursor(
            self._store.meta("error_cursor")
        )
        try:
            rows = conn.execute(
                "SELECT content_id, state, last_error, step_key,"
                " updated_at FROM dispatcher_jobs"
                " WHERE last_error IS NOT NULL AND TRIM(last_error) <> ''"
                " AND (updated_at > ? OR (updated_at = ? AND content_id > ?))"
                " ORDER BY updated_at, content_id LIMIT ?",
                (updated_at, updated_at, last_content, EVENT_BATCH),
            ).fetchall()
            for row in rows:
                content_id = str(row["content_id"])
                key = self._error_key(
                    content_id,
                    row["last_error"],
                    step_key=row["step_key"],
                    updated_at=row["updated_at"],
                )
                state = self._store.attempt(key)
                if state is not None and state.done:
                    self._advance_error_cursor(row)
                    continue
                if content_id in self._blocked_content:
                    return False
                if state is not None and state.next_attempt_at > now:
                    self._blocked_content.add(content_id)
                    return False
                job = JobView(
                    content_id=content_id,
                    card_number=None,
                    state=str(row["state"]),
                    reason=None,
                    last_error=row["last_error"],
                    step_key=row["step_key"],
                )
                text = _render_error(job)
                if not self._deliver(key, content_id, text, now):
                    self._blocked_content.add(content_id)
                    return False
                self._advance_error_cursor(row)
        except sqlite3.Error:
            self._log.error("Không đọc được lỗi Dispatcher; thử lượt sau")
        finally:
            conn.close()
        return True

    def _advance_error_cursor(self, row: sqlite3.Row) -> None:
        self._store.set_meta(
            "error_cursor",
            _encode_cursor(
                (float(row["updated_at"]), str(row["content_id"]), "")
            ),
        )

    def _narrate_published(self, now: float) -> None:
        for name, path in self.settings.queues.items():
            cursor_key = f"queue_cursor:{name}"
            updated_at, last_content, last_account = self._queue_cursor(cursor_key)
            conn = _open_readonly(path)
            if conn is None or not _table_exists(conn, "jobs"):
                if conn is not None:
                    conn.close()
                continue
            try:
                rows = conn.execute(
                    "SELECT content_id, account, remote_id, updated_at FROM jobs"
                    " WHERE state = 'sent' AND (updated_at > ?"
                    " OR (updated_at = ? AND content_id > ?)"
                    " OR (updated_at = ? AND content_id = ? AND account > ?))"
                    " ORDER BY updated_at, content_id, account LIMIT ?",
                    (
                        updated_at,
                        updated_at,
                        last_content,
                        updated_at,
                        last_content,
                        last_account,
                        EVENT_BATCH,
                    ),
                ).fetchall()
                for row in rows:
                    content_id = str(row["content_id"])
                    account = str(row["account"])
                    key = f"sent:{content_id}:{account}"
                    state = self._store.attempt(key)
                    if state is not None and state.done:
                        self._store.set_meta(
                            cursor_key,
                            _encode_cursor(
                                (float(row["updated_at"]), content_id, account)
                            ),
                        )
                        continue
                    if content_id in self._blocked_content:
                        break
                    if state is not None and state.next_attempt_at > now:
                        self._blocked_content.add(content_id)
                        break
                    platform, link = _published_link(
                        account,
                        "" if row["remote_id"] is None else row["remote_id"],
                        self.settings.telegram_chat_id,
                    )
                    if link:
                        text = f"📌 Publisher: Published: {platform} {link}."
                    elif platform == "Telegram":
                        text = "📌 Publisher: Published to the Telegram channel."
                    else:
                        text = f"📌 Publisher: Published: {platform}."
                    if not self._deliver(key, content_id, text, now):
                        self._blocked_content.add(content_id)
                        break
                    self._store.set_meta(
                        cursor_key,
                        _encode_cursor(
                            (float(row["updated_at"]), content_id, account)
                        ),
                    )
            except sqlite3.Error:
                self._log.error("Không đọc được hàng đợi đăng; thử lượt sau")
            finally:
                conn.close()

    # ---------------------------------------------------------------- gửi

    def _error_key(
        self,
        content_id: str,
        message: object,
        *,
        step_key: object = None,
        updated_at: object = 0.0,
    ) -> str:
        """Khóa theo job + bước + lần lỗi: lỗi lặp lại sau khi khỏi sẽ được kể lại."""
        digest = hashlib.sha1(
            ("" if message is None else str(message)).encode("utf-8", "replace")
        ).hexdigest()[:12]
        step = "" if step_key is None else str(step_key)
        try:
            occurrence = float(updated_at)
        except (TypeError, ValueError):
            occurrence = 0.0
        return f"error:{content_id}:{step}:{occurrence!r}:{digest}"

    def _deliver(self, key: str, content_id: str, text: str, now: float) -> bool:
        """Gửi một tin và ghi trạng thái; ``False`` nghĩa là dừng lượt để thử lại sau."""
        state = self._store.attempt(key)
        attempts = 0 if state is None else state.attempts
        try:
            reply_to = self._store.root_message_for_topic(
                content_id,
                self.settings.chat_id,
                self.settings.thread_id,
                accept_legacy=self.settings.legacy_roots_current_topic,
            )
        except sqlite3.Error:
            # Chưa gửi gì: bỏ cả lượt để nhịp sau thử lại, không tạo tin mồ côi.
            self._log.warning(
                "Không đọc được tin gốc của chuỗi; bỏ lượt này để không gửi trùng"
            )
            return False
        try:
            message_id = self._send(text, reply_to)
        except Exception:
            attempts += 1
            if attempts >= self.settings.max_attempts:
                self._store.mark_skipped(key, content_id, now)
                self._log.warning(
                    "Bỏ qua một tin kể chuyện sau %s lần gửi lỗi", attempts
                )
                return True
            delay = min(
                self.settings.backoff_max_seconds,
                self.settings.backoff_base_seconds * 2 ** (attempts - 1),
            )
            self._store.record_failure(key, content_id, attempts, now + delay)
            self._log.warning(
                "Không gửi được tin kể chuyện; thử lại sau %s giây", int(delay)
            )
            return False
        if not isinstance(message_id, str) or not message_id.strip():
            attempts += 1
            if attempts >= self.settings.max_attempts:
                self._store.mark_skipped(key, content_id, now)
                return True
            delay = min(
                self.settings.backoff_max_seconds,
                self.settings.backoff_base_seconds * 2 ** (attempts - 1),
            )
            self._store.record_failure(key, content_id, attempts, now + delay)
            return False
        if reply_to is None:
            try:
                self._store.set_root_message_id(
                    content_id,
                    message_id,
                    now,
                    chat_id=self.settings.chat_id,
                    thread_id=self.settings.thread_id,
                )
            except sqlite3.Error:
                # Tin đã gửi: không lưu được tin gốc thì thà mất phần nối chuỗi còn
                # hơn để lượt sau gửi lặp đúng tin này.
                self._log.warning(
                    "Không lưu được tin gốc của chuỗi; tin đã gửi, chỉ mất phần nối"
                )
        self._store.mark_sent(key, content_id, now)
        return True
