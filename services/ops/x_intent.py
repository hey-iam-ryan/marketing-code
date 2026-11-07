"""Tạo link X Web Intent cho Publisher (T016).

Cấu hình 0 đồng: X không đăng qua API mà soạn sẵn link, Giám đốc tự đính kèm media rồi
bấm đăng. Mô-đun chỉ dựng URL từ đúng nội dung đã duyệt, không gọi mạng, không giữ token.
Theo D12 trong thiết kế, bài X **không** đặt link (link để ở bio) nên nội dung có URL bị
chặn. Giới hạn 280 ký tự đếm theo code point; X thật cân theo trọng số riêng và tính mỗi
URL là 23 ký tự, nên đây là kiểm tra sớm, không phải bản sao bộ đếm của X.

Tham chiếu: ``docs/design-phong-marketing-ai.md`` mục 6 (bảng nền tảng) và mục 9 Phase 3.

Ví dụ::

    link = build_intent("content-1", "Bài đã duyệt")
    print(link.url)   # https://x.com/intent/post?text=B%C3%A0i+%C4%91%C3%A3+duy%E1%BB%87t
"""
from __future__ import annotations

import re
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


def build_intent_url(text: str, *, max_length: int = MAX_TEXT_LENGTH) -> str:
    """Dựng URL Web Intent, giữ nguyên nội dung đã duyệt."""
    if not isinstance(text, str):
        raise IntentError("nội dung phải là chuỗi")
    if not text.strip():
        raise IntentError("nội dung rỗng")
    if len(text) > max_length:
        raise IntentError(f"nội dung dài {len(text)} ký tự, vượt giới hạn X {max_length}")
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
