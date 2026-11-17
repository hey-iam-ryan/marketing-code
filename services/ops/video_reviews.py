"""Kho SQLite nhận xét frame video của Ops (T063), một DB nhỏ trên volume ``ops-data``.

Mỗi lượt review một video ghi **một** hàng ``video_reviews`` (tổng hợp) và nhiều hàng
``video_frame_reviews`` (một hàng mỗi frame đã gọi model). DB chỉ chứa số, nhãn lỗi trong
danh sách cố định và câu gợi ý ngắn do model viết; **không** chứa ảnh, bytes hay dữ liệu
Internet thô. Nhờ vậy agent sau (writer/motion/image) đọc lại được lỗi lặp mà không cần
đọc media.

Cột lý do: ``video_reviews.skip_reason`` là lý do **dừng cả lượt** (``quota``,
``requests``, ``budget``, ``config``, ``import``, ``internal``, ``no_scenes``);
``video_frame_reviews.reason`` là lý do **một frame** không có điểm (``extract``,
``format``, ``model_error``, ``internal``). Nhờ vậy một lần ffmpeg lỗi không còn làm mất
nhận xét của các frame khác.

Câu gợi ý do model viết được làm sạch bằng ``content.textutil.prompt_safe_text`` **trước
khi ghi**, vì nó được ghép vào prompt của agent khác.

Schema v2 thêm cột ``channel`` để nối hai phía: bước review biết **account** (đích đầu
tiên trong manifest), còn writer/motion chỉ biết **content_id** (``vn-0001`` → kênh
``vn``, cùng quy ước ``video.channel`` trong ``content/text_pipeline.py``). Migration v2
backfill ``channel`` từ tiền tố ``content_id`` và chạy lại được trên file v1.

``prompt_notes_for(content_id)`` là cửa đọc duy nhất cho writer/motion: gated bằng
``FRAME_REVIEW_NOTES_ENABLED`` (mặc định tắt), mở DB **read-only** (URI ``mode=ro``) nên
không bao giờ tạo/ghi file, và trả chuỗi rỗng thay vì ném khi DB thiếu/hỏng/đang khoá.

Đường dẫn mặc định ``/data/video-reviews.db`` (env ``VIDEO_REVIEW_STATE_DB``), cùng kiểu
với ``REPORT_STATE_DB``/``SCRIPT_DRAFT_STATE_DB``. Schema có phiên bản qua
``PRAGMA user_version`` và migration chỉ chạy một lần; mở DB của bản mới hơn thì từ chối
thay vì ghi đè.

Chỉ dùng thư viện chuẩn và ``content.textutil`` (cũng chỉ stdlib); không mạng, không
đọc key, không gọi LLM. Ví dụ::

    store = VideoReviewStore("/data/video-reviews.db")
    store.save_review(content_id="vn-0001", account="youtube-main", ...)
    stats = store.recent_issue_stats("youtube-main", days=7, limit=5)
    stats = store.recent_issue_stats(channel="vn", days=30, limit=5)
    note = render_issue_notes(stats, max_chars=400)
    note = prompt_notes_for("vn-0001", {"FRAME_REVIEW_NOTES_ENABLED": "1"})
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from content.textutil import prompt_safe_text

ENV_DB = "VIDEO_REVIEW_STATE_DB"
ENV_NOTES_ENABLED = "FRAME_REVIEW_NOTES_ENABLED"
DEFAULT_DB_PATH = "/data/video-reviews.db"
SCHEMA_VERSION = 2
STATS_VERSION = 1
DEFAULT_PROMPT_DAYS = 30
DEFAULT_PROMPT_LABELS = 5
READ_BUSY_TIMEOUT_MS = 2000
_OFF_VALUES = frozenset({"0", "false", "no", "off"})
FRAME_STATUSES = frozenset({"reviewed", "unreviewed"})
REVIEW_STATUSES = frozenset({"reviewed", "partial", "review_skipped"})
DEFAULT_RECENT_DAYS = 7
MAX_RECENT_DAYS = 90
DEFAULT_RECENT_LIMIT = 5
MAX_RECENT_LIMIT = 10
MAX_EXAMPLES = 2
MAX_SUGGESTION_CHARS = 200
MAX_REASON_CHARS = 32
MAX_EXAMPLE_CHARS = 160
MAX_NOTE_CHARS = 400

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS video_reviews (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id      TEXT NOT NULL,
    account         TEXT NOT NULL,
    model           TEXT NOT NULL,
    prompt_version  TEXT NOT NULL,
    status          TEXT NOT NULL,
    skip_reason     TEXT,
    avg_score       REAL,
    frames_reviewed INTEGER NOT NULL DEFAULT 0,
    frames_skipped  INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_video_reviews_account_created
    ON video_reviews(account, created_at);
CREATE TABLE IF NOT EXISTS video_frame_reviews (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id   INTEGER NOT NULL REFERENCES video_reviews(id) ON DELETE CASCADE,
    scene_id    TEXT NOT NULL,
    frame_ts    REAL NOT NULL,
    score       INTEGER,
    issues      TEXT NOT NULL DEFAULT '[]',
    suggestion  TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL,
    reason      TEXT
);
CREATE INDEX IF NOT EXISTS idx_video_frame_reviews_review
    ON video_frame_reviews(review_id);
"""

