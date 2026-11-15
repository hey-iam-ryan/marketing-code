"""Kiểu thẻ Kanban và bất biến label dùng chung cho Planner, Dispatcher và content.

Tách khỏi ``planner.cards`` để lệnh ``python3 -m content cards`` trong image Ops chỉ cần
kiểu thẻ + bất biến label, không kéo theo ``planner.plan``/``planner.trends`` và chuỗi
phân tích tuần. ``planner.cards`` nhập lại các tên ở đây nên nơi gọi cũ không đổi.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from planner.labels import CONTENT_LABEL, TT_LABELS

VALID_NV_CODES = frozenset(
    {
        "trend-scout",
        "strategist",
        "copywriter-vn",
        "copywriter-en",
        "social-editor",
        "designer",
        "brand-guard",
        "video-factory",
        "analyst",
        "claude-code",
        "codex",
    }
)
VALID_CHANNEL_LABELS = frozenset({"kenh:vn", "kenh:en", "kenh:ca-hai"})

PLANNER_MARKER_RE = re.compile(
    r"^<!-- planner:\d{4}-W\d{2}:slot[1-9][0-9]* -->$"
)
MAX_ISSUE_TITLE_CHARS = 256


@dataclass(frozen=True)
class KanbanCard:
    """Thẻ Issue đã dựng; ``labels`` được kiểm tra bất biến ngay khi tạo."""

    title: str
    body: str
    labels: tuple[str, ...]
    marker: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("tiêu đề thẻ phải là chuỗi không rỗng")
        if len(self.title) > MAX_ISSUE_TITLE_CHARS:
            raise ValueError(
                f"tiêu đề thẻ vượt {MAX_ISSUE_TITLE_CHARS} ký tự"
            )
        if not isinstance(self.body, str) or not self.body.strip():
            raise ValueError("thân thẻ phải là chuỗi không rỗng")
        if not isinstance(self.labels, tuple):
            raise ValueError("labels phải là tuple")
        validate_labels(self.labels)
        if self.marker:
            if not isinstance(self.marker, str) or not PLANNER_MARKER_RE.fullmatch(
                self.marker
            ):
                raise ValueError("marker Planner sai định dạng")
            if self.marker not in self.body:
                raise ValueError("marker Planner phải nằm trong thân thẻ")

    def as_dict(self) -> dict[str, object]:
        return {
            "title": self.title,
            "body": self.body,
            "labels": list(self.labels),
            "marker": self.marker,
        }


def validate_labels(labels: Sequence[str]) -> None:
    """Kiểm tra bất biến label: đúng 1 ``tt:*``, 1 ``nv:<mã>``, 1 ``kenh:*``, 1 ``loai:*`` nội dung."""
    if isinstance(labels, (str, bytes)) or not isinstance(labels, Sequence):
        raise ValueError("labels phải là danh sách chuỗi")
    values = list(labels)
    if not all(isinstance(label, str) and label.strip() for label in values):
        raise ValueError("mỗi label phải là chuỗi không rỗng")

    status = [label for label in values if label.startswith("tt:")]
    staff = [label for label in values if label.startswith("nv:")]
    channels = [label for label in values if label.startswith("kenh:")]
    content = [label for label in values if label == CONTENT_LABEL]
    if len(status) != 1:
        raise ValueError("mỗi thẻ phải có đúng 1 label tt:*")
    if len(staff) != 1:
        raise ValueError("mỗi thẻ phải có đúng 1 label nv:*")
    if len(channels) != 1:
        raise ValueError("mỗi thẻ phải có đúng 1 label kenh:*")
    if len(content) != 1:
        raise ValueError(
            f"mỗi thẻ nội dung phải có đúng 1 label {CONTENT_LABEL}"
        )

    if status[0] not in TT_LABELS:
        raise ValueError(f"label trạng thái không hợp lệ: {status[0]!r}")
    code = staff[0][3:]
    if code not in VALID_NV_CODES:
        raise ValueError(f"mã nhân viên không có trong bang-giao-viec.md: {code!r}")
    if channels[0] not in VALID_CHANNEL_LABELS:
        raise ValueError(f"label kênh không hợp lệ: {channels[0]!r}")


__all__ = [
    "KanbanCard",
    "MAX_ISSUE_TITLE_CHARS",
    "PLANNER_MARKER_RE",
    "VALID_CHANNEL_LABELS",
    "VALID_NV_CODES",
    "validate_labels",
]
