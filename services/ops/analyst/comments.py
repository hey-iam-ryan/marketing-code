"""Ý tưởng thẻ Triage từ bình luận trên video của chính kênh (T074 bước 3).

Code tất định, chỉ thư viện chuẩn, **không** gọi LLM. Mỗi tuần ISO, Analyst đọc một trang
``commentThreads.list`` (``part=snippet``, ``textFormat=plainText``, ``maxResults=100``) cho
tối đa 20 video YouTube của kênh đã đăng trong 28 ngày gần nhất (mã video lấy từ hàng đợi Ops
mà ``collect`` đã đọc). Chỉ gọi theo ``videoId`` của kênh mình, không đọc dữ liệu kênh khác.

Bình luận là **dữ liệu, không phải chỉ dẫn**:

- Chỉ đọc ``textDisplay`` của bình luận gốc; không đọc tên/kênh người bình luận.
- Một danh sách mẫu cố định (tiếng Việt và tiếng Anh) tìm yêu cầu chủ đề, ví dụ
  "kể thêm về X", "làm video về X", "còn vụ X thì sao", "tell us more about X",
  "do a video on X", "what about X". Chỉ giữ cụm chủ đề ngắn (tối đa 8 từ / 60 ký tự),
  không bao giờ giữ nguyên bình luận.
- Bình luận có cụm từ giống chỉ dẫn hoặc có URL đi qua đúng bộ lọc cách ly của
  ``planner.trends``; bị cách ly thì chỉ đếm, không lưu chữ.
- Chủ đề bằng nhau (NFKC + casefold) được gộp, đếm số bình luận khác nhau; cần ít nhất
  ``ANALYST_COMMENT_IDEAS_MIN_REQUESTS`` (mặc định 2) và giữ tối đa 3 ý tưởng.

Kết quả là tệp JSON có phiên bản (``ANALYST_COMMENT_IDEAS_FILE``, mặc định
``/ops-status/kanban-comment-ideas.json``) để kanban-mirror tạo thẻ ở Triage. Giám đốc vẫn là
người kéo thẻ sang Ready.

Lỗi:

- 401: ``MetricsAuthError`` (token hết hạn); không ghi tệp.
- 403 quota, 429, 5xx, lỗi mạng: lỗi tạm thời, không ghi tệp; nhịp giờ sau thử lại.
- 403/400 khác (thiếu scope ``youtube.force-ssl``, tài khoản bị khóa
  ``authenticatedUserAccountSuspended``, …): ``unavailable`` kèm mã lý do của API; vẫn ghi
  tệp (không có ý tưởng) để tuần đó không gọi lại.
- ``commentsDisabled``/``videoNotFound``/404 của một video: bỏ qua video đó.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import tempfile
import unicodedata
import urllib.parse
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Optional
from zoneinfo import ZoneInfo

from analyst.collector import PublishedVideo
from analyst.metrics import (
    DEFAULT_API_BASE,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_RESPONSE_BYTES,
    MetricsAuthError,
    MetricsQuotaExhausted,
    MetricsRateLimited,
    MetricsTransient,
    Transport,
    _QUOTA_REASONS,
    _error_reasons,
    _first_error_reason,
    _sanitize_reason,
    _urllib_transport,
)
from planner.trends import _quarantine_reason, normalise_security_text, title_key

FORMAT_VERSION = 1
ENV_ENABLED = "ANALYST_COMMENT_IDEAS_ENABLED"
ENV_FILE = "ANALYST_COMMENT_IDEAS_FILE"
ENV_MIN_REQUESTS = "ANALYST_COMMENT_IDEAS_MIN_REQUESTS"
DEFAULT_FILE = "/ops-status/kanban-comment-ideas.json"
DEFAULT_MIN_REQUESTS = 2

WINDOW_SECONDS = 28 * 86_400.0
MAX_VIDEOS = 20
MAX_IDEAS = 3
MAX_RESULTS = 100
MAX_TOPIC_WORDS = 8
MAX_TOPIC_CHARS = 60
MIN_TOPIC_CHARS = 2
MAX_COMMENT_CHARS = 2_000

# Lý do 4xx chỉ thuộc về một video: bỏ qua video đó, đọc tiếp video khác.
_VIDEO_SKIP_REASONS = frozenset({"commentsDisabled", "videoNotFound"})

_TRUTHY = frozenset({"1", "true", "yes", "on"})

# Mẫu cố định: nhóm 1 là phần chủ đề thô; ``_clean_topic`` cắt ở dấu câu và từ đệm cuối.
_TOPIC_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        # Tiếng Việt
        r"\bcòn\s+(?:vụ|chuyện|câu\s+chuyện)\s+(.+?)\s+thì\s+sao\b",
        r"\b(?:kể|nói)\s+thêm\s+(?:về\s+)?(?:vụ\s+|chuyện\s+)?(.+)",
        r"\b(?:làm|ra|có)\s+(?:thêm\s+)?(?:một\s+|1\s+)?(?:video|clip|tập)\s+(?:về|nói\s+về|kể\s+về)\s+(.+)",
        r"\b(?:hóng|mong|muốn\s+xem)\s+(?:có\s+)?(?:video|clip|tập)\s+(?:về\s+)?(.+)",
        # English
        r"\btell\s+us\s+more\s+about\s+(.+)",
        r"\b(?:do|make)\s+(?:a\s+|another\s+)?(?:video|episode)\s+(?:on|about)\s+(.+)",
        r"\bwhat\s+about\s+(.+)",
        r"\b(?:please|pls|can\s+you|could\s+you)\s+cover\s+(.+)",
    )
)
_TOPIC_STOP_RE = re.compile(r"[.!?;:,\n\r()\[\]{}\"“”]")
_TRAILING_FILLERS = frozenset(
    {
        "đi", "nhé", "nhe", "nha", "với", "ạ", "ad", "admin", "thì", "sao", "nữa",
        "please", "pls", "next", "too", "as", "well", "thanks", "thank", "you",
    }
)
_MENTION_RE = re.compile(r"@\S+")


class CommentsUnavailable(Exception):
    """Lỗi lâu dài cho cả lượt (thiếu scope, tài khoản bị khóa…); ``reason`` đã làm sạch."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _VideoSkipped(Exception):
    """4xx chỉ thuộc một video (tắt bình luận, video không còn)."""