# Mỗi bản một bước; thêm bản mới thì nối vào cuối, không sửa bản đã phát hành.
# Bản v1 là script; bản v2 cần kiểm cột nên là hàm Python (vẫn chỉ chạy khi user_version < 2).
def _migrate_v2(conn: sqlite3.Connection) -> None:
    """Thêm ``channel`` rồi backfill từ ``content_id``; chạy lại được trên file v1.

    ``ALTER TABLE`` không có ``IF NOT EXISTS``, nên kiểm cột trước để một file đã có
    ``channel`` (migration dở dang, hoặc ai đó chạy tay) không làm hỏng lượt mở tiếp theo.
    """
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(video_reviews)")}
    if "channel" not in columns:
        conn.execute(
            "ALTER TABLE video_reviews ADD COLUMN channel TEXT NOT NULL DEFAULT ''"
        )
    conn.execute(
        "UPDATE video_reviews"
        "   SET channel = CASE"
        "       WHEN instr(content_id, '-') > 1"
        "            THEN substr(content_id, 1, instr(content_id, '-') - 1)"
        "       ELSE content_id"
        "   END"
        " WHERE channel = ''"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_video_reviews_channel_created"
        " ON video_reviews(channel, created_at)"
    )


_MIGRATIONS: tuple[Callable[[sqlite3.Connection], None] | str, ...] = (
    _SCHEMA_V1,
    _migrate_v2,
)


