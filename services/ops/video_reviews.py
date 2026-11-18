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
backfill ``channel`` từ tiền tố ``content_id`` và chạy lại được trên file v1. Schema v3
thêm index ``(content_id, created_at)`` cho truy vấn một lượt review theo thời điểm của
sự kiện ``packaged`` (người kể chuyện phòng ban); bước v3 chỉ tạo index nên nâng được cả
file v1 lẫn v2 và chạy lại vô hại.

Schema v4 thêm hai bảng **riêng** cho quan sát của Đạo diễn dựng (T070 slice 3):
``video_director_reviews`` (một hàng mỗi vòng: model, prompt_version, trạng thái
``ok``/``changed``/``skipped``/``reverted``, lý do, số request/cảnh) và
``video_director_scenes`` (một hàng mỗi cảnh đã xem: ``sequence_ok``, nhãn lỗi trong
danh sách đóng, cảnh có đổi beat không). Bảng riêng thay vì cột ``source`` vì Đạo diễn
**không có điểm 1–5**: hàng của nó không bao giờ được lẫn vào thống kê frame hay câu tóm
tắt ``latest_review_summary`` của người kể chuyện. Hai bảng chỉ có số/nhãn, không ảnh và
không chữ do model viết (Đạo diễn không có câu gợi ý). Bước v4 toàn DDL ``IF NOT EXISTS``
nên nâng được file v1/v2/v3 và chạy lại vô hại.

``director_notes_for(content_id)`` là cửa đọc cho prompt motion: gated bằng
``RENDER_DIRECTOR_NOTES_ENABLED`` (mặc định tắt, công tắc riêng của slice 3), mở DB
**read-only** như ``prompt_notes_for``, cần schema v4, và trả chuỗi rỗng thay vì ném khi
DB thiếu/hỏng/đang khoá/cũ hơn. Ghi chú chỉ đếm cảnh có ``sequence_ok = 0`` của **kênh**
chứa ``content_id`` trong cửa sổ ``days`` ngày, tối đa ``limit`` nhãn, cắt còn
:data:`MAX_NOTE_CHARS` ký tự. Đây là cửa **anh em** của ``prompt_notes_for``: hai công
tắc, hai câu ghi chú, cùng một DB.

``prompt_notes_for(content_id)`` là cửa đọc ghi chú lỗi hình cho writer/motion (lỗi
trình tự của Đạo diễn đọc qua ``director_notes_for``, công tắc riêng): gated bằng
``FRAME_REVIEW_NOTES_ENABLED`` (mặc định tắt), mở DB **read-only** (URI ``mode=ro``) nên
không ghi nội dung DB, và trả chuỗi rỗng thay vì ném khi DB thiếu/hỏng/đang khoá. Ghi chú
chỉ có khi DB đã ở schema v2: phải chạy ``FRAME_REVIEW_ENABLED`` ít nhất một lần để tạo
và nâng DB. Vì DB dùng WAL, một lần đọc ``mode=ro`` vẫn có thể tạo ``-wal``/``-shm`` cạnh
file; nếu ``/data`` không cho phép tạo/ghi hai file sidecar đó thì lần đọc lỗi và hàm trả
``""`` (ghi chú **im lặng** tắt), nên volume phải cho phép hai file sidecar đó.

``latest_review_summary(content_id, created_after=..., created_before=...)`` là cửa đọc
cho người kể chuyện phòng ban (T063 slice 3): trả **một** dict nhỏ của lượt review mới
nhất **trong cửa sổ thời gian người gọi chọn** (trạng thái, điểm trung bình một chữ số
thập phân, số frame, tối đa ba mã cảnh điểm thấp, tối đa hai nhãn lỗi, lý do bỏ qua) hoặc
``None``. Cửa sổ để hàng review của lần đóng gói cũ không bị gắn vào gói mới; bỏ trống
nghĩa là không giới hạn (dùng cho test/CLI). Hàm không ghi nội dung DB, **không** trả câu
gợi ý do model viết và **không bao giờ** ném; đọc WAL bằng ``mode=ro`` vẫn có thể tạo
``-wal``/``-shm`` cạnh file như ``prompt_notes_for``, và nếu ``/data`` không cho phép hai
file sidecar đó thì lần đọc trả ``None`` (câu tóm tắt im lặng tắt).

