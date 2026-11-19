"""Tín hiệu xu hướng toàn cầu cho ``content stories`` (plan 261116-0956 phase 01).

Nguồn (mỗi nguồn bật/tắt bằng cấu hình, lỗi một nguồn chỉ là cảnh báo):

- YouTube Data API ``videos.list?chart=mostPopular`` theo từng nước. Dùng lại helper OAuth
  dùng chung ``oauth_refresh.refresh_access_token`` với đúng bộ biến của Analyst/Publisher
  (refresh token, fallback access token tĩnh); mỗi lần gọi tốn khoảng 1 đơn vị hạn mức.
- Google Trends RSS ``https://trends.google.com/trending/rss?geo=…`` (URL cũ
  ``/trends/trendingsearches/daily/rss`` trả HTTP 404, đã bỏ).
- Reddit JSON công khai ``/r/<sub>/top.json?t=day``; User-Agent chung, không tên người dùng,
  chỉ gọi tuần tự vài lần mỗi lượt để tôn trọng rate limit. Reddit có thể trả 403 cho một
  số dải mạng; khi đó nguồn này chỉ cảnh báo và bỏ qua.
- RSS mục tin lạ/khoa học của báo quốc tế và Việt Nam, danh sách cấu hình được.

Mỗi ứng viên giữ nguyên ``Candidate`` và thêm ``trend_score`` (0–1, chuẩn hóa theo thứ hạng
trong từng nguồn) cùng ``trend_sources`` (nhãn nguồn/không gian). Chủ đề trùng giữa các nguồn
được gộp bằng ``same_event`` sẵn có; mỗi nguồn/không gian thêm cộng 0,1 điểm (trần 1,0).
Tiêu đề/mô tả vẫn chỉ là **dữ liệu**: đi qua đúng các helper làm sạch của ``content.sources``.

Lỗi của một nước/geo/subreddit/feed chỉ thêm cảnh báo và bỏ qua phần đó; cả lượt lấy trend có
ngân sách thời gian tổng (``TrendConfig.total_timeout``, mặc định 60 giây) và mỗi request bị
chặn bởi ``TrendConfig.request_timeout`` (mặc định 10 giây), nên không lượt chạy nào treo
hàng phút vì một nguồn chậm. Ngân sách là hạn cứng: hạn còn lại được truyền xuống lớp HTTP
và kiểm tra giữa các khối đọc, nên phản hồi nhỏ giọt cũng bị bỏ với cảnh báo.
"""
from __future__ import annotations

import math
import os
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from content.domains import source_host
from content.http import (
    DEFAULT_TIMEOUT_SECONDS,
    MAX_RESPONSE_BYTES,
    HttpError,
    Transport,
    deadline_scope,
    fetch_json,
    fetch_text,
)
from content.policy import is_blocked_domain
from content.sources import (
    MAX_ITEMS_PER_SOURCE,
    SUMMARY_MAX,
    TITLE_MAX,
    Candidate,
    SourceError,
    _candidate,
    _clean,
    _first_child_text,
    _headers,
    _local_name,
    _safe_url,
    fetch_news_rss,
    same_event,
)

YOUTUBE_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
GOOGLE_TRENDS_RSS_URL = "https://trends.google.com/trending/rss"
REDDIT_TOP_URL = "https://www.reddit.com/r/{subreddit}/top.json"
WIKIPEDIA_TOP_URL = (
    "https://wikimedia.org/api/rest_v1/metrics/pageviews/top/{project}/all-access/{day}"
)
MAX_TREND_WEIGHT = 2.0
TREND_SOURCE_BOOST = 0.1

DEFAULT_TREND_WEIGHT = 0.3
DEFAULT_TREND_TOTAL_TIMEOUT = 60.0
DEFAULT_TREND_REQUEST_TIMEOUT = 10.0
MAX_TREND_TIMEOUT = 600.0
# CA, AU, PH, SG thêm ngày 2026-11-19 (T074): nước nói tiếng Anh cho chuyện lạ toàn cầu.
DEFAULT_TREND_REGIONS = ("US", "GB", "VN", "IN", "JP", "KR", "CA", "AU", "PH", "SG")
# Dự án Wikipedia cho "bài được xem nhiều nhất hôm qua" (Wikimedia REST, không cần key).
DEFAULT_TREND_WIKIPEDIA_PROJECTS = ("en.wikipedia", "vi.wikipedia")
DEFAULT_TREND_SUBREDDITS = ("nottheonion", "todayilearned", "interestingasfuck")
DEFAULT_TREND_NEWS_FEEDS = (
    "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml",
    "https://www.theguardian.com/science/rss",
    "https://feeds.npr.org/1007/rss.xml",
    "https://vnexpress.net/rss/chuyen-la.rss",
    "https://vietnamnet.vn/rss/khoa-hoc.rss",
    "https://tuoitre.vn/rss/khoa-hoc.rss",
)

