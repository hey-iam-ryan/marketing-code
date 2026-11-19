"""Chọn khung giờ đăng YouTube theo giờ Việt Nam (T075).

Chỉ dùng thư viện chuẩn. Mô-đun này không đọc tệp và không gọi mạng: nơi gọi truyền
``now`` cùng các mốc đã chiếm, nhận về mốc kế tiếp dạng epoch giây. Khung giờ được khai
báo bằng ``PUBLISH_SLOTS_VN`` (ví dụ ``mon-sun:11:30,19:30``) theo múi giờ
``PUBLISH_TIMEZONE_VN`` (mặc định ``Asia/Saigon``); không đặt biến thì trả ``None`` và
Publisher giữ nguyên hành vi đăng ngay.

Quy tắc chọn:

- Khung phải còn cách ``now`` ít nhất :data:`MIN_LEAD_SECONDS`: YouTube cần
  ``status.publishAt`` ở tương lai, và video phải tải lên xong trước mốc đó.
- Bỏ qua khung đã có video khác chiếm, và khung cách video đã chiếm dưới
  :data:`MIN_GAP_SECONDS` — nhờ vậy trần mỗi ngày đúng bằng số khung đã khai báo và
  hai video không bao giờ sát nhau, kể cả khi cấu hình khai hai khung quá gần.
- Hết :data:`HORIZON_DAYS` ngày mà không còn khung trống thì trả ``None``: nơi gọi
  phải giữ yêu cầu chờ duyệt, **không** đăng ngay để thay thế.
- Múi giờ có DST được ``zoneinfo`` xử lý theo giờ địa phương; mặc định ``Asia/Saigon``
  không có DST.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SLOTS_ENV = "PUBLISH_SLOTS_VN"
TIMEZONE_ENV = "PUBLISH_TIMEZONE_VN"
DEFAULT_TIMEZONE = "Asia/Saigon"

# YouTube từ chối publishAt đã qua; 15 phút còn là thời gian tải video lên.
MIN_LEAD_SECONDS = 15 * 60
# Hai video trong cùng kênh không đăng sát nhau hơn 3 giờ (giả thuyết của plan).
MIN_GAP_SECONDS = 3 * 3600
# Xa hơn 7 ngày thì không còn là "hẹn giờ" nữa; yêu cầu giữ nguyên chờ duyệt.
HORIZON_DAYS = 7

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAY_LABELS_VN = (
    "thứ Hai",
    "thứ Ba",
    "thứ Tư",
    "thứ Năm",
    "thứ Sáu",
    "thứ Bảy",
    "Chủ Nhật",
)

_DAY_RE = re.compile(r"^(mon|tue|wed|thu|fri|sat|sun)(?:-(mon|tue|wed|thu|fri|sat|sun))?$")
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class ScheduleError(ValueError):
    """Cấu hình khung giờ sai; nơi gọi tắt tính năng hẹn giờ (fail closed)."""


@dataclass(frozen=True)
class PublishSchedule:
    """Khung giờ đã kiểm: mỗi thứ có danh sách ``(giờ, phút)`` đã sắp xếp."""

    timezone: str
    slots_by_weekday: Mapping[int, tuple[tuple[int, int], ...]]
    _zone: ZoneInfo = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.timezone, str) or not self.timezone.strip():
            raise ScheduleError("múi giờ của lịch đăng phải là chuỗi không rỗng")
        try:
            zone = ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ScheduleError(
                f"không biết múi giờ {self.timezone!r} của {TIMEZONE_ENV}"
            ) from None
        if not isinstance(self.slots_by_weekday, Mapping):
            raise ScheduleError("khung giờ phải là mapping theo thứ")
        slots: dict[int, tuple[tuple[int, int], ...]] = {}
        for weekday, times in self.slots_by_weekday.items():
            if (
                isinstance(weekday, bool)
                or not isinstance(weekday, int)
                or weekday not in range(7)
            ):
                raise ScheduleError(f"thứ {weekday!r} không hợp lệ (0 = thứ Hai..6 = Chủ Nhật)")
            if not isinstance(times, tuple):
                raise ScheduleError("khung giờ của một thứ phải là tuple")
            for value in times:
                if (
                    not isinstance(value, tuple)
                    or len(value) != 2
                    or any(isinstance(part, bool) or not isinstance(part, int) for part in value)
                ):
                    raise ScheduleError("khung giờ phải là cặp (giờ, phút)")
                hour, minute = value
                if hour not in range(24) or minute not in range(60):
                    raise ScheduleError(f"khung giờ {hour:02d}:{minute:02d} không hợp lệ")
            slots[weekday] = tuple(sorted(times))
        object.__setattr__(self, "slots_by_weekday", slots)
        object.__setattr__(self, "_zone", zone)

    def slots_for(self, weekday: int) -> tuple[tuple[int, int], ...]:
        """Các khung giờ của một thứ (0 = thứ Hai); thứ không khai báo thì rỗng."""
        return tuple(self.slots_by_weekday.get(weekday, ()))

    def next_slot(
        self, now: float, occupied: Iterable[float] = ()
    ) -> float | None:
        """Mốc kế tiếp còn trống, hoặc ``None`` khi hết tầm nhìn 7 ngày."""
        now_value = float(now)
        taken = tuple(float(value) for value in occupied if value is not None)
        local_now = datetime.fromtimestamp(now_value, self._zone)
        deadline = now_value + MIN_LEAD_SECONDS
        for offset in range(HORIZON_DAYS):
            day = (local_now + timedelta(days=offset)).date()
            for hour, minute in self.slots_for(day.weekday()):
                candidate = datetime(
                    day.year, day.month, day.day, hour, minute, tzinfo=self._zone
                ).timestamp()
                if candidate <= deadline:
                    continue
                if any(abs(candidate - value) < MIN_GAP_SECONDS for value in taken):
                    continue
                return candidate
        return None

    def with_timezone(self, timezone_name: str) -> "PublishSchedule":
        """Bản sao của lịch với múi giờ khác, giữ nguyên khung giờ đã đọc."""
        return PublishSchedule(
            timezone=timezone_name, slots_by_weekday=self.slots_by_weekday
        )

    def describe(self, epoch: float) -> str:
        """Câu giờ đăng theo múi giờ của lịch, ví dụ ``19:30 thứ Năm 19/11 (giờ VN)``."""
        return describe_publish_time(epoch, self._zone, self.timezone)


def parse_schedule(value: str) -> PublishSchedule:
    """Đọc chuỗi khung giờ ``thứ:giờ,giờ;thứ:giờ``; sai thì ném ``ScheduleError``.

    Nhóm sau thay nhóm trước cho cùng một thứ, nên cấu hình dài như
    ``mon-wed:11:30,19:30;thu-sun:11:30,19:30,21:00`` vẫn đọc được. Khoảng thứ được
    phép vòng qua Chủ Nhật (``fri-mon``).
    """
    if not isinstance(value, str) or not value.strip():
        raise ScheduleError(f"{SLOTS_ENV} rỗng")
    slots: dict[int, tuple[tuple[int, int], ...]] = {}
    for raw_group in value.split(";"):
        group = raw_group.strip()
        if not group:
            raise ScheduleError(f"{SLOTS_ENV} có nhóm rỗng")
        days_part, separator, times_part = group.partition(":")
        if not separator or not days_part.strip() or not times_part.strip():
            raise ScheduleError(
                f"{SLOTS_ENV} phải có dạng 'thứ:giờ,giờ' (ví dụ 'mon-sun:11:30,19:30')"
            )
        weekdays = _parse_days(days_part.strip())
        times = _parse_times(times_part.strip())
        for weekday in weekdays:
            slots[weekday] = times
    if not slots:
        raise ScheduleError(f"{SLOTS_ENV} không có khung giờ nào")
    return PublishSchedule(timezone=DEFAULT_TIMEZONE, slots_by_weekday=slots)


def _parse_days(value: str) -> tuple[int, ...]:
    match = _DAY_RE.fullmatch(value)
    if match is None:
        raise ScheduleError(
            f"{SLOTS_ENV}: thứ {value!r} không hợp lệ"
            " (chỉ mon, tue, wed, thu, fri, sat, sun và khoảng 'a-b')"
        )
    start = WEEKDAYS.index(match.group(1))
    if match.group(2) is None:
        return (start,)
    end = WEEKDAYS.index(match.group(2))
    if start <= end:
        return tuple(range(start, end + 1))
    # Vòng qua Chủ Nhật: fri-mon = 4,5,6,0,1.
    return tuple(range(start, 7)) + tuple(range(0, end + 1))


def _parse_times(value: str) -> tuple[tuple[int, int], ...]:
    times: list[tuple[int, int]] = []
    for raw in value.split(","):
        token = raw.strip()
        match = _TIME_RE.fullmatch(token)
        if match is None:
            raise ScheduleError(
                f"{SLOTS_ENV}: giờ {token!r} không hợp lệ (dạng HH:MM, ví dụ 19:30)"
            )
        slot = (int(match.group(1)), int(match.group(2)))
        if slot in times:
            raise ScheduleError(f"{SLOTS_ENV}: giờ {token!r} bị lặp trong cùng một nhóm")
        times.append(slot)
    if not times:
        raise ScheduleError(f"{SLOTS_ENV}: nhóm không có giờ nào")
    return tuple(sorted(times))


def from_env(env: Mapping[str, str]) -> PublishSchedule | None:
    """Đọc lịch đăng từ biến môi trường; không đặt ``PUBLISH_SLOTS_VN`` thì trả ``None``."""
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    raw = env.get(SLOTS_ENV)
    value = raw.strip() if isinstance(raw, str) else ""
    if not value:
        return None
    timezone_raw = env.get(TIMEZONE_ENV)
    timezone_name = (
        timezone_raw.strip() if isinstance(timezone_raw, str) else ""
    ) or DEFAULT_TIMEZONE
    return parse_schedule(value).with_timezone(timezone_name)


def describe_publish_time(
    epoch: float, zone: ZoneInfo | None = None, timezone_name: str = DEFAULT_TIMEZONE
) -> str:
    """Câu giờ đăng kiểu ``19:30 thứ Năm 19/11 (giờ VN)`` theo múi giờ của lịch."""
    moment = datetime.fromtimestamp(float(epoch), zone or ZoneInfo(DEFAULT_TIMEZONE))
    label = "giờ VN" if timezone_name == DEFAULT_TIMEZONE else f"giờ {timezone_name}"
    return (
        f"{moment.hour:02d}:{moment.minute:02d}"
        f" {WEEKDAY_LABELS_VN[moment.weekday()]}"
        f" {moment.day:02d}/{moment.month:02d} ({label})"
    )


def format_rfc3339_utc(epoch: float) -> str:
    """Mốc epoch thành RFC 3339 UTC mà YouTube nhận cho ``status.publishAt``."""
    moment = datetime.fromtimestamp(float(epoch), timezone.utc)
    return (
        f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d}"
        f"T{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d}Z"
    )
