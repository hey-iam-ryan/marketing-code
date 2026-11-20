"""Làm sạch chữ hiển thị: bỏ ký tự điều khiển C0/ESC và gộp khoảng trắng.

Nội dung nguồn và fact do model khai là dữ liệu không đáng tin; ký tự điều khiển có thể
phá định dạng terminal khi Giám đốc đọc kết quả. Hàm dùng chung cho nguồn, scoring và CLI.

``prompt_safe_text`` là mức chặt hơn cho chữ do model viết mà slice sau sẽ **ghép vào
prompt** của writer/motion/image (T063): ngoài ký tự điều khiển, nó bỏ backtick, ngoặc
nhọn và mọi dấu nháy để câu gợi ý không thể đóng khối dữ liệu hay mở một khối lệnh.
``sanitize_credit_text`` dành cho metadata Internet trong dòng ghi công audio: bỏ URL,
mention, hashtag, HTML và ký tự bidi, rồi cắt ngắn tên tác giả/tựa.
"""
from __future__ import annotations

import html
import re
import unicodedata
import urllib.parse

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


CREDIT_TEXT_MAX = 80
CREDIT_LICENSE_LABELS = frozenset(
    {"CC0", "Public domain", "CC BY", "CC BY-SA"}
    | {f"CC BY {version}.0" for version in (1, 2, 3, 4)}
    | {f"CC BY-SA {version}.0" for version in (1, 2, 3, 4)}
)
_CREDIT_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_CREDIT_MENTION = re.compile(r"(?<![\w@])@[\w.-]+")
_CREDIT_HASHTAG = re.compile(r"(?<![\w#])#[\w]+")
_HTML_TAG = re.compile(r"<[^>]*>")


def sanitize_credit_text(
    value: object, *, limit: int = CREDIT_TEXT_MAX, fallback: str = ""
) -> str:
    """Làm sạch metadata Internet trước khi ghép vào dòng ghi công.

    Bỏ URL, @mention, #hashtag, HTML, ký tự điều khiển/bidi và gộp khoảng trắng;
    cắt còn tối đa ``limit`` ký tự. Không bao giờ trả chuỗi rỗng khi có ``fallback``.
    """
    if not isinstance(value, str):
        return fallback
    text = html.unescape(value)
    text = _HTML_TAG.sub(" ", text)
    text = "".join(
        " "
        if unicodedata.category(char) in {"Cc", "Cf", "Zl", "Zp"}
        else char
        for char in text
    )
    text = _CREDIT_URL.sub(" ", text)
    text = _CREDIT_MENTION.sub(" ", text)
    text = _CREDIT_HASHTAG.sub(" ", text)
    text = re.sub(r"[<>]", " ", text)
    text = clean_text(text)
    if not text:
        return fallback
    return cap_text(" ".join(text.split()), limit)


def credit_license_label(key: str, raw: object = "") -> str:
    """Nhãn giấy phép cố định, chỉ dùng ``key`` đã ánh xạ và phiên bản nếu nhận ra."""
    text = ""
    if isinstance(raw, str):
        text = re.sub(r"[^a-z0-9]+", " ", raw.casefold()).strip()
    tokens = text.split()
    if key == "public-domain":
        return "CC0" if "cc0" in tokens else "Public domain"
    base = "CC BY-SA" if key == "cc-by-sa" else "CC BY"
    match = re.search(r"\b([1-4]) 0\b", text)
    return f"{base} {match.group(1)}.0" if match else base


def commons_file_source(value: object) -> str:
    """Trả URL nếu đúng trang file Commons do code dựng; ngược lại trả chuỗi rỗng."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or any(char.isspace() for char in text):
        return ""
    if any(unicodedata.category(char) in {"Cc", "Cf", "Zl", "Zp"} for char in text):
        return ""
    try:
        parsed = urllib.parse.urlsplit(text)
        port = parsed.port
    except ValueError:
        return ""
    if (
        parsed.scheme != "https"
        or parsed.hostname != "commons.wikimedia.org"
        or port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        return ""
    path = urllib.parse.unquote(parsed.path)
    if not path.startswith("/wiki/File:") or len(path) <= len("/wiki/File:"):
        return ""
    return text
