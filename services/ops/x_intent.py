"""Tạo link X Web Intent cho Publisher (T016).

Cấu hình 0 đồng: X không đăng qua API mà soạn sẵn link, Giám đốc tự đính kèm media rồi
bấm đăng. Mô-đun chỉ dựng URL từ đúng nội dung đã duyệt, không gọi mạng, không giữ token.
Theo D12 trong thiết kế, bài X **không** đặt link (link để ở bio) nên nội dung có URL bị
chặn. Giới hạn 280 theo trọng số X sau chuẩn hóa NFC; URL bị chặn theo D12. Bộ đếm là
kiểm tra sớm: cờ quốc gia và chuỗi ZWJ không hợp lệ có thể bị tính khác X; bộ đếm
trong ô soạn X là kết quả cuối cùng.

Tham chiếu: ``docs/design-phong-marketing-ai.md`` mục 6 (bảng nền tảng) và mục 9 Phase 3.

Ví dụ::

    link = build_intent("content-1", "Bài đã duyệt")
    print(link.url)   # https://x.com/intent/post?text=B%C3%A0i+%C4%91%C3%A3+duy%E1%BB%87t
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlencode

INTENT_ENDPOINT = "https://x.com/intent/post"
MAX_TEXT_LENGTH = 280

MEDIA_NOTE = (
    "Web Intent không tự đính kèm media: người duyệt tự đính kèm tệp đã duyệt "
    "trước khi bấm đăng."
)

_LINK_RE = re.compile(r"https?://|www\.", re.IGNORECASE)


class IntentError(ValueError):
    """Nội dung không dựng được Web Intent (rỗng, quá dài, hoặc có link)."""


@dataclass(frozen=True)
class IntentLink:
    """Một link soạn sẵn cho Giám đốc bấm đăng."""

    content_id: str
    text: str
    url: str


def contains_link(text: str) -> bool:
    """Có URL trong nội dung hay không (D12: bài X không đặt link)."""
    return bool(_LINK_RE.search(text))


def weighted_length(text: str) -> int:
    """Kiểm tra sớm theo NFC; chuỗi cờ/ZWJ không hợp lệ có thể khác bộ đếm X."""
    text = unicodedata.normalize("NFC", text)

    def emoji(char: str) -> bool:
        cp = ord(char)
        return (
            0x1F000 <= cp <= 0x1FAFF
            or 0x2600 <= cp <= 0x27BF
            or 0x2194 <= cp <= 0x2199
            or 0x21A9 <= cp <= 0x21AA
            or 0x23E9 <= cp <= 0x23F3
            or 0x23F8 <= cp <= 0x23FA
            or cp in (
                0x00A9, 0x00AE, 0x203C, 0x2049, 0x2122, 0x2139,
                0x231A, 0x231B, 0x2328, 0x23CF, 0x24C2, 0x24DC, 0x25AA,
                0x25AB, 0x25B6, 0x25C0, 0x25FB, 0x25FC, 0x25FD,
                0x25FE, 0x2934, 0x2935, 0x2B05, 0x2B06, 0x2B07,
                0x2B1B, 0x2B1C, 0x2B50, 0x2B55, 0x3030, 0x303D,
                0x3297, 0x3299,
            )
        )

    def extension(char: str) -> bool:
        cp = ord(char)
        return cp in (0xFE0E, 0xFE0F, 0x20E3) or 0x1F3FB <= cp <= 0x1F3FF

    count = 0
    i = 0
    while i < len(text):
        cp = ord(text[i])
        keycap = text[i] in '#*0123456789' and (
            text[i + 1:i + 2] == '\u20e3'
            or text[i + 1:i + 3] == '\ufe0f\u20e3'
        )
        text_symbol = cp in (0x00A9, 0x00AE) and (
            i + 1 >= len(text) or text[i + 1] not in ('\ufe0e', '\ufe0f')
        )
        if (emoji(text[i]) and not text_symbol) or keycap:
            i += 1
            if cp == 0x1F3F4:
                tags = text[i:i + 6]
                if (
                    len(tags) == 6
                    and tags[-1] == '\U000e007f'
                    and all(0xE0061 <= ord(ch) <= 0xE007A for ch in tags[:-1])
                ):
                    country = ''.join(chr(ord(ch) - 0xE0000) for ch in tags[:-1])
                    if country in ('gbeng', 'gbsct', 'gbwls'):
                        i += 6
            if (
                0x1F1E6 <= cp <= 0x1F1FF
                and i < len(text)
                and 0x1F1E6 <= ord(text[i]) <= 0x1F1FF
            ):
                i += 1
            while i < len(text) and extension(text[i]):
                i += 1
            while i + 1 < len(text) and text[i] == '\u200d' and emoji(text[i + 1]):
                i += 2
                while i < len(text) and extension(text[i]):
                    i += 1
            count += 2
        else:
            light = (
                cp <= 4351 or 8192 <= cp <= 8205
                or 8208 <= cp <= 8223 or 8242 <= cp <= 8247
            )
            count += 1 if light else 2
            i += 1
    return count


def build_intent_url(text: str, *, max_length: int = MAX_TEXT_LENGTH) -> str:
    """Dựng URL Web Intent, giữ nguyên nội dung đã duyệt."""
    if not isinstance(text, str):
        raise IntentError("nội dung phải là chuỗi")
    if not text.strip():
        raise IntentError("nội dung rỗng")
    length = weighted_length(text)
    if length > max_length:
        raise IntentError(
            f"nội dung dài {length} ký tự theo trọng số, vượt giới hạn X {max_length}"
        )
    if contains_link(text):
        raise IntentError("bài X không đặt link (D12): để link ở bio")
    return f"{INTENT_ENDPOINT}?{urlencode({'text': text})}"


def build_intent(
    content_id: str,
    text: str,
    *,
    max_length: int = MAX_TEXT_LENGTH,
) -> IntentLink:
    """Trả gói link Web Intent kèm ``content_id`` để đối chiếu với gói đã duyệt."""
    if not isinstance(content_id, str) or not content_id.strip():
        raise IntentError("content_id không được rỗng")
    return IntentLink(
        content_id=content_id,
        text=text,
        url=build_intent_url(text, max_length=max_length),
    )
