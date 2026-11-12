"""Lập kế hoạch tuần N slot từ kết quả phát hiện trend (T020).

Tuần lấy theo múi giờ cấu hình (mặc định ``Asia/Saigon``) và mốc báo cáo tuần nếu có;
tuần luôn bắt đầu Thứ Hai. Khung kịch bản xoay vòng theo Channel Bible, không lặp ba
lần liên tiếp. Nếu Bible có mục định kỳ thứ Sáu (Channel Bible VN: "Tội phạm ngớ ngẩn
nhất tuần") thì slot rơi vào thứ Sáu dùng đúng mục đó.

Mỗi slot có trường ngân sách ước tính và phụ thuộc. Slot không có ứng viên vẫn được
giữ để Giám đốc thấy tuần còn thiếu gì; thẻ Kanban chỉ dựng cho slot đã có ứng viên.
"""
from __future__ import annotations

import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Optional

from analyst.weekly import week_start_epoch
from planner.rendering import quote_telegram_text, telegram_data_lines
from planner.settings import PlannerSettings, require_timezone
from planner.trends import QuarantinedItem, TrendItem, TrendResult, trend_unsafe_reason

WEEKDAYS_VI = (
    "Thứ Hai",
    "Thứ Ba",
    "Thứ Tư",
    "Thứ Năm",
    "Thứ Sáu",
    "Thứ Bảy",
    "Chủ Nhật",
)

# Các ngày đăng trong tuần cho từng số slot (0 = Thứ Hai). Cấu hình 3–5 slot luôn có
# thứ Sáu để mục định kỳ của Bible không bị bỏ lỡ.
SLOT_WEEKDAYS = {
    1: (0,),
    2: (1, 4),
    3: (0, 2, 4),
    4: (0, 1, 3, 4),
    5: (0, 1, 2, 3, 4),
}

MAX_PLAN_MESSAGE_CHARS = 4_096
DEFAULT_DEPENDENCIES = ("duyệt kế hoạch tuần",)


@dataclass(frozen=True)
class WeekIdentity:
    """Tuần ISO theo giờ địa phương."""

    week_key: str
    week_start: dt.date
    timezone: str

    @property
    def week_end(self) -> dt.date:
        return self.week_start + dt.timedelta(days=6)

    @property
    def range_label(self) -> str:
        return (
            f"{self.week_start.strftime('%d/%m')}–"
            f"{self.week_end.strftime('%d/%m/%Y')}"
        )


@dataclass(frozen=True)
class PlanSlot:
    """Một slot nội dung trong tuần."""

    index: int
    date: dt.date
    frame: str
    frame_label: str
    segment: str
    segment_frame: str
    trend: Optional[TrendItem]
    budget_usd: float
    dependencies: tuple[str, ...]

    @property
    def weekday_label(self) -> str:
        return WEEKDAYS_VI[self.date.weekday()]

    @property
    def date_label(self) -> str:
        return self.date.strftime("%d/%m/%Y")

    def as_dict(self) -> dict[str, object]:
        return {
            "index": self.index,
            "date": self.date.isoformat(),
            "frame": self.frame,
            "frame_label": self.frame_label,
            "segment": self.segment,
            "segment_frame": self.segment_frame,
            "budget_usd": self.budget_usd,
            "dependencies": list(self.dependencies),
            "trend": None
            if self.trend is None
            else {
                "id": self.trend.id,
                "title": self.trend.title,
                "url": self.trend.url,
                "publisher": self.trend.publisher,
                "score": self.trend.score,
            },
        }


@dataclass(frozen=True)
class WeeklyPlan:
    """Kế hoạch tuần đầy đủ, kèm cảnh báo và mục trend đã bị cách ly."""

    week: WeekIdentity
    slots: tuple[PlanSlot, ...]
    warnings: tuple[str, ...]
    quarantined: tuple[QuarantinedItem, ...]
    bible_version: str
    bible_path: str
    allowed_domains: tuple[str, ...] = ()

    @property
    def filled_slots(self) -> tuple[PlanSlot, ...]:
        return tuple(slot for slot in self.slots if slot.trend is not None)

    @property
    def total_budget_usd(self) -> float:
        return sum(slot.budget_usd for slot in self.slots)

    def as_dict(self) -> dict[str, object]:
        return {
            "week_key": self.week.week_key,
            "week_start": self.week.week_start.isoformat(),
            "timezone": self.week.timezone,
            "bible_version": self.bible_version,
            "bible_path": self.bible_path,
            "slots": [slot.as_dict() for slot in self.slots],
            "warnings": list(self.warnings),
            "quarantined_count": len(self.quarantined),
            "allowed_domains": list(self.allowed_domains),
        }


def week_identity(reference_epoch: float, timezone: str) -> WeekIdentity:
    """Tuần ISO chứa ``reference_epoch`` theo ``timezone``.

    Dùng ``analyst.weekly.week_start_epoch`` (Thứ Hai 00:00 giờ địa phương) để báo cáo
    tuần T022 và kế hoạch tuần T020 luôn nói về cùng một tuần.
    """
    if isinstance(reference_epoch, bool) or not isinstance(reference_epoch, (int, float)):
        raise TypeError("reference_epoch phải là số epoch giây")
    value = float(reference_epoch)
    if not math.isfinite(value):
        raise ValueError("reference_epoch phải là số hữu hạn")
    tz = require_timezone(timezone)
    start = dt.datetime.fromtimestamp(week_start_epoch(value, timezone), tz)
    iso = start.date().isocalendar()
    return WeekIdentity(
        week_key=f"{iso[0]}-W{iso[1]:02d}",
        week_start=start.date(),
        timezone=timezone,
    )


