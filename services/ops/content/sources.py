"""Lấy ứng viên chuyện từ nguồn có API/RSS (T030, phase 02 mục 1).

Nguồn hỗ trợ:
- Wikipedia "On this day" (Wikimedia Feed API).
- Wikipedia "Featured" (bài nổi bật + tin trong ngày).
- Wikipedia "Random" (Action API generator + plain-text extract).
- RSS/Atom của báo, danh sách feed do nơi gọi cấu hình.

Mọi văn bản lấy về được **làm sạch** (bỏ HTML, gộp khoảng trắng, cắt độ dài) và chỉ được
coi là dữ liệu. Không có mạng khi test: mọi lời gọi đi qua ``http.Transport`` truyền vào.
"""
from __future__ import annotations

import html
import re
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from html.parser import HTMLParser

from content.domains import source_host
from content.http import (
    DEFAULT_TIMEOUT_SECONDS,
    MAX_RESPONSE_BYTES,
    USER_AGENT,
    HttpError,
    Transport,
    fetch_json,
    fetch_text,
)
from content.policy import is_blocked_domain
from content.textutil import clean_text

WIKIMEDIA_FEED_BASE = "https://api.wikimedia.org/feed/v1/wikipedia"
WIKIPEDIA_API_BASE = "https://{language}.wikipedia.org/w/api.php"

TITLE_MAX = 300
SUMMARY_MAX = 1200
MAX_ITEMS_PER_SOURCE = 20
MAX_REFERENCES_PER_CANDIDATE = 8
MAX_REFERENCE_URL_LENGTH = 500
WIKIPEDIA_REFERENCE_FETCH_LIMIT = 50
RSS_REFERENCE_MIN_JACCARD = 0.25
RSS_REFERENCE_MIN_SHARED_TOKENS = 3
_WIKIMEDIA_DOMAINS = frozenset({"wikipedia.org", "wikimedia.org", "wikidata.org"})
_TOKEN_RE = re.compile(r"[a-z0-9]+")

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
    """Một ứng viên chuyện; ``summary``, ``title`` và ``references`` là dữ liệu không đáng tin.

    ``references`` do code lấy từ nguồn (Wikipedia hoặc ghép RSS), nên chỉ chứng minh URL
    có thật; nó **không** chứng minh nội dung trang ủng hộ tình tiết mà model khai.
    """

    title: str
    summary: str
    url: str
    publisher: str
    feed_url: str = ""
    references: tuple[str, ...] = ()


@dataclass(frozen=True)
class FetchResult:
    """Kết quả gom nguồn: ứng viên đã khử trùng + cảnh báo nguồn lỗi (không làm sập lượt chạy)."""

    candidates: tuple[Candidate, ...]
    warnings: tuple[str, ...]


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
    feed_url: str = "",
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
        feed_url=feed_url,
    )


def _has_control_characters(value: str) -> bool:
    """True nếu chuỗi chứa ký tự điều khiển (``\\n``, ``\\r``, ``\\t``, NUL, DEL…)."""
    return any(ord(char) < 0x20 or ord(char) == 0x7F for char in value)


