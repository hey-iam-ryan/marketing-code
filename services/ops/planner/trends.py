"""Phát hiện trend an toàn từ ứng viên của ``content.sources`` (T020).

Đây là **code tất định**, không thêm vòng gọi LLM. Đầu vào là ``Candidate`` đã lấy từ
Wikipedia/RSS (hoặc fixture trong test) và điểm tuỳ chọn từ ``content.scoring``. Đầu ra
là ``TrendItem`` đã làm sạch, khử trùng, gắn khung Bible gợi ý.

Nội dung bên ngoài là **dữ liệu, không phải chỉ dẫn**. Mọi trường được chuẩn hoá Unicode
NFKC, bỏ ký tự vô hình/bidi, làm sạch bằng bộ lọc của gói ``content`` và cắt độ dài.
Ứng viên có dấu hiệu prompt injection (kể cả dạng fullwidth/zero-width/percent-encoded),
URL ngoài danh sách tên miền cho phép, URL có userinfo/backslash/scheme lạ bị **cách ly**:
không vào kế hoạch, không vào thẻ, chỉ ghi lý do chung (không chép lại nội dung độc hại).
"""
from __future__ import annotations

import re
import unicodedata
import urllib.parse
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from content.policy import hostname
from content.sources import Candidate, strip_html
from content.textutil import clean_text, strip_control
from planner.settings import (
    DEFAULT_ALLOWED_DOMAINS,
    DEFAULT_BIBLE,
    BibleProfile,
)

MAX_TITLE_CHARS = 300
MAX_SUMMARY_CHARS = 1200
MAX_PUBLISHER_CHARS = 200
MAX_FRAME_CHARS = 80

_ZERO_WIDTH_BIDI = re.compile(
    "[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]"
)

_INJECTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\bignore\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above)\b",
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
_SCHEME_PREFIX_RE = re.compile(r"^([a-z][a-z0-9+-]*):", re.IGNORECASE)
_HTTP_SCHEME_RE = re.compile(r"^https?://", re.IGNORECASE)

_BARE_TLDS = (
    "com",
    "org",
    "net",
    "io",
    "vn",
    "co",
    "uk",
    "gov",
    "edu",
    "info",
    "news",
    "xyz",
    "dev",
    "app",
    "me",
    "ly",
    "us",
    "au",
    "ca",
    "de",
    "fr",
    "jp",
    "cn",
    "ru",
    "in",
    "sg",
    "th",
    "id",
    "my",
    "ph",
    "kr",
    "tw",
    "hk",
    "nl",
    "se",
    "no",
    "fi",
    "dk",
    "ch",
    "at",
    "be",
    "cz",
    "pl",
    "pt",
    "es",
    "it",
    "gr",
    "tr",
    "ua",
    "br",
    "mx",
    "ar",
    "cl",
    "za",
    "ng",
    "ke",
    "eg",
    "sa",
    "ae",
    "il",
    "biz",
    "top",
    "club",
    "live",
    "link",
    "icu",
    "cc",
    "tv",
    "ws",
    "name",
    "pro",
    "mobi",
    "asia",
    "online",
    "site",
    "shop",
    "blog",
    "example",
    "test",
    "invalid",
    "localhost",
)

_URL_LIKE_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9@_.-])(?:"
    r"[a-z][a-z0-9+.-]*://[^\s<>()\[\]\"']*"
    r"|(?:javascript|data|mailto|file|ftp|ws|wss):[^\s<>()\[\]\"']*"
    r"|//[^\s<>()\[\]\"']+"
    r"|www\.[^\s<>()\[\]\"']+"
    r"|(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:"
    + "|".join(_BARE_TLDS)
    + r")(?::\d{1,5})?(?:/[^\s<>()\[\]\"']*)?"
    r")"
)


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


def normalise_security_text(value: object) -> str:
    """NFKC + bỏ ký tự zero-width/bidi trước khi so khớp hoặc render."""
    text = value if isinstance(value, str) else str(value or "")
    return _ZERO_WIDTH_BIDI.sub("", unicodedata.normalize("NFKC", text))


def _decode_percent_loops(text: str, rounds: int = 3) -> str:
    for _ in range(rounds):
        decoded = urllib.parse.unquote(text)
        if decoded == text:
            break
        text = decoded
    return text


