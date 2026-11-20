"""Kho snapshot SQLite của Analyst.

Chỉ dùng thư viện chuẩn. Không đọc bí mật, không gọi mạng. Mọi thao tác ghi đều idempotent
theo khóa chính để chạy lại sau restart không tạo bản trùng và không đếm hai lần.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

ANALYST_PLATFORM_YOUTUBE = "youtube"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    platform     TEXT NOT NULL,
    video_id     TEXT NOT NULL,
    account      TEXT NOT NULL,
    title        TEXT,
    published_at REAL NOT NULL,
    PRIMARY KEY (platform, video_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS snapshots (
    platform              TEXT NOT NULL,
    video_id              TEXT NOT NULL,
    checkpoint            TEXT NOT NULL,
    captured_at           REAL NOT NULL,
    views                 INTEGER,
    likes                 INTEGER,
    comments              INTEGER,
    minutes_watched       REAL,
    avg_view_duration     REAL,
    avg_view_percentage   REAL,
    subscribers_gained    INTEGER,
    ctr                   REAL,
    revenue               REAL,
    statistics_status     TEXT NOT NULL,
    analytics_status      TEXT NOT NULL,
    ctr_status            TEXT NOT NULL DEFAULT 'unavailable',
    revenue_status        TEXT NOT NULL DEFAULT 'unavailable',
    statistics_reason     TEXT,
    analytics_reason      TEXT,
    PRIMARY KEY (platform, video_id, checkpoint)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS channel_snapshots (
    captured_at     REAL PRIMARY KEY,
    subscribers     INTEGER,
    watch_minutes   REAL,
    statistics_status TEXT NOT NULL,
    analytics_status  TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS proposal_runs (
    week_start REAL PRIMARY KEY,
    payload    TEXT NOT NULL,
    created_at REAL NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS collector_runs (
    ran_at REAL PRIMARY KEY,
    status TEXT NOT NULL,
    detail TEXT
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS learning_trials (
    week_start     REAL PRIMARY KEY,
    evaluate_after REAL NOT NULL,
    payload        TEXT NOT NULL,
    created_at     REAL NOT NULL
) WITHOUT ROWID;
"""


@dataclass(frozen=True)
class VideoRow:
    platform: str
    video_id: str
    account: str
    title: Optional[str]
    published_at: float


@dataclass(frozen=True)
class SnapshotRow:
    platform: str
    video_id: str
    checkpoint: str
    captured_at: float
    views: Optional[int]
    likes: Optional[int]
    comments: Optional[int]
    minutes_watched: Optional[float]
    avg_view_duration: Optional[float]
    avg_view_percentage: Optional[float]
    subscribers_gained: Optional[int]
    statistics_status: str
    analytics_status: str
    ctr: Optional[float] = None
    revenue: Optional[float] = None
    ctr_status: str = "unavailable"
    revenue_status: str = "unavailable"
    statistics_reason: Optional[str] = None
    analytics_reason: Optional[str] = None


@dataclass(frozen=True)
class ChannelSnapshotRow:
    captured_at: float
    subscribers: Optional[int]
    watch_minutes: Optional[float]
    statistics_status: str
    analytics_status: str