Đường dẫn mặc định ``/data/video-reviews.db`` (env ``VIDEO_REVIEW_STATE_DB``), cùng kiểu
với ``REPORT_STATE_DB``/``SCRIPT_DRAFT_STATE_DB``. Schema có phiên bản qua
``PRAGMA user_version`` và migration chỉ chạy một lần; mở DB của bản mới hơn thì từ chối
thay vì ghi đè.

Chỉ dùng thư viện chuẩn và ``content.textutil`` (cũng chỉ stdlib) trên đường ghi; đường
đọc ghi chú dùng thêm ``ops_status.open_readonly`` (import muộn). Không mạng, không đọc
key, không gọi LLM. Ví dụ::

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
from typing import Any, NoReturn

from content.textutil import prompt_safe_text

ENV_DB = "VIDEO_REVIEW_STATE_DB"
ENV_NOTES_ENABLED = "FRAME_REVIEW_NOTES_ENABLED"
ENV_DIRECTOR_NOTES_ENABLED = "RENDER_DIRECTOR_NOTES_ENABLED"
DEFAULT_DB_PATH = "/data/video-reviews.db"
SCHEMA_VERSION = 4
STATS_VERSION = 1
DIRECTOR_STATS_VERSION = 1
DEFAULT_PROMPT_DAYS = 30
DEFAULT_PROMPT_LABELS = 5
READ_BUSY_TIMEOUT_MS = 2000
_OFF_VALUES = frozenset({"0", "false", "no", "off"})
FRAME_STATUSES = frozenset({"reviewed", "unreviewed"})
REVIEW_STATUSES = frozenset({"reviewed", "partial", "review_skipped"})
# Trạng thái một vòng Đạo diễn dựng (T070 slice 3): ``reverted`` là lượt dựng lại sau
# Đạo diễn bị lỗi và bản dựng trước đã được trả về.
DIRECTOR_STATUSES = frozenset({"ok", "changed", "skipped", "reverted"})
# Phải khớp ``content.render_director.ISSUE_LABELS``; chép literal để đường ghi DB chỉ
# dùng thư viện chuẩn + ``content.textutil`` (có test đối chiếu hai danh sách).
DIRECTOR_ISSUE_LABELS = frozenset(
    {
        "hien_som",
        "lo_cau_sau",
        "canh_dung_yen",
        "chuyen_canh_gay",
        "chu_de_hinh",
        "khac",
    }
)
DEFAULT_RECENT_DAYS = 7
MAX_RECENT_DAYS = 90
DEFAULT_RECENT_LIMIT = 5
MAX_RECENT_LIMIT = 10
MAX_EXAMPLES = 2
MAX_SUGGESTION_CHARS = 200
MAX_REASON_CHARS = 32
MAX_EXAMPLE_CHARS = 160
MAX_NOTE_CHARS = 400
# T063 slice 3: tóm tắt một lượt review cho người kể chuyện phòng ban.
MAX_SUMMARY_SCENES = 3
MAX_SUMMARY_LABELS = 2
LOW_SCORE_SCENE_MAX = 2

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

# Bản v1 là DDL idempotent (mọi câu đều ``IF NOT EXISTS``), nên chạy lại không đổi dữ
# liệu. Migration chạy **từng câu** thay vì ``executescript``: ``executescript`` tự
# COMMIT trước khi chạy và sẽ nhả khoá giữa transaction của :meth:`_migrate`.
_SCHEMA_V1_STATEMENTS: tuple[str, ...] = tuple(
    statement.strip() for statement in _SCHEMA_V1.split(";") if statement.strip()
)


def _migrate_v1(conn: sqlite3.Connection) -> None:
    """Tạo schema v1; an toàn khi chạy lại sau một lần migration dở dang."""
    for statement in _SCHEMA_V1_STATEMENTS:
        conn.execute(statement)