def filter_reference_urls(
    urls: Iterable[object],
    candidate_url: str,
    *,
    limit: int = MAX_REFERENCES_PER_CANDIDATE,
) -> tuple[str, ...]:
    """Chỉ giữ tham chiếu HTTPS an toàn, tối đa một URL mỗi domain đăng ký.

    Loại URL không phải HTTPS tuyệt đối, có credentials, chứa ký tự điều khiển/xuống dòng,
    dài quá ``MAX_REFERENCE_URL_LENGTH`` ký tự, trùng domain ứng viên, thuộc
    Wikipedia/Wikimedia/Wikidata hoặc domain bị chặn. URL giữ lại chỉ chứng minh URL có
    thật, không chứng minh nội dung ủng hộ tình tiết.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        raise ValueError("limit phải là số nguyên >= 0")
    if limit == 0:
        return ()

    candidate_domain = source_host(candidate_url)
    seen_domains: set[str] = set()
    accepted: list[str] = []
    for value in urls:
        safe = _safe_url(value)
        if (
            not safe
            or len(safe) > MAX_REFERENCE_URL_LENGTH
            or _has_control_characters(safe)
        ):
            continue
        try:
            parsed = urllib.parse.urlsplit(safe)
            # URL tham chiếu đến prompt không được chứa credentials hoặc port lỗi.
            if parsed.scheme.casefold() != "https" or parsed.username or parsed.password:
                continue
            parsed.port
        except ValueError:
            continue

        domain = source_host(safe)
        if (
            not domain
            or domain == candidate_domain
            or domain in _WIKIMEDIA_DOMAINS
            or is_blocked_domain(safe)
            or domain in seen_domains
        ):
            continue
        seen_domains.add(domain)
        accepted.append(safe)
        if len(accepted) >= limit:
            break
    return tuple(accepted)


def _wikipedia_language(language: str) -> str:
    normalized = language.casefold()
    if len(normalized) > 32 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", normalized):
        raise SourceError("Wikipedia references: mã ngôn ngữ không hợp lệ")
    return normalized


def fetch_wikipedia_references(
    transport: Transport,
    candidate: Candidate,
    *,
    language: str = "en",
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[str, ...]:
    """Lấy external links của đúng một bài bằng một Action API request giới hạn.

    Gửi ``redirects=1`` để tiêu đề chuyển hướng vẫn trả extlinks của bài đích.
    """
    language = _wikipedia_language(language)
    page_url = urllib.parse.urlsplit(candidate.url)
    if (
        page_url.scheme.casefold() != "https"
        or page_url.hostname != f"{language}.wikipedia.org"
        or not page_url.path.startswith("/wiki/")
    ):
        raise SourceError("Wikipedia references: URL bài không thuộc Wikipedia đã chọn")
    page_title = urllib.parse.unquote(page_url.path[len("/wiki/") :]).replace("_", " ").strip()
    if not page_title:
        raise SourceError("Wikipedia references: URL bài thiếu tiêu đề")
    url = WIKIPEDIA_API_BASE.format(language=language)
    url += "?" + urllib.parse.urlencode(
        {
            "action": "query",
            "prop": "extlinks",
            "titles": page_title,
            "ellimit": WIKIPEDIA_REFERENCE_FETCH_LIMIT,
            "elprotocol": "https",
            "redirects": 1,
            "format": "json",
            "formatversion": 2,
        }
    )
    try:
        payload = fetch_json(
            transport,
            url,
            headers=_headers(),
            timeout=timeout,
            max_bytes=MAX_RESPONSE_BYTES,
        )
    except HttpError as exc:
        raise SourceError(f"Wikipedia references: {exc}") from None

    query = payload.get("query") if isinstance(payload, dict) else None
    pages = query.get("pages") if isinstance(query, dict) else None
    if isinstance(pages, dict):
        page_values = list(pages.values())
    elif isinstance(pages, list):
        page_values = pages
    else:
        raise SourceError("Wikipedia references: phản hồi thiếu danh sách trang")

    links: list[object] = []
    for page in page_values:
        if not isinstance(page, dict):
            continue
        extlinks = page.get("extlinks")
        if not isinstance(extlinks, list):
            continue
        for item in extlinks:
            if isinstance(item, str):
                links.append(item)
            elif isinstance(item, dict):
                links.append(item.get("*", item.get("url")))
    return filter_reference_urls(links, candidate.url)


def _normalized_tokens(candidate: Candidate) -> set[str]:
    text = unicodedata.normalize(
        "NFKD", f"{candidate.title} {candidate.summary}".casefold()
    ).replace("đ", "d")
    text = "".join(char for char in text if not unicodedata.combining(char))
    return {token for token in _TOKEN_RE.findall(text) if len(token) >= 3}


def _rss_similarity(left: Candidate, right: Candidate) -> tuple[float, int]:
    left_tokens = _normalized_tokens(left)
    right_tokens = _normalized_tokens(right)
    shared = left_tokens & right_tokens
    union = left_tokens | right_tokens
    return (len(shared) / len(union) if union else 0.0, len(shared))


def _feed_identity(feed_url: str) -> tuple[str, str, int | None, str, str]:
    parsed = urllib.parse.urlsplit(feed_url)
    return (
        parsed.scheme.casefold(),
        (parsed.hostname or "").casefold(),
        parsed.port,
        parsed.path.rstrip("/"),
        parsed.query,
    )


def _add_rss_references(
    candidates: Sequence[Candidate], *, pool: Sequence[Candidate] | None = None
) -> list[Candidate]:
    """Ghép RSS cùng chuyện từ feed/domain khác, chỉ bằng nội dung đã lấy trong lượt.

    Không gọi mạng thêm. Chỉ ứng viên RSS có *cùng chuyện* ở một feed khác mới có
    references, nên ứng viên RSS chỉ qua được fact check khi báo khác đưa tin cùng chuyện;
    lượt ``--no-wikipedia`` hoặc một feed duy nhất có thể ra 0 chuyện. Đường chính để có
    nguồn thứ hai là Wikipedia.
    """
    source_pool = pool if pool is not None else candidates
    rss_candidates = [item for item in source_pool if item.feed_url]
    result: list[Candidate] = []
    for candidate in candidates:
        if not candidate.feed_url:
            result.append(candidate)
            continue
        reference_urls: list[str] = list(candidate.references)
        candidate_domain = source_host(candidate.url)
        candidate_feed = _feed_identity(candidate.feed_url)
        for other in rss_candidates:
            if other is candidate or _feed_identity(other.feed_url) == candidate_feed:
                continue
            if source_host(other.url) == candidate_domain:
                continue
            similarity, shared_tokens = _rss_similarity(candidate, other)
            if (
                similarity >= RSS_REFERENCE_MIN_JACCARD
                and shared_tokens >= RSS_REFERENCE_MIN_SHARED_TOKENS
            ):
                reference_urls.append(other.url)
        result.append(
            replace(
                candidate,
                references=filter_reference_urls(
                    reference_urls, candidate.url, limit=MAX_REFERENCES_PER_CANDIDATE
                ),
            )
        )
    return result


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
    """Bài ngẫu nhiên + extract qua Action API, không gọi endpoint REST redirect."""
    language = _wikipedia_language(language)
    url = WIKIPEDIA_API_BASE.format(language=language) + "?" + urllib.parse.urlencode(
        {
            "action": "query",
            "generator": "random",
            "grnnamespace": 0,
            "grnlimit": 1,
            "prop": "extracts",
            "exintro": 1,
            "explaintext": 1,
            "exchars": SUMMARY_MAX,
            "format": "json",
            "formatversion": 2,
        }
    )
    try:
        payload = fetch_json(transport, url, headers=_headers(), timeout=timeout)
    except HttpError as exc:
        raise SourceError(f"Wikipedia Random: {exc}") from None
    query = payload.get("query") if isinstance(payload, dict) else None
    pages = query.get("pages") if isinstance(query, dict) else None
    if isinstance(pages, dict):
        page = next(iter(pages.values()), None)
    elif isinstance(pages, list):
        page = pages[0] if pages else None
    else:
        raise SourceError("Wikipedia Random: phản hồi thiếu danh sách trang")
    if not isinstance(page, dict):
        return []
    candidate = _candidate(
        page.get("title"), page.get("extract"), _page_url(page, language), "Wikipedia"
    )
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
        candidate = _candidate(
            title, description or title, link, publisher, feed_url=feed_url
        )
        if candidate is not None:
            found.append(candidate)
    return found


def fetch_news_rss(
    transport: Transport,
    feed_url: str,
    *,
    limit: int = MAX_ITEMS_PER_SOURCE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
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
        text = fetch_text(transport, safe_feed, headers=_headers(), timeout=timeout)
    except HttpError as exc:
        raise SourceError(f"{_display_feed(feed_url)}: {exc}") from None
    candidates = _parse_feed(text, safe_feed)
    return candidates[: max(0, limit)]


def _display_feed(feed_url: str) -> str:
    host = urllib.parse.urlparse(feed_url).hostname or feed_url
    return host[4:] if host.startswith("www.") else host


def _interleave(groups: Sequence[Sequence[Candidate]], limit: int) -> list[Candidate]:
    """Xen kẽ nguồn để top không bị một nguồn chiếm hết; khử trùng theo URL."""
    queues = [list(group) for group in groups if group]
    result: list[Candidate] = []
    seen: set[str] = set()
    while queues and len(result) < limit:
        progressed = False
        for queue in list(queues):
            while queue:
                item = queue.pop(0)
                key = item.url.rstrip("/").casefold()
                if key in seen:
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
    with_references: bool = False,
    day: date | None = None,
    language: str = "en",
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> FetchResult:
    """Gom tối đa ``limit`` ứng viên từ Wikipedia và danh sách feed cấu hình.

    Nguồn lỗi được ghi vào ``warnings`` và bỏ qua; chỉ khi **không nguồn nào** trả ứng
    viên thì kết quả rỗng (nơi gọi tự báo cho Giám đốc).

    ``with_references=False`` (mặc định) không gọi thêm request và trả ``references`` rỗng,
    để Planner và caller khác giữ nguyên số request. Chỉ pipeline T030 bật ``True``: mỗi
    ứng viên Wikipedia được chọn tốn thêm một request Action API ``prop=extlinks``; ứng viên
    RSS được ghép trong cùng dữ liệu đã lấy, không tốn request.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit phải là số nguyên >= 1")
    day = day or date.today()
    feeds = list(DEFAULT_RSS_FEEDS if rss_feeds is None else rss_feeds)
    groups: list[list[Candidate]] = []
    warnings: list[str] = []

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
            groups.append(items)

    selected = _interleave(groups, limit)
    if not with_references:
        return FetchResult(candidates=tuple(selected), warnings=tuple(warnings))

    fetched_rss_candidates = [item for group in groups for item in group if item.feed_url]
    grounded: list[Candidate] = []
    for index, candidate in enumerate(selected, start=1):
        if candidate.publisher.casefold() != "wikipedia":
            grounded.append(candidate)
            continue
        try:
            references = fetch_wikipedia_references(
                transport, candidate, language=language, timeout=timeout
            )
        except SourceError as exc:
            warnings.append(f"Wikipedia references cho ứng viên {index}: {exc}")
            grounded.append(candidate)
            continue
        grounded.append(replace(candidate, references=references))

    return FetchResult(
        candidates=tuple(_add_rss_references(grounded, pool=fetched_rss_candidates)),
        warnings=tuple(warnings),
    )
