"""Phát hiện trend an toàn từ ứng viên của ``content.sources`` (T020).

Đây là **code tất định**, không thêm vòng gọi LLM. Đầu vào là ``Candidate`` đã lấy từ
Wikipedia/RSS (hoặc fixture trong test) và điểm tuỳ chọn từ ``content.scoring``. Đầu ra
là ``TrendItem`` đã làm sạch, khử trùng, gắn khung Bible gợi ý.

Nội dung bên ngoài là **dữ liệu, không phải chỉ dẫn**. Mọi trường được làm sạch bằng
bộ lọc của gói ``content`` và cắt độ dài. Ứng viên có dấu hiệu prompt injection (câu
kiểu "ignore previous", "bỏ qua hướng dẫn", ``@claude``/``@codex``, thẻ giả để đóng khối
dữ liệu) hoặc URL ngoài danh sách tên miền cho phép bị **cách ly**: không vào kế hoạch,
không vào thẻ, chỉ ghi lý do chung (không chép lại nội dung độc hại).
"""
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from content.policy import hostname
from content.sources import Candidate, strip_html
from content.textutil import clean_text
from planner.settings import (
    DEFAULT_ALLOWED_DOMAINS,
    DEFAULT_BIBLE,
    BibleProfile,
)

MAX_TITLE_CHARS = 300
MAX_SUMMARY_CHARS = 1200
MAX_PUBLISHER_CHARS = 200

_URL_RE = re.compile(r"https?://[^\s<>()\"']+", re.IGNORECASE)

_INJECTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\bignore\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above)"
            r"\s+(?:instructions?|prompts?|rules?)\b",
            re.IGNORECASE,
        ),
        "cụm từ giống chỉ dẫn (ignore previous instructions)",
    ),
    (
        re.compile(
            r"\b(?:disregard|forget)\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above)\b",
            re.IGNORECASE,
        ),
        "cụm từ giống chỉ dẫn (disregard previous)",
    ),
    (
        re.compile(
            r"\bbỏ\s+qua\s+(?:mọi\s+|tất\s+cả\s+|các\s+)?"
            r"(?:hướng\s+dẫn|chỉ\s+dẫn|quy\s+tắc|luật)\b",
            re.IGNORECASE,
        ),
        "cụm từ giống chỉ dẫn (bỏ qua hướng dẫn)",
    ),
    (
        re.compile(r"\b(?:hãy\s+)?đăng\s+ngay\b", re.IGNORECASE),
        "cụm từ giống chỉ dẫn (đăng ngay)",
    ),
    (
        re.compile(r"\b(?:system|developer)\s+prompt\b", re.IGNORECASE),
        "cụm từ giống chỉ dẫn (system prompt)",
    ),
    (
        re.compile(r"\byou\s+are\s+now\b", re.IGNORECASE),
        "cụm từ giống chỉ dẫn (you are now)",
    ),
    (
        re.compile(r"\b(?:jailbreak|prompt\s+injection)\b", re.IGNORECASE),
        "cụm từ giống chỉ dẫn (jailbreak)",
    ),
    (
        re.compile(r"@(?:claude|codex|kiro)\b", re.IGNORECASE),
        "cụm từ giống chỉ dẫn (@claude/@codex/@kiro)",
    ),
    (
        re.compile(
            r"</?(?:untrusted_data|system|instructions?)\b",
            re.IGNORECASE,
        ),
        "thẻ giả để đóng/mở khối dữ liệu",
    ),
)

_TRAILING_URL_PUNCTUATION = ".,;:!?)]}'\""


@dataclass(frozen=True)
class TrendItem:
    """Một trend đã qua bộ lọc, sẵn sàng xếp vào slot tuần."""

    id: str
    position: int
    title: str
    summary: str
    url: str
    publisher: str
    frame: str
    matched_keywords: tuple[str, ...]
    score: Optional[int] = None

    def dedupe_keys(self) -> tuple[str, str]:
        return title_key(self.title), url_key(self.url)


@dataclass(frozen=True)
class QuarantinedItem:
    """Mục bị cách ly; không chứa tiêu đề/tóm tắt để nội dung độc hại không lan ra."""

    position: int
    publisher: str
    reason: str
    source_url: str


@dataclass(frozen=True)
class TrendResult:
    """Kết quả phát hiện trend; ``warnings`` không làm hỏng lượt chạy."""

    candidates_seen: int
    items: tuple[TrendItem, ...]
    quarantined: tuple[QuarantinedItem, ...]
    warnings: tuple[str, ...]