# Mỗi bản một bước; thêm bản mới thì nối vào cuối, không sửa bản đã phát hành.
# Bước nhận connection đang trong ``BEGIN IMMEDIATE`` của :meth:`_migrate` nên không tự
# COMMIT; bước phải chạy lại được (kiểm phiên bản/cột) vì bên thua cuộc đua có thể tới đây
# sau khi bên kia đã áp dụng.
def _migrate_v2(conn: sqlite3.Connection) -> None:
    """Thêm ``channel`` rồi backfill từ ``content_id``; chạy lại được trên file v1.

    ``ALTER TABLE`` không có ``IF NOT EXISTS``, nên kiểm cột trước để một file đã có
    ``channel`` (migration dở dang, hoặc ai đó chạy tay) không làm hỏng lượt mở tiếp theo.
    Phép kiểm chạy **sau** khi đã có khoá ghi, nên hai tiến trình mở cùng file v1 không
    cùng thấy thiếu cột rồi cùng ``ALTER``.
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


def _migrate_v3(conn: sqlite3.Connection) -> None:
    """Thêm index ``(content_id, created_at)``; chạy lại được trên file v1/v2.

    Người kể chuyện đọc một lượt review theo ``content_id`` **và** cửa sổ thời gian của
    sự kiện ``packaged``, nên index này phục vụ đúng truy vấn đó. ``CREATE INDEX IF NOT
    EXISTS`` là DDL idempotent, không đổi dữ liệu.
    """
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_video_reviews_content_created"
        " ON video_reviews(content_id, created_at)"
    )


# T070 slice 3: quan sát của Đạo diễn dựng nằm ở **bảng riêng**, không phải cột
# ``source`` của bảng frame: Đạo diễn không chấm điểm 1–5 và không viết câu gợi ý, nên
# hàng của nó không bao giờ được lọt vào thống kê frame hay tóm tắt của người kể chuyện.
# Mọi câu đều ``IF NOT EXISTS`` nên bước này nâng được file v1/v2/v3 và chạy lại vô hại.
_SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS video_director_reviews (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id      TEXT NOT NULL,
    channel         TEXT NOT NULL DEFAULT '',
    model           TEXT NOT NULL DEFAULT '',
    prompt_version  TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL,
    reason          TEXT,
    requests        INTEGER NOT NULL DEFAULT 0,
    scenes_reviewed INTEGER NOT NULL DEFAULT 0,
    scenes_changed  INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_video_director_reviews_channel_created
    ON video_director_reviews(channel, created_at);
CREATE INDEX IF NOT EXISTS idx_video_director_reviews_content_created
    ON video_director_reviews(content_id, created_at);
CREATE TABLE IF NOT EXISTS video_director_scenes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id     INTEGER NOT NULL REFERENCES video_director_reviews(id) ON DELETE CASCADE,
    scene_id      TEXT NOT NULL,
    sequence_ok   INTEGER NOT NULL DEFAULT 1,
    issues        TEXT NOT NULL DEFAULT '[]',
    beats_changed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_video_director_scenes_review
    ON video_director_scenes(review_id);
"""

_SCHEMA_V4_STATEMENTS: tuple[str, ...] = tuple(
    statement.strip() for statement in _SCHEMA_V4.split(";") if statement.strip()
)


def _migrate_v4(conn: sqlite3.Connection) -> None:
    """Tạo hai bảng quan sát của Đạo diễn dựng; chạy lại được trên file v1/v2/v3."""
    for statement in _SCHEMA_V4_STATEMENTS:
        conn.execute(statement)


_MIGRATIONS: tuple[Callable[[sqlite3.Connection], None], ...] = (
    _migrate_v1,
    _migrate_v2,
    _migrate_v3,
    _migrate_v4,
)


