"""Làm sạch chữ hiển thị: bỏ ký tự điều khiển C0/ESC và gộp khoảng trắng.

Nội dung nguồn và fact do model khai là dữ liệu không đáng tin; ký tự điều khiển có thể
phá định dạng terminal khi Giám đốc đọc kết quả. Hàm dùng chung cho nguồn, scoring và CLI.

``prompt_safe_text`` là mức chặt hơn cho chữ do model viết mà slice sau sẽ **ghép vào
prompt** của writer/motion/image (T063): ngoài ký tự điều khiển, nó bỏ backtick, ngoặc
nhọn và mọi dấu nháy để câu gợi ý không thể đóng khối dữ liệu hay mở một khối lệnh.
"""
from __future__ import annotations

import re

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
# Backtick, ngoặc nhọn và dấu nháy (ASCII + nháy cong/kép kiểu châu Âu).
_PROMPT_UNSAFE = re.compile(r"[`<>\"'‘’‚‛“”„‟«»‹›]")
_SPACES = re.compile(r"\s+")


def strip_control(value: str) -> str:
    """Thay C0/ESC và DEL bằng khoảng trắng."""
    text = value if isinstance(value, str) else str(value)
    return _CONTROL_CHARS.sub(" ", _ANSI_ESCAPE.sub("", text))


def clean_text(value: str) -> str:
    """Bỏ ký tự điều khiển rồi gộp mọi khoảng trắng thành một dấu cách."""
    return re.sub(r"\s+", " ", strip_control(value)).strip()


def prompt_safe_text(value: object, limit: int) -> str:
    """Chữ an toàn để ghép vào prompt, đã cắt còn tối đa ``limit`` ký tự.

    Bỏ ký tự điều khiển, backtick, ``<``/``>`` và dấu nháy; gộp khoảng trắng. Ký tự bị
    bỏ được thay bằng dấu cách để hai từ không dính vào nhau (``a"b`` → ``a b``).
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit phải là số nguyên > 0")
    text = clean_text(value if isinstance(value, str) else "")
    text = _SPACES.sub(" ", _PROMPT_UNSAFE.sub(" ", text)).strip()
    return cap_text(text, limit)


def cap_text(text: str, limit: int) -> str:
    """Cắt ``text`` còn ``limit`` ký tự, đánh dấu bằng dấu ba chấm khi bị cắt."""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"
