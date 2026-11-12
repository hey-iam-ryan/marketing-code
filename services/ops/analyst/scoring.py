"""Xếp hạng video và tiến độ ngưỡng kiếm tiền, hoàn toàn tất định (T023).

Điểm số (đã tài liệu hoá, không đổi nghĩa khi chưa tăng ``SCORE_VERSION``):

    score = 0.7 × giữ chân (%) + min(lượt xem, 1.000) / 10

- Giữ chân là ``averageViewPercentage`` tại checkpoint ``72h``; nếu checkpoint đó chưa có
  thì dùng snapshot mới nhất của video. Không có số giữ chân thì chỉ dùng phần lượt xem
  (``min(lượt xem, 1.000) / 10``); không có cả hai thì video không được xếp hạng.
- Lượt xem cũng lấy từ đúng snapshot đã chọn, không cộng dồn checkpoint.
- Điểm tối đa là 170 (100 × 0,7 + 100). Sắp xếp giảm dần, hòa điểm thì nhiều lượt xem hơn
  trước, rồi ``video_id`` tăng dần để kết quả ổn định giữa các lần chạy.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

from analyst.metrics import STATUS_PENDING
from analyst.store import (
    ANALYST_PLATFORM_YOUTUBE,
    ChannelSnapshotRow,
    SnapshotRow,
    VideoRow,
)

SCORE_VERSION = 1
WEEK_SECONDS = 7 * 86_400.0
TOP_COUNT = 3
BOTTOM_COUNT = 3
RETENTION_WEIGHT = 0.7
VIEWS_CAP = 1_000
VIEWS_DIVISOR = 10.0
PREFERRED_CHECKPOINT = "72h"
MAX_TITLE_CHARS = 90

MONETISATION_SUBSCRIBERS = 1_000
MONETISATION_WATCH_HOURS = 4_000


@dataclass(frozen=True)
class VideoPerformance:
    """Một video kèm điểm và nguồn số liệu đã dùng."""

    video_id: str
    title: Optional[str]
    published_at: float
    views: Optional[int]
    retention: Optional[float]
    likes: Optional[int]
    comments: Optional[int]
    checkpoint: Optional[str]
    score: float
    captured_at: Optional[float] = None
    ctr: Optional[float] = None
    revenue: Optional[float] = None
    ctr_status: str = "unavailable"
    revenue_status: str = "unavailable"

    def to_dict(self) -> dict[str, object]:
        return {
            "video_id": self.video_id,
            "title": self.title,
            "published_at": self.published_at,
            "views": self.views,
            "retention": self.retention,
            "likes": self.likes,
            "comments": self.comments,
            "checkpoint": self.checkpoint,
            "score": round(self.score, 3),
            "captured_at": self.captured_at,
            "ctr": self.ctr,
            "revenue": self.revenue,
            "ctr_status": self.ctr_status,
            "revenue_status": self.revenue_status,
        }


@dataclass(frozen=True)
class Ranking:
    """Top và bottom không trùng nhau."""

    top: tuple[VideoPerformance, ...]
    bottom: tuple[VideoPerformance, ...]


def _usable_snapshots(snapshots: Sequence[SnapshotRow]) -> list[SnapshotRow]:
    """Bỏ snapshot đang ``pending`` (chưa chốt) khỏi mọi phép chọn số liệu."""
    return [
        snapshot
        for snapshot in snapshots
        if snapshot.analytics_status != STATUS_PENDING
        and snapshot.ctr_status != STATUS_PENDING
        and snapshot.revenue_status != STATUS_PENDING
    ]


def _checkpoint_rank(checkpoint: str) -> int:
    order = {"24h": 0, "72h": 1, "7d": 2, "28d": 3}
    return order.get(checkpoint, -1)


def _latest_with(
    snapshots: Sequence[SnapshotRow], extractor: object
) -> tuple[Optional[SnapshotRow], object]:
    candidates = []
    for snapshot in _usable_snapshots(snapshots):
        value = extractor(snapshot)  # type: ignore[operator]
        if value is not None:
            candidates.append((snapshot, value))
    if not candidates:
        return None, None
    chosen = max(
        candidates,
        key=lambda pair: (
            pair[0].captured_at,
            _checkpoint_rank(pair[0].checkpoint),
        ),
    )
    return chosen[0], chosen[1]


def choose_snapshot(
    snapshots: Sequence[SnapshotRow],
    preferred: str = PREFERRED_CHECKPOINT,
) -> Optional[SnapshotRow]:
    """Chọn snapshot mới nhất có số liệu; ``72h`` thắng khi cùng thời điểm chụp.

    Snapshot ``pending`` không được chọn. Một snapshot mới nhưng rỗng không che snapshot
    cũ có số liệu.
    """
    usable = [
        snapshot
        for snapshot in _usable_snapshots(snapshots)
        if _non_negative_int(snapshot.views) is not None
        or _retention(snapshot.avg_view_percentage) is not None
    ]
    if not usable:
        return None
    return max(
        usable,
        key=lambda item: (
            item.captured_at,
            item.checkpoint == preferred,
            _checkpoint_rank(item.checkpoint),
        ),
    )


def performance_for(
    video: VideoRow, snapshots: Sequence[SnapshotRow]
) -> Optional[VideoPerformance]:
    """Dựng ``VideoPerformance`` từ snapshot mới nhất có từng trường cần dùng."""
    views_snapshot, views = _latest_with(snapshots, lambda item: _non_negative_int(item.views))
    retention_snapshot, retention = _latest_with(
        snapshots, lambda item: _retention(item.avg_view_percentage)
    )
    ctr_snapshot, ctr = _latest_with(snapshots, lambda item: _non_negative_float(item.ctr))
    revenue_snapshot, revenue = _latest_with(
        snapshots, lambda item: _non_negative_float(item.revenue)
    )
    if views is None and retention is None:
        return None
    chosen = [item for item in (views_snapshot, retention_snapshot) if item is not None]
    source = max(chosen, key=lambda item: (item.captured_at, _checkpoint_rank(item.checkpoint)))
    views_for_score = 0 if views is None else min(int(views), VIEWS_CAP)
    score = views_for_score / VIEWS_DIVISOR
    if retention is not None:
        score += RETENTION_WEIGHT * float(retention)
    likes = _non_negative_int(views_snapshot.likes) if views_snapshot else None
    comments = _non_negative_int(views_snapshot.comments) if views_snapshot else None
    return VideoPerformance(
        video_id=video.video_id,
        title=normalise_title(video.title),
        published_at=video.published_at,
        views=None if views is None else int(views),
        retention=None if retention is None else float(retention),
        likes=likes,
        comments=comments,
        checkpoint=source.checkpoint,
        score=score,
        captured_at=source.captured_at,
        ctr=None if ctr is None else float(ctr),
        revenue=None if revenue is None else float(revenue),
        ctr_status=(
            ctr_snapshot.ctr_status if ctr_snapshot is not None else "unavailable"
        ),
        revenue_status=(
            revenue_snapshot.revenue_status
            if revenue_snapshot is not None
            else "unavailable"
        ),
    )


def rank(
    performances: Sequence[VideoPerformance],
    *,
    top_count: int = TOP_COUNT,
    bottom_count: int = BOTTOM_COUNT,
) -> Ranking:
    """Trả top/bottom theo điểm; không video nào xuất hiện ở cả hai danh sách."""
    if top_count < 0 or bottom_count < 0:
        raise ValueError("top_count và bottom_count phải >= 0")
    items = [item for item in performances if isinstance(item, VideoPerformance)]
    ordered = sorted(
        items,
        key=lambda item: (-item.score, -(item.views or 0), item.video_id),
    )
    top = tuple(ordered[:top_count])
    top_ids = {item.video_id for item in top}
    rest = [item for item in ordered if item.video_id not in top_ids]
    # ``rest`` đang giảm dần, nên ba phần tử cuối là điểm thấp nhất; đảo lại để
    # danh sách bottom cũng bắt đầu từ video kém nhất.
    bottom = tuple(list(reversed(rest))[:bottom_count])
    return Ranking(top=top, bottom=bottom)


def monetisation_progress(
    snapshots: object,
) -> dict[str, object]:
    """Tiến độ tới ngưỡng YouTube Partner Program (1.000 người đăng ký / 4.000 giờ).

    Nhận một ``ChannelSnapshotRow`` hoặc danh sách snapshot. Mỗi chỉ số lấy snapshot mới
    nhất **có** chỉ số đó, nên một lần đọc kênh rỗng không che số cũ.
    """
    if snapshots is None:
        rows: list[ChannelSnapshotRow] = []
    elif isinstance(snapshots, ChannelSnapshotRow):
        rows = [snapshots]
    else:
        rows = [row for row in snapshots if isinstance(row, ChannelSnapshotRow)]  # type: ignore[union-attr]
    subscribers_row = None
    watch_row = None
    for row in rows:
        if _non_negative_int(row.subscribers) is not None:
            if subscribers_row is None or row.captured_at > subscribers_row.captured_at:
                subscribers_row = row
        if _non_negative_float(row.watch_minutes) is not None:
            if watch_row is None or row.captured_at > watch_row.captured_at:
                watch_row = row
    subscribers = None if subscribers_row is None else _non_negative_int(
        subscribers_row.subscribers
    )
    watch_minutes = None if watch_row is None else _non_negative_float(
        watch_row.watch_minutes
    )
    watch_hours = None if watch_minutes is None else watch_minutes / 60.0
    captured = [
        row.captured_at for row in (subscribers_row, watch_row) if row is not None
    ]
    return {
        "available": subscribers is not None or watch_hours is not None,
        "captured_at": max(captured) if captured else None,
        "subscribers_captured_at": (
            None if subscribers_row is None else subscribers_row.captured_at
        ),
        "watch_captured_at": None if watch_row is None else watch_row.captured_at,
        "subscribers": subscribers,
        "subscribers_goal": MONETISATION_SUBSCRIBERS,
        "subscribers_percent": _percent(subscribers, MONETISATION_SUBSCRIBERS),
        "watch_hours": None if watch_hours is None else round(watch_hours, 1),
        "watch_hours_goal": MONETISATION_WATCH_HOURS,
        "watch_hours_percent": _percent(watch_hours, MONETISATION_WATCH_HOURS),
    }


def normalise_title(title: Optional[str]) -> Optional[str]:
    """Làm phẳng tiêu đề để in an toàn: bỏ xuống dòng/điều khiển, cắt độ dài.

    Tiêu đề do người ngoài đặt là **dữ liệu**; hàm này không diễn giải nội dung, chỉ
    chuẩn hoá khoảng trắng để một tiêu đề nhiều dòng không phá định dạng báo cáo.
    """
    if not isinstance(title, str):
        return None
    cleaned = " ".join("".join(ch if ch.isprintable() else " " for ch in title).split())
    if not cleaned:
        return None
    if len(cleaned) > MAX_TITLE_CHARS:
        cleaned = cleaned[: MAX_TITLE_CHARS - 1].rstrip() + "…"
    return cleaned


def load_weekly_performances(
    store: object,
    now: float,
    *,
    platform: str = ANALYST_PLATFORM_YOUTUBE,
    window_seconds: float = WEEK_SECONDS,
) -> list[VideoPerformance]:
    """Đọc video đăng trong cửa sổ tuần và dựng hiệu suất; sắp xếp ổn định."""
    if isinstance(now, bool) or not isinstance(now, (int, float)):
        raise TypeError("now phải là số epoch giây")
    if window_seconds <= 0:
        raise ValueError("window_seconds phải > 0")
    start = float(now) - float(window_seconds)
    performances: list[VideoPerformance] = []
    for video in store.videos_published_between(platform, start, float(now)):
        perf = performance_for(video, store.list_snapshots(platform, video.video_id))
        if perf is not None:
            performances.append(perf)
    return performances


def _percent(value: Optional[float], goal: int) -> Optional[float]:
    if value is None:
        return None
    return round(min(100.0, max(0.0, value / goal * 100.0)), 1)


def _retention(value: Optional[float]) -> Optional[float]:
    number = _non_negative_float(value)
    if number is None:
        return None
    return min(100.0, number)


def _non_negative_int(value: object) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _non_negative_float(value: object) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    return number
