"""Chính sách tên miền dùng chung: danh sách chặn tải tự động và chuẩn hóa host.

Áp dụng cho cả tài nguyên (Wikimedia) lẫn feed RSS: không tải/tìm nguồn từ YouTube,
TikTok, Facebook, X/Twitter, kể cả tên miền con và link rút gọn.

Ngoài danh sách chặn, permalink Reddit và các trang Google (Google Trends, tìm kiếm,
Google News) chỉ là tín hiệu chủ đề/xu hướng, **không** phải nguồn kiểm chứng độc lập;
``is_verification_source`` gom quy tắc đó cho cả bước lấy ứng viên lẫn bước fact check.
"""
from __future__ import annotations

import urllib.parse

BLOCKED_DOMAINS = frozenset(
    {
        "youtube.com",
        "youtube-nocookie.com",
        "youtu.be",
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


def hostname(value: str) -> str:
    """Host chuẩn hóa (bỏ cổng, bỏ dấu chấm cuối); hỗ trợ URL thiếu scheme."""
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlparse(raw)
    if not parsed.netloc:
        parsed = urllib.parse.urlparse("//" + raw.lstrip("/"))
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


TREND_SIGNAL_DOMAINS = frozenset({"reddit.com", "redd.it", "google.com"})


def is_verification_source(value: str) -> bool:
    """True nếu URL có thể làm nguồn đối chiếu (bài báo, Wikipedia, tài liệu tham khảo).

    Nền tảng video/mạng xã hội bị chặn và permalink Reddit/Google chỉ là tín hiệu xu hướng;
    chúng không được tính vào điều kiện ≥ 2 nguồn độc lập hay host ứng viên.
    """
    if is_blocked_domain(value):
        return False
    host = hostname(value)
    if not host:
        return False
    return not any(
        host == domain or host.endswith("." + domain) for domain in TREND_SIGNAL_DOMAINS
    )
