"""Label trạng thái Kanban và hằng dùng chung cho thẻ nội dung (T020, T033).

Tách khỏi ``planner.cards`` để Dispatcher đọc/ghi đúng bộ label mà không phải nạp
toàn bộ chuỗi kế hoạch tuần. Mỗi thẻ có **đúng một** label ``tt:*``.

Từ quyết định D4 ngày 2026-11-15, thẻ nội dung và thẻ dev cùng nằm trong
``hey-iam-ryan/marketing-code``. ``CONTENT_LABEL`` là ranh giới duy nhất: Dispatcher,
Planner và ``content cards`` chỉ đọc/tạo Issue có label này; ``scripts/roadmap.py``
không bao giờ ghi vào Issue có label này. Repo mặc định cũng chỉ khai báo ở đây, các
biến môi trường hiện có (``DISPATCHER_GITHUB_REPO``, ``PLANNER_REPO``) ghi đè.
"""
from __future__ import annotations

CONTENT_LABEL = "loai:noi-dung"
DEFAULT_CONTENT_REPO = "hey-iam-ryan/marketing-code"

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
    "CONTENT_LABEL",
    "DEFAULT_CONTENT_REPO",
    "TT_BI_CHAN",
    "TT_CHO_DUYET",
    "TT_DANG_LAM",
    "TT_INBOX",
    "TT_LABELS",
    "TT_READY",
    "TT_XONG",
]