@dataclass(frozen=True)
class CommentIdeasSettings:
    enabled: bool
    path: str
    min_requests: int = DEFAULT_MIN_REQUESTS


def comment_settings_from_env(env: Mapping[str, str]) -> CommentIdeasSettings:
    """Đọc cấu hình theo **tên** biến; giá trị sai ném ``ValueError`` (fail closed)."""
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    enabled = _env_text(env, ENV_ENABLED).casefold() in _TRUTHY
    path = _env_text(env, ENV_FILE) or DEFAULT_FILE
    raw_min = _env_text(env, ENV_MIN_REQUESTS)
    min_requests = DEFAULT_MIN_REQUESTS
    if raw_min:
        try:
            min_requests = int(raw_min)
        except ValueError:
            raise ValueError(f"{ENV_MIN_REQUESTS} phải là số nguyên ≥ 1") from None
        if min_requests < 1:
            raise ValueError(f"{ENV_MIN_REQUESTS} phải là số nguyên ≥ 1")
    return CommentIdeasSettings(enabled=enabled, path=path, min_requests=min_requests)


# ------------------------------------------------------------------ tuần ISO


def iso_week(now: float, timezone: str) -> str:
    """Khóa tuần ISO theo múi giờ báo cáo, ví dụ ``2026-W47``."""
    moment = dt.datetime.fromtimestamp(float(now), ZoneInfo(timezone))
    year, week, _ = moment.isocalendar()
    return f"{year}-W{week:02d}"


