"""Báo cáo sáng và báo cáo tuần của Ops (việc định kỳ bằng code, không dùng LLM).

Chỉ dùng thư viện chuẩn. Mô-đun này **không** đọc tệp key và không giữ token: nơi gọi
truyền hàm ``send(text)`` (client Telegram thật nằm ở ``telegram_channel.TelegramSender``)
và nguồn số liệu (các hàng đợi ``OpsQueue``). Ở đây không có client mạng; biến môi trường
chỉ được đọc trong hàm thuần ``report_settings_from_env`` và CLI xem trước ``main``.

Định dạng số liệu đầu ra là dict JSON-able, version 1; hợp đồng được mô tả trong
``services/ops/README.md`` (mục "Báo cáo sáng và báo cáo tuần"). T023 (Analyst) đọc
đúng định dạng này.

Tham chiếu: ``docs/design-phong-marketing-ai.md`` mục 4.1 (topic ``#báo-cáo``),
mục 4.4 (việc định kỳ do Dispatcher chạy bằng code) và mục 9 Phase 4.

Ví dụ::

    settings = report_settings_from_env(os.environ)
    state = ReportStateStore(settings.state_db)
    runner = ReportRunner(settings, state, send=telegram_send, source=jobs_by_platform)
    runner.tick(time.time())

Xem trước báo cáo mà không gửi Telegram (không cần token, không ghi mốc)::

    python3 -m reports morning
    python3 -m reports weekly

Lệnh xem trước chỉ đọc ``REPORT_TIMEZONE``/``OPS_REPORT_QUEUES``, mở DB hàng đợi ở
chế độ chỉ đọc và không có đường gửi Telegram.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import os
import re
import sqlite3
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ops_queue import Job, PermanentError, State, TransientError

REPORT_FORMAT_VERSION = 1
MORNING_WINDOW_SECONDS = 24 * 3_600
WEEKLY_WINDOW_SECONDS = 7 * 24 * 3_600
DEFAULT_TIMEZONE = "Asia/Saigon"
DEFAULT_STATE_DB = "/data/ops-reports.db"
DEFAULT_QUEUES = "ops=/data/ops.db"
MAX_MESSAGE_LENGTH = 4_096
MAX_ANALYST_LINES = 24
MAX_ANALYST_LINE_CHARS = 400
DEFAULT_BACKOFF_BASE_SECONDS = 30.0
DEFAULT_BACKOFF_MAX_SECONDS = 900.0

_COUNTER_KEYS = ("sent", "failed", "waiting", "in_flight", "cancelled")

_WEEKDAY_NAMES = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class ReportKind(str, Enum):
    """Loại báo cáo định kỳ."""

    MORNING = "morning"
    WEEKLY = "weekly"

    @property
    def window_seconds(self) -> int:
        return (
            MORNING_WINDOW_SECONDS
            if self is ReportKind.MORNING
            else WEEKLY_WINDOW_SECONDS
        )

    @property
    def title(self) -> str:
        return "Báo cáo sáng Ops" if self is ReportKind.MORNING else "Báo cáo tuần Ops"

    @property
    def window_label(self) -> str:
        return "24 giờ" if self is ReportKind.MORNING else "7 ngày"


# --------------------------------------------------------------------- tổng hợp


def aggregate(
    jobs_by_platform: Mapping[str, Iterable[Job]],
    now: float,
    window_seconds: float,
) -> dict[str, Any]:
    """Tổng hợp job của từng nền tảng trong cửa sổ ``window_seconds`` tính đến ``now``.

    ``sent``/``failed``/``cancelled`` đếm job có lần chuyển trạng thái gần nhất
    (``Job.updated_at``) nằm trong cửa sổ. ``waiting`` (``queued``) và ``in_flight``
    (``sending``) là ảnh chụp hiện tại, không phụ thuộc cửa sổ. Kết quả sắp xếp theo
    tên nền tảng rồi tên tài khoản để ổn định giữa các lần chạy.
    """
    now_value = _require_epoch("now", now)
    window = _require_positive("window_seconds", window_seconds)
    if not isinstance(jobs_by_platform, Mapping):
        raise TypeError("jobs_by_platform phải là mapping nền tảng -> danh sách Job")
    window_start = now_value - window

    totals = _empty_counts()
    platforms: dict[str, Any] = {}
    for platform in sorted(jobs_by_platform):
        if not isinstance(platform, str) or not platform.strip():
            raise ValueError("tên nền tảng phải là chuỗi không rỗng")
        raw_jobs = jobs_by_platform[platform]
        if isinstance(raw_jobs, (str, bytes)):
            raise TypeError(f"jobs của nền tảng {platform!r} phải là danh sách Job")
        try:
            jobs = list(raw_jobs)
        except TypeError as exc:
            raise TypeError(
                f"jobs của nền tảng {platform!r} phải là danh sách Job"
            ) from exc

        counts = _empty_counts()
        accounts: dict[str, dict[str, int]] = {}
        for job in jobs:
            if not isinstance(job, Job):
                raise TypeError(f"phần tử của nền tảng {platform!r} phải là Job")
            if not isinstance(job.account, str) or not job.account.strip():
                raise ValueError("account của job phải là chuỗi không rỗng")
            account_counts = accounts.setdefault(job.account, _empty_counts())
            bucket = _state_bucket(job.state)
            if bucket in ("sent", "failed", "cancelled"):
                if window_start <= job.updated_at <= now_value:
                    counts[bucket] += 1
                    account_counts[bucket] += 1
            else:
                counts[bucket] += 1
                account_counts[bucket] += 1

        for key in _COUNTER_KEYS:
            totals[key] += counts[key]
        platforms[platform] = {
            **counts,
            "accounts": {name: accounts[name] for name in sorted(accounts)},
        }

    return {
        "version": REPORT_FORMAT_VERSION,
        "window": {
            "seconds": int(window),
            "from": window_start,
            "to": now_value,
        },
        "totals": totals,
        "platforms": platforms,
    }


def build_report(
    kind: ReportKind,
    jobs_by_platform: Mapping[str, Iterable[Job]],
    now: float,
    *,
    timezone: str = DEFAULT_TIMEZONE,
    analyst: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Dựng dict số liệu version 1 cho một loại báo cáo.

    ``analyst`` là phần tuỳ chọn do T023 cung cấp (số liệu tuần + đề xuất). Chỉ thêm
    trường ``analyst`` khi có, nên báo cáo không bật Analyst giữ nguyên định dạng cũ.
    """
    if not isinstance(kind, ReportKind):
        raise TypeError("kind phải là ReportKind")
    _require_timezone(timezone)
    report = aggregate(jobs_by_platform, now, kind.window_seconds)
    result = {
        "version": REPORT_FORMAT_VERSION,
        "kind": kind.value,
        "generated_at": report["window"]["to"],
        "timezone": timezone,
        "window": report["window"],
        "totals": report["totals"],
        "platforms": report["platforms"],
    }
    if analyst is not None:
        if not isinstance(analyst, Mapping):
            raise TypeError("analyst phải là mapping hoặc None")
        result["analyst"] = dict(analyst)
    return result


