"""Chính sách tên miền dùng chung: danh sách chặn tải tự động và chuẩn hóa host.

Áp dụng cho cả tài nguyên (Wikimedia) lẫn feed RSS: không tải/tìm nguồn từ YouTube,
TikTok, Facebook, X/Twitter, kể cả tên miền con và link rút gọn.

Ngoài danh sách chặn, permalink Reddit và các trang Google (Google Trends, tìm kiếm,
Google News) chỉ là tín hiệu chủ đề/xu hướng, **không** phải nguồn kiểm chứng độc lập;
``is_verification_source`` gom quy tắc đó cho cả bước lấy ứng viên lẫn bước fact check.
Tài liệu Google thật (books., research., scholar., patents.) vẫn là nguồn kiểm chứng.
"""
from __future__ import annotations

import urllib.parse

BLOCKED_DOMAINS = frozenset(
    {
        "youtube.com",
        "youtube-nocookie.com",
        "youtu.be",
        "yt.be",
        "tiktok.com",
        "vm.tiktok.com",
        "facebook.com",
        "fb.com",
        "fb.watch",
        "x.com",
        "twitter.com",
        "t.co",
    }
)


def _url_parts(value: str) -> urllib.parse.ParseResult | None:
    """Kết quả ``urlparse``, tự thêm ``//`` cho URL thiếu scheme; ``None`` nếu rỗng."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    parsed = urllib.parse.urlparse(raw)
    if not parsed.netloc:
        parsed = urllib.parse.urlparse("//" + raw.lstrip("/"))
    return parsed


def hostname(value: str) -> str:
    """Host chuẩn hóa (bỏ cổng, bỏ dấu chấm cuối); hỗ trợ URL thiếu scheme."""
    parsed = _url_parts(value)
    if parsed is None:
        return ""
    try:
        host = (parsed.hostname or "").rstrip(".").casefold()
    except ValueError:
        return ""
    if not host:
        return ""
    try:
        return host.encode("idna").decode("ascii")
    except UnicodeError:
        return host


def is_blocked_domain(value: str) -> bool:
    """True nếu host trùng hoặc là tên miền con của một tên miền bị cấm."""
    host = hostname(value)
    if not host:
        return False
    return any(host == blocked or host.endswith("." + blocked) for blocked in BLOCKED_DOMAINS)


TREND_SIGNAL_DOMAINS = frozenset({"reddit.com", "redd.it"})
GOOGLE_DOMAIN = "google.com"
GOOGLE_TREND_HOSTS = frozenset({"trends.google.com", "news.google.com"})
GOOGLE_SEARCH_PATHS = ("/search", "/url", "/imgres", "/aclk", "/amp/", "/local_url")


def _matches_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def _is_google_trend_signal(host: str, path: str) -> bool:
    """Google Trends/News và trang tìm kiếm/chuyển hướng của Google chỉ là tín hiệu."""
    if any(_matches_domain(host, signal) for signal in GOOGLE_TREND_HOSTS):
        return True
    if not _matches_domain(host, GOOGLE_DOMAIN):
        return False
    normalized = "/" + path.lstrip("/") if path else "/"
    return normalized.casefold().startswith(GOOGLE_SEARCH_PATHS)


def is_verification_source(value: str) -> bool:
    """True nếu URL có thể làm nguồn đối chiếu (bài báo, Wikipedia, tài liệu tham khảo).

    Nền tảng video/mạng xã hội bị chặn và permalink Reddit/Google Trends/tìm kiếm Google
    chỉ là tín hiệu xu hướng; chúng không được tính vào điều kiện ≥ 2 nguồn độc lập hay
    host ứng viên. Tài liệu Google (books., research., scholar., patents.) vẫn được tính.
    """
    if is_blocked_domain(value):
        return False
    host = hostname(value)
    if not host:
        return False
    if any(_matches_domain(host, domain) for domain in TREND_SIGNAL_DOMAINS):
        return False
    parts = _url_parts(value)
    return not _is_google_trend_signal(host, parts.path if parts is not None else "")