class VideoReviewStore:
    """Đọc/ghi nhận xét frame trong một file SQLite có migration và ``busy_timeout``."""

    def __init__(self, db_path: str = DEFAULT_DB_PATH) -> None:
        if not isinstance(db_path, str) or not db_path.strip():
            raise ValueError("db_path phải là chuỗi không rỗng")
        self._path = db_path.strip()
        if self._path != ":memory:":
            Path(self._path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._path, isolation_level=None)
        self._conn.execute("PRAGMA busy_timeout = 5000")
        try:
            self._conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            pass
        self._conn.execute("PRAGMA foreign_keys = ON")
        try:
            self._migrate()
        except BaseException:
            self._conn.close()
            raise

    def __repr__(self) -> str:
        return f"VideoReviewStore(path={self._path!r}, schema={SCHEMA_VERSION})"

    @property
    def schema_version(self) -> int:
        row = self._conn.execute("PRAGMA user_version").fetchone()
        return 0 if row is None else int(row[0])

    def close(self) -> None:
        self._conn.close()

    def _migrate(self) -> None:
        current = self.schema_version
        if current > SCHEMA_VERSION:
            raise ValueError(
                f"DB {self._path!r} có schema {current}, bản này chỉ hiểu tới "
                f"{SCHEMA_VERSION}; nâng Ops thay vì ghi đè"
            )
        while current < SCHEMA_VERSION:
            step = _MIGRATIONS[current]
            if callable(step):
                step(self._conn)
            else:
                self._conn.executescript(step)
            current += 1
            self._conn.execute(f"PRAGMA user_version = {current}")

    # ------------------------------------------------------------- ghi

    def save_review(
        self,
        *,
        content_id: str,
        account: str,
        model: str,
        prompt_version: str,
        status: str,
        avg_score: float | None,
        frames_reviewed: int,
        frames_skipped: int,
        created_at: float,
        frames: Sequence[Mapping[str, Any]],
        skip_reason: str | None = None,
        channel: str | None = None,
    ) -> int:
        """Ghi một lượt review + các frame trong **một** transaction; trả ``review_id``.

        ``frames`` chứa các hàng đã thử (kể cả ``unreviewed``); ``frames_skipped`` có thể
        lớn hơn số hàng vì frame không thử (hết ngân sách/hạn mức) không có hàng riêng.
        ``skip_reason`` chỉ là lý do dừng cả lượt; lý do của từng frame nằm ở hàng frame.
        ``channel`` mặc định lấy từ tiền tố ``content_id`` (cùng quy ước với writer/motion);
        truyền tường minh khi nơi gọi đã biết kênh.
        """
        content = _text(content_id, "content_id", limit=64)
        owner = _text(account, "account", limit=100)
        model_name = _text(model, "model", limit=100)
        prompt = _text(prompt_version, "prompt_version", limit=64)
        channel_name = (
            channel_from_content_id(content)
            if channel is None
            else _text(channel, "channel", limit=64)
        )
        if status not in REVIEW_STATUSES:
            raise ValueError(
                "status phải là một trong: " + ", ".join(sorted(REVIEW_STATUSES))
            )
        stopped = _optional_text(
            skip_reason, "skip_reason", limit=MAX_REASON_CHARS
        )
        if avg_score is not None:
            avg_score = _finite(avg_score, "avg_score")
            if not 0.0 <= avg_score <= 5.0:
                raise ValueError("avg_score phải trong khoảng 0–5")
        reviewed = _count(frames_reviewed, "frames_reviewed")
        skipped = _count(frames_skipped, "frames_skipped")
        created = _finite(created_at, "created_at")
        rows = [_frame_row(item, index) for index, item in enumerate(frames)]

        self._conn.execute("BEGIN IMMEDIATE")
        try:
            cursor = self._conn.execute(
                "INSERT INTO video_reviews"
                " (content_id, channel, account, model, prompt_version, status,"
                " skip_reason, avg_score, frames_reviewed, frames_skipped, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    content,
                    channel_name,
                    owner,
                    model_name,
                    prompt,
                    status,
                    stopped,
                    avg_score,
                    reviewed,
                    skipped,
                    created,
                ),
            )
            review_id = int(cursor.lastrowid)
            self._conn.executemany(
                "INSERT INTO video_frame_reviews"
                " (review_id, scene_id, frame_ts, score, issues, suggestion, status,"
                " reason)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        review_id,
                        scene_id,
                        frame_ts,
                        score,
                        issues_json,
                        suggestion,
                        frame_status,
                        reason,
                    )
                    for (
                        scene_id,
                        frame_ts,
                        score,
                        issues_json,
                        suggestion,
                        frame_status,
                        reason,
                    ) in rows
                ],
            )
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")
        return review_id

    # ------------------------------------------------------------- đọc

    def recent_issue_stats(
        self,
        account: str | None = None,
        days: int = DEFAULT_RECENT_DAYS,
        limit: int = DEFAULT_RECENT_LIMIT,
        *,
        now: float | None = None,
        channel: str | None = None,
    ) -> dict[str, Any]:
        """Nhãn lỗi lặp nhiều nhất của một **account** hoặc một **kênh** trong ``days`` ngày.

        Bước review biết ``account`` (đích đầu tiên trong manifest); writer/motion chỉ biết
        ``content_id`` nên đọc theo ``channel`` (tiền tố ``content_id``). Truyền đúng một
        trong hai. Kết quả đã sắp theo số lần giảm dần (rồi tên nhãn) và cắt còn ``limit``
        nhãn; mỗi nhãn có tối đa :data:`MAX_EXAMPLES` câu gợi ý gần nhất. ``days``/``limit``
        vượt trần bị kẹp, giá trị nhỏ hơn 1 bị từ chối.
        """
        if account is not None and channel is not None:
            raise ValueError("chỉ truyền một trong account hoặc channel")
        if channel is None:
            owner = _text(account, "account", limit=100)
            column, value = "account", owner
            account_label, channel_label = owner, ""
        else:
            name = _text(channel, "channel", limit=64)
            column, value = "channel", name
            account_label, channel_label = "", name
        window_days = _bounded_int(days, "days", MAX_RECENT_DAYS)
        cap = _bounded_int(limit, "limit", MAX_RECENT_LIMIT)
        moment = time.time() if now is None else _finite(now, "now")
        return _collect_issue_stats(
            self._conn,
            column=column,
            value=value,
            window_days=window_days,
            cap=cap,
            cutoff=moment - window_days * 86_400,
            account=account_label,
            channel=channel_label,
        )