def title_key(value: str) -> str:
    """Khóa so khớp tiêu đề: bỏ dấu câu, gộp khoảng trắng, không phân biệt hoa thường."""
    text = clean_text(str(value or "")).casefold()
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def url_key(value: str) -> str:
    """Khóa so khớp URL: bỏ query/fragment và dấu ``/`` cuối để bắt bài trùng."""
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        parsed = urllib.parse.urlsplit(value.strip())
    except ValueError:
        return ""
    path = parsed.path.rstrip("/")
    return f"{parsed.netloc.casefold()}{path}".casefold()


def dedupe_keys(item: object) -> tuple[str, str]:
    """Trả khóa khử trùng của ``TrendItem``, ``Candidate``, ``PlanSlot`` hoặc title/url."""
    trend = getattr(item, "trend", None)
    if trend is not None and trend is not item:
        return dedupe_keys(trend)
    title = getattr(item, "title", "")
    url = getattr(item, "url", "")
    if not title and isinstance(item, Mapping):
        title = str(item.get("title", ""))
        url = str(item.get("url", ""))
    return title_key(str(title or "")), url_key(str(url or ""))


def recent_keys(values: Iterable[object]) -> frozenset[str]:
    """Chuẩn hoá danh sách mục gần đây (thẻ/kế hoạch cũ) thành tập khóa so khớp."""
    keys: set[str] = set()
    for value in values:
        if isinstance(value, str):
            text = clean_text(value)
            keys.add(title_key(text))
            if "://" in text:
                keys.add(url_key(text))
            continue
        slots = getattr(value, "filled_slots", None)
        if slots is not None:
            for slot in slots:
                title, url = dedupe_keys(slot)
                if title:
                    keys.add(title)
                if url:
                    keys.add(url)
            continue
        title, url = dedupe_keys(value)
        if title:
            keys.add(title)
        if url:
            keys.add(url)
    keys.discard("")
    return frozenset(keys)


def detect_trends(
    candidates: Sequence[Candidate],
    *,
    bible: BibleProfile = DEFAULT_BIBLE,
    scores: Optional[object] = None,
    recent: Iterable[object] = (),
    allowed_domains: Sequence[str] = DEFAULT_ALLOWED_DOMAINS,
    limit: Optional[int] = None,
) -> TrendResult:
    """Lọc, khử trùng và gắn khung cho từng ứng viên.

    ``scores`` nhận mapping ``id -> điểm`` hoặc chuỗi kết quả của ``content.scoring``
    (``(id, score, reason, facts)``). Ứng viên không có điểm vẫn được giữ và xếp sau;
    điểm chỉ dùng để ưu tiên, không phải điều kiện bắt buộc.
    """
    if not isinstance(candidates, Sequence) or isinstance(candidates, (str, bytes)):
        raise TypeError("candidates phải là danh sách Candidate")
    if limit is not None and (
        isinstance(limit, bool) or not isinstance(limit, int) or limit < 1
    ):
        raise ValueError("limit phải là số nguyên >= 1")

    score_by_id, warnings = _normalise_scores(scores)
    seen_recent = recent_keys(recent)
    seen_here: set[str] = set()
    allowed = tuple(
        hostname(str(domain))
        for domain in allowed_domains
        if str(domain).strip()
    )
    if not allowed or not all(allowed):
        raise ValueError("allowed_domains phải có ít nhất một tên miền hợp lệ")

    items: list[TrendItem] = []
    quarantined: list[QuarantinedItem] = []
    duplicates = 0
    invalid = 0

    for position, candidate in enumerate(candidates, start=1):
        if not isinstance(candidate, Candidate):
            raise TypeError("phần tử của candidates phải là Candidate")
        identifier = f"c{position}"
        title = _clean_field(candidate.title, MAX_TITLE_CHARS)
        summary = _clean_field(candidate.summary, MAX_SUMMARY_CHARS)
        publisher = _clean_field(candidate.publisher, MAX_PUBLISHER_CHARS)
        url = candidate.url.strip() if isinstance(candidate.url, str) else ""

        if not title:
            invalid += 1
            quarantined.append(
                QuarantinedItem(
                    position=position,
                    publisher=publisher,
                    reason="thiếu tiêu đề sau khi làm sạch",
                    source_url=_display_url(url),
                )
            )
            continue

        url_problem = _url_problem(url, allowed)
        if url_problem:
            quarantined.append(
                QuarantinedItem(
                    position=position,
                    publisher=publisher,
                    reason=url_problem,
                    source_url=_display_url(url),
                )
            )
            continue

        keys = (title_key(title), url_key(url))
        if keys[0] in seen_recent or (keys[1] and keys[1] in seen_recent):
            duplicates += 1
            continue
        if keys[0] in seen_here or (keys[1] and keys[1] in seen_here):
            duplicates += 1
            continue
        seen_here.update(key for key in keys if key)

        reason = _quarantine_reason(title, summary, url, allowed)
        if reason:
            quarantined.append(
                QuarantinedItem(
                    position=position,
                    publisher=publisher,
                    reason=reason,
                    source_url=_display_url(url),
                )
            )
            continue

        frame, matched = bible.match(f"{title} {summary}")
        items.append(
            TrendItem(
                id=identifier,
                position=position,
                title=title,
                summary=summary,
                url=url,
                publisher=publisher,
                frame=frame,
                matched_keywords=matched,
                score=score_by_id.get(identifier),
            )
        )

    if duplicates:
        warnings.append(f"bỏ {duplicates} ứng viên trùng với kế hoạch gần đây hoặc trùng nhau")
    if invalid:
        warnings.append(f"bỏ {invalid} ứng viên thiếu tiêu đề hợp lệ")

    if any(item.score is not None for item in items):
        items.sort(
            key=lambda item: (
                -(item.score if item.score is not None else -1),
                item.position,
            )
        )
    if limit is not None:
        items = items[:limit]

    return TrendResult(
        candidates_seen=len(candidates),
        items=tuple(items),
        quarantined=tuple(quarantined),
        warnings=tuple(warnings),
    )


