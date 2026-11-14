"""Label trạng thái Kanban dùng chung (T020, T033).

Tách khỏi ``planner.cards`` để Dispatcher đọc/ghi đúng bộ label mà không phải nạp
toàn bộ chuỗi kế hoạch tuần. Mỗi thẻ có **đúng một** label ``tt:*``.
"""
from __future__ import annotations

TT_INBOX = "tt:inbox"
TT_READY = "tt:ready"
TT_DANG_LAM = "tt:dang-lam"
TT_CHO_DUYET = "tt:cho-duyet"
TT_XONG = "tt:xong"
TT_BI_CHAN = "tt:bi-chan"

TT_LABELS = frozenset(
    {
        TT_INBOX,
        TT_READY,
        TT_DANG_LAM,
        TT_CHO_DUYET,
        TT_XONG,
        TT_BI_CHAN,
    }
)

__all__ = [
    "TT_BI_CHAN",
    "TT_CHO_DUYET",
    "TT_DANG_LAM",
    "TT_INBOX",
    "TT_LABELS",
    "TT_READY",
    "TT_XONG",
]