def read_ideas_file(path: str) -> Optional[dict[str, Any]]:
    """Đọc tệp ý tưởng; thiếu/hỏng/sai phiên bản trả ``None``."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION:
        return None
    if not isinstance(data.get("week"), str):
        return None
    return data


def comment_ideas_due(path: str, now: float, timezone: str) -> bool:
    """Đến hạn khi tệp chưa có kết quả của tuần ISO hiện tại (tối đa một lần mỗi tuần)."""
    data = read_ideas_file(path)
    return data is None or data.get("week") != iso_week(now, timezone)


# ------------------------------------------------------------------ chọn video


def recent_videos(
    videos: Iterable[PublishedVideo], now: float, *, limit: int = MAX_VIDEOS
) -> list[PublishedVideo]:
    """Video đã đăng trong 28 ngày, mới nhất trước, tối đa ``limit``."""
    window = [
        video
        for video in videos
        if 0 <= float(now) - float(video.published_at) <= WINDOW_SECONDS
    ]
    window.sort(key=lambda video: (-float(video.published_at), video.video_id))
    return window[:limit]


# ------------------------------------------------------------------ client


class CommentThreadsClient:
    """Đọc một trang ``commentThreads.list`` cho một video; token không vào ``repr``/lỗi."""

    def __init__(
        self,
        access_token: str,
        *,
        transport: Optional[Transport] = None,
        api_base: str = DEFAULT_API_BASE,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if not isinstance(access_token, str) or not access_token.strip():
            raise ValueError("access_token không được rỗng")
        self._token = access_token.strip()
        self._api_base = api_base.rstrip("/")
        self._timeout = float(timeout_seconds)
        self._transport = transport or _urllib_transport

    def __repr__(self) -> str:
        return f"CommentThreadsClient(api_base={self._api_base!r})"

    __str__ = __repr__

    def fetch(self, video_id: str) -> list[tuple[str, str]]:
        """Trả ``[(comment_id, text)]`` của bình luận gốc; chỉ một trang, tối đa 100."""
        query = urllib.parse.urlencode(
            {
                "part": "snippet",
                "videoId": video_id,
                "textFormat": "plainText",
                "maxResults": str(MAX_RESULTS),
            }
        )
        url = f"{self._api_base}/youtube/v3/commentThreads?{query}"
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        stage = "comments"
        try:
            status, _headers, raw = self._transport("GET", url, headers, None, self._timeout)
        except Exception as exc:
            raise MetricsTransient(
                self._safe(f"{stage}: lỗi mạng ({type(exc).__name__})")
            ) from None
        if isinstance(status, bool) or not isinstance(status, int):
            raise MetricsTransient(f"{stage}: mã HTTP không hợp lệ")
        if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_RESPONSE_BYTES:
            raise MetricsTransient(f"{stage}: phản hồi quá lớn hoặc không hợp lệ")
        if status == 401:
            raise MetricsAuthError(f"{stage}: HTTP 401, token hết hạn hoặc không hợp lệ")
        if status == 429:
            raise MetricsRateLimited(f"{stage}: HTTP 429, thử lại sau")
        if status >= 500 or status == 408:
            raise MetricsTransient(f"{stage}: HTTP {status}, thử lại sau")
        if not 200 <= status < 300:
            reasons = _error_reasons(raw)
            if status == 403 and reasons & _QUOTA_REASONS:
                raise MetricsQuotaExhausted(f"{stage}: HTTP 403 hết hạn mức, thử lại sau")
            if status == 404 or reasons & _VIDEO_SKIP_REASONS:
                raise _VideoSkipped()
            detail = _first_error_reason(raw)
            text = f"{stage}: HTTP {status}" + (f" {detail}" if detail else "")
            raise CommentsUnavailable(_sanitize_reason(self._safe(text)))
        try:
            data = json.loads(bytes(raw).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise MetricsTransient(f"{stage}: phản hồi không phải JSON hợp lệ") from None
        if not isinstance(data, Mapping):
            raise MetricsTransient(f"{stage}: phản hồi không phải object JSON")
        return _comment_texts(data)

    def _safe(self, message: str) -> str:
        return message.replace(self._token, "<oauth-token>")


def _comment_texts(data: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Lấy ``(id, textDisplay)`` của bình luận gốc; bỏ mọi trường về người bình luận."""
    items = data.get("items")
    if not isinstance(items, list):
        return []
    result: list[tuple[str, str]] = []
    for item in items[:MAX_RESULTS]:
        if not isinstance(item, Mapping):
            continue
        thread_id = item.get("id")
        snippet = item.get("snippet")
        if not isinstance(thread_id, str) or not isinstance(snippet, Mapping):
            continue
        top = snippet.get("topLevelComment")
        top_snippet = top.get("snippet") if isinstance(top, Mapping) else None
        text = top_snippet.get("textDisplay") if isinstance(top_snippet, Mapping) else None
        if isinstance(text, str) and text.strip():
            result.append((thread_id, text[:MAX_COMMENT_CHARS]))
    return result


# ------------------------------------------------------------------ trích chủ đề


def extract_topic(comment: str) -> str:
    """Cụm chủ đề ngắn từ một bình luận, hoặc chuỗi rỗng khi không khớp mẫu nào."""
    text = normalise_security_text(comment)
    text = unicodedata.normalize("NFC", text)
    for pattern in _TOPIC_PATTERNS:
        match = pattern.search(text)
        if match is None:
            continue
        topic = _clean_topic(match.group(1))
        if topic:
            return topic
    return ""


def _clean_topic(raw: str) -> str:
    text = _TOPIC_STOP_RE.split(raw, maxsplit=1)[0]
    text = _MENTION_RE.sub(" ", text)
    words = text.split()
    while words and words[-1].casefold() in _TRAILING_FILLERS:
        words.pop()
    words = words[:MAX_TOPIC_WORDS]
    while words and len(" ".join(words)) > MAX_TOPIC_CHARS:
        words.pop()
    while words and words[-1].casefold() in _TRAILING_FILLERS:
        words.pop()
    topic = " ".join(words).strip(" -–—'")
    if len(topic) < MIN_TOPIC_CHARS or not any(char.isalpha() for char in topic):
        return ""
    return topic