ENV_TREND_ENABLED = "STORY_TREND_ENABLED"
ENV_TREND_WEIGHT = "STORY_TREND_WEIGHT"
ENV_TREND_REGIONS = "STORY_TREND_REGIONS"
ENV_TREND_TOTAL_TIMEOUT = "STORY_TREND_TOTAL_TIMEOUT"
ENV_TREND_REQUEST_TIMEOUT = "STORY_TREND_REQUEST_TIMEOUT"
ENV_TREND_YOUTUBE = "STORY_TREND_YOUTUBE"
ENV_TREND_GOOGLE = "STORY_TREND_GOOGLE_TRENDS"
ENV_TREND_REDDIT = "STORY_TREND_REDDIT"
ENV_TREND_SUBREDDITS = "STORY_TREND_REDDIT_SUBREDDITS"
ENV_TREND_NEWS = "STORY_TREND_NEWS"
ENV_TREND_NEWS_FEEDS = "STORY_TREND_NEWS_FEEDS"
ENV_TREND_WIKIPEDIA = "STORY_TREND_WIKIPEDIA"
ENV_TREND_WIKIPEDIA_PROJECTS = "STORY_TREND_WIKIPEDIA_PROJECTS"
ENV_YOUTUBE_ACCESS_TOKEN = "YOUTUBE_ANALYST_ACCESS_TOKEN"
ENV_YOUTUBE_REFRESH_TOKEN = "YOUTUBE_REFRESH_TOKEN"
ENV_YOUTUBE_CLIENT_ID = "YOUTUBE_CLIENT_ID"
ENV_YOUTUBE_CLIENT_SECRET = "YOUTUBE_CLIENT_SECRET"

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})
_REGION_RE = re.compile(r"^[A-Z]{2}$")
_SUBREDDIT_RE = re.compile(r"^[A-Za-z0-9_]{2,21}$")
_WIKI_PROJECT_RE = re.compile(r"^[a-z][a-z-]{1,11}\.wikipedia$")
# Trang không phải chủ đề: trang chính, trang đặc biệt và không gian tên (có dấu ":").
_WIKI_SKIP = frozenset({"Main_Page", "Trang_Chính", "-"})
_DECLARATION_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)


class TrendConfigError(ValueError):
    """Cấu hình nguồn xu hướng sai (tên biến nêu trong thông điệp, không có bí mật)."""


def _env_text(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "")
    return "" if value is None else str(value).strip()


def _env_flag(environ: Mapping[str, str], name: str, default: bool) -> bool:
    raw = _env_text(environ, name).casefold()
    if not raw:
        return default
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise TrendConfigError(
        f"{name} phải là 1/0, true/false, yes/no hoặc on/off"
    )


