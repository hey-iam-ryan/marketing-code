"""Chọn video đã đăng và thu số liệu theo checkpoint (T023).

Deterministic, chỉ dùng thư viện chuẩn. Mỗi checkpoint (24 h, 72 h, 7 ngày, 28 ngày sau
``published_at``) được ghi **đúng một lần** vào SQLite; chạy lại sau restart bỏ qua
checkpoint đã có và thu bù checkpoint đã quá hạn nhưng chưa ghi. Không có vòng gọi LLM.

Nguồn video: các DB hàng đợi của Ops (cùng định dạng ``OPS_REPORT_QUEUES``). Job phải ở
trạng thái ``sent``, có ``remote_id`` và tài khoản bắt đầu bằng ``youtube`` (ví dụ
``youtube-main``); ``published_at`` lấy từ ``updated_at`` — mốc hàng đợi ghi lúc chuyển
sang ``sent``.

Điểm mở rộng nền tảng khác: ``checkpoints_for(platform)``. Meta Insights sẽ dùng đủ bốn
checkpoint; **X chỉ đọc một lần sau 7 ngày** vì mỗi lần đọc đều tính phí (thiết kế mục 8),
nên X chỉ trả về checkpoint ``7d``. PR này chưa gọi Meta/X.
"""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Optional

from analyst.metrics import ChannelMetrics, MetricsTransient, VideoMetrics
from analyst.store import ANALYST_PLATFORM_YOUTUBE, AnalystStore

HOUR = 3_600.0
DAY = 86_400.0

CHECKPOINTS: tuple[tuple[str, float], ...] = (
    ("24h", 24 * HOUR),
    ("72h", 72 * HOUR),
    ("7d", 7 * DAY),
    ("28d", 28 * DAY),
)
CHECKPOINT_NAMES = tuple(name for name, _ in CHECKPOINTS)

# Điểm mở rộng: X đọc một lần sau 7 ngày; Meta dùng đủ bốn mốc.
PLATFORM_CHECKPOINTS: Mapping[str, tuple[str, ...]] = {
    ANALYST_PLATFORM_YOUTUBE: CHECKPOINT_NAMES,
    "x": ("7d",),
    "meta": CHECKPOINT_NAMES,
}

_SAFE_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

FetchVideo = Callable[[str, float, float], VideoMetrics]
FetchChannel = Callable[[float], ChannelMetrics]


@dataclass(frozen=True)
class PublishedVideo:
    """Một video đã đăng lấy từ hàng đợi Ops."""

    platform: str
    video_id: str
    account: str
    content_id: str
    published_at: float


@dataclass
class CollectionReport:
    """Kết quả một lượt thu; đủ để in tổng kết không chứa bí mật."""

    videos_seen: int = 0
    videos_new: int = 0
    checkpoints_saved: int = 0
    checkpoints_pending: int = 0
    unavailable: int = 0
    transient_errors: int = 0
    skipped_queues: list[str] = field(default_factory=list)
    skipped_videos: int = 0

    def summary(self) -> str:
        parts = [
            f"{self.videos_seen} video đã đăng",
            f"{self.checkpoints_saved} checkpoint đã lưu",
            f"{self.checkpoints_pending} checkpoint còn chờ",
        ]
        if self.unavailable:
            parts.append(f"{self.unavailable} checkpoint không có quyền số liệu")
        if self.transient_errors:
            parts.append(f"{self.transient_errors} lỗi tạm thời (thử lại sau)")
        if self.skipped_videos:
            parts.append(f"{self.skipped_videos} video bị bỏ qua")
        if self.skipped_queues:
            parts.append(f"{len(self.skipped_queues)} DB hàng đợi không đọc được")
        return ", ".join(parts)


def checkpoints_for(platform: str) -> tuple[str, ...]:
    """Checkpoint áp dụng cho một nền tảng; nền tảng lạ thì không thu."""
    return PLATFORM_CHECKPOINTS.get(platform, ())