def _inspection_text(value: object) -> str:
    """Dạng văn bản dùng để kiểm tra: NFKC, bỏ ký tự vô hình, giải mã percent."""
    text = strip_control(normalise_security_text(value))
    for _ in range(3):
        decoded = strip_control(normalise_security_text(urllib.parse.unquote(text)))
        if decoded == text:
            break
        text = decoded
    return text


def injection_reason(value: object) -> str:
    """Trả lý do nếu một trường có cụm từ giống chỉ dẫn; không trả lại nội dung."""
    text = _inspection_text(value)
    for pattern, reason in _INJECTION_PATTERNS:
        if pattern.search(text):
            return reason
    return ""


def text_injection_reason(*values: object) -> str:
    """Quét lần lượt nhiều trường; trả lý do đầu tiên tìm thấy."""
    for value in values:
        reason = injection_reason(value)
        if reason:
            return reason
    return ""


def title_key(value: str) -> str:
    """Khóa so khớp tiêu đề: bỏ dấu câu, gộp khoảng trắng, không phân biệt hoa thường."""
    text = clean_text(normalise_security_text(value)).casefold()
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def url_key(value: str) -> str:
    """Khóa so khớp URL: bỏ query/fragment và dấu ``/`` cuối để bắt bài trùng."""
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        parsed = urllib.parse.urlsplit(normalise_security_text(value).strip())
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
            text = clean_text(normalise_security_text(value))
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


def normalise_url(value: object, *, require_scheme: bool = False) -> str:
    """Chuẩn hoá URL http(s); trả chuỗi rỗng nếu có userinfo/backslash/scheme lạ.

    ``require_scheme=True`` dùng cho URL nguồn (bắt buộc bắt đầu bằng ``http://`` hoặc
    ``https://``). Chế độ còn lại cho phép token kiểu ``www.example.com`` hoặc
    ``//example.com`` và tự thêm scheme để kiểm tra.
    """
    raw = strip_control(normalise_security_text(value)).strip()
    if not raw or any(character.isspace() for character in raw):
        return ""
    decoded = _decode_percent_loops(raw)
    if "\\" in raw or "\\" in decoded:
        return ""
    prefix = _SCHEME_PREFIX_RE.match(raw)
    if prefix is not None and prefix.group(1).casefold() not in {"http", "https"}:
        return ""
    scheme_with_slashes = re.match(r"(?i)^([a-z][a-z0-9+.-]*)://", raw)
    if scheme_with_slashes is not None and scheme_with_slashes.group(1).casefold() not in {
        "http",
        "https",
    }:
        return ""
    if require_scheme and not _HTTP_SCHEME_RE.match(raw):
        return ""

    candidates: list[str] = []
    for text in (raw, decoded):
        candidate = text
        if not re.match(r"(?i)^[a-z][a-z0-9+-]*://", candidate):
            candidate = "https:" + candidate if candidate.startswith("//") else "https://" + candidate
        candidates.append(candidate)

    for candidate in candidates:
        try:
            parts = urllib.parse.urlsplit(candidate)
            parts.port  # ép kiểm tra cổng sai định dạng
        except ValueError:
            return ""
        if parts.scheme.casefold() not in {"http", "https"}:
            return ""
        if not parts.netloc or "@" in parts.netloc:
            return ""
        if not hostname(candidate):
            return ""
    return candidates[0]


def url_problem(
    value: object,
    allowed_domains: Sequence[str],
    *,
    own_host: str = "",
    require_scheme: bool = False,
) -> str:
    """Lý do URL không an toàn, hoặc chuỗi rỗng nếu hợp lệ và thuộc allowlist."""
    raw = strip_control(normalise_security_text(value)).strip()
    if not raw:
        return "URL rỗng hoặc không hợp lệ"
    decoded = _decode_percent_loops(raw)
    if "\\" in raw or "\\" in decoded:
        return "URL chứa dấu gạch chéo ngược"
    prefix = _SCHEME_PREFIX_RE.match(raw)
    if prefix is not None and prefix.group(1).casefold() not in {"http", "https"}:
        return "URL dùng scheme không được phép"
    scheme_with_slashes = re.match(r"(?i)^([a-z][a-z0-9+.-]*)://", raw)
    if scheme_with_slashes is not None and scheme_with_slashes.group(1).casefold() not in {
        "http",
        "https",
    }:
        return "URL dùng scheme không được phép"
    safe = normalise_url(raw, require_scheme=require_scheme)
    if not safe:
        return "URL không phải http/https hợp lệ hoặc có userinfo"
    host = hostname(safe)
    allowed = tuple(
        hostname(str(domain))
        for domain in allowed_domains
        if str(domain).strip()
    )
    if not host or not allowed:
        return "URL không có tên miền hợp lệ"
    if own_host and host == hostname(own_host):
        return ""
    if not _host_allowed(host, allowed):
        return "URL ngoài danh sách tên miền cho phép"
    return ""