def _refuse_newer_schema(path: str, version: int) -> NoReturn:
    raise ValueError(
        f"DB {path!r} có schema {version}, bản này chỉ hiểu tới "
        f"{SCHEMA_VERSION}; nâng Ops thay vì ghi đè"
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
            _refuse_newer_schema(self._path, current)
        while current < SCHEMA_VERSION:
            # Lấy khoá ghi **trước** rồi mới đọc lại schema: tiến trình khác mở cùng file
            # v1 sẽ chờ ở đây, thấy bước đã được bên kia áp dụng và bỏ qua thay vì
            # ALTER lần hai (lỗi "duplicate column name").
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                current = self.schema_version
                if current > SCHEMA_VERSION:
                    _refuse_newer_schema(self._path, current)
                if current < SCHEMA_VERSION:
                    _MIGRATIONS[current](self._conn)
                    current += 1
                    self._conn.execute(f"PRAGMA user_version = {current}")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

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

    def save_director_review(
        self,
        *,
        content_id: str,
        status: str,
        created_at: float,
        model: str = "",
        prompt_version: str = "",
        requests: int = 0,
        scenes_reviewed: int = 0,
        scenes_changed: int = 0,
        scenes: Sequence[Mapping[str, Any]] = (),
        reason: str | None = None,
        channel: str | None = None,
    ) -> int:
        """Ghi một vòng quan sát của Đạo diễn dựng + từng cảnh trong **một** transaction.

        Bảng **riêng** (không phải cột ``source`` của bảng frame): Đạo diễn không có
        điểm 1–5 và không viết câu gợi ý, nên hàng của nó không bao giờ được lẫn vào
        thống kê frame hay ``latest_review_summary``. ``model``/``prompt_version`` được
        phép rỗng vì một vòng ``skipped`` có thể dừng trước khi dựng client. Nhãn trong
        ``scenes[].issues`` chỉ giữ nhãn thuộc :data:`DIRECTOR_ISSUE_LABELS` (model đã
        bị validate ở bước Đạo diễn); nhãn lạ bị bỏ thay vì ghi rác vào prompt sau này.
        Không ảnh, không chữ do model viết. Trả ``review_id``.
        """
        content = _text(content_id, "content_id", limit=64)
        channel_name = (
            channel_from_content_id(content)
            if channel is None
            else _text(channel, "channel", limit=64)
        )
        if status not in DIRECTOR_STATUSES:
            raise ValueError(
                "status phải là một trong: " + ", ".join(sorted(DIRECTOR_STATUSES))
            )
        model_name = _optional_text(model, "model", limit=100) or ""
        prompt = _optional_text(prompt_version, "prompt_version", limit=64) or ""
        stopped = _optional_text(reason, "reason", limit=MAX_REASON_CHARS)
        request_count = _count(requests, "requests")
        reviewed = _count(scenes_reviewed, "scenes_reviewed")
        changed = _count(scenes_changed, "scenes_changed")
        created = _finite(created_at, "created_at")
        rows = [_director_scene_row(item, index) for index, item in enumerate(scenes)]

        self._conn.execute("BEGIN IMMEDIATE")
        try:
            cursor = self._conn.execute(
                "INSERT INTO video_director_reviews"
                " (content_id, channel, model, prompt_version, status, reason,"
                " requests, scenes_reviewed, scenes_changed, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    content,
                    channel_name,
                    model_name,
                    prompt,
                    status,
                    stopped,
                    request_count,
                    reviewed,
                    changed,
                    created,
                ),
            )
            review_id = int(cursor.lastrowid)
            if rows:
                self._conn.executemany(
                    "INSERT INTO video_director_scenes"
                    " (review_id, scene_id, sequence_ok, issues, beats_changed)"
                    " VALUES (?, ?, ?, ?, ?)",
                    [(review_id, *row) for row in rows],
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


def _collect_director_issue_stats(
    conn: sqlite3.Connection,
    *,
    channel: str,
    window_days: int,
    cap: int,
    cutoff: float,
) -> dict[str, Any]:
    """Đếm nhãn lỗi trình tự trên các cảnh ``sequence_ok = 0`` của một kênh.

    Chỉ cảnh có ``sequence_ok = 0`` mới vào ghi chú prompt motion: đó là các ca "hình
    lệch lời" Đạo diễn quan sát được, không phải mọi cảnh đã xem. Bảng Đạo diễn không có
    câu gợi ý nên kết quả chỉ gồm nhãn + số lần.
    """
    rows = conn.execute(
        "SELECT s.issues"
        " FROM video_director_scenes AS s"
        " JOIN video_director_reviews AS r ON r.id = s.review_id"
        " WHERE r.channel = ? AND r.created_at >= ? AND s.sequence_ok = 0"
        " ORDER BY r.created_at DESC, s.id DESC",
        (channel, cutoff),
    ).fetchall()
    counts: dict[str, int] = {}
    scenes = 0
    for (issues_raw,) in rows:
        try:
            labels = json.loads(issues_raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(labels, list):
            continue
        names = {
            name
            for name in (
                _flatten(label, 64) for label in labels if isinstance(label, str)
            )
            if name
        }
        # Chỉ đếm cảnh có ít nhất một nhãn, để "N cảnh" khớp với các nhãn được liệt kê.
        if not names:
            continue
        scenes += 1
        for name in names:
            counts[name] = counts.get(name, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:cap]
    return {
        "version": DIRECTOR_STATS_VERSION,
        "channel": channel,
        "days": window_days,
        "scenes": scenes,
        "issues": [{"label": label, "count": count} for label, count in ordered],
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
    return _switch_on(environ, ENV_NOTES_ENABLED)


def director_notes_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Công tắc ``RENDER_DIRECTOR_NOTES_ENABLED`` (T070 slice 3); trống/0/... là tắt.

    Công tắc **riêng** của ghi chú lỗi trình tự, độc lập với ``FRAME_REVIEW_NOTES_ENABLED``
    và với ``RENDER_DIRECTOR_ENABLED`` (Đạo diễn có thể chạy mà chưa ghép ghi chú).
    """
    return _switch_on(environ, ENV_DIRECTOR_NOTES_ENABLED)


def _switch_on(environ: Mapping[str, str] | None, name: str) -> bool:
    """Giá trị công tắc đã chuẩn hoá; mapping lạ là tắt."""
    env = os.environ if environ is None else environ
    if not isinstance(env, Mapping):
        return False
    raw = env.get(name)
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
    chưa có nhãn lỗi. Ghi chú cần DB schema v2, nghĩa là ``FRAME_REVIEW_ENABLED`` đã chạy
    ít nhất một lần. DB mở **read-only** (URI ``mode=ro``, qua
    ``ops_status.open_readonly``) nên không ghi nội dung DB, nhưng với DB WAL SQLite vẫn
    có thể tạo ``-wal``/``-shm`` cạnh file; nếu ``/data`` không cho phép tạo/ghi hai file
    sidecar đó thì lần đọc lỗi và hàm trả ``""``.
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


def director_notes_for(
    content_id: str,
    environ: Mapping[str, str] | None = None,
    *,
    days: int = DEFAULT_PROMPT_DAYS,
    limit: int = DEFAULT_PROMPT_LABELS,
    now: float | None = None,
) -> str:
    """Ghi chú lỗi **trình tự** lặp lại của kênh chứa ``content_id`` (T070 slice 3).

    Cửa anh em của :func:`prompt_notes_for`: đọc **bảng riêng của Đạo diễn dựng**, gated
    bằng ``RENDER_DIRECTOR_NOTES_ENABLED`` (mặc định tắt), và **không bao giờ ném**. Chỉ
    đếm cảnh có ``sequence_ok = 0`` (hình lệch lời) của đúng **kênh** trong ``days``
    ngày, tối đa ``limit`` nhãn; không có câu gợi ý vì Đạo diễn không viết câu gợi ý.
    Trả ``""`` khi công tắc tắt, DB thiếu/chưa ở schema v4/hỏng/đang khoá, hoặc chưa có
    lỗi trình tự. DB mở **read-only** qua ``ops_status.open_readonly`` nên không ghi nội
    dung DB; với DB WAL, đọc ``mode=ro`` vẫn có thể cần tạo ``-wal``/``-shm`` trong
    ``/data`` như ``prompt_notes_for``.
    """
    try:
        env = os.environ if environ is None else environ
        if not director_notes_enabled(env):
            return ""
        if not isinstance(content_id, str) or not content_id.strip():
            return ""
        path = db_path_from_env(env)
        if path == ":memory:" or not Path(path).expanduser().is_file():
            return ""
        stats = _read_only_director_stats(
            path,
            channel_from_content_id(content_id),
            days=days,
            limit=limit,
            now=now,
        )
        if stats is None or not stats["issues"]:
            return ""
        return render_director_notes(stats, max_chars=MAX_NOTE_CHARS)
    except Exception:
        return ""


def latest_review_summary(
    content_id: str,
    environ: Mapping[str, str] | None = None,
    *,
    created_after: float | None = None,
    created_before: float | None = None,
) -> dict[str, Any] | None:
    """Tóm tắt lượt review **mới nhất** của một ``content_id`` cho người kể chuyện (T063).

    Trả dict nhỏ gồm ``status``, ``avg_score`` (một chữ số thập phân), ``frames_reviewed``,
    ``low_score_scenes`` (tối đa :data:`MAX_SUMMARY_SCENES` mã cảnh có frame điểm
    <= :data:`LOW_SCORE_SCENE_MAX`, theo thứ tự cảnh trong video), ``issues`` (tối đa
    :data:`MAX_SUMMARY_LABELS` nhãn lỗi lặp nhiều nhất) và ``skip_reason``. Chỉ đọc DB,
    **không** gọi model và **không** trả câu gợi ý do model viết; người gọi tự ánh xạ nhãn
    sang câu tiếng Việt.

    ``created_after``/``created_before`` giới hạn cửa sổ ``created_at`` (bao gồm hai đầu).
    Người kể chuyện truyền cửa sổ quanh sự kiện ``packaged`` để hàng review của lần đóng
    gói cũ không bị gắn vào gói mới; bỏ trống nghĩa là không giới hạn.

    DB mở **read-only** qua ``ops_status.open_readonly``; trả ``None`` khi thiếu DB, không
    có hàng nào trong cửa sổ hoặc lỗi bất kỳ (hỏng/khoá/schema lạ). Đọc WAL bằng
    ``mode=ro`` vẫn có thể tạo ``-wal``/``-shm`` cạnh file như ``prompt_notes_for``; nếu
    ``/data`` không cho phép hai file sidecar đó thì lần đọc trả ``None`` (câu im lặng
    tắt). ``environ`` mặc định ``os.environ``, dùng cùng biến ``VIDEO_REVIEW_STATE_DB``
    với bước review.
    """
    try:
        if not isinstance(content_id, str) or not content_id.strip():
            return None
        lower = None if created_after is None else _finite(created_after, "created_after")
        upper = None if created_before is None else _finite(created_before, "created_before")
        env = os.environ if environ is None else environ
        path = db_path_from_env(env)
        if path == ":memory:" or not Path(path).expanduser().is_file():
            return None
        return _read_latest_summary(
            path, content_id.strip(), created_after=lower, created_before=upper
        )
    except Exception:
        return None


def _read_latest_summary(
    path: str,
    content_id: str,
    *,
    created_after: float | None = None,
    created_before: float | None = None,
) -> dict[str, Any] | None:
    """Đọc hàng review mới nhất trong cửa sổ + frame của nó qua ``ops_status.open_readonly``."""
    # Import muộn như ``prompt_notes_for``: đường ghi (frame-review/writer) không kéo
    # theo approvals/telegram.
    from ops_status import open_readonly  # noqa: PLC0415

    conn = open_readonly(path)
    if conn is None:
        return None
    try:
        conn.execute(f"PRAGMA busy_timeout = {READ_BUSY_TIMEOUT_MS}")
        clauses = ["content_id = ?"]
        params: list[Any] = [content_id]
        if created_after is not None:
            clauses.append("created_at >= ?")
            params.append(created_after)
        if created_before is not None:
            clauses.append("created_at <= ?")
            params.append(created_before)
        where = " AND ".join(clauses)
        review = conn.execute(
            "SELECT id, status, skip_reason, avg_score, frames_reviewed"
            f" FROM video_reviews WHERE {where}"
            " ORDER BY created_at DESC, id DESC LIMIT 1",
            params,
        ).fetchone()
        if review is None:
            return None
        status = str(review["status"])
        if status not in REVIEW_STATUSES:
            return None
        frames = conn.execute(
            "SELECT scene_id, frame_ts, score, issues FROM video_frame_reviews"
            " WHERE review_id = ? ORDER BY frame_ts, id",
            (int(review["id"]),),
        ).fetchall()
        raw_avg = review["avg_score"]
        avg_score = None
        if (
            isinstance(raw_avg, (int, float))
            and not isinstance(raw_avg, bool)
            and math.isfinite(float(raw_avg))
            and 0.0 <= float(raw_avg) <= 5.0
        ):
            avg_score = round(float(raw_avg), 1)
        raw_reviewed = review["frames_reviewed"]
        frames_reviewed = (
            int(raw_reviewed)
            if isinstance(raw_reviewed, int)
            and not isinstance(raw_reviewed, bool)
            and raw_reviewed >= 0
            else 0
        )
        raw_reason = review["skip_reason"]
        return {
            "status": status,
            "avg_score": avg_score,
            "frames_reviewed": frames_reviewed,
            "low_score_scenes": _low_score_scenes(frames),
            "issues": _summary_issue_labels(frames),
            "skip_reason": raw_reason if isinstance(raw_reason, str) else "",
        }
    finally:
        conn.close()


def _low_score_scenes(rows: Sequence[sqlite3.Row]) -> list[str]:
    """Mã cảnh có ít nhất một frame điểm <= ngưỡng, theo thứ tự cảnh trong video.

    Sắp theo ``frame_ts`` sớm nhất của frame điểm thấp trong cảnh (hoà thì theo mã cảnh)
    để câu tiếng Việt đọc theo đúng thứ tự video, rồi cắt :data:`MAX_SUMMARY_SCENES`.
    """
    scenes: dict[str, float] = {}
    for row in rows:
        score = row["score"]
        if (
            isinstance(score, bool)
            or not isinstance(score, int)
            or score > LOW_SCORE_SCENE_MAX
        ):
            continue
        raw_scene = row["scene_id"]
        if not isinstance(raw_scene, str) or not raw_scene.strip():
            continue
        name = raw_scene.strip()[:64]
        moment = row["frame_ts"]
        seconds = (
            float(moment)
            if isinstance(moment, (int, float)) and not isinstance(moment, bool)
            else 0.0
        )
        if name not in scenes or seconds < scenes[name]:
            scenes[name] = seconds
    ordered = sorted(scenes.items(), key=lambda item: (item[1], item[0]))
    return [name for name, _ in ordered[:MAX_SUMMARY_SCENES]]


def _summary_issue_labels(rows: Sequence[sqlite3.Row]) -> list[str]:
    """Nhãn lỗi lặp nhiều nhất của các frame **đã chấm** trong một lượt review."""
    counts: dict[str, int] = {}
    for row in rows:
        score = row["score"]
        if isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 5:
            continue
        try:
            labels = json.loads(row["issues"])
        except (TypeError, ValueError):
            continue
        if not isinstance(labels, list):
            continue
        for label in labels:
            if not isinstance(label, str) or not label.strip():
                continue
            name = label.strip()
            counts[name] = counts.get(name, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [label for label, _ in ordered[:MAX_SUMMARY_LABELS]]


def _read_only_issue_stats(
    path: str,
    channel: str,
    *,
    days: int,
    limit: int,
    now: float | None,
) -> dict[str, Any] | None:
    """Đọc thống kê qua ``ops_status.open_readonly``; ``None`` khi DB chưa có schema v2."""
    # Import muộn: ``ops_status`` kéo theo approvals/dispatcher/telegram, còn module này
    # được writer và bước frame-review import. Chỉ đường đọc ghi chú (đã gated bằng
    # FRAME_REVIEW_NOTES_ENABLED) cần opener dùng chung, nhờ vậy đường writer mặc định
    # vẫn chỉ nạp thư viện chuẩn + content.textutil.
    from ops_status import open_readonly  # noqa: PLC0415

    conn = open_readonly(path)
    if conn is None:
        return None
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


def _read_only_director_stats(
    path: str,
    channel: str,
    *,
    days: int,
    limit: int,
    now: float | None,
) -> dict[str, Any] | None:
    """Đọc thống kê lỗi trình tự qua ``ops_status.open_readonly``; cần schema v4."""
    # Import muộn như ``prompt_notes_for``: đường ghi (dispatcher/frame-review) không kéo
    # theo approvals/telegram.
    from ops_status import open_readonly  # noqa: PLC0415

    conn = open_readonly(path)
    if conn is None:
        return None
    try:
        conn.execute(f"PRAGMA busy_timeout = {READ_BUSY_TIMEOUT_MS}")
        row = conn.execute("PRAGMA user_version").fetchone()
        if row is None or int(row[0]) < 4:
            return None
        window_days = _bounded_int(days, "days", MAX_RECENT_DAYS)
        cap = _bounded_int(limit, "limit", MAX_RECENT_LIMIT)
        moment = time.time() if now is None else _finite(now, "now")
        return _collect_director_issue_stats(
            conn,
            channel=channel,
            window_days=window_days,
            cap=cap,
            cutoff=moment - window_days * 86_400,
        )
    finally:
        conn.close()


def render_director_notes(
    stats: Mapping[str, Any], *, max_chars: int = MAX_NOTE_CHARS
) -> str:
    """Câu ghi chú ngắn (đã cắt độ dài) về lỗi trình tự lặp lại cho prompt motion.

    Chỉ là **dữ liệu**: nhãn cố định + số cảnh + số lần. Không câu gợi ý (Đạo diễn không
    viết câu gợi ý), không chữ thô; nơi dùng tự đóng khung dữ liệu khi ghép prompt.
    """
    if not isinstance(stats, Mapping):
        raise TypeError("stats phải là mapping")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 1:
        raise ValueError("max_chars phải là số nguyên > 0")
    issues = stats.get("issues")
    issues = issues if isinstance(issues, (list, tuple)) else []
    days = _bounded_int(stats.get("days") or DEFAULT_RECENT_DAYS, "days", MAX_RECENT_DAYS)
    raw_scenes = stats.get("scenes")
    scenes = (
        raw_scenes
        if isinstance(raw_scenes, int)
        and not isinstance(raw_scenes, bool)
        and raw_scenes >= 0
        else 0
    )
    counts: list[tuple[str, int]] = []
    for item in issues:
        if not isinstance(item, Mapping):
            continue
        label = _flatten(item.get("label"), 64)
        count = item.get("count")
        if not label:
            continue
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            continue
        counts.append((label, count))
    if not counts:
        return _cap(f"Chưa có lỗi trình tự nào được ghi trong {days} ngày.", max_chars)
    counts.sort(key=lambda item: (-item[1], item[0]))
    text = (
        f"Lỗi trình tự thường gặp ({days} ngày, {scenes} cảnh): "
        + "; ".join(f"{label} ({count})" for label, count in counts)
        + "."
    )
    return _cap(text, max_chars)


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


def _director_scene_row(raw: Mapping[str, Any], index: int) -> tuple[Any, ...]:
    """Kiểm một hàng cảnh của Đạo diễn; trả bộ giá trị đã chuẩn hoá cho câu INSERT."""
    if not isinstance(raw, Mapping):
        raise ValueError(f"scenes[{index}] phải là object")
    scene_id = _text(raw.get("scene_id"), f"scenes[{index}].scene_id", limit=64)
    sequence_ok = raw.get("sequence_ok", True)
    if not isinstance(sequence_ok, bool):
        raise ValueError(f"scenes[{index}].sequence_ok phải là true/false")
    beats_changed = raw.get("beats_changed", False)
    if not isinstance(beats_changed, bool):
        raise ValueError(f"scenes[{index}].beats_changed phải là true/false")
    issues = raw.get("issues", ())
    if not isinstance(issues, (list, tuple)):
        raise ValueError(f"scenes[{index}].issues phải là danh sách")
    labels: list[str] = []
    for item in issues:
        if not isinstance(item, str):
            raise ValueError(f"scenes[{index}].issues chỉ chứa nhãn dạng chuỗi")
        label = item.strip().casefold()
        if label in DIRECTOR_ISSUE_LABELS and label not in labels:
            labels.append(label)
    return (
        scene_id,
        int(sequence_ok),
        json.dumps(labels, ensure_ascii=False),
        int(beats_changed),
    )
