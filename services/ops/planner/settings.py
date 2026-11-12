"""Cấu hình Planner đọc từ **tên** biến môi trường; không chứa token.

Planner là phần chuẩn bị cho T020 (thiết kế Phase 4): phát hiện trend, lập kế hoạch
tuần và dựng thẻ Kanban. Mọi giá trị bí mật chỉ được đọc theo tên biến trong
``planner.github``/CLI; ``PlannerSettings`` không giữ token và không in giá trị key.

Bible mặc định bám theo ``templates/channel-bible.vn.md`` (khung kịch bản + mục định kỳ
thứ Sáu). Đây là bản sao nhỏ, có thể thay bằng ``BibleProfile`` khác khi nơi gọi có
Channel Bible đã được Giám đốc duyệt.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from content.policy import hostname

DEFAULT_TIMEZONE = "Asia/Saigon"
DEFAULT_SLOTS = 3
MAX_SLOTS = 5
DEFAULT_SLOT_BUDGET_USD = 0.0

ENV_SLOTS = "PLANNER_SLOTS"
ENV_TIMEZONE = "PLANNER_TIMEZONE"
ENV_REPO = "PLANNER_REPO"
ENV_SLOT_BUDGET_USD = "PLANNER_SLOT_BUDGET_USD"
ENV_RSS_FEEDS = "PLANNER_RSS_FEEDS"
ENV_ALLOWED_DOMAINS = "PLANNER_ALLOWED_DOMAINS"

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

DEFAULT_ALLOWED_DOMAINS = (
    "wikipedia.org",
    "wikimedia.org",
    "bbc.co.uk",
    "bbc.com",
    "theguardian.com",
    "npr.org",
)


@dataclass(frozen=True)
class BibleFrame:
    """Một khung kịch bản trong Channel Bible và các từ khóa nhận diện."""

    code: str
    label: str
    keywords: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or not re.fullmatch(
            r"[a-z0-9]+(?:-[a-z0-9]+)*", self.code
        ):
            raise ValueError("mã khung phải là chữ thường ASCII dạng khung-ten")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("tên khung phải là chuỗi không rỗng")
        if not self.keywords:
            raise ValueError(f"khung {self.code!r} phải có ít nhất một từ khóa")


@dataclass(frozen=True)
class RecurringSegment:
    """Mục định kỳ theo thứ trong tuần (0 = Thứ Hai)."""

    name: str
    weekday: int
    frame: str

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("tên mục định kỳ phải là chuỗi không rỗng")
        if isinstance(self.weekday, bool) or not isinstance(self.weekday, int):
            raise ValueError("weekday của mục định kỳ phải là số nguyên 0..6")
        if not 0 <= self.weekday <= 6:
            raise ValueError("weekday của mục định kỳ phải trong khoảng 0..6")
        if not isinstance(self.frame, str) or not self.frame.strip():
            raise ValueError("khung của mục định kỳ phải là chuỗi không rỗng")


@dataclass(frozen=True)
class BibleProfile:
    """Phần tối thiểu của Channel Bible mà Planner cần để xoay khung và ghép trend."""

    version: str
    frames: tuple[BibleFrame, ...]
    recurring: Optional[RecurringSegment] = None
    source_path: str = "marketing-hq/channel-bible/vn.md"

    def __post_init__(self) -> None:
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("phiên bản Bible phải là chuỗi không rỗng")
        if not isinstance(self.source_path, str) or not self.source_path.strip():
            raise ValueError("đường dẫn Bible phải là chuỗi không rỗng")
        if len(self.frames) < 3:
            raise ValueError("Bible phải có ít nhất 3 khung để xoay vòng")
        codes = [frame.code for frame in self.frames]
        if len(set(codes)) != len(codes):
            raise ValueError("mã khung trong Bible bị trùng")
        if self.recurring is not None and self.recurring.frame not in codes:
            raise ValueError("khung của mục định kỳ phải có trong Bible")

    @property
    def frame_codes(self) -> tuple[str, ...]:
        return tuple(frame.code for frame in self.frames)

    def frame(self, code: str) -> BibleFrame:
        for frame in self.frames:
            if frame.code == code:
                return frame
        raise KeyError(code)

    def match(self, value: str) -> tuple[str, tuple[str, ...]]:
        """Trả ``(mã khung, từ khóa khớp)``; không khớp thì trả khung đầu tiên.

        Chọn khung có nhiều từ khóa khớp nhất; hòa thì chọn khung đứng trước trong
        Bible để kết quả tất định.
        """
        text = " ".join(str(value or "").split()).casefold()
        best_code = ""
        best_hits: tuple[str, ...] = ()
        best_score = 0
        for frame in self.frames:
            hits = tuple(
                keyword
                for keyword in frame.keywords
                if keyword.casefold() in text
            )
            if len(hits) > best_score:
                best_code = frame.code
                best_hits = hits
                best_score = len(hits)
        if not best_code:
            return self.frames[0].code, ()
        return best_code, best_hits


DEFAULT_BIBLE = BibleProfile(
    version="0.1",
    frames=(
        BibleFrame(
            code="chuyen-la",
            label="Chuyện lạ có thật",
            keywords=(
                "chuyện lạ",
                "kỳ lạ",
                "kì lạ",
                "kỳ quặc",
                "bí ẩn",
                "lạ thường",
                "unbelievable",
                "strange",
                "mystery",
            ),
        ),
        BibleFrame(
            code="cu-lua",
            label="Cú lừa",
            keywords=(
                "lừa đảo",
                "lừa",
                "gian lận",
                "tội phạm",
                "bịp",
                "scam",
                "fraud",
                "crime",
            ),
        ),
        BibleFrame(
            code="doi-doi",
            label="Đổi đời",
            keywords=(
                "đổi đời",
                "đổi vận",
                "trúng số",
                "thoát nghèo",
                "cảm động",
                "cứu sống",
                "life-changing",
                "lottery",
            ),
        ),
        BibleFrame(
            code="cai-ket-bat-ngo",
            label="Cái kết bất ngờ",
            keywords=("bất ngờ", "kết ngược", "twist", "hóa ra", "hoá ra"),
        ),
        BibleFrame(
            code="su-that-dang-sau",
            label="Sự thật đằng sau",
            keywords=(
                "sự thật",
                "đằng sau",
                "tiết lộ",
                "đối chiếu",
                "secret",
                "revealed",
            ),
        ),
    ),
    recurring=RecurringSegment(
        name="Tội phạm ngớ ngẩn nhất tuần",
        weekday=4,
        frame="cu-lua",
    ),
)


@dataclass(frozen=True)
class PlannerSettings:
    """Cấu hình không bí mật của Planner."""

    slots: int = DEFAULT_SLOTS
    timezone: str = DEFAULT_TIMEZONE
    repo: str = ""
    slot_budget_usd: float = DEFAULT_SLOT_BUDGET_USD
    rss_feeds: Optional[tuple[str, ...]] = None
    allowed_domains: tuple[str, ...] = field(
        default_factory=lambda: DEFAULT_ALLOWED_DOMAINS
    )
    bible: BibleProfile = DEFAULT_BIBLE

    def __post_init__(self) -> None:
        if isinstance(self.slots, bool) or not isinstance(self.slots, int):
            raise ValueError(f"{ENV_SLOTS} phải là số nguyên")
        if not 1 <= self.slots <= MAX_SLOTS:
            raise ValueError(f"{ENV_SLOTS} phải trong khoảng 1–{MAX_SLOTS}")
        require_timezone(self.timezone)
        if self.repo and not _REPO_RE.fullmatch(self.repo):
            raise ValueError(f"{ENV_REPO} phải có dạng owner/repo")
        budget = self.slot_budget_usd
        if isinstance(budget, bool) or not isinstance(budget, (int, float)):
            raise ValueError(f"{ENV_SLOT_BUDGET_USD} phải là số")
        if budget < 0:
            raise ValueError(f"{ENV_SLOT_BUDGET_USD} phải >= 0")
        object.__setattr__(self, "slot_budget_usd", float(budget))
        if self.rss_feeds is not None:
            feeds = tuple(str(feed).strip() for feed in self.rss_feeds if str(feed).strip())
            if not feeds:
                raise ValueError(f"{ENV_RSS_FEEDS} không có feed nào hợp lệ")
            object.__setattr__(self, "rss_feeds", feeds)
        domains = tuple(
            hostname(str(domain))
            for domain in self.allowed_domains
            if str(domain).strip()
        )
        if not domains or not all(domains):
            raise ValueError(f"{ENV_ALLOWED_DOMAINS} không có tên miền nào hợp lệ")
        object.__setattr__(self, "allowed_domains", domains)
        if not isinstance(self.bible, BibleProfile):
            raise ValueError("bible phải là BibleProfile")


def planner_settings_from_env(env: Mapping[str, str]) -> PlannerSettings:
    """Đọc cấu hình Planner; cấu hình sai ném ``ValueError`` để nơi gọi fail closed.

    ``PLANNER_REPO`` và token ``PLANNER_GITHUB_TOKEN`` chỉ bắt buộc khi chạy
    ``--apply``; chế độ dry-run không cần. Token không bao giờ nằm trong đối tượng này.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")

    slots_raw = _env_text(env, ENV_SLOTS)
    slots = DEFAULT_SLOTS
    if slots_raw:
        try:
            slots = int(slots_raw)
        except ValueError:
            raise ValueError(f"{ENV_SLOTS} phải là số nguyên") from None

    timezone = (
        _env_text(env, ENV_TIMEZONE)
        or _env_text(env, "REPORT_TIMEZONE")
        or DEFAULT_TIMEZONE
    )

    budget_raw = _env_text(env, ENV_SLOT_BUDGET_USD)
    budget: float = DEFAULT_SLOT_BUDGET_USD
    if budget_raw:
        try:
            budget = float(budget_raw)
        except ValueError:
            raise ValueError(f"{ENV_SLOT_BUDGET_USD} phải là số") from None

    feeds_raw = _env_text(env, ENV_RSS_FEEDS) or _env_text(env, "STORY_RSS_FEEDS")
    rss_feeds = _parse_list(feeds_raw) if feeds_raw else None

    domains_raw = _env_text(env, ENV_ALLOWED_DOMAINS)
    allowed_domains = (
        _parse_list(domains_raw) if domains_raw else DEFAULT_ALLOWED_DOMAINS
    )

    return PlannerSettings(
        slots=slots,
        timezone=timezone,
        repo=_env_text(env, ENV_REPO),
        slot_budget_usd=budget,
        rss_feeds=rss_feeds,
        allowed_domains=allowed_domains,
        bible=DEFAULT_BIBLE,
    )


def token_from_env(env: Mapping[str, str]) -> str:
    """Đọc token GitHub theo **tên** biến; không ghi log hay đưa vào ``repr``."""
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    return _env_text(env, "PLANNER_GITHUB_TOKEN")


def require_timezone(value: str) -> ZoneInfo:
    """Trả ``ZoneInfo`` hợp lệ hoặc ném ``ValueError`` nêu tên biến."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timezone phải là chuỗi IANA không rỗng")
    try:
        return ZoneInfo(value.strip())
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"timezone không hợp lệ: {value!r}") from exc


def _parse_list(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()