def format_message(report: Mapping[str, Any]) -> str:
    """Soạn tin nhắn tiếng Việt ngắn cho topic ``#báo-cáo`` từ dict số liệu.

    Chỉ có số tổng và số theo nền tảng (chi tiết theo tài khoản nằm trong dict số
    liệu). Không chứa token hay nội dung bài. Tin nhắn được cắt an toàn theo giới hạn
    4096 ký tự của Telegram.
    """
    if not isinstance(report, Mapping):
        raise TypeError("report phải là mapping")
    if report.get("version") != REPORT_FORMAT_VERSION:
        raise ValueError("version của report không hỗ trợ")
    try:
        kind = ReportKind(report["kind"])
        totals = report["totals"]
        platforms = report["platforms"]
        window = report["window"]
        generated = float(report["generated_at"])
        timezone = str(report["timezone"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("report thiếu trường hoặc sai kiểu") from exc
    if not isinstance(totals, Mapping) or not isinstance(platforms, Mapping):
        raise TypeError("totals và platforms phải là mapping")
    if not isinstance(window, Mapping):
        raise TypeError("window phải là mapping")

    tz = _require_timezone(timezone)
    lines = [
        kind.title + f" ({kind.window_label})",
        f"{_format_local(float(window['from']), tz)} → {_format_local(generated, tz)}"
        f" ({timezone})",
        f"Đã đăng: {_count(totals, 'sent')} · Lỗi: {_count(totals, 'failed')}"
        f" · Chờ đăng: {_count(totals, 'waiting')}",
    ]
    analyst = report.get("analyst")
    if analyst is not None:
        if not isinstance(analyst, Mapping):
            raise TypeError("analyst trong report phải là mapping")
        lines.extend(_analyst_lines(analyst))
    if platforms:
        lines.append("Theo nền tảng:")
        for name in sorted(platforms):
            data = platforms[name]
            if not isinstance(data, Mapping):
                raise TypeError(f"số liệu nền tảng {name!r} phải là mapping")
            extra = []
            in_flight = _count(data, "in_flight")
            cancelled = _count(data, "cancelled")
            if in_flight:
                extra.append(f"đang gửi {in_flight}")
            if cancelled:
                extra.append(f"đã hủy {cancelled}")
            suffix = f" · {' · '.join(extra)}" if extra else ""
            lines.append(
                f"- {name}: đăng {_count(data, 'sent')}, lỗi {_count(data, 'failed')},"
                f" chờ {_count(data, 'waiting')}{suffix}"
            )
    else:
        lines.append("Chưa có nền tảng nào được cấu hình.")
    return _fit_message(lines)


# --------------------------------------------------------------------- dry-run


def read_queue_jobs(db_path: str) -> list[Job]:
    """Đọc job ở chế độ chỉ đọc, sau khi kiểm tra bảng ``jobs`` khớp schema ``Job``.

    DB/bảng chưa có thì trả danh sách rỗng; bảng thiếu hoặc thừa cột thì ném
    ``ValueError`` để CLI báo lỗi cấu hình thay vì đọc sai cột (đặc biệt không mặc
    định ``updated_at`` thành 0.0 và in báo cáo rỗng).
    """
    path = db_path.strip()
    if path == ":memory:":
        return []
    if not os.path.exists(path):
        raise FileNotFoundError(f"không tìm thấy DB hàng đợi: {path}")
    conn = sqlite3.connect(
        f"file:{quote(path, safe='/')}?mode=ro", uri=True, timeout=5.0
    )
    conn.row_factory = sqlite3.Row
    try:
        columns = {
            str(row["name"]) for row in conn.execute("PRAGMA table_info(jobs)")
        }
        if not columns:  # DB mới, Ops chưa từng đăng bài
            return []
        missing = set(Job.__dataclass_fields__) - columns
        extra = columns - set(Job.__dataclass_fields__)
        if missing or extra:
            problems = []
            if missing:
                problems.append("thiếu cột " + ", ".join(sorted(missing)))
            if extra:
                problems.append("thừa cột " + ", ".join(sorted(extra)))
            raise ValueError(
                "bảng jobs không khớp schema Job ("
                + "; ".join(problems)
                + "); kiểm tra DB hàng đợi và phiên bản Ops"
            )
        rows = conn.execute("SELECT * FROM jobs").fetchall()
    finally:
        conn.close()
    return [Job(**{**row, "state": State(row["state"])}) for row in rows]


# --------------------------------------------------------------------- lịch chạy


@dataclass(frozen=True)
class ReportSchedule:
    """Giờ gửi theo giờ địa phương; loại nào không đặt thì không chạy."""

    morning_time: dt.time | None = None
    weekly_day: int | None = None
    weekly_time: dt.time | None = None
    timezone: str = DEFAULT_TIMEZONE

    def __post_init__(self) -> None:
        _require_timezone(self.timezone)
        if (self.weekly_day is None) != (self.weekly_time is None):
            raise ValueError("REPORT_WEEKLY_DAY và REPORT_WEEKLY_TIME phải đi cùng nhau")
        if self.weekly_day is not None and not 0 <= self.weekly_day <= 6:
            raise ValueError("weekly_day phải trong khoảng 0..6")
        for value in (self.morning_time, self.weekly_time):
            if value is not None and not isinstance(value, dt.time):
                raise TypeError("giờ báo cáo phải là datetime.time")

    def kinds(self) -> tuple[ReportKind, ...]:
        found: list[ReportKind] = []
        if self.morning_time is not None:
            found.append(ReportKind.MORNING)
        if self.weekly_day is not None and self.weekly_time is not None:
            found.append(ReportKind.WEEKLY)
        return tuple(found)

    def day_start_slot(self, now: float) -> float:
        """Mốc đầu ngày địa phương trừ 1 giây; dùng làm mốc gốc khi chưa gửi lần nào.

        Nhờ vậy lần chạy đầu tiên không gửi bù báo cáo của ngày hôm trước, nhưng vẫn
        gửi báo cáo của mốc trong ngày hiện tại nếu tiến trình khởi động muộn.
        """
        now_value = _require_epoch("now", now)
        tz = _require_timezone(self.timezone)
        local = dt.datetime.fromtimestamp(now_value, tz)
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        return float(midnight.timestamp()) - 1.0

    def latest_slot(self, kind: ReportKind, now: float) -> float | None:
        """Mốc gần nhất (epoch giây) đã đến hạn của ``kind``, hoặc ``None`` nếu tắt.

        Chỉ trả mốc đã qua, nên tiến trình khởi động lại sau giờ hẹn vẫn gửi bù đúng
        một lần cho mốc gần nhất; các mốc cũ hơn bị bỏ qua (không gửi dồn).
        """
        if not isinstance(kind, ReportKind):
            raise TypeError("kind phải là ReportKind")
        now_value = _require_epoch("now", now)
        tz = _require_timezone(self.timezone)
        local = dt.datetime.fromtimestamp(now_value, tz)

        if kind is ReportKind.MORNING:
            if self.morning_time is None:
                return None
            slot = local.replace(
                hour=self.morning_time.hour,
                minute=self.morning_time.minute,
                second=0,
                microsecond=0,
            )
            if slot > local:
                slot -= dt.timedelta(days=1)
            return float(slot.timestamp())

        if self.weekly_day is None or self.weekly_time is None:
            return None
        offset = (local.weekday() - self.weekly_day) % 7
        slot = (local - dt.timedelta(days=offset)).replace(
            hour=self.weekly_time.hour,
            minute=self.weekly_time.minute,
            second=0,
            microsecond=0,
        )
        if slot > local:
            slot -= dt.timedelta(days=7)
        return float(slot.timestamp())


@dataclass(frozen=True)
class ReportSettings:
    """Cấu hình đọc từ biến môi trường; không chứa token."""

    schedule: ReportSchedule
    chat_id: str
    message_thread_id: int | None
    state_db: str
    queues: Mapping[str, str]


def report_settings_from_env(
    env: Mapping[str, str],
) -> ReportSettings | None:
    """Đọc cấu hình báo cáo; trả ``None`` khi không đặt giờ nào (báo cáo tắt).

    Tên biến: ``REPORT_MORNING_TIME``, ``REPORT_WEEKLY_DAY``, ``REPORT_WEEKLY_TIME``,
    ``REPORT_TIMEZONE``, ``REPORT_TELEGRAM_CHAT_ID``, ``REPORT_TELEGRAM_THREAD_ID``,
    ``REPORT_STATE_DB``, ``OPS_REPORT_QUEUES``. Token bot do nơi gọi đọc riêng.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    schedule = _schedule_from_env(env)
    if schedule is None:
        return None

    chat_id = _env_text(env, "REPORT_TELEGRAM_CHAT_ID")
    if not chat_id:
        raise ValueError(
            "REPORT_TELEGRAM_CHAT_ID phải được đặt khi bật báo cáo định kỳ"
        )

    thread_raw = _env_text(env, "REPORT_TELEGRAM_THREAD_ID")
    if not thread_raw:
        raise ValueError(
            "REPORT_TELEGRAM_THREAD_ID phải được đặt khi bật báo cáo định kỳ"
            " (topic #báo-cáo); báo cáo tắt nếu thiếu"
        )
    if not thread_raw.isdigit() or int(thread_raw) <= 0:
        raise ValueError("REPORT_TELEGRAM_THREAD_ID phải là số nguyên > 0")
    message_thread_id = int(thread_raw)

    state_db = _env_text(env, "REPORT_STATE_DB") or DEFAULT_STATE_DB
    queues_raw = _env_text(env, "OPS_REPORT_QUEUES") or DEFAULT_QUEUES
    return ReportSettings(
        schedule=schedule,
        chat_id=chat_id,
        message_thread_id=message_thread_id,
        state_db=state_db,
        queues=_parse_queues(queues_raw),
    )


def _schedule_from_env(env: Mapping[str, str]) -> ReportSchedule | None:
    morning_raw = _env_text(env, "REPORT_MORNING_TIME")
    weekly_day_raw = _env_text(env, "REPORT_WEEKLY_DAY")
    weekly_time_raw = _env_text(env, "REPORT_WEEKLY_TIME")
    if not morning_raw and not weekly_day_raw and not weekly_time_raw:
        return None
    if bool(weekly_day_raw) != bool(weekly_time_raw):
        raise ValueError("REPORT_WEEKLY_DAY và REPORT_WEEKLY_TIME phải đi cùng nhau")
    timezone = _env_text(env, "REPORT_TIMEZONE") or DEFAULT_TIMEZONE
    return ReportSchedule(
        morning_time=parse_time_of_day("REPORT_MORNING_TIME", morning_raw)
        if morning_raw
        else None,
        weekly_day=parse_weekday(weekly_day_raw) if weekly_day_raw else None,
        weekly_time=parse_time_of_day("REPORT_WEEKLY_TIME", weekly_time_raw)
        if weekly_time_raw
        else None,
        timezone=timezone,
    )


def parse_time_of_day(label: str, value: str) -> dt.time:
    """Đọc ``HH:MM`` (24 giờ); sai định dạng thì ném ``ValueError`` nêu tên biến."""
    if not isinstance(value, str):
        raise TypeError(f"{label} phải là chuỗi HH:MM")
    match = _TIME_RE.fullmatch(value.strip())
    if match is None:
        raise ValueError(f"{label} phải có dạng HH:MM (24 giờ), ví dụ 07:30")
    return dt.time(int(match.group(1)), int(match.group(2)))


def parse_weekday(value: str) -> int:
    """Đọc thứ trong tuần: ``mon``..``sun`` (không phân biệt hoa thường) hoặc ``0``..``6``."""
    if not isinstance(value, str):
        raise TypeError("REPORT_WEEKLY_DAY phải là chuỗi")
    text = value.strip().lower()
    if text in _WEEKDAY_NAMES:
        return _WEEKDAY_NAMES[text]
    if text.isdigit() and 0 <= int(text) <= 6:
        return int(text)
    raise ValueError("REPORT_WEEKLY_DAY phải là mon..sun hoặc 0..6")


def _parse_queues(value: str) -> dict[str, str]:
    queues: dict[str, str] = {}
    for item in value.split(","):
        part = item.strip()
        if not part:
            continue
        name, separator, path = part.partition("=")
        name, path = name.strip(), path.strip()
        if not separator or not name or not path:
            raise ValueError("OPS_REPORT_QUEUES phải có dạng tên=đường_dẫn, cách nhau bằng dấu phẩy")
        if name in queues:
            raise ValueError(f"OPS_REPORT_QUEUES bị trùng tên nền tảng: {name!r}")
        queues[name] = path
    if not queues:
        raise ValueError("OPS_REPORT_QUEUES không có mục nào hợp lệ")
    return queues


# --------------------------------------------------------------------- trạng thái


_STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS report_state (
    kind    TEXT PRIMARY KEY,
    slot    REAL NOT NULL,
    sent_at REAL NOT NULL
);
"""


class ReportStateStore:
    """Bảng nhỏ trong SQLite (/data) ghi mốc báo cáo đã gửi, bền qua khởi động lại."""

    def __init__(self, db_path: str) -> None:
        if not isinstance(db_path, str) or not db_path.strip():
            raise ValueError("db_path phải là chuỗi không rỗng")
        self._path = db_path
        self._conn = sqlite3.connect(db_path, isolation_level=None)
        self._conn.execute("PRAGMA busy_timeout = 5000")
        try:
            self._conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            pass
        self._conn.executescript(_STATE_SCHEMA)

    def __repr__(self) -> str:
        return f"ReportStateStore(path={self._path!r})"

    def last_slot(self, kind: str) -> float | None:
        """Mốc đã gửi gần nhất của ``kind``; ``None`` nếu chưa gửi lần nào."""
        name = _state_kind(kind)
        row = self._conn.execute(
            "SELECT slot FROM report_state WHERE kind = ?", (name,)
        ).fetchone()
        return None if row is None else float(row[0])

    def mark_sent(self, kind: str, slot: float, sent_at: float) -> None:
        """Ghi đè mốc đã gửi sau khi gửi thành công."""
        name = _state_kind(kind)
        slot_value = _require_epoch("slot", slot)
        sent_value = _require_epoch("sent_at", sent_at)
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                "INSERT INTO report_state (kind, slot, sent_at) VALUES (?, ?, ?)"
                " ON CONFLICT(kind) DO UPDATE SET"
                " slot = excluded.slot, sent_at = excluded.sent_at",
                (name, slot_value, sent_value),
            )
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def close(self) -> None:
        self._conn.close()


# --------------------------------------------------------------------- vòng chạy


class ReportRunner:
    """Gửi báo cáo đến hạn, mỗi mốc đúng một lần, dựa trên trạng thái đã lưu.

    Lỗi tạm thời/429 được thử lại theo backoff mũ (tôn trọng ``retry_after`` của
    Telegram). Lỗi hẳn (``PermanentError``) dừng loại báo cáo đó đến khi khởi động lại
    hoặc đổi cấu hình. Nếu gửi thành công nhưng không ghi được mốc, mốc được giữ trong
    bộ nhớ để không gửi lặp mỗi lượt và sẽ thử ghi lại sau.
    """

    def __init__(
        self,
        settings: ReportSettings,
        state: ReportStateStore,
        send: Callable[[str], object],
        source: Callable[[], Mapping[str, Iterable[Job]]],
        *,
        clock: Callable[[], float] = time.time,
        backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS,
        backoff_max_seconds: float = DEFAULT_BACKOFF_MAX_SECONDS,
        analyst_source: Callable[[float, float], Mapping[str, Any] | None] | None = None,
        analyst_auto: bool = True,
    ) -> None:
        if not isinstance(settings, ReportSettings):
            raise TypeError("settings phải là ReportSettings")
        if not isinstance(state, ReportStateStore):
            raise TypeError("state phải là ReportStateStore")
        if not callable(send):
            raise TypeError("send phải là hàm gọi được")
        if not callable(source):
            raise TypeError("source phải là hàm gọi được")
        if not callable(clock):
            raise TypeError("clock phải là hàm gọi được")
        if analyst_source is not None and not callable(analyst_source):
            raise TypeError("analyst_source phải là hàm gọi được hoặc None")
        base = _require_positive("backoff_base_seconds", backoff_base_seconds)
        cap = _require_positive("backoff_max_seconds", backoff_max_seconds)
        if cap < base:
            raise ValueError("backoff_max_seconds phải >= backoff_base_seconds")

        self._settings = settings
        self._state = state
        self._send = send
        self._source = source
        self._clock = clock
        self._backoff_base = base
        self._backoff_max = cap
        # Phần Analyst chỉ có ở báo cáo tuần; mặc định tự dò ANALYST_ENABLED, tắt im lặng
        # khi chưa cấu hình hoặc gói analyst không có trong image.
        self._analyst_source = (
            analyst_source
            if analyst_source is not None
            else (_default_analyst_source() if analyst_auto else None)
        )
        self._analyst_logged = False
        # Trạng thái chỉ trong bộ nhớ, mất khi khởi động lại (đúng ý "đến khi restart").
        self._failures: dict[ReportKind, int] = {}
        self._retry_at: dict[ReportKind, float] = {}
        self._permanent_failed: set[ReportKind] = set()
        self._memory_sent: dict[ReportKind, float] = {}
        self._pending_persist: dict[ReportKind, tuple[float, float]] = {}
        self._persist_logged: set[ReportKind] = set()

    def tick(self, now: float | None = None) -> list[ReportKind]:
        """Gửi các báo cáo đã đến mốc mới; trả danh sách loại đã gửi thành công.

        Ghi mốc sau khi gửi nên tiến trình chết đúng giữa hai bước có thể gửi lặp một
        lần (at-least-once). Gửi lỗi tạm thời thì không ghi mốc và bị hoãn theo backoff;
        gửi lỗi hẳn thì loại đó không được thử lại trong tiến trình này.
        """
        now_value = self._clock() if now is None else _require_epoch("now", now)
        jobs_by_platform: Mapping[str, Iterable[Job]] | None = None
        sent: list[ReportKind] = []

        for kind in self._settings.schedule.kinds():
            if kind in self._permanent_failed:
                continue
            self._retry_persist(kind)
            slot = self._settings.schedule.latest_slot(kind, now_value)
            if slot is None:
                continue
            last = self._last_slot(kind, now_value)
            if slot <= last:
                continue
            retry_at = self._retry_at.get(kind)
            if retry_at is not None and now_value < retry_at:
                continue
            if jobs_by_platform is None:
                jobs_by_platform = self._source()
            analyst_section = (
                self._analyst(now_value, slot) if kind is ReportKind.WEEKLY else None
            )
            report = build_report(
                kind,
                jobs_by_platform,
                now_value,
                timezone=self._settings.schedule.timezone,
                analyst=analyst_section,
            )
            message = format_message(report)
            try:
                self._send(message)
            except PermanentError:
                self._permanent_failed.add(kind)
                logging.getLogger(__name__).error(
                    "Ngừng gửi báo cáo %s do lỗi hẳn; cần khởi động lại hoặc đổi cấu hình",
                    kind.value,
                )
                continue
            except Exception as exc:
                self._defer(kind, now_value, exc)
                continue

            self._failures.pop(kind, None)
            self._retry_at.pop(kind, None)
            self._memory_sent[kind] = max(slot, self._memory_sent.get(kind, slot))
            try:
                self._state.mark_sent(kind.value, slot, now_value)
            except Exception:
                # Gửi đã thành công: giữ mốc trong bộ nhớ để không gửi lặp mỗi lượt và
                # thử ghi lại ở các lượt sau. Chỉ ghi log một lần cho mỗi loại.
                self._pending_persist[kind] = (slot, now_value)
                if kind not in self._persist_logged:
                    self._persist_logged.add(kind)
                    logging.getLogger(__name__).error(
                        "Không ghi được mốc báo cáo %s; giữ mốc trong bộ nhớ", kind.value
                    )
            sent.append(kind)
        return sent

    def _analyst(self, now: float, slot: float) -> Mapping[str, Any] | None:
        """Dựng phần Analyst một lần cho báo cáo tuần; lỗi thì bỏ phần này.

        ``slot`` là mốc báo cáo đã đến hạn, được truyền xuống Analyst để tuần đề xuất
        không bị dịch khi báo cáo chạy muộn.

        Không nối thông điệp ngoại lệ vào log: nguồn dữ liệu có thể chứa đường dẫn nội
        bộ hoặc chi tiết cấu hình. Báo cáo T022 vẫn gửi bình thường.
        """
        if self._analyst_source is None:
            return None
        try:
            section = self._analyst_source(now, slot)
        except Exception:
            if not self._analyst_logged:
                self._analyst_logged = True
                logging.getLogger(__name__).warning(
                    "Bỏ phần Analyst của báo cáo tuần; báo cáo Ops vẫn gửi"
                )
            return None
        if section is None:
            return None
        if not isinstance(section, Mapping):
            if not self._analyst_logged:
                self._analyst_logged = True
                logging.getLogger(__name__).warning(
                    "Phần Analyst không phải mapping; bỏ phần này"
                )
            return None
        return dict(section)

    def _last_slot(self, kind: ReportKind, now: float) -> float:
        stored = self._state.last_slot(kind.value)
        remembered = self._memory_sent.get(kind)
        if remembered is not None and (stored is None or remembered > stored):
            stored = remembered
        if stored is None:
            # Chưa gửi lần nào: bỏ qua mốc trước ngày hiện tại để không gửi bù báo cáo
            # cũ ngay khi bật service.
            return self._settings.schedule.day_start_slot(now)
        return stored

    def _defer(self, kind: ReportKind, now: float, exc: Exception) -> None:
        """Hoãn loại báo cáo theo backoff mũ; 429/retry_after được tôn trọng."""
        failures = self._failures.get(kind, 0) + 1
        self._failures[kind] = failures
        delay = min(self._backoff_base * (2 ** (failures - 1)), self._backoff_max)
        retry_after = getattr(exc, "retry_after", None)
        if (
            retry_after is not None
            and not isinstance(retry_after, bool)
            and isinstance(retry_after, (int, float))
            and math.isfinite(float(retry_after))
            and float(retry_after) >= 0
        ):
            delay = max(delay, float(retry_after))
        self._retry_at[kind] = now + delay
        logging.getLogger(__name__).warning(
            "Gửi báo cáo %s thất bại; thử lại sau %.0f giây", kind.value, delay
        )

    def _retry_persist(self, kind: ReportKind) -> None:
        """Thử ghi lại mốc còn kẹt trong bộ nhớ; không gửi lại báo cáo."""
        pending = self._pending_persist.get(kind)
        if pending is None:
            return
        try:
            self._state.mark_sent(kind.value, pending[0], pending[1])
        except Exception:
            if kind not in self._persist_logged:
                self._persist_logged.add(kind)
                logging.getLogger(__name__).error(
                    "Không ghi được mốc báo cáo %s; giữ mốc trong bộ nhớ", kind.value
                )
            return
        self._pending_persist.pop(kind, None)
        self._persist_logged.discard(kind)

    def close(self) -> None:
        self._state.close()


# --------------------------------------------------------------------- nội bộ


def _analyst_lines(analyst: Mapping[str, Any]) -> list[str]:
    """Các dòng tiếng Việt của phần Analyst, đã chuẩn hoá và cắt độ dài.

    Tiêu đề video là dữ liệu bên ngoài; mỗi dòng được làm phẳng xuống dòng để không phá
    bố cục tin nhắn. ``lines`` không có thì phần Analyst bị bỏ qua an toàn.
    """
    raw = analyst.get("lines")
    if not isinstance(raw, (list, tuple)):
        return []
    lines: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        text = " ".join(item.split())
        if not text:
            continue
        if len(text) > MAX_ANALYST_LINE_CHARS:
            text = text[: MAX_ANALYST_LINE_CHARS - 1].rstrip() + "…"
        lines.append(text)
        if len(lines) >= MAX_ANALYST_LINES:
            break
    return lines


def _default_analyst_source() -> Callable[[float, float], Mapping[str, Any] | None] | None:
    """Tự dò cấu hình Analyst; ``None`` khi tắt, thiếu gói hoặc cấu hình sai.

    Chỉ đọc tên biến môi trường. Gói ``analyst`` có thể không được copy vào image Ops
    (Dockerfile/compose ngoài phạm vi T023), khi đó phần Analyst tự tắt.
    """
    enabled = os.environ.get("ANALYST_ENABLED", "").strip().casefold()
    if enabled not in {"1", "true", "yes", "on"}:
        return None
    try:
        from analyst.settings import analyst_settings_from_env
        from analyst.weekly import section_source_from_env
    except Exception:
        return None
    try:
        settings = analyst_settings_from_env(os.environ)
    except Exception:
        logging.getLogger(__name__).error(
            "Cấu hình Analyst không hợp lệ; tắt phần Analyst của báo cáo tuần"
        )
        return None
    if settings is None:
        return None
    try:
        return section_source_from_env(settings, env=os.environ)
    except Exception:
        logging.getLogger(__name__).error(
            "Không dựng được phần Analyst; tắt phần này"
        )
        return None


def _empty_counts() -> dict[str, int]:
    return {key: 0 for key in _COUNTER_KEYS}


def _state_bucket(state: State) -> str:
    return {
        State.SENT: "sent",
        State.FAILED: "failed",
        State.QUEUED: "waiting",
        State.SENDING: "in_flight",
        State.CANCELLED: "cancelled",
    }[state]


def _count(data: Mapping[str, Any], key: str) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"số liệu {key!r} phải là số nguyên không âm")
    return value


