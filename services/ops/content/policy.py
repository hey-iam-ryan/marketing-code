"""Chính sách tên miền dùng chung: danh sách chặn tải tự động và chuẩn hóa host.

Áp dụng cho cả tài nguyên (Wikimedia) lẫn feed RSS: không tải/tìm nguồn từ YouTube,
TikTok, Facebook, X/Twitter, kể cả tên miền con và link rút gọn.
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