def _collect_issue_stats(
    conn: sqlite3.Connection,
    *,
    column: str,
    value: str,
    window_days: int,
    cap: int,
    cutoff: float,
    account: str = "",
    channel: str = "",
) -> dict[str, Any]:
    """Đếm nhãn lỗi + ví dụ gợi ý trên một kết nối đã mở (dùng cho cả store và đọc RO)."""
    if column not in ("account", "channel"):
        raise ValueError("column phải là 'account' hoặc 'channel'")
    rows = conn.execute(
        "SELECT f.issues, f.suggestion"
        " FROM video_frame_reviews AS f"
        " JOIN video_reviews AS r ON r.id = f.review_id"
        f" WHERE r.{column} = ? AND r.created_at >= ? AND f.status = 'reviewed'"
        " ORDER BY r.created_at DESC, f.id DESC",
        (value, cutoff),
    ).fetchall()

    counts: dict[str, int] = {}
    examples: dict[str, list[str]] = {}
    frames = 0
    for issues_raw, suggestion in rows:
        frames += 1
        try:
            labels = json.loads(issues_raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(labels, list):
            continue
        hint = _flatten(suggestion, MAX_EXAMPLE_CHARS)
        for label in labels:
            if not isinstance(label, str) or not label.strip():
                continue
            name = label.strip()
            counts[name] = counts.get(name, 0) + 1
            bucket = examples.setdefault(name, [])
            if hint and hint not in bucket and len(bucket) < MAX_EXAMPLES:
                bucket.append(hint)

    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:cap]
    return {
        "version": STATS_VERSION,
        "account": account,
        "channel": channel,
        "days": window_days,
        "frames": frames,
        "issues": [
            {
                "label": label,
                "count": count,
                "examples": examples.get(label, []),
            }
            for label, count in ordered
        ],
    }


def channel_from_content_id(content_id: str) -> str:
    """Kênh = tiền tố trước ``-`` của ``content_id`` (cùng quy ước writer/motion dùng)."""
    text = content_id.strip() if isinstance(content_id, str) else ""
    if not text:
        return "unknown"
    return text.partition("-")[0] or text


def db_path_from_env(env: Mapping[str, str]) -> str:
    """Đường dẫn DB review từ ``VIDEO_REVIEW_STATE_DB``; trống dùng mặc định."""
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    value = env.get(ENV_DB)
    text = value.strip() if isinstance(value, str) else ""
    return text or DEFAULT_DB_PATH


