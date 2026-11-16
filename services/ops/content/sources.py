"""Lấy ứng viên chuyện từ nguồn có API/RSS (T030, phase 02 mục 1; trend phase 01).

Nguồn hỗ trợ:
- Wikipedia "On this day" (Wikimedia Feed API).
- Wikipedia "Featured" (bài nổi bật + tin trong ngày).
- Wikipedia "Random" (Action API).
- RSS/Atom của báo, danh sách feed do nơi gọi cấu hình.
- Nguồn xu hướng trong ``content.trends`` (YouTube, Google Trends, Reddit, báo lạ/khoa học);
  nơi gọi truyền ``trend_config`` để bật.

Mọi văn bản lấy về được **làm sạch** (bỏ HTML, gộp khoảng trắng, cắt độ dài) và chỉ được
coi là dữ liệu. Không có mạng khi test: mọi lời gọi đi qua ``http.Transport`` truyền vào.
"""
from __future__ import annotations

import html
import re
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from typing import TYPE_CHECKING

from content.domains import source_host
from content.http import (
    DEFAULT_TIMEOUT_SECONDS,
    USER_AGENT,
    HttpError,
    Transport,
    fetch_json,
    fetch_text,
)
from content.policy import is_blocked_domain, is_verification_source
from content.textutil import clean_text

if TYPE_CHECKING:  # tránh vòng import: trends dùng lại helper của module này
    from content.trends import TrendConfig

WIKIMEDIA_FEED_BASE = "https://api.wikimedia.org/feed/v1/wikipedia"
WIKIPEDIA_API_BASE = "https://{language}.wikipedia.org/w/api.php"

TITLE_MAX = 300
SUMMARY_MAX = 1200
MAX_ITEMS_PER_SOURCE = 20

_TITLE_WORD = re.compile(r"[^\W_]+", re.UNICODE)
TITLE_STOPWORDS = frozenset((
    "the and for with from that this have has had was were are but not its their into over "
    "after before says said new will amid about more than they them who what when where how "
    "his her our out one two as at by in of on or to a an is it be "
    "analysis opinion live explainer watch video review interview comment update updates "
    "breaking exclusive letters editorial"
).split())


def title_words(title: str) -> set[str]:
    return {word.casefold() for word in _TITLE_WORD.findall(title)
            if len(word) >= 3 and word.casefold() not in TITLE_STOPWORDS}


def _title_features(title: str) -> tuple[set[str], set[str], str, bool]:
    words = _TITLE_WORD.findall(title)
    content = [(index, word) for index, word in enumerate(words)
               if len(word) >= 3 and word.casefold() not in TITLE_STOPWORDS]
    following = [word for index, word in content if index > 0]
    first = words[0] if words else ""
    title_case = len(following) >= 3 and all(word[0].isupper() for word in following)
    proper = {word.casefold() for index, word in content if index > 0 and word[0].isupper()}
    return ({word.casefold() for _, word in content}, proper,
            first.casefold() if first[:1].isupper() else "", title_case)


def same_event(a: str, b: str) -> bool:
    """Đối chiếu bảo thủ tiêu đề tin tiếng Anh, không xác minh nội dung bài."""
    words_a, proper_a, first_a, title_case_a = _title_features(a)
    words_b, proper_b, first_b, title_case_b = _title_features(b)
    if title_case_a and title_case_b:
        return False
    common = words_a & words_b
    entities = (set() if title_case_a else proper_a) | (set() if title_case_b else proper_b)
    if first_a and first_a == first_b:
        entities.add(first_a)
    return (len(common) >= 3 and bool(common & entities)
            and len(common) / min(len(words_a), len(words_b)) >= 0.4)

# Feed công khai mẫu; Giám đốc có thể thay bằng --rss hoặc STORY_RSS_FEEDS.
DEFAULT_RSS_FEEDS = (
    "https://feeds.bbci.co.uk/news/world/rss.xml",
    "https://www.theguardian.com/world/rss",
    "https://feeds.npr.org/1004/rss.xml",
)


class SourceError(Exception):
    """Không đọc được một nguồn chuyện (mạng, JSON/XML sai hoặc hình dạng lạ)."""