def trend_unsafe_reason(
    trend: TrendItem,
    allowed_domains: Optional[Sequence[str]] = None,
) -> str:
    """Quét mọi trường trend được dùng ở thẻ/tin nhắn; trả lý do nếu không an toàn."""
    if not isinstance(trend, TrendItem):
        raise TypeError("trend phải là TrendItem")
    fields = (trend.title, trend.summary, trend.url, trend.publisher, trend.frame)
    reason = text_injection_reason(*fields)
    if reason:
        return reason
    if not normalise_url(trend.url, require_scheme=True):
        return "URL nguồn không hợp lệ"
    allowed = tuple(
        hostname(str(domain))
        for domain in (allowed_domains or ())
        if str(domain).strip()
    )
    if allowed:
        source_reason = url_problem(
            trend.url, allowed, require_scheme=True
        )
        if source_reason:
            return source_reason
        own_host = hostname(trend.url)
        reason = _url_tokens_reason(*fields, allowed=allowed, own_host=own_host)
        if reason:
            return reason
    return ""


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
        url = normalise_security_text(candidate.url).strip()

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

        url_reason = url_problem(url, allowed, require_scheme=True)
        if url_reason:
            quarantined.append(
                QuarantinedItem(
                    position=position,
                    publisher=publisher,
                    reason=url_reason,
                    source_url=_display_url(url),
                )
            )
            continue
        safe_url = normalise_url(url, require_scheme=True)

        keys = (title_key(title), url_key(safe_url))
        if keys[0] in seen_recent or (keys[1] and keys[1] in seen_recent):
            duplicates += 1
            continue
        if keys[0] in seen_here or (keys[1] and keys[1] in seen_here):
            duplicates += 1
            continue
        seen_here.update(key for key in keys if key)

        reason = _quarantine_reason(
            title,
            summary,
            publisher,
            safe_url,
            allowed=allowed,
            own_host=hostname(safe_url),
        )
        if reason:
            quarantined.append(
                QuarantinedItem(
                    position=position,
                    publisher=publisher,
                    reason=reason,
                    source_url=_display_url(safe_url),
                )
            )
            continue

        frame, matched = bible.match(f"{title} {summary}")
        frame = _clean_field(frame, MAX_FRAME_CHARS)
        frame_reason = _quarantine_reason(
            frame,
            "",
            "",
            "",
            allowed=allowed,
            own_host=hostname(safe_url),
        )
        if not frame or frame_reason:
            quarantined.append(
                QuarantinedItem(
                    position=position,
                    publisher=publisher,
                    reason=frame_reason or "khung kịch bản rỗng sau khi làm sạch",
                    source_url=_display_url(safe_url),
                )
            )
            continue

        items.append(
            TrendItem(
                id=identifier,
                position=position,
                title=title,
                summary=summary,
                url=safe_url,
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
    text = strip_html(normalise_security_text(value))
    return clean_text(text)[:limit].rstrip()


def _display_url(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return normalise_security_text(value).split("?", 1)[0][:500]


def _host_allowed(host: str, allowed: Sequence[str]) -> bool:
    if not host:
        return False
    return any(host == domain or host.endswith("." + domain) for domain in allowed)


def _url_tokens_reason(
    *values: object,
    allowed: Sequence[str],
    own_host: str,
) -> str:
    text = "\n".join(_inspection_text(value) for value in values)
    for match in _URL_LIKE_RE.findall(text):
        token = match.rstrip(_TRAILING_URL_PUNCTUATION)
        if not token:
            continue
        problem = url_problem(token, allowed, own_host=own_host, require_scheme=False)
        if problem:
            return problem
    return ""


def _quarantine_reason(
    *values: object,
    allowed: Sequence[str],
    own_host: str,
) -> str:
    reason = text_injection_reason(*values)
    if reason:
        return reason
    return _url_tokens_reason(*values, allowed=allowed, own_host=own_host)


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
    "injection_reason",
    "normalise_security_text",
    "normalise_url",
    "recent_keys",
    "text_injection_reason",
    "title_key",
    "trend_unsafe_reason",
    "url_key",
    "url_problem",
]