def prompt_notes_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Công tắc ``FRAME_REVIEW_NOTES_ENABLED``; trống/0/false/no/off là tắt (mặc định)."""
    env = os.environ if environ is None else environ
    if not isinstance(env, Mapping):
        return False
    raw = env.get(ENV_NOTES_ENABLED)
    text = raw.strip().casefold() if isinstance(raw, str) else ""
    return bool(text) and text not in _OFF_VALUES


def prompt_notes_for(
    content_id: str,
    environ: Mapping[str, str] | None = None,
    *,
    days: int = DEFAULT_PROMPT_DAYS,
    limit: int = DEFAULT_PROMPT_LABELS,
    now: float | None = None,
) -> str:
    """Ghi chú lỗi hình lặp lại của kênh chứa ``content_id`` để ghép vào prompt writer/motion.

    Gated bằng ``FRAME_REVIEW_NOTES_ENABLED`` (mặc định tắt) và **không bao giờ ném**:
    trả ``""`` khi công tắc tắt, DB thiếu/chưa có kênh (schema v1)/hỏng/đang khoá, hoặc
    chưa có nhãn lỗi. DB mở ở chế độ **read-only** (URI ``mode=ro``) nên đường đọc của
    writer/motion không thể tạo file mới hay ghi vào DB của bước review.
    """
    try:
        env = os.environ if environ is None else environ
        if not prompt_notes_enabled(env):
            return ""
        if not isinstance(content_id, str) or not content_id.strip():
            return ""
        path = db_path_from_env(env)
        if path == ":memory:" or not Path(path).expanduser().is_file():
            return ""
        stats = _read_only_issue_stats(
            path,
            channel_from_content_id(content_id),
            days=days,
            limit=limit,
            now=now,
        )
        if stats is None or not stats["issues"]:
            return ""
        return render_issue_notes(stats, max_chars=MAX_NOTE_CHARS)
    except Exception:
        return ""


def _read_only_issue_stats(
    path: str,
    channel: str,
    *,
    days: int,
    limit: int,
    now: float | None,
) -> dict[str, Any] | None:
    """Đọc thống kê qua kết nối read-only; ``None`` khi DB chưa có schema v2."""
    uri = Path(path).expanduser().resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, isolation_level=None)
    try:
        conn.execute(f"PRAGMA busy_timeout = {READ_BUSY_TIMEOUT_MS}")
        row = conn.execute("PRAGMA user_version").fetchone()
        if row is None or int(row[0]) < 2:
            return None
        window_days = _bounded_int(days, "days", MAX_RECENT_DAYS)
        cap = _bounded_int(limit, "limit", MAX_RECENT_LIMIT)
        moment = time.time() if now is None else _finite(now, "now")
        return _collect_issue_stats(
            conn,
            column="channel",
            value=channel,
            window_days=window_days,
            cap=cap,
            cutoff=moment - window_days * 86_400,
            channel=channel,
        )
    finally:
        conn.close()


def render_issue_notes(
    stats: Mapping[str, Any], *, max_chars: int = MAX_NOTE_CHARS
) -> str:
    """Câu ghi chú ngắn (đã cắt độ dài) để chèn vào prompt của agent sau.

    Chỉ là **dữ liệu**: nhãn cố định + số lần + tối đa một câu gợi ý mỗi nhãn. Không kèm
    hướng dẫn, không kèm nội dung thô; nơi dùng tự đóng khung dữ liệu khi ghép prompt.
    """
    if not isinstance(stats, Mapping):
        raise TypeError("stats phải là mapping")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 1:
        raise ValueError("max_chars phải là số nguyên > 0")
    issues = stats.get("issues")
    issues = issues if isinstance(issues, (list, tuple)) else []
    days = _bounded_int(stats.get("days") or DEFAULT_RECENT_DAYS, "days", MAX_RECENT_DAYS)
    raw_frames = stats.get("frames")
    frames = raw_frames if isinstance(raw_frames, int) and raw_frames >= 0 else 0

    if not issues:
        text = f"Chưa có lỗi hình nào được ghi trong {days} ngày."
        return _cap(text, max_chars)

    parts: list[str] = []
    for item in issues:
        if not isinstance(item, Mapping):
            continue
        label = _flatten(item.get("label"), 64)
        count = item.get("count")
        if not label:
            continue
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            continue
        part = f"{label} ({count})"
        examples = item.get("examples")
        if isinstance(examples, (list, tuple)):
            hint = next(
                (
                    _flatten(value, MAX_EXAMPLE_CHARS)
                    for value in examples
                    if isinstance(value, str) and value.strip()
                ),
                "",
            )
            if hint:
                part += f' — "{hint}"'
        parts.append(part)
    if not parts:
        return _cap(f"Chưa có lỗi hình nào được ghi trong {days} ngày.", max_chars)
    text = (
        f"Lỗi hình thường gặp ({days} ngày, {frames} frame): "
        + "; ".join(parts)
        + "."
    )
    return _cap(text, max_chars)


# --------------------------------------------------------------------- nội bộ


def _text(value: object, name: str, *, limit: int) -> str:
    """Chuỗi bắt buộc, làm phẳng xuống một dòng và cắt theo ``limit``."""
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi")
    text = _flatten(value, limit)
    if not text:
        raise ValueError(f"{name} không được rỗng")
    return text


def _optional_text(value: object, name: str, *, limit: int) -> str | None:
    """Chuỗi tùy chọn: ``None``/chuỗi rỗng thành ``None``; kiểu khác là lỗi."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi hoặc null")
    return _flatten(value, limit) or None