def _split_list(raw: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _env_seconds(environ: Mapping[str, str], name: str, default: float) -> float:
    raw = _env_text(environ, name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise TrendConfigError(f"{name} phải là số giây") from None
    if (
        not math.isfinite(value)
        or value <= 0
        or value > MAX_TREND_TIMEOUT
    ):
        raise TrendConfigError(
            f"{name} phải trong khoảng 0–{MAX_TREND_TIMEOUT:g} giây"
        )
    return value


@dataclass(frozen=True)
class TrendConfig:
    """Cấu hình không bí mật của các nguồn xu hướng; bí mật YouTube đọc theo tên biến."""

    enabled: bool = True
    weight: float = DEFAULT_TREND_WEIGHT
    regions: tuple[str, ...] = DEFAULT_TREND_REGIONS
    youtube: bool = True
    google_trends: bool = True
    # Reddit tắt mặc định: Server check `trends` ngày 2026-11-19 nhận HTTP 403 cho cả ba
    # subreddit từ server. Bật lại bằng STORY_TREND_REDDIT=1 nếu mạng khác cho phép.
    reddit: bool = False
    reddit_subreddits: tuple[str, ...] = DEFAULT_TREND_SUBREDDITS
    news: bool = True
    news_feeds: tuple[str, ...] = DEFAULT_TREND_NEWS_FEEDS
    wikipedia: bool = True
    wikipedia_projects: tuple[str, ...] = DEFAULT_TREND_WIKIPEDIA_PROJECTS
    total_timeout: float = DEFAULT_TREND_TOTAL_TIMEOUT
    request_timeout: float = DEFAULT_TREND_REQUEST_TIMEOUT

    def __post_init__(self) -> None:
        for name in ("enabled", "youtube", "google_trends", "reddit", "news", "wikipedia"):
            if not isinstance(getattr(self, name), bool):
                raise TrendConfigError(f"{name} phải là true/false")
        if isinstance(self.weight, bool) or not isinstance(self.weight, (int, float)):
            raise TrendConfigError(f"{ENV_TREND_WEIGHT} phải là số")
        if not math.isfinite(float(self.weight)) or not 0 <= float(self.weight) <= MAX_TREND_WEIGHT:
            raise TrendConfigError(
                f"{ENV_TREND_WEIGHT} phải trong khoảng 0–{MAX_TREND_WEIGHT:g}"
            )
        for name, value in (
            (ENV_TREND_TOTAL_TIMEOUT, self.total_timeout),
            (ENV_TREND_REQUEST_TIMEOUT, self.request_timeout),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TrendConfigError(f"{name} phải là số giây")
            if not math.isfinite(float(value)) or not 0 < float(value) <= MAX_TREND_TIMEOUT:
                raise TrendConfigError(
                    f"{name} phải trong khoảng 0–{MAX_TREND_TIMEOUT:g} giây"
                )
        for region in self.regions:
            if not isinstance(region, str) or not _REGION_RE.fullmatch(region):
                raise TrendConfigError(
                    f"{ENV_TREND_REGIONS} phải là mã nước hai chữ cái, ví dụ US,GB,VN"
                )
        for project in self.wikipedia_projects:
            if not isinstance(project, str) or not _WIKI_PROJECT_RE.fullmatch(project):
                raise TrendConfigError(
                    f"{ENV_TREND_WIKIPEDIA_PROJECTS} nhận dạng en.wikipedia,vi.wikipedia"
                )
        for subreddit in self.reddit_subreddits:
            if not isinstance(subreddit, str) or not _SUBREDDIT_RE.fullmatch(subreddit):
                raise TrendConfigError(
                    f"{ENV_TREND_SUBREDDITS} chỉ nhận tên subreddit chữ, số, dấu gạch dưới"
                )

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "TrendConfig":
        """Đọc cấu hình theo **tên** biến môi trường; giá trị trống dùng mặc định."""
        env = os.environ if environ is None else environ
        raw_weight = _env_text(env, ENV_TREND_WEIGHT)
        if raw_weight:
            try:
                weight = float(raw_weight)
            except ValueError:
                raise TrendConfigError(f"{ENV_TREND_WEIGHT} phải là số") from None
        else:
            weight = DEFAULT_TREND_WEIGHT
        raw_regions = _env_text(env, ENV_TREND_REGIONS)
        regions = (
            tuple(dict.fromkeys(part.upper() for part in _split_list(raw_regions)))
            if raw_regions else DEFAULT_TREND_REGIONS
        )
        raw_subreddits = _env_text(env, ENV_TREND_SUBREDDITS)
        subreddits = (
            _split_list(raw_subreddits) if raw_subreddits else DEFAULT_TREND_SUBREDDITS
        )
        raw_feeds = _env_text(env, ENV_TREND_NEWS_FEEDS)
        feeds = _split_list(raw_feeds) if raw_feeds else DEFAULT_TREND_NEWS_FEEDS
        raw_projects = _env_text(env, ENV_TREND_WIKIPEDIA_PROJECTS)
        projects = (
            tuple(dict.fromkeys(part.lower() for part in _split_list(raw_projects)))
            if raw_projects else DEFAULT_TREND_WIKIPEDIA_PROJECTS
        )
        return cls(
            enabled=_env_flag(env, ENV_TREND_ENABLED, True),
            weight=weight,
            regions=regions,
            youtube=_env_flag(env, ENV_TREND_YOUTUBE, True),
            google_trends=_env_flag(env, ENV_TREND_GOOGLE, True),
            reddit=_env_flag(env, ENV_TREND_REDDIT, False),
            reddit_subreddits=subreddits,
            news=_env_flag(env, ENV_TREND_NEWS, True),
            news_feeds=feeds,
            wikipedia=_env_flag(env, ENV_TREND_WIKIPEDIA, True),
            wikipedia_projects=projects,
            total_timeout=_env_seconds(
                env, ENV_TREND_TOTAL_TIMEOUT, DEFAULT_TREND_TOTAL_TIMEOUT
            ),
            request_timeout=_env_seconds(
                env, ENV_TREND_REQUEST_TIMEOUT, DEFAULT_TREND_REQUEST_TIMEOUT
            ),
        )


@dataclass(frozen=True)
class TrendFetchResult:
    """Ứng viên xu hướng đã gộp và cảnh báo nguồn lỗi (không làm sập lượt chạy)."""

    candidates: tuple[Candidate, ...]
    warnings: tuple[str, ...]


_monotonic = time.monotonic


@dataclass(frozen=True)
class _TimeBudget:
    """Ngân sách thời gian dùng chung cho cả lượt lấy trend, chia cho từng request."""

    deadline: float
    request_timeout: float

    @classmethod
    def start(cls, total: float, request_timeout: float) -> "_TimeBudget":
        return cls(_monotonic() + total, request_timeout)

    def remaining(self) -> float | None:
        """Số giây còn lại của cả lượt, hoặc ``None`` khi đã hết ngân sách."""
        remaining = self.deadline - _monotonic()
        if remaining <= 0:
            return None
        return remaining


def _record_failure(warnings: list[str] | None, message: str) -> None:
    """Ghi cảnh báo rồi đi tiếp; không có nơi nhận cảnh báo thì giữ hợp đồng cũ (ném lỗi)."""
    if warnings is None:
        raise SourceError(message)
    warnings.append(message)


def _request_window(
    budget: _TimeBudget | None,
    timeout: float,
    warnings: list[str] | None,
    label: str,
) -> tuple[float, float | None] | None:
    """(timeout socket, hạn cứng còn lại) cho request kế tiếp; ``None`` khi hết ngân sách.

    Hạn cứng là số giây còn lại của cả lượt, không phải timeout từng lần đọc, nên lớp HTTP
    dừng phản hồi nhỏ giọt dù mỗi khối vẫn về trước timeout socket.
    """
    if budget is None:
        return timeout, None
    remaining = budget.remaining()
    if remaining is None:
        if warnings is not None:
            warnings.append(f"{label}: hết ngân sách thời gian, bỏ phần còn lại")
        return None
    return min(budget.request_timeout, remaining), remaining


def _rank_scores(total: int) -> list[float]:
    """Điểm theo thứ hạng trong một nguồn: hạng 1 = 1,0; hạng cuối = 1/n."""
    if total <= 0:
        return []
    return [round(1.0 - index / total, 4) for index in range(total)]


def _token_transport(transport: Transport, deadline: float | None = None):
    """Chuyển transport 6 tham số của ``content`` sang dạng 5 tham số của OAuth.

    ``deadline`` là số giây còn lại của ngân sách trend, áp cho cả lời gọi đổi token.
    """

    def send(method, url, headers, data, timeout):  # noqa: ANN001
        with deadline_scope(deadline):
            status, body = transport(
                method, url, dict(headers or {}), data, float(timeout), MAX_RESPONSE_BYTES
            )
        return status, {}, body

    return send


def _youtube_access_token(
    transport: Transport,
    environ: Mapping[str, str],
    timeout: float,
    deadline: float | None = None,
) -> str:
    """Dùng lại luồng OAuth của Analyst/Publisher (refresh token, fallback token tĩnh).

    ``oauth_refresh.refresh_access_token`` là helper dùng chung đã có; thứ tự ưu tiên
    giống ``analyst.metrics.access_token_for_run``: đủ bộ refresh thì làm mới, lỗi làm
    mới mà có token tĩnh thì dùng token tĩnh. Không in giá trị token.
    """
    from oauth_refresh import OAuthRefreshError, refresh_access_token

    static = _env_text(environ, ENV_YOUTUBE_ACCESS_TOKEN)
    refresh_token = _env_text(environ, ENV_YOUTUBE_REFRESH_TOKEN)
    client_id = _env_text(environ, ENV_YOUTUBE_CLIENT_ID)
    client_secret = _env_text(environ, ENV_YOUTUBE_CLIENT_SECRET)
    if refresh_token and client_id and client_secret:
        try:
            refreshed = refresh_access_token(
                refresh_token,
                client_id,
                client_secret,
                transport=_token_transport(transport, deadline),
                timeout=timeout,
            )
            return refreshed.access_token
        except OAuthRefreshError as exc:
            if static:
                return static
            raise SourceError(f"YouTube xu hướng: {exc}") from None
    if static:
        return static
    raise SourceError(
        "YouTube xu hướng: thiếu "
        f"{ENV_YOUTUBE_ACCESS_TOKEN} hoặc bộ "
        f"{ENV_YOUTUBE_REFRESH_TOKEN}/{ENV_YOUTUBE_CLIENT_ID}/{ENV_YOUTUBE_CLIENT_SECRET}"
        " (đặt trong ops.env ngoài repo, quyền 600)"
    )


def fetch_youtube_trends(
    transport: Transport,
    regions: Sequence[str],
    *,
    environ: Mapping[str, str],
    limit: int = MAX_ITEMS_PER_SOURCE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    warnings: list[str] | None = None,
    budget: _TimeBudget | None = None,
) -> list[Candidate]:
    """Video thịnh hành của từng nước; một lần gọi ``videos.list`` mỗi nước.

    Lỗi một nước chỉ cảnh báo và bỏ qua nước đó khi có ``warnings``; ngân sách thời gian
    dừng các nước còn lại khi hết.
    """
    token_window = _request_window(budget, timeout, warnings, "YouTube xu hướng")
    if token_window is None:
        return []
    token_timeout, token_deadline = token_window
    token = _youtube_access_token(
        transport, environ, token_timeout, deadline=token_deadline
    )
    found: list[Candidate] = []
    for region in regions:
        window = _request_window(budget, timeout, warnings, "YouTube xu hướng")
        if window is None:
            break
        request_timeout, request_deadline = window
        query = urllib.parse.urlencode(
            {
                "part": "snippet,statistics",
                "chart": "mostPopular",
                "regionCode": region,
                "maxResults": str(max(1, limit)),
            }
        )
        url = f"{YOUTUBE_VIDEOS_URL}?{query}"
        try:
            payload = fetch_json(
                transport,
                url,
                headers={**_headers(), "Authorization": f"Bearer {token}"},
                timeout=request_timeout,
                deadline=request_deadline,
            )
        except HttpError as exc:
            _record_failure(warnings, f"YouTube xu hướng {region}: {exc}")
            continue
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            _record_failure(
                warnings, f"YouTube xu hướng {region}: thiếu danh sách 'items'"
            )
            continue
        rows = [item for item in payload["items"][: max(0, limit)] if isinstance(item, dict)]
        scores = _rank_scores(len(rows))
        for index, item in enumerate(rows):
            snippet = item.get("snippet")
            if not isinstance(snippet, dict):
                continue
            video_id = item.get("id")
            if not isinstance(video_id, str) or not video_id.strip():
                continue
            watch_url = (
                "https://www.youtube.com/watch?v="
                + urllib.parse.quote(video_id.strip(), safe="")
            )
            publisher = _clean(snippet.get("channelTitle"), TITLE_MAX) or "YouTube"
            candidate = _candidate(
                snippet.get("title"),
                snippet.get("description"),
                watch_url,
                publisher,
                trend_score=scores[index],
                trend_sources=(f"YouTube {region}",),
            )
            if candidate is not None:
                found.append(candidate)
    return found


def _google_trend_item(item: ET.Element, geo: str, score: float) -> Candidate | None:
    title = _clean(_first_child_text(item, ("title",)), TITLE_MAX)
    description = _clean(_first_child_text(item, ("description",)), SUMMARY_MAX)
    traffic = _clean(_first_child_text(item, ("approx_traffic",)), 40)
    news_titles: list[str] = []
    link = ""
    for child in item:
        if _local_name(child.tag) != "news_item":
            continue
        news_title = _clean(_first_child_text(child, ("news_item_title",)), TITLE_MAX)
        if news_title:
            news_titles.append(news_title)
        if not link:
            link = _safe_url(_first_child_text(child, ("news_item_url",)))
    if not link and title:
        link = (
            "https://trends.google.com/trends/explore?q="
            + urllib.parse.quote(title, safe="")
            + "&geo="
            + urllib.parse.quote(geo, safe="")
        )
    parts = [description] if description else []
    if news_titles:
        parts.append("Tin liên quan: " + "; ".join(news_titles[:3]))
    if traffic:
        parts.append(f"Lượng tìm: {traffic}")
    return _candidate(
        title,
        " · ".join(parts),
        link,
        "Google Trends",
        trend_score=score,
        trend_sources=(f"Google Trends {geo}",),
    )


def fetch_google_trends(
    transport: Transport,
    geos: Sequence[str],
    *,
    limit: int = MAX_ITEMS_PER_SOURCE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    warnings: list[str] | None = None,
    budget: _TimeBudget | None = None,
) -> list[Candidate]:
    """RSS "trending now" của Google Trends theo từng ``geo``; lỗi một geo chỉ cảnh báo."""
    found: list[Candidate] = []
    for geo in geos:
        window = _request_window(budget, timeout, warnings, "Google Trends")
        if window is None:
            break
        request_timeout, request_deadline = window
        url = f"{GOOGLE_TRENDS_RSS_URL}?{urllib.parse.urlencode({'geo': geo})}"
        try:
            text = fetch_text(
                transport,
                url,
                headers=_headers(),
                timeout=request_timeout,
                deadline=request_deadline,
            )
        except HttpError as exc:
            _record_failure(warnings, f"Google Trends {geo}: {exc}")
            continue
        if _DECLARATION_RE.search(text):
            _record_failure(
                warnings, f"Google Trends {geo}: RSS không hợp lệ (DOCTYPE/ENTITY)"
            )
            continue
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            _record_failure(warnings, f"Google Trends {geo}: RSS không hợp lệ: {exc}")
            continue
        channel = next((child for child in root if _local_name(child.tag) == "channel"), None)
        if channel is None:
            _record_failure(warnings, f"Google Trends {geo}: RSS thiếu phần 'channel'")
            continue
        rows = [child for child in channel if _local_name(child.tag) == "item"]
        scores = _rank_scores(len(rows[: max(0, limit)]))
        for index, item in enumerate(rows[: max(0, limit)]):
            candidate = _google_trend_item(item, geo, scores[index])
            if candidate is not None:
                found.append(candidate)
    return found


def _reddit_url(data: Mapping[str, object]) -> str:
    link = _safe_url(data.get("url_overridden_by_dest")) or _safe_url(data.get("url"))
    permalink = data.get("permalink")
    reddit_link = (
        _safe_url(f"https://www.reddit.com{permalink}")
        if isinstance(permalink, str) and permalink.startswith("/")
        else ""
    )
    if not link or is_blocked_domain(link) or source_host(link) == "reddit.com":
        return reddit_link
    return link


def fetch_reddit_trends(
    transport: Transport,
    subreddits: Sequence[str],
    *,
    limit: int = MAX_ITEMS_PER_SOURCE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    warnings: list[str] | None = None,
    budget: _TimeBudget | None = None,
) -> list[Candidate]:
    """Bài top/day của từng subreddit qua JSON công khai; lỗi một sub chỉ cảnh báo."""
    found: list[Candidate] = []
    for subreddit in subreddits:
        window = _request_window(budget, timeout, warnings, "Reddit")
        if window is None:
            break
        request_timeout, request_deadline = window
        query = urllib.parse.urlencode(
            {"t": "day", "limit": str(max(1, limit)), "raw_json": "1"}
        )
        url = f"{REDDIT_TOP_URL.format(subreddit=subreddit)}?{query}"
        try:
            payload = fetch_json(
                transport,
                url,
                headers=_headers(),
                timeout=request_timeout,
                deadline=request_deadline,
            )
        except HttpError as exc:
            _record_failure(warnings, f"Reddit r/{subreddit}: {exc}")
            continue
        data = payload.get("data") if isinstance(payload, dict) else None
        children = data.get("children") if isinstance(data, dict) else None
        if not isinstance(children, list):
            _record_failure(
                warnings, f"Reddit r/{subreddit}: thiếu danh sách 'children'"
            )
            continue
        rows: list[Mapping[str, object]] = []
        for child in children:
            entry = child.get("data") if isinstance(child, dict) else None
            if not isinstance(entry, dict) or entry.get("over_18") is True:
                continue
            if entry.get("title"):
                rows.append(entry)
        scores = _rank_scores(len(rows[: max(0, limit)]))
        for index, entry in enumerate(rows[: max(0, limit)]):
            candidate = _candidate(
                entry.get("title"),
                entry.get("selftext") or entry.get("title"),
                _reddit_url(entry),
                f"Reddit r/{subreddit}",
                trend_score=scores[index],
                trend_sources=(f"Reddit r/{subreddit}",),
            )
            if candidate is not None:
                found.append(candidate)
    return found


def fetch_wikipedia_trends(
    transport: Transport,
    projects: Sequence[str],
    *,
    now: float | None = None,
    limit: int = MAX_ITEMS_PER_SOURCE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    warnings: list[str] | None = None,
    budget: _TimeBudget | None = None,
) -> list[Candidate]:
    """Bài Wikipedia được xem nhiều nhất hôm qua (UTC) theo từng dự án; lỗi một dự án chỉ cảnh báo.

    Wikimedia REST ``pageviews/top`` miễn phí, không cần key; số liệu một ngày có sau nửa đêm
    UTC nên luôn đọc ngày hôm qua. Bỏ trang chính và trang có không gian tên (``Special:`` ...).
    Link bài Wikipedia chỉ là tín hiệu chủ đề như các nguồn trend khác.
    """
    moment = time.time() if now is None else float(now)
    day = time.strftime("%Y/%m/%d", time.gmtime(moment - 86_400))
    found: list[Candidate] = []
    for project in projects:
        label = f"Wikipedia {project.split('.', 1)[0]}"
        window = _request_window(budget, timeout, warnings, "Wikipedia")
        if window is None:
            break
        request_timeout, request_deadline = window
        url = WIKIPEDIA_TOP_URL.format(project=project, day=day)
        try:
            payload = fetch_json(
                transport,
                url,
                headers=_headers(),
                timeout=request_timeout,
                deadline=request_deadline,
            )
        except HttpError as exc:
            _record_failure(warnings, f"{label}: {exc}")
            continue
        items = payload.get("items") if isinstance(payload, dict) else None
        articles = (
            items[0].get("articles")
            if isinstance(items, list) and items and isinstance(items[0], dict)
            else None
        )
        if not isinstance(articles, list):
            _record_failure(warnings, f"{label}: thiếu danh sách 'articles'")
            continue
        names = [
            entry["article"]
            for entry in articles
            if isinstance(entry, dict)
            and isinstance(entry.get("article"), str)
            and ":" not in entry["article"]
            and entry["article"] not in _WIKI_SKIP
        ][: max(0, limit)]
        scores = _rank_scores(len(names))
        for index, name in enumerate(names):
            title = name.replace("_", " ")
            candidate = _candidate(
                title,
                title,
                f"https://{project}.org/wiki/{urllib.parse.quote(name)}",
                label,
                trend_score=scores[index],
                trend_sources=(label,),
            )
            if candidate is not None:
                found.append(candidate)
    return found


def fetch_trend_news(
    transport: Transport,
    feeds: Sequence[str],
    *,
    limit: int = MAX_ITEMS_PER_SOURCE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    warnings: list[str] | None = None,
    budget: _TimeBudget | None = None,
) -> list[Candidate]:
    """Ứng viên từ mục tin lạ/khoa học; mỗi feed giữ nhãn "Báo <tên báo>"."""
    found: list[Candidate] = []
    for feed in feeds:
        window = _request_window(budget, timeout, warnings, "Tin xu hướng")
        if window is None:
            break
        request_timeout, request_deadline = window
        try:
            items = fetch_news_rss(
                transport,
                feed,
                limit=limit,
                timeout=request_timeout,
                deadline=request_deadline,
            )
        except SourceError as exc:
            _record_failure(warnings, str(exc))
            continue
        scores = _rank_scores(len(items))
        for index, item in enumerate(items):
            found.append(
                replace(
                    item,
                    trend_score=scores[index],
                    trend_sources=(f"Báo {item.publisher}",),
                )
            )
    return found


def _same_topic(first: Candidate, second: Candidate) -> bool:
    same_url = first.url.rstrip("/").casefold() == second.url.rstrip("/").casefold()
    return same_url or same_event(first.title, second.title)


def _combine(
    first: Candidate, second: Candidate, *, prefer: Candidate | None = None
) -> Candidate:
    """Gộp hai ứng viên cùng chủ đề; giữ bản ``prefer`` (nếu có) làm đại diện."""
    if prefer is not None:
        major = prefer
        minor = second if prefer is first else first
    else:
        major, minor = (
            (first, second) if first.trend_score >= second.trend_score else (second, first)
        )
    sources = tuple(dict.fromkeys((*major.trend_sources, *minor.trend_sources)))
    score = min(
        1.0,
        max(first.trend_score, second.trend_score)
        + TREND_SOURCE_BOOST * max(0, len(sources) - 1),
    )
    return replace(
        major,
        summary=major.summary or minor.summary,
        trend_score=round(score, 4),
        trend_sources=sources,
    )


def merge_candidates(items: Iterable[Candidate]) -> list[Candidate]:
    """Gộp chủ đề trùng trong danh sách; chủ đề ở nhiều nguồn/không gian được cộng điểm."""
    merged: list[Candidate] = []
    for item in items:
        for index, existing in enumerate(merged):
            if _same_topic(existing, item):
                merged[index] = _combine(existing, item)
                break
        else:
            merged.append(item)
    return merged


def merge_into_groups(
    groups: list[list[Candidate]], trend_items: Sequence[Candidate]
) -> list[Candidate]:
    """Gắn tín hiệu trend vào ứng viên có sẵn, giữ URL/publisher của bản gốc.

    Ứng viên trend không trùng chủ đề nào được trả về để nơi gọi tự xếp vào nhóm riêng.
    """
    remaining: list[Candidate] = []
    for trend in trend_items:
        merged = False
        for group in groups:
            for index, item in enumerate(group):
                if _same_topic(item, trend):
                    group[index] = _combine(item, trend, prefer=item)
                    merged = True
                    break
            if merged:
                break
        if not merged:
            remaining.append(trend)
    return remaining


def fetch_trend_candidates(
    transport: Transport,
    config: TrendConfig,
    *,
    environ: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> TrendFetchResult:
    """Gom ứng viên từ các nguồn đang bật; nguồn lỗi chỉ thêm cảnh báo."""
    if not isinstance(config, TrendConfig):
        raise TypeError("config phải là TrendConfig")
    if not config.enabled:
        return TrendFetchResult((), ())
    env = os.environ if environ is None else environ
    warnings: list[str] = []
    items: list[Candidate] = []
    budget = _TimeBudget.start(
        config.total_timeout, min(float(timeout), config.request_timeout)
    )

    if config.youtube and config.regions:
        try:
            items.extend(fetch_youtube_trends(
                transport,
                config.regions,
                environ=env,
                timeout=timeout,
                warnings=warnings,
                budget=budget,
            ))
        except SourceError as exc:
            warnings.append(str(exc))
    if config.google_trends and config.regions:
        try:
            items.extend(fetch_google_trends(
                transport,
                config.regions,
                timeout=timeout,
                warnings=warnings,
                budget=budget,
            ))
        except SourceError as exc:
            warnings.append(str(exc))
    if config.reddit and config.reddit_subreddits:
        try:
            items.extend(fetch_reddit_trends(
                transport,
                config.reddit_subreddits,
                timeout=timeout,
                warnings=warnings,
                budget=budget,
            ))
        except SourceError as exc:
            warnings.append(str(exc))
    if config.wikipedia and config.wikipedia_projects:
        items.extend(fetch_wikipedia_trends(
            transport,
            config.wikipedia_projects,
            timeout=timeout,
            warnings=warnings,
            budget=budget,
        ))
    if config.news and config.news_feeds:
        items.extend(fetch_trend_news(
            transport,
            config.news_feeds,
            timeout=timeout,
            warnings=warnings,
            budget=budget,
        ))

    merged = merge_candidates(items)
    merged.sort(key=lambda item: (-item.trend_score, item.title.casefold()))
    return TrendFetchResult(tuple(merged), tuple(warnings))


# ------------------------------------------------------------------ đo nguồn (T074)

MAX_REPORT_WARNINGS_PER_FAMILY = 3
MAX_REPORT_WARNING_CHARS = 160
_FAMILIES = ("YouTube", "Google Trends", "Reddit", "Wikipedia")


def _family(label: str) -> str:
    """Nhóm nguồn của một nhãn ``trend_sources`` hoặc một cảnh báo."""
    for family in _FAMILIES:
        if label.startswith(family):
            return family
    return "Báo/RSS"


def build_trend_report(result: TrendFetchResult, config: TrendConfig, elapsed: float) -> str:
    """Báo cáo Markdown số ứng viên theo nguồn/nước và cảnh báo theo nguồn; không có bí mật.

    Đếm trên ứng viên **đã gộp**: một ứng viên có nhiều nhãn được tính cho mỗi nhãn, nên
    tổng theo nhãn có thể lớn hơn số ứng viên. "Nhiều nguồn" là ứng viên có từ 2 nhãn trở lên,
    tức tín hiệu tốc độ lan (velocity) của phase 04.
    """
    by_label: dict[str, int] = {}
    multi = 0
    for candidate in result.candidates:
        labels = tuple(dict.fromkeys(candidate.trend_sources))
        if len(labels) >= 2:
            multi += 1
        for label in labels:
            by_label[label] = by_label.get(label, 0) + 1
    warnings_by_family: dict[str, list[str]] = {}
    for message in result.warnings:
        warnings_by_family.setdefault(_family(message), []).append(message)

    enabled = [
        name for name, on in (
            ("YouTube", config.youtube), ("Google Trends", config.google_trends),
            ("Reddit", config.reddit), ("Wikipedia", config.wikipedia),
            ("Báo/RSS", config.news),
        ) if on
    ]
    lines = [
        f"Nguồn bật: {', '.join(enabled) or 'không có'} · nước: {', '.join(config.regions)}"
        f" · ngân sách {config.total_timeout:g} s · chạy {elapsed:.1f} s",
        f"Ứng viên sau gộp: {len(result.candidates)} · nhiều nguồn (≥ 2 nhãn): {multi}"
        f" · cảnh báo: {len(result.warnings)}",
        "",
        "| Nguồn | Nhãn | Ứng viên |",
        "|---|---|---|",
    ]
    for label, count in sorted(by_label.items(), key=lambda item: (_family(item[0]), -item[1], item[0])):
        lines.append(f"| {_family(label)} | {label} | {count} |")
    if not by_label:
        lines.append("| — | — | 0 |")
    lines.extend(["", "| Nguồn | Cảnh báo | Ví dụ |", "|---|---|---|"])
    for family in (*_FAMILIES, "Báo/RSS"):
        messages = warnings_by_family.get(family, [])
        examples = "; ".join(
            message.replace("|", "/")[:MAX_REPORT_WARNING_CHARS]
            for message in messages[:MAX_REPORT_WARNINGS_PER_FAMILY]
        )
        lines.append(f"| {family} | {len(messages)} | {examples or '—'} |")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    """``python3 -m content.trends --report``: một lượt lấy trend chỉ đọc rồi in báo cáo nguồn."""
    import argparse

    from content.http import default_transport

    parser = argparse.ArgumentParser(
        prog="python3 -m content.trends",
        description="Đo nguồn xu hướng: một lượt lấy trend chỉ đọc, in số ứng viên theo nguồn.",
    )
    parser.add_argument("--report", action="store_true", help="in báo cáo nguồn (bắt buộc)")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not args.report:
        parser.print_usage()
        return 2
    env = os.environ if environ is None else environ
    try:
        config = TrendConfig.from_env(env)
    except TrendConfigError as exc:
        print(f"Cấu hình trend không hợp lệ: {exc}")
        return 2
    started = time.monotonic()
    result = fetch_trend_candidates(default_transport(), config, environ=env)
    print(build_trend_report(result, config, time.monotonic() - started))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