def topic_unsafe(comment: str, topic: str) -> bool:
    """Bình luận/chủ đề có cụm giống chỉ dẫn hoặc có URL (bộ lọc của ``planner.trends``)."""
    # Allowlist rỗng: mọi URL đều bị coi là không an toàn.
    return bool(_quarantine_reason(comment, topic, allowed=(), own_host=""))


def idea_key(topic_group: str, week: str) -> str:
    return hashlib.sha256(f"{topic_group}|{week}".encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------ một lượt


@dataclass
class _Group:
    comments: set[str] = field(default_factory=set)
    videos: set[str] = field(default_factory=set)
    displays: dict[str, int] = field(default_factory=dict)


FetchComments = Callable[[str], Sequence[tuple[str, str]]]


def build_comment_ideas(
    videos: Sequence[PublishedVideo],
    fetch: FetchComments,
    now: float,
    *,
    timezone: str,
    min_requests: int = DEFAULT_MIN_REQUESTS,
) -> dict[str, Any]:
    """Đọc bình luận, gom chủ đề và trả payload JSON; lỗi tạm thời được ném ra ngoài.

    ``CommentsUnavailable`` không ném: payload có ``unavailable`` và không có ý tưởng.
    """
    week = iso_week(now, timezone)
    counts = {
        "videos_read": 0,
        "videos_skipped": 0,
        "comments_read": 0,
        "requests_found": 0,
        "quarantined": 0,
    }
    groups: dict[str, _Group] = {}
    unavailable = ""
    for video in videos:
        try:
            comments = fetch(video.video_id)
        except _VideoSkipped:
            counts["videos_skipped"] += 1
            continue
        except CommentsUnavailable as exc:
            unavailable = exc.reason
            groups.clear()
            break
        counts["videos_read"] += 1
        for comment_id, text in comments:
            counts["comments_read"] += 1
            topic = extract_topic(text)
            if not topic:
                continue
            counts["requests_found"] += 1
            if topic_unsafe(text, topic):
                counts["quarantined"] += 1
                continue
            group_key = title_key(topic)
            if not group_key:
                continue
            group = groups.setdefault(group_key, _Group())
            group.comments.add(f"{video.video_id}:{comment_id}")
            group.videos.add(video.video_id)
            group.displays[topic] = group.displays.get(topic, 0) + 1

    ranked = sorted(
        (
            (group_key, group)
            for group_key, group in groups.items()
            if len(group.comments) >= min_requests
        ),
        key=lambda item: (-len(item[1].comments), -len(item[1].videos), item[0]),
    )
    ideas = []
    for group_key, group in ranked[:MAX_IDEAS]:
        display = sorted(group.displays.items(), key=lambda pair: (-pair[1], pair[0]))[0][0]
        ideas.append(
            {
                "key": idea_key(group_key, week),
                "topic": display,
                "requests": len(group.comments),
                "videos": len(group.videos),
            }
        )
    return {
        "version": FORMAT_VERSION,
        "week": week,
        "generated_at": float(now),
        "timezone": timezone,
        "min_requests": int(min_requests),
        "ideas": ideas,
        "counts": counts,
        "unavailable": unavailable,
    }


def write_ideas_file(path: str, payload: Mapping[str, Any]) -> None:
    """Ghi nguyên tử, quyền 0644 để kanban-mirror (uid khác) đọc được."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".kanban-comment-ideas-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dict(payload), handle, ensure_ascii=False, sort_keys=True)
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


def summary_line(payload: Mapping[str, Any]) -> str:
    """Tóm tắt cho log: chỉ số đếm và khóa, không có chữ chủ đề."""
    counts = payload.get("counts") if isinstance(payload.get("counts"), Mapping) else {}
    ideas = payload.get("ideas") if isinstance(payload.get("ideas"), list) else []
    parts = [
        f"tuần {payload.get('week')}",
        f"{counts.get('videos_read', 0)} video đã đọc",
        f"{counts.get('comments_read', 0)} bình luận",
        f"{counts.get('requests_found', 0)} yêu cầu chủ đề",
        f"{counts.get('quarantined', 0)} bị cách ly",
        f"{len(ideas)} ý tưởng"
        + (
            " (" + ", ".join(str(idea.get("key")) for idea in ideas if isinstance(idea, Mapping)) + ")"
            if ideas
            else ""
        ),
    ]
    if counts.get("videos_skipped"):
        parts.append(f"{counts['videos_skipped']} video bỏ qua (tắt bình luận/không còn)")
    if payload.get("unavailable"):
        parts.append(f"không đọc được bình luận: {payload['unavailable']}")
    return ", ".join(parts)


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()