def _flatten(value: object, limit: int) -> str:
    """Chữ một dòng, đã làm sạch để ghép prompt (bỏ nháy/backtick/ngoặc nhọn)."""
    return prompt_safe_text(value, limit)


def _cap(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _finite(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} phải là số")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} phải là số hữu hạn")
    return number


def _count(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} phải là số nguyên >= 0")
    return value


def _bounded_int(value: object, name: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} phải là số nguyên")
    if value < 1:
        raise ValueError(f"{name} phải >= 1")
    return min(value, maximum)


def _frame_row(raw: Mapping[str, Any], index: int) -> tuple[Any, ...]:
    """Kiểm một hàng frame; trả bộ giá trị đã chuẩn hoá cho câu INSERT."""
    if not isinstance(raw, Mapping):
        raise ValueError(f"frames[{index}] phải là object")
    scene_id = _text(raw.get("scene_id"), f"frames[{index}].scene_id", limit=64)
    frame_ts = _finite(raw.get("frame_ts"), f"frames[{index}].frame_ts")
    if frame_ts < 0:
        raise ValueError(f"frames[{index}].frame_ts phải >= 0")
    status = raw.get("status")
    if status not in FRAME_STATUSES:
        raise ValueError(
            f"frames[{index}].status phải là một trong: "
            + ", ".join(sorted(FRAME_STATUSES))
        )
    score = raw.get("score")
    if status == "reviewed":
        if isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 5:
            raise ValueError(f"frames[{index}].score phải là số nguyên 1–5")
    elif score is not None:
        raise ValueError(f"frames[{index}].score phải là null khi chưa review")
    reason = _optional_text(
        raw.get("reason"), f"frames[{index}].reason", limit=MAX_REASON_CHARS
    )
    if status == "reviewed" and reason is not None:
        raise ValueError(f"frames[{index}].reason phải là null khi đã review")
    issues = raw.get("issues", ())
    if not isinstance(issues, (list, tuple)):
        raise ValueError(f"frames[{index}].issues phải là danh sách")
    labels: list[str] = []
    for item in issues:
        if not isinstance(item, str) or not item.strip() or len(item.strip()) > 64:
            raise ValueError(f"frames[{index}].issues chỉ chứa nhãn không rỗng, tối đa 64 ký tự")
        label = item.strip()
        if label not in labels:
            labels.append(label)
    suggestion = _flatten(raw.get("suggestion"), MAX_SUGGESTION_CHARS)
    return (
        scene_id,
        frame_ts,
        score,
        json.dumps(labels, ensure_ascii=False),
        suggestion,
        status,
        reason,
    )