def _format_local(epoch: float, tz: ZoneInfo) -> str:
    return dt.datetime.fromtimestamp(_require_epoch("epoch", epoch), tz).strftime(
        "%d/%m %H:%M"
    )


def _utf16_units(text: str) -> int:
    """Độ dài theo đơn vị mã UTF-16 — đơn vị Telegram dùng cho giới hạn 4096."""
    return len(text.encode("utf-16-le")) // 2


def _fit_message(lines: list[str]) -> str:
    """Cắt bớt dòng chi tiết nếu tin nhắn vượt giới hạn Telegram (UTF-16)."""
    while _utf16_units("\n".join(lines)) > MAX_MESSAGE_LENGTH and len(lines) > 1:
        lines.pop()
    text = "\n".join(lines)
    while _utf16_units(text) > MAX_MESSAGE_LENGTH:
        text = text[:-1]
    return text


def _require_timezone(value: str) -> ZoneInfo:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timezone phải là chuỗi IANA không rỗng")
    try:
        return ZoneInfo(value.strip())
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"timezone không hợp lệ: {value!r}") from exc


def _state_kind(kind: str) -> str:
    if isinstance(kind, ReportKind):
        return kind.value
    if not isinstance(kind, str) or not kind.strip():
        raise ValueError("kind phải là chuỗi không rỗng")
    return kind