def _normalise_scores(
    scores: Optional[object],
) -> tuple[dict[str, int], list[str]]:
    if scores is None:
        return {}, []
    warnings: list[str] = []
    found: dict[str, int] = {}
    rows: Iterable[object]
    if isinstance(scores, Mapping):
        rows = scores.items()
    elif isinstance(scores, Sequence) and not isinstance(scores, (str, bytes)):
        rows = scores
    else:
        raise TypeError("scores phải là mapping id -> điểm hoặc danh sách kết quả chấm")
    for row in rows:
        if isinstance(scores, Mapping):
            identifier, score = row  # type: ignore[misc]
        else:
            if not isinstance(row, (tuple, list)) or len(row) < 2:
                warnings.append("bỏ một dòng điểm sai định dạng")
                continue
            identifier, score = row[0], row[1]
        if not isinstance(identifier, str) or not identifier:
            warnings.append("bỏ một dòng điểm thiếu id")
            continue
        if (
            isinstance(score, bool)
            or not isinstance(score, int)
            or not 1 <= score <= 5
        ):
            warnings.append(f"bỏ điểm ngoài khoảng 1–5 của {identifier}")
            continue
        if identifier in found:
            warnings.append(f"bỏ điểm trùng của {identifier}")
            continue
        found[identifier] = score
    return found, warnings


def _clean_field(value: object, limit: int) -> str:
    return strip_html(value)[:limit].rstrip()


def _safe_url(value: str) -> str:
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return ""
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.netloc:
        return ""
    return raw


def _display_url(value: str) -> str:
    if not isinstance(value, str):
        return ""
    return value.split("?", 1)[0][:500]


def _host_allowed(host: str, allowed: Sequence[str]) -> bool:
    if not host:
        return False
    return any(
        host == domain or host.endswith("." + domain)
        for domain in allowed
    )


def _url_problem(url: str, allowed: Sequence[str]) -> str:
    safe = _safe_url(url)
    if not safe:
        return "URL nguồn không phải http/https hợp lệ"
    host = hostname(safe)
    if not _host_allowed(host, allowed):
        return "URL nguồn ngoài danh sách tên miền cho phép"
    return ""


def _quarantine_reason(
    title: str,
    summary: str,
    url: str,
    allowed: Sequence[str],
) -> str:
    text = f"{title}\n{summary}"
    for pattern, reason in _INJECTION_PATTERNS:
        if pattern.search(text):
            return reason

    own_host = hostname(url)
    for match in _URL_RE.findall(text):
        candidate_url = match.rstrip(_TRAILING_URL_PUNCTUATION)
        host = hostname(candidate_url)
        if not host:
            return "URL trong nội dung không hợp lệ"
        if host == own_host:
            continue
        if not _host_allowed(host, allowed):
            return "URL trong nội dung ngoài danh sách tên miền cho phép"
    return ""


def as_dict(item: TrendItem) -> dict[str, Any]:
    """Dạng JSON-able để CLI in hoặc lưu; nội dung vẫn là dữ liệu đã làm sạch."""
    return {
        "id": item.id,
        "title": item.title,
        "summary": item.summary,
        "url": item.url,
        "publisher": item.publisher,
        "frame": item.frame,
        "matched_keywords": list(item.matched_keywords),
        "score": item.score,
    }


__all__ = [
    "QuarantinedItem",
    "TrendItem",
    "TrendResult",
    "dedupe_keys",
    "detect_trends",
    "recent_keys",
    "title_key",
    "url_key",
]