def checkpoint_seconds(name: str) -> float:
    for candidate, seconds in CHECKPOINTS:
        if candidate == name:
            return seconds
    raise ValueError(f"checkpoint không hỗ trợ: {name!r}")


def platform_of_account(account: str) -> Optional[str]:
    """Nền tảng của một tài khoản Ops: ``youtube-main`` -> ``youtube``.

    Quy ước tài khoản của Publisher dùng tiền tố nền tảng; đây là điểm mở rộng duy nhất
    để thêm Meta/X khi có client số liệu.
    """
    if not isinstance(account, str) or not account.strip():
        return None
    prefix = account.strip().split("-", 1)[0].strip().casefold()
    if prefix == ANALYST_PLATFORM_YOUTUBE:
        return ANALYST_PLATFORM_YOUTUBE
    if prefix in ("meta", "facebook", "fb", "instagram", "threads"):
        return "meta"
    if prefix == "x":
        return "x"
    return None


def load_published_videos(
    queues: Mapping[str, str],
    *,
    platform: str = ANALYST_PLATFORM_YOUTUBE,
    report: Optional[CollectionReport] = None,
) -> list[PublishedVideo]:
    """Đọc job ``sent`` từ các DB hàng đợi; bỏ qua DB không tồn tại/không đọc được.

    Không tạo DB mới: mở bằng chế độ chỉ đọc. Trùng ``video_id`` giữa nhiều DB được gộp,
    giữ mốc đăng sớm nhất.
    """
    found: dict[str, PublishedVideo] = {}
    for queue_name, path in sorted(queues.items()):
        if not isinstance(path, str) or not path.strip() or path == ":memory:":
            if report is not None:
                report.skipped_queues.append(queue_name)
            continue
        try:
            conn = sqlite3.connect(
                f"file:{_uri_path(path)}?mode=ro", uri=True, timeout=5.0
            )
        except sqlite3.Error:
            if report is not None:
                report.skipped_queues.append(queue_name)
            continue
        try:
            try:
                rows = conn.execute(
                    "SELECT content_id, account, remote_id, updated_at FROM jobs"
                    " WHERE state = 'sent' AND remote_id IS NOT NULL"
                    " AND trim(remote_id) != '' ORDER BY updated_at, content_id, account"
                ).fetchall()
            except sqlite3.Error:
                if report is not None:
                    report.skipped_queues.append(queue_name)
                continue
        finally:
            conn.close()

        for content_id, account, remote_id, updated_at in rows:
            if not isinstance(account, str) or platform_of_account(account) != platform:
                continue
            video_id = remote_id.strip() if isinstance(remote_id, str) else ""
            if not _SAFE_VIDEO_ID.fullmatch(video_id):
                if report is not None:
                    report.skipped_videos += 1
                continue
            published_at = float(updated_at) if isinstance(updated_at, (int, float)) else 0.0
            if published_at <= 0:
                if report is not None:
                    report.skipped_videos += 1
                continue
            existing = found.get(video_id)
            candidate = PublishedVideo(
                platform=platform,
                video_id=video_id,
                account=account.strip(),
                content_id=str(content_id),
                published_at=published_at,
            )
            if existing is None or candidate.published_at < existing.published_at:
                found[video_id] = candidate
    return [found[key] for key in sorted(found, key=lambda item: (found[item].published_at, item))]


def due_checkpoints(
    published_at: float,
    now: float,
    captured: Sequence[str] = (),
    platform: str = ANALYST_PLATFORM_YOUTUBE,
) -> list[str]:
    """Checkpoint đã quá hạn và chưa có snapshot, theo thứ tự thời gian."""
    if isinstance(published_at, bool) or not isinstance(published_at, (int, float)):
        raise TypeError("published_at phải là số epoch giây")
    if isinstance(now, bool) or not isinstance(now, (int, float)):
        raise TypeError("now phải là số epoch giây")
    done = set(captured)
    allowed = set(checkpoints_for(platform))
    due: list[str] = []
    for name, seconds in CHECKPOINTS:
        if name not in allowed or name in done:
            continue
        if float(published_at) + seconds <= float(now):
            due.append(name)
    return due


