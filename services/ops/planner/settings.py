"""Cấu hình Planner đọc từ **tên** biến môi trường; không chứa token.

Planner là phần chuẩn bị cho T020 (thiết kế Phase 4): phát hiện trend, lập kế hoạch
tuần và dựng thẻ Kanban. Mọi giá trị bí mật chỉ được đọc theo tên biến trong
``planner.github``/CLI; ``PlannerSettings`` không giữ token và không in giá trị key.

Channel Bible có **một nguồn duy nhất** là ``templates/channel-bible.vn.md`` trong
``marketing-code``. ``load_bible_profile`` đọc ``Phiên bản`` ở bảng đầu file, mã khung ở
mục 6 và mục định kỳ ở mục 7; từ khóa ghép trend không có trong Bible nên nằm trong code
(``FRAME_KEYWORDS``) và bị ``scripts/test_bible_single_source.py`` ràng buộc với file.
Thiếu hoặc hỏng file thì Planner fail closed: dùng ``DEFAULT_BIBLE`` và ghi đúng một
cảnh báo chỉ nêu tên file.
"""
from __future__ import annotations

import logging
import pathlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Optional, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from content.domains import source_host
from content.policy import hostname
from content.sources import DEFAULT_RSS_FEEDS
from planner.labels import DEFAULT_CONTENT_REPO

DEFAULT_TIMEZONE = "Asia/Saigon"
DEFAULT_SLOTS = 3
MAX_SLOTS = 5
DEFAULT_SLOT_BUDGET_USD = 0.0
DEFAULT_BIBLE_PATH = "templates/channel-bible.vn.md"

ENV_SLOTS = "PLANNER_SLOTS"
ENV_TIMEZONE = "PLANNER_TIMEZONE"
ENV_REPO = "PLANNER_REPO"
ENV_SLOT_BUDGET_USD = "PLANNER_SLOT_BUDGET_USD"
ENV_RSS_FEEDS = "PLANNER_RSS_FEEDS"
ENV_ALLOWED_DOMAINS = "PLANNER_ALLOWED_DOMAINS"

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SECTION_HEADING_RE = re.compile(r"^##\s+(\d+)\.\s")
_FIRST_SECTION_RE = re.compile(r"^##\s+1\.", re.MULTILINE)
_VERSION_ROW_RE = re.compile(r"^\|\s*Phiên bản\s*\|\s*([^|]+?)\s*\|", re.MULTILINE)
_FRAME_ROW_RE = re.compile(r"^\|\s*`?([a-z0-9]+(?:-[a-z0-9]+)*)`?\s*\|")
_RECURRING_LINE_RE = re.compile(
    r"^-\s*[\"“](?P<name>[^\"”]+)[\"”]\s*:\s*thứ\s*(?P<weekday>[2-7]|chủ\s*nhật)\b",
    re.IGNORECASE,
)
_WEEKDAYS = {"2": 0, "3": 1, "4": 2, "5": 3, "6": 4, "7": 5, "chủ nhật": 6}
_RECURRING_FRAMES = {"tội phạm ngớ ngẩn nhất tuần": "cu-lua"}

DEFAULT_ALLOWED_DOMAINS = tuple(dict.fromkeys((
    "wikipedia.org",
    "wikimedia.org",
    "bbc.co.uk",
    "bbc.com",
    "theguardian.com",
    "npr.org",
    *(source_host(feed) for feed in DEFAULT_RSS_FEEDS),
)))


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
    source_path: str = DEFAULT_BIBLE_PATH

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