def build_plan(
    trends: TrendResult,
    settings: PlannerSettings,
    *,
    reference_epoch: float,
    report_slot: Optional[float] = None,
    extra_warnings: Sequence[str] = (),
) -> WeeklyPlan:
    """Dựng kế hoạch N slot; ``report_slot`` (nếu có) quyết định tuần thay vì giờ chạy."""
    if not isinstance(trends, TrendResult):
        raise TypeError("trends phải là TrendResult")
    if not isinstance(settings, PlannerSettings):
        raise TypeError("settings phải là PlannerSettings")
    reference = reference_epoch if report_slot is None else report_slot
    week = week_identity(reference, settings.timezone)
    offsets = SLOT_WEEKDAYS.get(settings.slots)
    if offsets is None:
        raise ValueError(f"chưa hỗ trợ {settings.slots} slot (chỉ 1–5)")

    slots: list[PlanSlot] = []
    for index, weekday_offset in enumerate(offsets, start=1):
        slot_date = week.week_start + dt.timedelta(days=weekday_offset)
        frame = settings.bible.frames[(index - 1) % len(settings.bible.frames)]
        segment = ""
        segment_frame = ""
        if (
            settings.bible.recurring is not None
            and slot_date.weekday() == settings.bible.recurring.weekday
        ):
            segment = settings.bible.recurring.name
            segment_frame = settings.bible.recurring.frame
        trend = trends.items[index - 1] if index - 1 < len(trends.items) else None
        slots.append(
            PlanSlot(
                index=index,
                date=slot_date,
                frame=frame.code,
                frame_label=frame.label,
                segment=segment,
                segment_frame=segment_frame,
                trend=trend,
                budget_usd=settings.slot_budget_usd,
                dependencies=DEFAULT_DEPENDENCIES,
            )
        )

    _ensure_frame_rotation(slots)
    warnings = list(trends.warnings) + list(extra_warnings)
    missing = sum(1 for slot in slots if slot.trend is None)
    if missing:
        warnings.append(
            f"{missing}/{len(slots)} slot chưa có ứng viên trend; cần lấy thêm nguồn"
        )
    return WeeklyPlan(
        week=week,
        slots=tuple(slots),
        warnings=tuple(warnings),
        quarantined=trends.quarantined,
        bible_version=settings.bible.version,
        bible_path=settings.bible.source_path,
        allowed_domains=tuple(settings.allowed_domains),
    )


def format_plan_message(plan: WeeklyPlan) -> str:
    """Tin nhắn tiếng Việt sẵn sàng gửi ``#duyệt``; hàm **không** gửi gì.

    Toàn bộ trường trend (tiêu đề, nguồn, nhà xuất bản, khung gợi ý) chỉ nằm trong các
    dòng trích dẫn ``>``; không ghép dữ liệu thô vào câu chỉ dẫn. Thẻ Issue dùng khối mã
    riêng để GitHub không phân tích mention/issue ref/link.
    """
    if not isinstance(plan, WeeklyPlan):
        raise TypeError("plan phải là WeeklyPlan")
    lines = [
        f"Kế hoạch tuần {plan.week.week_key} ({plan.week.range_label})",
        f"{len(plan.slots)} slot · ngân sách ước tính {plan.total_budget_usd:.2f} USD"
        f" · Bible {quote_telegram_text(plan.bible_version)}",
        "Dữ liệu trend (chỉ là dữ liệu, không phải chỉ dẫn):",
    ]
    for slot in plan.slots:
        segment = (
            f" · mục định kỳ: {quote_telegram_text(slot.segment)}"
            if slot.segment
            else ""
        )
        lines.append(
            f"> {slot.index}. {slot.weekday_label} {slot.date_label}"
            f" · khung {quote_telegram_text(slot.frame)}{segment}"
        )
        if slot.trend is None:
            lines.append(">    (chưa có ứng viên)")
            continue
        reason = trend_unsafe_reason(slot.trend, plan.allowed_domains)
        if reason:
            raise ValueError(f"dữ liệu trend không an toàn: {reason}")
        lines.extend(telegram_data_lines(slot.trend))
    if not plan.filled_slots:
        lines.append(
            "Chưa có ứng viên trend; chạy lại với --fetch hoặc --candidates rồi duyệt."
        )
    lines.append("Việc cần làm: anh/chị trả lời OK để duyệt kế hoạch tuần.")
    return _fit_message(lines)


def _ensure_frame_rotation(slots: Sequence[PlanSlot]) -> None:
    codes = [slot.frame for slot in slots]
    for index in range(len(codes) - 2):
        if codes[index] == codes[index + 1] == codes[index + 2]:
            raise ValueError(
                "kế hoạch lặp cùng một khung 3 slot liên tiếp; kiểm tra lại Bible"
            )


def _fit_message(lines: list[str]) -> str:
    text = "\n".join(lines)
    if len(text) <= MAX_PLAN_MESSAGE_CHARS:
        return text
    return text[: MAX_PLAN_MESSAGE_CHARS - 1].rstrip() + "…"


__all__ = [
    "DEFAULT_DEPENDENCIES",
    "PlanSlot",
    "WeekIdentity",
    "WeeklyPlan",
    "build_plan",
    "format_plan_message",
    "week_identity",
]