def collect_due(
    store: AnalystStore,
    videos: Sequence[PublishedVideo],
    fetch_video: FetchVideo,
    now: float,
    *,
    report: Optional[CollectionReport] = None,
) -> CollectionReport:
    """Thu mọi checkpoint đã đến hạn nhưng chưa ghi; idempotent và chạy lại được.

    Lỗi tạm thời của một video không dừng các video khác và không ghi checkpoint, nên lần
    chạy sau sẽ thử lại đúng checkpoint đó.
    """
    if not isinstance(store, AnalystStore):
        raise TypeError("store phải là AnalystStore")
    if not callable(fetch_video):
        raise TypeError("fetch_video phải là hàm gọi được")
    result = report if report is not None else CollectionReport()
    now_value = float(now)

    for video in videos:
        if not isinstance(video, PublishedVideo):
            raise TypeError("phần tử của videos phải là PublishedVideo")
        if video.platform not in PLATFORM_CHECKPOINTS:
            result.skipped_videos += 1
            continue
        result.videos_seen += 1
        existed = store.get_video(video.platform, video.video_id) is not None
        store.upsert_video(
            video.platform,
            video.video_id,
            video.account,
            video.published_at,
        )
        if not existed:
            result.videos_new += 1
        captured = store.captured_checkpoints(video.platform, video.video_id)
        due = due_checkpoints(video.published_at, now_value, captured, video.platform)
        for checkpoint in due:
            try:
                metrics = fetch_video(video.video_id, video.published_at, now_value)
            except MetricsTransient:
                result.transient_errors += 1
                continue
            if not isinstance(metrics, VideoMetrics):
                result.transient_errors += 1
                continue
            saved = store.save_snapshot(
                video.platform,
                video.video_id,
                checkpoint,
                now_value,
                views=metrics.views,
                likes=metrics.likes,
                comments=metrics.comments,
                minutes_watched=metrics.minutes_watched,
                avg_view_duration=metrics.average_view_duration,
                avg_view_percentage=metrics.average_view_percentage,
                subscribers_gained=metrics.subscribers_gained,
                statistics_status=metrics.statistics_status,
                analytics_status=metrics.analytics_status,
            )
            if saved:
                result.checkpoints_saved += 1
            else:
                result.checkpoints_pending += 1
            if (
                metrics.statistics_status != "ok"
                or metrics.analytics_status != "ok"
            ):
                result.unavailable += 1
            if metrics.title:
                current = store.get_video(video.platform, video.video_id)
                if current is None or not current.title:
                    store.set_title(video.platform, video.video_id, metrics.title)
    return result


def collect_channel(
    store: AnalystStore, fetch_channel: FetchChannel, now: float
) -> Optional[ChannelMetrics]:
    """Ghi snapshot kênh nếu API trả ít nhất một số; lỗi tạm thời trả ``None``."""
    if not callable(fetch_channel):
        raise TypeError("fetch_channel phải là hàm gọi được")
    try:
        metrics = fetch_channel(float(now))
    except MetricsTransient:
        return None
    if not isinstance(metrics, ChannelMetrics) or not metrics.usable:
        return None
    store.save_channel_snapshot(
        float(now),
        subscribers=metrics.subscribers,
        watch_minutes=metrics.watch_minutes,
        statistics_status=metrics.statistics_status,
        analytics_status=metrics.analytics_status,
    )
    return metrics


def _uri_path(path: str) -> str:
    """URI an toàn cho sqlite3; đường dẫn tuyệt đối giữ nguyên dấu ``/``."""
    from urllib.parse import quote

    return quote(path, safe="/:")
