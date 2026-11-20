"""Chọn video đã đăng và thu số liệu theo checkpoint (T023).

Deterministic, chỉ dùng thư viện chuẩn. Mỗi checkpoint (24 h, 72 h, 7 ngày, 28 ngày sau
``published_at``) được ghi **đúng một lần** vào SQLite; chạy lại sau restart bỏ qua
checkpoint đã hoàn tất và thu bù checkpoint đã quá hạn nhưng chưa ghi. Mỗi video chỉ được
gọi API **một lần mỗi lượt chạy**, dù nhiều checkpoint cùng đến hạn.

Nguồn video: các DB hàng đợi của Ops (cùng định dạng ``OPS_REPORT_QUEUES``). Job phải ở
trạng thái ``sent``, có ``remote_id`` và tài khoản bắt đầu bằng ``youtube`` (ví dụ
``youtube-main``); ``published_at`` lấy từ ``updated_at`` — mốc hàng đợi ghi lúc chuyển
sang ``sent``.

Analytics có độ trễ 24–72 h: checkpoint nhận phản hồi 200 nhưng không có dòng dữ liệu sẽ
được ghi ``pending`` và thử lại ở các lượt sau. Khi đã qua mốc checkpoint kế tiếp mà vẫn
không có dữ liệu, checkpoint được ghi ``no_data`` và không thử lại nữa.

401/quota/429 dừng lượt thu sớm; 5xx/lỗi mạng bỏ checkpoint và thử lại lần sau. Không có
vòng gọi LLM.

Điểm mở rộng nền tảng khác: ``checkpoints_for(platform)``. Meta Insights sẽ dùng đủ bốn
checkpoint; **X chỉ đọc một lần sau 7 ngày** vì mỗi lần đọc đều tính phí (thiết kế mục 8),
nên X chỉ trả về checkpoint ``7d``. PR này chưa gọi Meta/X.
"""
from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Optional

from analyst.metrics import (
    STATUS_PENDING,
    ChannelMetrics,
    MetricsAuthError,
    MetricsQuotaExhausted,
    MetricsRateLimited,
    MetricsTransient,
    VideoMetrics,
)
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

# Hạn chót để chờ Analytics của một checkpoint: mốc checkpoint kế tiếp. Checkpoint cuối
# chờ thêm một chu kỳ 28 ngày trước khi chốt no_data.
CHECKPOINT_DEADLINE_SECONDS: Mapping[str, float] = {
    "24h": 72 * HOUR,
    "72h": 7 * DAY,
    "7d": 28 * DAY,
    "28d": 56 * DAY,
}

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


MAX_TRANSIENT_REASON_CHARS = 160


@dataclass
class CollectionReport:
    """Kết quả một lượt thu; đủ để in tổng kết không chứa bí mật."""

    videos_seen: int = 0
    videos_new: int = 0
    checkpoints_saved: int = 0
    checkpoints_pending: int = 0
    checkpoints_no_data: int = 0
    unavailable: int = 0
    transient_errors: int = 0
    # Lý do lỗi tạm thời đã làm sạch (MetricsTransient), tối đa 3 lý do khác nhau, để
    # log và ``collector_runs.detail`` cho biết vì sao lượt chạy chỉ ``partial``.
    transient_reasons: list[str] = field(default_factory=list)
    skipped_queues: list[str] = field(default_factory=list)
    skipped_videos: int = 0
    stop_reason: str = ""

    @property
    def status(self) -> str:
        """Trạng thái lượt chạy để lưu vào DB và báo trong báo cáo tuần."""
        if self.stop_reason:
            return self.stop_reason
        if self.transient_errors:
            return "partial"
        return "ok"

    def note_transient(self, reason: object) -> None:
        """Đếm một lỗi tạm thời và giữ lý do (đã làm sạch ở metrics), tối đa 3 lý do."""
        self.transient_errors += 1
        text = str(reason).strip()[:MAX_TRANSIENT_REASON_CHARS]
        if text and text not in self.transient_reasons and len(self.transient_reasons) < 3:
            self.transient_reasons.append(text)

    def summary(self) -> str:
        parts = [
            f"{self.videos_seen} video đã đăng",
            f"{self.checkpoints_saved} checkpoint đã lưu",
            f"{self.checkpoints_pending} checkpoint đang chờ dữ liệu",
        ]
        if self.checkpoints_no_data:
            parts.append(f"{self.checkpoints_no_data} checkpoint không có dữ liệu")
        if self.unavailable:
            parts.append(f"{self.unavailable} checkpoint không có quyền số liệu")
        if self.transient_errors:
            parts.append(f"{self.transient_errors} lỗi tạm thời (thử lại sau)")
        if self.transient_reasons:
            parts.append("lý do: " + "; ".join(self.transient_reasons))
        if self.skipped_videos:
            parts.append(f"{self.skipped_videos} video bị bỏ qua")
        if self.skipped_queues:
            parts.append(f"{len(self.skipped_queues)} DB hàng đợi không đọc được")
        if self.stop_reason == "token_expired":
            parts.append("token YouTube hết hạn, cần cấp lại")
        elif self.stop_reason == "quota":
            parts.append("hết hạn mức API, dừng lượt này")
        return ", ".join(parts)


def checkpoints_for(platform: str) -> tuple[str, ...]:
    """Checkpoint áp dụng cho một nền tảng; nền tảng lạ thì không thu."""
    return PLATFORM_CHECKPOINTS.get(platform, ())


def checkpoint_seconds(name: str) -> float:
    for candidate, seconds in CHECKPOINTS:
        if candidate == name:
            return seconds
    raise ValueError(f"checkpoint không hỗ trợ: {name!r}")