@dataclass(frozen=True)
class Candidate:
    """Một ứng viên chuyện; ``summary`` và ``title`` là dữ liệu không đáng tin.

    ``trend_score`` (0–1) và ``trend_sources`` chỉ được nguồn xu hướng điền; ứng viên từ
    Wikipedia/RSS thường để mặc định. Chúng chỉ là tín hiệu xếp hạng, không phải kiểm chứng.
    """

    title: str
    summary: str
    url: str
    publisher: str
    trend_score: float = 0.0
    trend_sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class FetchResult:
    """Kết quả gom nguồn: ứng viên đã khử trùng + cảnh báo nguồn lỗi (không làm sập lượt chạy)."""

    candidates: tuple[Candidate, ...]
    warnings: tuple[str, ...]
    pool: tuple[Candidate, ...] = ()


class _TextOnly(HTMLParser):
    """Bỏ thẻ HTML nhưng giữ chữ; thêm khoảng trắng ở ranh giới khối."""

    _BLOCK_TAGS = frozenset({"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "section"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() in self._BLOCK_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() in self._BLOCK_TAGS:
            self.parts.append(" ")


def strip_html(value: object) -> str:
    """Chuyển HTML/entity về chữ thuần, gộp khoảng trắng; không bao giờ trả ``None``."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    parser = _TextOnly()
    try:
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
    except Exception:  # HTML hỏng không đáng làm sập cả lượt chạy
        text = re.sub(r"<[^>]*>", " ", text)
    return clean_text(html.unescape(text))


def _clean(value: object, limit: int) -> str:
    return strip_html(value)[:limit].rstrip()


def _safe_url(value: object) -> str:
    """Chỉ nhận URL http/https tuyệt đối; nguồn khác bị bỏ (không có ``javascript:``)."""
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlparse(raw)
    except ValueError:
        return ""
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.netloc:
        return ""
    return raw


def _wikipedia_page_url(language: str, title: str) -> str:
    return f"https://{language}.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'), safe='')}"


def _page_url(page: object, language: str) -> str:
    if not isinstance(page, dict):
        return ""
    content_urls = page.get("content_urls")
    if isinstance(content_urls, dict):
        desktop = content_urls.get("desktop")
        if isinstance(desktop, dict):
            url = _safe_url(desktop.get("page"))
            if url:
                return url
    title = page.get("title")
    if isinstance(title, str) and title.strip():
        return _wikipedia_page_url(language, title.strip())
    return ""


def _candidate(
    title: object,
    summary: object,
    url: object,
    publisher: str,
    *,
    trend_score: float = 0.0,
    trend_sources: tuple[str, ...] = (),
) -> Candidate | None:
    clean_title = _clean(title, TITLE_MAX)
    clean_url = _safe_url(url)
    if not clean_title or not clean_url:
        return None
    return Candidate(
        title=clean_title,
        summary=_clean(summary, SUMMARY_MAX),
        url=clean_url,
        publisher=publisher,
        trend_score=trend_score,
        trend_sources=trend_sources,
    )


def _feed_url(language: str, path: str) -> str:
    return f"{WIKIMEDIA_FEED_BASE}/{urllib.parse.quote(language, safe='')}/{path}"


def fetch_wikipedia_onthisday(
    transport: Transport,
    *,
    day: date | None = None,
    language: str = "en",
    limit: int = MAX_ITEMS_PER_SOURCE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> list[Candidate]:
    """Ứng viên từ Wikipedia "On this day" (selected)."""
    day = day or date.today()
    url = _feed_url(language, f"onthisday/selected/{day.month:02d}/{day.day:02d}")
    try:
        payload = fetch_json(transport, url, headers=_headers(), timeout=timeout)
    except HttpError as exc:
        raise SourceError(f"Wikipedia On this day: {exc}") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("selected"), list):
        raise SourceError("Wikipedia On this day: thiếu danh sách 'selected'")

    found: list[Candidate] = []
    for item in payload["selected"][: max(0, limit)]:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        year = item.get("year")
        pages = item.get("pages")
        page = pages[0] if isinstance(pages, list) and pages else None
        summary = text
        if isinstance(year, int) and isinstance(text, str):
            summary = f"Năm {year}: {text}"
        candidate = _candidate(text, summary, _page_url(page, language), "Wikipedia")
        if candidate is not None:
            found.append(candidate)
    return found


def fetch_wikipedia_featured(
    transport: Transport,
    *,
    day: date | None = None,
    language: str = "en",
    limit: int = MAX_ITEMS_PER_SOURCE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> list[Candidate]:
    """Ứng viên từ Wikipedia "Featured": bài nổi bật (tfa) và tin trong ngày."""
    day = day or date.today()
    url = _feed_url(language, f"featured/{day.year}/{day.month:02d}/{day.day:02d}")
    try:
        payload = fetch_json(transport, url, headers=_headers(), timeout=timeout)
    except HttpError as exc:
        raise SourceError(f"Wikipedia Featured: {exc}") from None
    if not isinstance(payload, dict):
        raise SourceError("Wikipedia Featured: phản hồi không phải object JSON")

    found: list[Candidate] = []
    article = payload.get("tfa")
    if isinstance(article, dict):
        candidate = _candidate(
            article.get("titles", {}).get("normalized")
            if isinstance(article.get("titles"), dict)
            else article.get("title"),
            article.get("extract"),
            _page_url(article, language),
            "Wikipedia",
        )
        if candidate is not None:
            found.append(candidate)

    news = payload.get("news")
    if isinstance(news, list):
        for item in news:
            if not isinstance(item, dict):
                continue
            links = item.get("links")
            page = links[0] if isinstance(links, list) and links else None
            candidate = _candidate(
                item.get("story"), item.get("story"), _page_url(page, language), "Wikipedia"
            )
            if candidate is not None:
                found.append(candidate)
            if len(found) >= limit:
                break
    return found[: max(0, limit)]


def fetch_wikipedia_random(
    transport: Transport,
    *,
    language: str = "en",
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> list[Candidate]:
    """Một bài Wikipedia ngẫu nhiên qua Action API, không theo redirect."""
    params = {
        "action": "query", "format": "json", "formatversion": "2",
        "generator": "random", "grnnamespace": "0", "grnlimit": "1",
        "prop": "extracts|info", "exintro": "1", "explaintext": "1",
        "exsentences": "3", "inprop": "url",
    }
    url = f"{WIKIPEDIA_API_BASE.format(language=language)}?{urllib.parse.urlencode(params)}"
    try:
        payload = fetch_json(transport, url, headers=_headers(), timeout=timeout)
    except HttpError as exc:
        raise SourceError(f"Wikipedia Random: {exc}") from None
    if not isinstance(payload, dict):
        raise SourceError("Wikipedia Random: phản hồi không phải object JSON")
    query = payload.get("query", {})
    if not isinstance(query, dict):
        raise SourceError("Wikipedia Random: query không hợp lệ")
    pages = query.get("pages", [])
    if not isinstance(pages, list):
        raise SourceError("Wikipedia Random: pages không hợp lệ")
    if not pages:
        return []
    page = pages[0]
    if not isinstance(page, dict):
        raise SourceError("Wikipedia Random: trang không hợp lệ")
    page_url = _safe_url(page.get("fullurl")) or _safe_url(page.get("canonicalurl"))
    if urllib.parse.urlparse(page_url).scheme.casefold() != "https":
        return []
    candidate = _candidate(page.get("title"), page.get("extract"), page_url, "Wikipedia")
    return [candidate] if candidate is not None else []


def _headers() -> dict[str, str]:
    # Wikimedia yêu cầu User-Agent mô tả ứng dụng; không chứa bí mật hay thông tin cá nhân.
    return {"User-Agent": USER_AGENT}


def _local_name(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1].casefold()


def _first_child_text(node: ET.Element, names: Iterable[str]) -> str:
    wanted = {name.casefold() for name in names}
    for child in list(node):
        if _local_name(child.tag) in wanted:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _atom_link(node: ET.Element) -> str:
    for child in list(node):
        if _local_name(child.tag) != "link":
            continue
        href = child.attrib.get("href", "").strip()
        rel = child.attrib.get("rel", "alternate").strip().casefold()
        if href and rel in {"", "alternate"}:
            return href
    return ""


def _parse_feed(text: str, feed_url: str) -> list[Candidate]:
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.IGNORECASE):
        raise SourceError("RSS/Atom không hợp lệ: không cho phép DOCTYPE hoặc ENTITY")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise SourceError(f"RSS/Atom không hợp lệ: {exc}") from None

    publisher = ""
    entries: list[ET.Element] = []
    root_name = _local_name(root.tag)
    if root_name == "rss":
        channel = next((child for child in root if _local_name(child.tag) == "channel"), None)
        if channel is None:
            raise SourceError("RSS thiếu phần 'channel'")
        publisher = _clean(_first_child_text(channel, ("title",)), TITLE_MAX)
        entries = [child for child in channel if _local_name(child.tag) == "item"]
    elif root_name == "feed":
        publisher = _clean(_first_child_text(root, ("title",)), TITLE_MAX)
        entries = [child for child in root if _local_name(child.tag) == "entry"]
    else:
        # RSS 1.0/RDF: item nằm trực tiếp dưới root, có namespace.
        entries = [child for child in root.iter() if _local_name(child.tag) == "item"]
        if not entries:
            raise SourceError(f"không nhận ra định dạng feed ({root_name})")

    if not publisher:
        host = urllib.parse.urlparse(feed_url).hostname or ""
        publisher = host[4:] if host.startswith("www.") else host or "RSS"

    found: list[Candidate] = []
    for item in entries:
        title = _first_child_text(item, ("title",))
        description = _first_child_text(item, ("description", "summary", "content"))
        link = _first_child_text(item, ("link",)) or _atom_link(item)
        if not link:
            guid = _first_child_text(item, ("guid", "id"))
            link = guid if _safe_url(guid) else ""
        candidate = _candidate(title, description or title, link, publisher)
        if candidate is not None:
            found.append(candidate)
    return found


def fetch_news_rss(
    transport: Transport,
    feed_url: str,
    *,
    limit: int = MAX_ITEMS_PER_SOURCE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    deadline: float | None = None,
) -> list[Candidate]:
    """Ứng viên từ một feed RSS/Atom; lỗi được gói trong ``SourceError``."""
    safe_feed = _safe_url(feed_url)
    if not safe_feed:
        raise SourceError("feed URL phải là http/https tuyệt đối")
    if is_blocked_domain(safe_feed):
        raise SourceError(
            "feed thuộc tên miền bị chặn (YouTube/TikTok/Facebook/X): "
            f"{_display_feed(safe_feed)}"
        )
    try:
        text = fetch_text(
            transport,
            safe_feed,
            headers=_headers(),
            timeout=timeout,
            deadline=deadline,
        )
    except HttpError as exc:
        raise SourceError(f"{_display_feed(feed_url)}: {exc}") from None
    candidates = _parse_feed(text, safe_feed)
    return candidates[: max(0, limit)]


def _display_feed(feed_url: str) -> str:
    host = urllib.parse.urlparse(feed_url).hostname or feed_url
    return host[4:] if host.startswith("www.") else host


def _interleave(groups: Sequence[Sequence[Candidate]], limit: int) -> list[Candidate]:
    """Xen kẽ nguồn để top không bị một nguồn chiếm hết; khử trùng theo URL và sự kiện.

    Tin cùng sự kiện ở báo khác vẫn nằm trong ``pool`` để làm nguồn đối chiếu.
    """
    queues = [list(group) for group in groups if group]
    result: list[Candidate] = []
    seen: set[str] = set()
    while queues and len(result) < limit:
        progressed = False
        for queue in list(queues):
            while queue:
                item = queue.pop(0)
                key = item.url.rstrip("/").casefold()
                if key in seen or any(same_event(item.title, chosen.title) for chosen in result):
                    continue
                seen.add(key)
                result.append(item)
                progressed = True
                break
            if len(result) >= limit:
                break
        if not progressed:
            break
        queues = [queue for queue in queues if queue]
    return result


def fetch_candidates(
    transport: Transport,
    *,
    limit: int = 10,
    rss_feeds: Sequence[str] | None = None,
    include_wikipedia: bool = True,
    day: date | None = None,
    language: str = "en",
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    trend_config: "TrendConfig | None" = None,
    environ: Mapping[str, str] | None = None,
) -> FetchResult:
    """Gom tối đa ``limit`` ứng viên từ Wikipedia, RSS và nguồn xu hướng đang bật.

    Nguồn lỗi được ghi vào ``warnings`` và bỏ qua; chỉ khi **không nguồn nào** trả ứng
    viên thì kết quả rỗng (nơi gọi tự báo cho Giám đốc). Ứng viên trend trùng chủ đề với
    ứng viên có sẵn được gộp tín hiệu vào bản gốc; một phần ``limit`` chỉ được giữ cho
    trend có URL bài báo thật, còn trend chỉ có link mạng xã hội/Google không chiếm chỗ.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit phải là số nguyên >= 1")
    day = day or date.today()
    feeds = list(DEFAULT_RSS_FEEDS if rss_feeds is None else rss_feeds)
    groups: list[list[Candidate]] = []
    warnings: list[str] = []
    pool: list[Candidate] = []
    rss_groups: list[list[Candidate]] = []

    if include_wikipedia:
        wikipedia_fetches = (
            lambda: fetch_wikipedia_onthisday(
                transport, day=day, language=language, timeout=timeout
            ),
            lambda: fetch_wikipedia_featured(
                transport, day=day, language=language, timeout=timeout
            ),
            lambda: fetch_wikipedia_random(transport, language=language, timeout=timeout),
        )
        for fetch_source in wikipedia_fetches:
            try:
                items = fetch_source()
            except SourceError as exc:
                warnings.append(str(exc))
                continue
            if items:
                groups.append(items)

    for feed in feeds:
        try:
            items = fetch_news_rss(transport, feed, timeout=timeout)
        except SourceError as exc:
            warnings.append(str(exc))
            continue
        if items:
            rss_groups.append(items)
            pool.extend(items)

    for items in rss_groups:
        groups.append(sorted(items, key=lambda item: not any(
            source_host(item.url) != source_host(other.url)
            and same_event(item.title, other.title) for other in pool
        )))

    trend_group: list[Candidate] = []
    if trend_config is not None and trend_config.enabled:
        from content.trends import fetch_trend_candidates, merge_into_groups

        trend_result = fetch_trend_candidates(
            transport, trend_config, environ=environ, timeout=timeout
        )
        warnings.extend(trend_result.warnings)
        # Chỉ URL bài báo mới làm nguồn đối chiếu; watch YouTube, permalink Reddit và
        # Google Trends không phải nguồn độc lập. Ứng viên vẫn giữ URL gốc của mình.
        pool.extend(
            item for item in trend_result.candidates
            if is_verification_source(item.url)
        )
        trend_group = merge_into_groups(groups, trend_result.candidates)
        trend_group.sort(key=lambda item: (-item.trend_score, item.title.casefold()))

    selected: list[Candidate] = []
    # Chỉ giữ chỗ cho trend có URL bài báo thật; trend chỉ có link mạng xã hội/Google
    # không thể kiểm chứng nên không được đẩy ứng viên kiểm chứng được ra khỏi top nhỏ.
    verifiable_trends = [item for item in trend_group if is_verification_source(item.url)]
    if verifiable_trends:
        quota = min(len(verifiable_trends), max(1, limit // 3))
        selected.extend(verifiable_trends[:quota])
        selected.extend(_interleave(groups, limit - quota))
    else:
        selected = _interleave(groups, limit)
    if len(selected) < limit:
        seen = {item.url.rstrip("/").casefold() for item in selected}
        for item in trend_group:
            key = item.url.rstrip("/").casefold()
            if key in seen:
                continue
            seen.add(key)
            selected.append(item)
            if len(selected) >= limit:
                break

    return FetchResult(
        candidates=tuple(selected[:limit]),
        warnings=tuple(warnings),
        pool=tuple(pool),
    )