def _require_epoch(label: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} phải là số epoch giây")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} phải là số hữu hạn")
    return result


def _require_positive(label: str, value: object) -> float:
    result = _require_epoch(label, value)
    if result <= 0:
        raise ValueError(f"{label} phải > 0")
    return result


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()


# --------------------------------------------------------------------- CLI xem trước


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.time,
    stdout: Any = None,
    stderr: Any = None,
) -> int:
    """In thử báo cáo ``morning``/``weekly``; trả 0 hoặc 2.

    Không đọc token, không mở ``REPORT_STATE_DB`` và không có đường gửi Telegram.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    kind = args[0].strip().lower() if args else ReportKind.MORNING.value
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    if kind not in {value.value for value in ReportKind}:
        print("Dùng: python3 -m reports [morning|weekly]", file=err)
        return 2

    environment = dict(os.environ) if env is None else env
    try:
        queues = _parse_queues(
            _env_text(environment, "OPS_REPORT_QUEUES") or DEFAULT_QUEUES
        )
        jobs = {name: read_queue_jobs(path) for name, path in queues.items()}
        message = format_message(
            build_report(
                ReportKind(kind),
                jobs,
                float(clock()),
                timezone=_env_text(environment, "REPORT_TIMEZONE") or DEFAULT_TIMEZONE,
            )
        )
    except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
        print(f"Không dựng được báo cáo: {exc}", file=err)
        return 2

    print(message, file=out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
