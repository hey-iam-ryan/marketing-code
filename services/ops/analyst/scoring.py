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

from analyst.store import (
    ANALYST_PLATFORM_YOUTUBE,
    ChannelSnapshotRow,
    SnapshotRow,
    VideoRow,
    snapshots_by_checkpoint,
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
        }


@dataclass(frozen=True)
class Ranking:
    """Top và bottom không trùng nhau."""

    top: tuple[VideoPerformance, ...]
    bottom: tuple[VideoPerformance, ...]


def choose_snapshot(
    snapshots: Sequence[SnapshotRow],
    preferred: str = PREFERRED_CHECKPOINT,
) -> Optional[SnapshotRow]:
    """Chọn snapshot ưu tiên (mặc định ``72h``), nếu thiếu thì bản mới nhất."""
    by_checkpoint = snapshots_by_checkpoint(snapshots)
    chosen = by_checkpoint.get(preferred)
    if chosen is not None:
        return chosen
    if not snapshots:
        return None
    return max(snapshots, key=lambda item: (item.captured_at, item.checkpoint))


def performance_for(
    video: VideoRow, snapshots: Sequence[SnapshotRow]
) -> Optional[VideoPerformance]:
    """Dựng ``VideoPerformance``; ``None`` khi video không có số liệu số nào."""
    snapshot = choose_snapshot(snapshots)
    if snapshot is None:
        return None
    views = _non_negative_int(snapshot.views)
    retention = _retention(snapshot.avg_view_percentage)
    if views is None and retention is None:
        return None
    views_for_score = 0 if views is None else min(views, VIEWS_CAP)
    score = views_for_score / VIEWS_DIVISOR
    if retention is not None:
        score += RETENTION_WEIGHT * retention
    return VideoPerformance(
        video_id=video.video_id,
        title=normalise_title(video.title),
        published_at=video.published_at,
        views=views,
        retention=retention,
        likes=_non_negative_int(snapshot.likes),
        comments=_non_negative_int(snapshot.comments),
        checkpoint=snapshot.checkpoint,
        score=score,
        captured_at=snapshot.captured_at,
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
    snapshot: Optional[ChannelSnapshotRow],
) -> dict[str, object]:
    """Tiến độ tới ngưỡng YouTube Partner Program (1.000 người đăng ký / 4.000 giờ)."""
    subscribers = None if snapshot is None else _non_negative_int(snapshot.subscribers)
    watch_minutes = None if snapshot is None else _non_negative_float(snapshot.watch_minutes)
    watch_hours = None if watch_minutes is None else watch_minutes / 60.0
    return {
        "available": subscribers is not None or watch_hours is not None,
        "captured_at": None if snapshot is None else snapshot.captured_at,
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