FRAME_KEYWORDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "chuyen-la": (
        "Chuyện lạ có thật",
        (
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
    "cu-lua": (
        "Cú lừa",
        (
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
    "doi-doi": (
        "Đổi đời",
        (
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
    "cai-ket-bat-ngo": (
        "Cái kết bất ngờ",
        ("bất ngờ", "kết ngược", "twist", "hóa ra", "hoá ra"),
    ),
    "su-that-dang-sau": (
        "Sự thật đằng sau",
        (
            "sự thật",
            "đằng sau",
            "tiết lộ",
            "đối chiếu",
            "secret",
            "revealed",
        ),
    ),
}

DEFAULT_BIBLE = BibleProfile(
    version="1.4",
    frames=tuple(
        BibleFrame(code=code, label=label, keywords=keywords)
        for code, (label, keywords) in FRAME_KEYWORDS.items()
    ),
    recurring=RecurringSegment(
        name="Tội phạm ngớ ngẩn nhất tuần",
        weekday=4,
        frame="cu-lua",
    ),
)


def split_bible_sections(text: str) -> dict[int, str]:
    """Tách thân các mục ``## N.`` của Bible; khóa là số mục."""
    if not isinstance(text, str):
        raise TypeError("Bible phải là chuỗi")
    sections: dict[int, list[str]] = {}
    current: Optional[int] = None
    for line in text.splitlines():
        heading = _SECTION_HEADING_RE.match(line)
        if heading is not None:
            current = int(heading.group(1))
            sections[current] = []
            continue
        if current is not None:
            sections[current].append(line)
    return {number: "\n".join(lines) for number, lines in sections.items()}


def parse_bible_version(text: str) -> str:
    """Đọc ``Phiên bản`` trong bảng đầu file (trước mục 1)."""
    if not isinstance(text, str):
        raise TypeError("Bible phải là chuỗi")
    first_section = _FIRST_SECTION_RE.search(text)
    preamble = text[: first_section.start()] if first_section else text
    match = _VERSION_ROW_RE.search(preamble)
    if match is None:
        raise ValueError("Bible thiếu dòng 'Phiên bản' trong bảng đầu file")
    version = match.group(1).strip().strip("`*").strip()
    if not version:
        raise ValueError("Bible có dòng 'Phiên bản' rỗng")
    return version


def parse_bible_frame_codes(text: str) -> tuple[str, ...]:
    """Đọc mã khung ở mục 6, giữ đúng thứ tự trong bảng."""
    body = split_bible_sections(text).get(6)
    if body is None:
        raise ValueError("Bible thiếu mục 6 (khung kịch bản)")
    codes: list[str] = []
    for line in body.splitlines():
        row = _FRAME_ROW_RE.match(line.strip())
        if row is None:
            continue
        code = row.group(1)
        if code in codes:
            raise ValueError(f"mã khung {code!r} bị trùng ở mục 6")
        codes.append(code)
    if len(codes) < 3:
        raise ValueError("Bible phải có ít nhất 3 khung ở mục 6")
    return tuple(codes)


def parse_bible_recurring_segment(text: str) -> Optional[RecurringSegment]:
    """Đọc tên và thứ trong tuần của mục định kỳ ở mục 7.

    Khung gợi ý cho mục định kỳ không có trong Bible nên Planner giữ ở
    ``_RECURRING_FRAMES``; tên lạ chưa có khung thì coi là file không parse được.
    """
    body = split_bible_sections(text).get(7)
    if body is None:
        raise ValueError("Bible thiếu mục 7 (mục định kỳ)")
    matches = [
        match
        for match in (_RECURRING_LINE_RE.match(line.strip()) for line in body.splitlines())
        if match is not None
    ]
    if not matches:
        return None
    if len(matches) > 1:
        raise ValueError("Planner chỉ hỗ trợ một mục định kỳ trong Bible")
    name = " ".join(matches[0].group("name").split())
    weekday_key = " ".join(matches[0].group("weekday").split()).casefold()
    weekday = _WEEKDAYS.get(weekday_key)
    if weekday is None:
        raise ValueError(f"mục định kỳ {name!r} có thứ không hợp lệ")
    frame = _RECURRING_FRAMES.get(name.casefold())
    if frame is None:
        raise ValueError(f"chưa có khung Planner cho mục định kỳ {name!r}")
    return RecurringSegment(name=name, weekday=weekday, frame=frame)


def load_bible_profile(
    path: Union[str, pathlib.Path] = DEFAULT_BIBLE_PATH,
) -> BibleProfile:
    """Đọc Bible từ ``path``; thiếu/hỏng file hoặc thiếu từ khóa thì ném lỗi.

    Đường dẫn mặc định được hiểu theo thư mục làm việc (``/app`` trong container có
    mount ``templates/``); nếu chạy từ ``services/ops`` thì thử thêm gốc repo.
    """
    bible_path = _resolve_bible_path(path)
    try:
        text = bible_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{bible_path.name} không phải UTF-8") from exc
    codes = parse_bible_frame_codes(text)
    frames: list[BibleFrame] = []
    for code in codes:
        definition = FRAME_KEYWORDS.get(code)
        if definition is None:
            raise ValueError(f"khung {code!r} trong Bible chưa có từ khóa trong Planner")
        label, keywords = definition
        frames.append(BibleFrame(code=code, label=label, keywords=keywords))
    return BibleProfile(
        version=parse_bible_version(text),
        frames=tuple(frames),
        recurring=parse_bible_recurring_segment(text),
        source_path=str(path),
    )


def _resolve_bible_path(path: Union[str, pathlib.Path]) -> pathlib.Path:
    candidate = pathlib.Path(path)
    if candidate.is_file():
        return candidate
    if str(path) == DEFAULT_BIBLE_PATH:
        parents = pathlib.Path(__file__).resolve().parents
        if len(parents) > 3:
            from_repo = parents[3] / candidate
            if from_repo.is_file():
                return from_repo
    return candidate


@dataclass(frozen=True)
class PlannerSettings:
    """Cấu hình không bí mật của Planner."""

    slots: int = DEFAULT_SLOTS
    timezone: str = DEFAULT_TIMEZONE
    repo: str = DEFAULT_CONTENT_REPO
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


def planner_settings_from_env(
    env: Mapping[str, str],
    *,
    bible_path: Union[str, pathlib.Path] = DEFAULT_BIBLE_PATH,
) -> PlannerSettings:
    """Đọc cấu hình Planner; cấu hình sai ném ``ValueError`` để nơi gọi fail closed.

    ``PLANNER_GITHUB_TOKEN`` chỉ bắt buộc khi chạy ``--apply``; ``PLANNER_REPO`` để trống
    thì dùng ``DEFAULT_CONTENT_REPO``; chế độ dry-run không cần. Token không bao giờ nằm
    trong đối tượng này.
    Bible đọc từ ``bible_path``; thiếu hoặc hỏng file thì dùng ``DEFAULT_BIBLE`` và ghi
    đúng một cảnh báo chỉ nêu tên file (không nêu đường dẫn hay nội dung).
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")

    bible = DEFAULT_BIBLE
    try:
        bible = load_bible_profile(bible_path)
    except (OSError, ValueError, UnicodeError):
        logging.getLogger(__name__).warning(
            "Không đọc được Channel Bible %s; dùng profile mặc định",
            pathlib.Path(bible_path).name,
        )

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
        repo=_env_text(env, ENV_REPO) or DEFAULT_CONTENT_REPO,
        slot_budget_usd=budget,
        rss_feeds=rss_feeds,
        allowed_domains=allowed_domains,
        bible=bible,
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