class AnalystStore:
    """SQLite nhỏ (mặc định ``/data/analyst.db``) cho video, snapshot và đề xuất."""

    def __init__(self, db_path: str) -> None:
        if not isinstance(db_path, str) or not db_path.strip():
            raise ValueError("db_path phải là chuỗi không rỗng")
        self._path = db_path
        self._conn = sqlite3.connect(db_path, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout = 5000")
        try:
            self._conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            pass
        self._conn.executescript(_SCHEMA)
        _migrate_snapshots(self._conn)

    def __repr__(self) -> str:
        return f"AnalystStore(path={self._path!r})"

    # ------------------------------------------------------------------ video

    def upsert_video(
        self,
        platform: str,
        video_id: str,
        account: str,
        published_at: float,
        title: Optional[str] = None,
    ) -> bool:
        """Ghi ``videos``; trả ``True`` khi có thay đổi, bỏ qua hàng không đổi."""
        _require_text("platform", platform)
        _require_text("video_id", video_id)
        _require_text("account", account)
        published = _require_number("published_at", published_at)
        if title is not None and not isinstance(title, str):
            raise TypeError("title phải là chuỗi hoặc None")
        cursor = self._conn.execute(
            "INSERT INTO videos (platform, video_id, account, title, published_at)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(platform, video_id) DO UPDATE SET"
            " account = excluded.account,"
            " title = COALESCE(excluded.title, videos.title),"
            " published_at = videos.published_at"
            " WHERE videos.account != excluded.account"
            " OR (excluded.title IS NOT NULL"
            " AND COALESCE(videos.title, '') != excluded.title)",
            (platform, video_id, account, title if title else None, published),
        )
        return cursor.rowcount == 1

    def set_title(self, platform: str, video_id: str, title: str) -> None:
        _require_text("title", title)
        self._conn.execute(
            "UPDATE videos SET title = ? WHERE platform = ? AND video_id = ?",
            (title, platform, video_id),
        )

    def get_video(self, platform: str, video_id: str) -> Optional[VideoRow]:
        row = self._conn.execute(
            "SELECT * FROM videos WHERE platform = ? AND video_id = ?",
            (platform, video_id),
        ).fetchone()
        return None if row is None else _video(row)

    def list_videos(self, platform: str) -> list[VideoRow]:
        rows = self._conn.execute(
            "SELECT * FROM videos WHERE platform = ? ORDER BY published_at, video_id",
            (platform,),
        ).fetchall()
        return [_video(row) for row in rows]

    def videos_published_between(
        self, platform: str, start: float, end: float
    ) -> list[VideoRow]:
        rows = self._conn.execute(
            "SELECT * FROM videos WHERE platform = ? AND published_at >= ?"
            " AND published_at <= ? ORDER BY published_at, video_id",
            (platform, _require_number("start", start), _require_number("end", end)),
        ).fetchall()
        return [_video(row) for row in rows]

    # ------------------------------------------------------------------ snapshot

    def has_snapshot(self, platform: str, video_id: str, checkpoint: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM snapshots WHERE platform = ? AND video_id = ?"
            " AND checkpoint = ?",
            (platform, video_id, checkpoint),
        ).fetchone()
        return row is not None

    def captured_checkpoints(self, platform: str, video_id: str) -> set[str]:
        rows = self._conn.execute(
            "SELECT checkpoint FROM snapshots WHERE platform = ? AND video_id = ?",
            (platform, video_id),
        ).fetchall()
        return {str(row[0]) for row in rows}

    def save_snapshot(
        self,
        platform: str,
        video_id: str,
        checkpoint: str,
        captured_at: float,
        *,
        views: Optional[int] = None,
        likes: Optional[int] = None,
        comments: Optional[int] = None,
        minutes_watched: Optional[float] = None,
        avg_view_duration: Optional[float] = None,
        avg_view_percentage: Optional[float] = None,
        subscribers_gained: Optional[int] = None,
        ctr: Optional[float] = None,
        revenue: Optional[float] = None,
        statistics_status: str = "ok",
        analytics_status: str = "ok",
        ctr_status: str = "unavailable",
        revenue_status: str = "unavailable",
        statistics_reason: Optional[str] = None,
        analytics_reason: Optional[str] = None,
    ) -> bool:
        """Ghi snapshot nếu chưa có; trả ``True`` khi ghi mới (idempotent)."""
        _require_text("platform", platform)
        _require_text("video_id", video_id)
        _require_text("checkpoint", checkpoint)
        _require_text("statistics_status", statistics_status)
        _require_text("analytics_status", analytics_status)
        _require_text("ctr_status", ctr_status)
        _require_text("revenue_status", revenue_status)
        cursor = self._conn.execute(
            "INSERT INTO snapshots (platform, video_id, checkpoint, captured_at, views,"
            " likes, comments, minutes_watched, avg_view_duration,"
            " avg_view_percentage, subscribers_gained, ctr, revenue,"
            " statistics_status, analytics_status, ctr_status, revenue_status,"
            " statistics_reason, analytics_reason)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(platform, video_id, checkpoint) DO NOTHING",
            (
                platform,
                video_id,
                checkpoint,
                _require_number("captured_at", captured_at),
                _optional_int(views),
                _optional_int(likes),
                _optional_int(comments),
                _optional_number(minutes_watched),
                _optional_number(avg_view_duration),
                _optional_number(avg_view_percentage),
                _optional_int(subscribers_gained),
                _optional_number(ctr),
                _optional_number(revenue),
                statistics_status,
                analytics_status,
                ctr_status,
                revenue_status,
                _optional_reason(statistics_reason),
                _optional_reason(analytics_reason),
            ),
        )
        return cursor.rowcount == 1

    def update_snapshot(
        self,
        platform: str,
        video_id: str,
        checkpoint: str,
        captured_at: float,
        *,
        views: Optional[int] = None,
        likes: Optional[int] = None,
        comments: Optional[int] = None,
        minutes_watched: Optional[float] = None,
        avg_view_duration: Optional[float] = None,
        avg_view_percentage: Optional[float] = None,
        subscribers_gained: Optional[int] = None,
        ctr: Optional[float] = None,
        revenue: Optional[float] = None,
        statistics_status: str = "ok",
        analytics_status: str = "ok",
        ctr_status: str = "unavailable",
        revenue_status: str = "unavailable",
        statistics_reason: Optional[str] = None,
        analytics_reason: Optional[str] = None,
    ) -> bool:
        """Cập nhật snapshot đang ``pending`` (retry Analytics); không tạo hàng mới."""
        _require_text("platform", platform)
        _require_text("video_id", video_id)
        _require_text("checkpoint", checkpoint)
        cursor = self._conn.execute(
            "UPDATE snapshots SET captured_at = ?, views = ?, likes = ?, comments = ?,"
            " minutes_watched = ?, avg_view_duration = ?, avg_view_percentage = ?,"
            " subscribers_gained = ?, ctr = ?, revenue = ?, statistics_status = ?,"
            " analytics_status = ?, ctr_status = ?, revenue_status = ?,"
            " statistics_reason = ?, analytics_reason = ?"
            " WHERE platform = ? AND video_id = ? AND checkpoint = ?"
            " AND (analytics_status = 'pending' OR ctr_status = 'pending'"
            " OR revenue_status = 'pending')",
            (
                _require_number("captured_at", captured_at),
                _optional_int(views),
                _optional_int(likes),
                _optional_int(comments),
                _optional_number(minutes_watched),
                _optional_number(avg_view_duration),
                _optional_number(avg_view_percentage),
                _optional_int(subscribers_gained),
                _optional_number(ctr),
                _optional_number(revenue),
                statistics_status,
                analytics_status,
                ctr_status,
                revenue_status,
                _optional_reason(statistics_reason),
                _optional_reason(analytics_reason),
                platform,
                video_id,
                checkpoint,
            ),
        )
        return cursor.rowcount == 1

    def mark_snapshot_no_data(
        self, platform: str, video_id: str, checkpoint: str
    ) -> bool:
        """Chốt checkpoint ``pending`` thành ``no_data`` khi đã hết hạn chờ Analytics."""
        cursor = self._conn.execute(
            "UPDATE snapshots SET analytics_status = CASE"
            " WHEN analytics_status = 'pending' THEN 'no_data' ELSE analytics_status END,"
            " ctr_status = CASE WHEN ctr_status = 'pending' THEN 'no_data'"
            " ELSE ctr_status END,"
            " revenue_status = CASE WHEN revenue_status = 'pending' THEN 'no_data'"
            " ELSE revenue_status END"
            " WHERE platform = ? AND video_id = ? AND checkpoint = ?"
            " AND (analytics_status = 'pending' OR ctr_status = 'pending'"
            " OR revenue_status = 'pending')",
            (platform, video_id, checkpoint),
        )
        return cursor.rowcount == 1

    def pending_snapshots(
        self, platform: str, video_id: str
    ) -> dict[str, SnapshotRow]:
        """Các checkpoint đang chờ Analytics (chưa được coi là hoàn tất)."""
        rows = self._conn.execute(
            "SELECT * FROM snapshots WHERE platform = ? AND video_id = ?"
            " AND (analytics_status = 'pending' OR ctr_status = 'pending'"
            " OR revenue_status = 'pending') ORDER BY checkpoint",
            (platform, video_id),
        ).fetchall()
        return {str(row["checkpoint"]): _snapshot(row) for row in rows}

    def list_snapshots(self, platform: str, video_id: str) -> list[SnapshotRow]:
        rows = self._conn.execute(
            "SELECT * FROM snapshots WHERE platform = ? AND video_id = ?"
            " ORDER BY captured_at, checkpoint",
            (platform, video_id),
        ).fetchall()
        return [_snapshot(row) for row in rows]

    # ------------------------------------------------------------------ kênh

    def save_channel_snapshot(
        self,
        captured_at: float,
        *,
        subscribers: Optional[int] = None,
        watch_minutes: Optional[float] = None,
        statistics_status: str = "ok",
        analytics_status: str = "ok",
    ) -> bool:
        cursor = self._conn.execute(
            "INSERT INTO channel_snapshots (captured_at, subscribers, watch_minutes,"
            " statistics_status, analytics_status) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(captured_at) DO NOTHING",
            (
                _require_number("captured_at", captured_at),
                _optional_int(subscribers),
                _optional_number(watch_minutes),
                statistics_status,
                analytics_status,
            ),
        )
        return cursor.rowcount == 1

    def latest_channel_snapshot(self) -> Optional[ChannelSnapshotRow]:
        """Snapshot kênh mới nhất **có ít nhất một số**, bỏ qua lần đọc rỗng."""
        row = self._conn.execute(
            "SELECT * FROM channel_snapshots"
            " WHERE subscribers IS NOT NULL OR watch_minutes IS NOT NULL"
            " ORDER BY captured_at DESC LIMIT 1"
        ).fetchone()
        return None if row is None else _channel_snapshot(row)

    def list_channel_snapshots(self, limit: int = 400) -> list[ChannelSnapshotRow]:
        """Các snapshot kênh mới nhất trước; dùng để chọn mốc có số cho từng chỉ số."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit phải là số nguyên > 0")
        rows = self._conn.execute(
            "SELECT * FROM channel_snapshots ORDER BY captured_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [_channel_snapshot(row) for row in rows]

    # ------------------------------------------------------------------ đề xuất

    def get_proposal_run(self, week_start: float) -> Optional[Mapping[str, Any]]:
        row = self._conn.execute(
            "SELECT payload FROM proposal_runs WHERE week_start = ?",
            (_require_number("week_start", week_start),),
        ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row["payload"])
        except (TypeError, ValueError):
            return None
        return payload if isinstance(payload, Mapping) else None

    def save_proposal_run(
        self, week_start: float, payload: Mapping[str, Any], created_at: float
    ) -> bool:
        """Ghi payload tuần nếu chưa có; trả ``True`` khi ghi mới."""
        if not isinstance(payload, Mapping):
            raise TypeError("payload phải là mapping")
        cursor = self._conn.execute(
            "INSERT INTO proposal_runs (week_start, payload, created_at)"
            " VALUES (?, ?, ?) ON CONFLICT(week_start) DO NOTHING",
            (
                _require_number("week_start", week_start),
                json.dumps(dict(payload), ensure_ascii=False, sort_keys=True),
                _require_number("created_at", created_at),
            ),
        )
        return cursor.rowcount == 1

    # ------------------------------------------------------------------ lượt thu

    def save_collector_run(self, ran_at: float, status: str, detail: str = "") -> bool:
        _require_text("status", status)
        cursor = self._conn.execute(
            "INSERT INTO collector_runs (ran_at, status, detail) VALUES (?, ?, ?)"
            " ON CONFLICT(ran_at) DO NOTHING",
            (_require_number("ran_at", ran_at), status, detail[:500]),
        )
        return cursor.rowcount == 1

    def latest_collector_run(self) -> Optional[dict[str, object]]:
        row = self._conn.execute(
            "SELECT * FROM collector_runs ORDER BY ran_at DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        return {
            "ran_at": float(row["ran_at"]),
            "status": str(row["status"]),
            "detail": row["detail"] if isinstance(row["detail"], str) else "",
        }

    # ------------------------------------------------------------------ thử nghiệm

    def save_learning_trial(
        self,
        week_start: float,
        evaluate_after: float,
        payload: Mapping[str, Any],
        created_at: float,
    ) -> bool:
        """Lưu thay đổi đang thử; khóa theo tuần và không ghi đè bản đã có."""
        if not isinstance(payload, Mapping):
            raise TypeError("payload phải là mapping")
        cursor = self._conn.execute(
            "INSERT INTO learning_trials (week_start, evaluate_after, payload, created_at)"
            " VALUES (?, ?, ?, ?) ON CONFLICT(week_start) DO NOTHING",
            (
                _require_number("week_start", week_start),
                _require_number("evaluate_after", evaluate_after),
                json.dumps(dict(payload), ensure_ascii=False, sort_keys=True),
                _require_number("created_at", created_at),
            ),
        )
        return cursor.rowcount == 1

    def active_learning_trial(self, week_start: float) -> Optional[dict[str, object]]:
        """Thay đổi đang thử còn hiệu lực cho tuần ``week_start``.

        ``evaluate_after`` là tuần đánh giá; thay đổi vẫn đang thử trong chính tuần đó
        và chỉ hết hiệu lực khi tuần kế tiếp bắt đầu.
        """
        row = self._conn.execute(
            "SELECT * FROM learning_trials WHERE evaluate_after >= ?"
            " ORDER BY week_start DESC LIMIT 1",
            (_require_number("week_start", week_start),),
        ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row["payload"])
        except (TypeError, ValueError):
            return None
        if not isinstance(payload, Mapping):
            return None
        return {
            "week_start": float(row["week_start"]),
            "evaluate_after": float(row["evaluate_after"]),
            "payload": payload,
        }

    def close(self) -> None:
        self._conn.close()


def _migrate_snapshots(conn: sqlite3.Connection) -> None:
    """Thêm cột mới cho DB đã có từ bản trước (CREATE IF NOT EXISTS không làm việc này)."""
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(snapshots)")}
    additions = {
        "ctr": "REAL",
        "revenue": "REAL",
        "ctr_status": "TEXT NOT NULL DEFAULT 'unavailable'",
        "revenue_status": "TEXT NOT NULL DEFAULT 'unavailable'",
        "statistics_reason": "TEXT",
        "analytics_reason": "TEXT",
    }
    for name, declaration in additions.items():
        if name not in columns:
            try:
                conn.execute(f"ALTER TABLE snapshots ADD COLUMN {name} {declaration}")
            except sqlite3.OperationalError as exc:
                # Tiến trình khác (collect/weekly) vừa thêm cùng cột sau lúc đọc PRAGMA.
                if "duplicate column" not in str(exc).lower():
                    raise


def _channel_snapshot(row: sqlite3.Row) -> ChannelSnapshotRow:
    return ChannelSnapshotRow(
        captured_at=float(row["captured_at"]),
        subscribers=_optional_int(row["subscribers"]),
        watch_minutes=_optional_number(row["watch_minutes"]),
        statistics_status=str(row["statistics_status"]),
        analytics_status=str(row["analytics_status"]),
    )


def _video(row: sqlite3.Row) -> VideoRow:
    title = row["title"]
    return VideoRow(
        platform=str(row["platform"]),
        video_id=str(row["video_id"]),
        account=str(row["account"]),
        title=title if isinstance(title, str) and title.strip() else None,
        published_at=float(row["published_at"]),
    )


def _snapshot(row: sqlite3.Row) -> SnapshotRow:
    return SnapshotRow(
        platform=str(row["platform"]),
        video_id=str(row["video_id"]),
        checkpoint=str(row["checkpoint"]),
        captured_at=float(row["captured_at"]),
        views=_optional_int(row["views"]),
        likes=_optional_int(row["likes"]),
        comments=_optional_int(row["comments"]),
        minutes_watched=_optional_number(row["minutes_watched"]),
        avg_view_duration=_optional_number(row["avg_view_duration"]),
        avg_view_percentage=_optional_number(row["avg_view_percentage"]),
        subscribers_gained=_optional_int(row["subscribers_gained"]),
        statistics_status=str(row["statistics_status"]),
        analytics_status=str(row["analytics_status"]),
        ctr=_optional_number(row["ctr"]),
        revenue=_optional_number(row["revenue"]),
        ctr_status=str(row["ctr_status"]),
        revenue_status=str(row["revenue_status"]),
        statistics_reason=_optional_reason(row["statistics_reason"], strict=False),
        analytics_reason=_optional_reason(row["analytics_reason"], strict=False),
    )


def _require_text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} phải là chuỗi không rỗng")


def _require_number(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} phải là số")
    return float(value)


def _optional_number(value: object) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _optional_int(value: object) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


MAX_REASON_CHARS = 120


def _optional_reason(value: object, *, strict: bool = True) -> Optional[str]:
    """Lý do ngắn: bỏ ký tự điều khiển, gộp khoảng trắng, cắt 120 ký tự.

    Khi đọc DB (``strict=False``), ô hỏng/không phải chữ được coi là không có lý do để
    lượt ``collect`` mỗi giờ không chết vì một hàng lỗi.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        if not strict:
            return None
        raise TypeError("reason phải là chuỗi hoặc None")
    printable = "".join(ch if ch.isprintable() else " " for ch in value)
    text = " ".join(printable.split())[:MAX_REASON_CHARS]
    return text or None


def snapshots_by_checkpoint(
    snapshots: Sequence[SnapshotRow],
) -> dict[str, SnapshotRow]:
    """Ánh xạ checkpoint -> snapshot; nếu trùng (không xảy ra) giữ bản ghi sớm nhất."""
    result: dict[str, SnapshotRow] = {}
    for snapshot in snapshots:
        result.setdefault(snapshot.checkpoint, snapshot)
    return result