def checkpoint_deadline(published_at: float, checkpoint: str) -> float:
    """Mốc cuối để chờ Analytics trước khi chốt ``no_data``."""
    if checkpoint not in CHECKPOINT_DEADLINE_SECONDS:
        raise ValueError(f"checkpoint không hỗ trợ: {checkpoint!r}")
    return float(published_at) + CHECKPOINT_DEADLINE_SECONDS[checkpoint]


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


def read_captured_checkpoints(
    db_path: str, platform: str, video_id: str
) -> set[str]:
    """Đọc checkpoint đã có trong DB ở chế độ chỉ đọc; không tạo/không sửa tệp.

    Dùng cho ``collect --dry-run``. DB hoặc bảng chưa có thì trả tập rỗng.
    """
    if not isinstance(db_path, str) or not db_path.strip() or not os.path.exists(db_path):
        return set()
    try:
        conn = sqlite3.connect(
            f"file:{_uri_path(db_path)}?mode=ro", uri=True, timeout=5.0
        )
    except sqlite3.Error:
        return set()
    try:
        rows = conn.execute(
            "SELECT checkpoint FROM snapshots WHERE platform = ? AND video_id = ?",
            (platform, video_id),
        ).fetchall()
    except sqlite3.Error:
        return set()
    finally:
        conn.close()
    return {str(row[0]) for row in rows}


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
    """Thu mọi checkpoint đã đến hạn hoặc đang chờ dữ liệu; idempotent.

    Một lời gọi ``fetch_video`` cho mỗi video đã đăng trong lượt, dùng chung cho mọi
    checkpoint của video đó. 401/quota/429 đặt ``stop_reason`` và dừng ngay; lỗi tạm thời
    khác bỏ qua video đó để lần chạy sau thử lại.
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

        pending = store.pending_snapshots(video.platform, video.video_id)
        # Checkpoint pending đã quá hạn chờ: chốt no_data, không gọi API nữa.
        for checkpoint in list(pending):
            if now_value >= checkpoint_deadline(video.published_at, checkpoint):
                if store.mark_snapshot_no_data(
                    video.platform, video.video_id, checkpoint
                ):
                    result.checkpoints_no_data += 1
                pending.pop(checkpoint, None)

        captured = store.captured_checkpoints(video.platform, video.video_id)
        due = due_checkpoints(video.published_at, now_value, captured, video.platform)
        retry = [
            checkpoint
            for checkpoint in pending
            if checkpoint in checkpoints_for(video.platform)
        ]
        targets = list(dict.fromkeys(due + retry))
        if not targets:
            continue

        try:
            metrics = fetch_video(video.video_id, video.published_at, now_value)
        except (MetricsAuthError, MetricsQuotaExhausted, MetricsRateLimited) as exc:
            result.transient_errors += 1
            result.stop_reason = (
                "token_expired" if isinstance(exc, MetricsAuthError) else "quota"
            )
            break
        except MetricsTransient as exc:
            result.note_transient(exc)
            continue
        if not isinstance(metrics, VideoMetrics):
            result.note_transient("kết quả số liệu không hợp lệ")
            continue

        if metrics.title:
            current = store.get_video(video.platform, video.video_id)
            if current is None or not current.title:
                store.set_title(video.platform, video.video_id, metrics.title)

        is_pending = _checkpoint_pending(metrics)
        for checkpoint in targets:
            values = {
                "views": metrics.views,
                "likes": metrics.likes,
                "comments": metrics.comments,
                "minutes_watched": metrics.minutes_watched,
                "avg_view_duration": metrics.average_view_duration,
                "avg_view_percentage": metrics.average_view_percentage,
                "subscribers_gained": metrics.subscribers_gained,
                "ctr": metrics.ctr,
                "revenue": metrics.revenue,
                "statistics_status": metrics.statistics_status,
                "analytics_status": metrics.analytics_status,
                "ctr_status": metrics.ctr_status,
                "revenue_status": metrics.revenue_status,
                "statistics_reason": metrics.statistics_reason,
                "analytics_reason": metrics.analytics_reason,
            }
            if checkpoint in pending:
                store.update_snapshot(
                    video.platform,
                    video.video_id,
                    checkpoint,
                    now_value,
                    **values,
                )
            else:
                store.save_snapshot(
                    video.platform,
                    video.video_id,
                    checkpoint,
                    now_value,
                    **values,
                )
            if is_pending:
                result.checkpoints_pending += 1
            else:
                result.checkpoints_saved += 1
            if (
                metrics.statistics_status != "ok"
                or metrics.analytics_status != "ok"
            ):
                result.unavailable += 1
    return result


def collect_channel(
    store: AnalystStore, fetch_channel: FetchChannel, now: float
) -> Optional[ChannelMetrics]:
    """Ghi snapshot kênh nếu API trả ít nhất một số.

    Lỗi tạm thời thường trả ``None``; 401/quota/429 được ném lên để nơi gọi dừng lượt và
    ghi trạng thái ``token_expired``/``quota`` cho báo cáo tuần.
    """
    if not callable(fetch_channel):
        raise TypeError("fetch_channel phải là hàm gọi được")
    try:
        metrics = fetch_channel(float(now))
    except (MetricsAuthError, MetricsQuotaExhausted, MetricsRateLimited):
        raise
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


def _checkpoint_pending(metrics: VideoMetrics) -> bool:
    # Chỉ Analytics lõi quyết định checkpoint hoàn tất; CTR/doanh thu là chỉ số phụ.
    return metrics.analytics_status == STATUS_PENDING


def _uri_path(path: str) -> str:
    """URI an toàn cho sqlite3; đường dẫn tuyệt đối giữ nguyên dấu ``/``."""
    from urllib.parse import quote

    return quote(path, safe="/:")
