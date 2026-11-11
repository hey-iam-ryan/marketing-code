"""Làm sạch chữ hiển thị: bỏ ký tự điều khiển C0/ESC và gộp khoảng trắng.

Nội dung nguồn và fact do model khai là dữ liệu không đáng tin; ký tự điều khiển có thể
phá định dạng terminal khi Giám đốc đọc kết quả. Hàm dùng chung cho nguồn, scoring và CLI.
"""
from __future__ import annotations

import re

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def strip_control(value: str) -> str:
    """Thay C0/ESC và DEL bằng khoảng trắng."""
    text = value if isinstance(value, str) else str(value)
    return _CONTROL_CHARS.sub(" ", _ANSI_ESCAPE.sub("", text))


def clean_text(value: str) -> str:
    """Bỏ ký tự điều khiển rồi gộp mọi khoảng trắng thành một dấu cách."""
    return re.sub(r"\s+", " ", strip_control(value)).strip()
