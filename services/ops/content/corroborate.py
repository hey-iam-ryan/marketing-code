"""Lấy URL đối chiếu từ Wikipedia Action API, không tải nội dung trang đích."""
from __future__ import annotations

import urllib.parse
from dataclasses import dataclass

from content.domains import source_host
from content.http import HttpError, Transport, fetch_json
from content.policy import is_blocked_domain
from content.sources import Candidate, SourceError, WIKIPEDIA_API_BASE, _headers, _safe_url, _wikipedia_page_url, strip_html
from content.textutil import clean_text

MAX_EVIDENCE_PER_CANDIDATE = 8
_WIKIMEDIA_DOMAINS = frozenset({
    "wikipedia.org", "wikimedia.org", "wikidata.org", "wiktionary.org", "mediawiki.org",
    "wikinews.org", "wikisource.org", "wikiquote.org", "wikibooks.org", "wikiversity.org",
    "wikivoyage.org", "wikifunctions.org", "wikimediafoundation.org",
})


@dataclass(frozen=True)
class Evidence:
    url: str
    title: str
    snippet: str


def evidence_for(transport: Transport, candidate: Candidate, *, language: str, timeout: float) -> tuple[Evidence, ...]:
    wiki = source_host(candidate.url) == "wikipedia.org"
    params = {"action": "query", "format": "json", "formatversion": "2"}
    if wiki:
        path = urllib.parse.urlparse(candidate.url).path
        if not path.startswith("/wiki/") or not path[6:]:
            raise SourceError("URL Wikipedia không có tên trang")
        params.update(titles=urllib.parse.unquote(path[6:]).replace("_", " "), prop="extlinks", ellimit="50")
    else:
        params.update(list="search", srsearch=candidate.title, srlimit="3")
    url = f"{WIKIPEDIA_API_BASE.format(language=language)}?{urllib.parse.urlencode(params)}"
    try:
        payload = fetch_json(transport, url, headers=_headers(), timeout=timeout)
    except HttpError as exc:
        raise SourceError(f"Wikipedia đối chiếu: {exc}") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("query"), dict):
        raise SourceError("Wikipedia đối chiếu: thiếu query")
    query = payload["query"]
    evidence = []
    if wiki:
        pages = query.get("pages")
        if not isinstance(pages, list) or any(not isinstance(page, dict) for page in pages):
            raise SourceError("Wikipedia đối chiếu: pages không hợp lệ")
        for page in pages:
            links = page.get("extlinks", [])
            if not isinstance(links, list):
                raise SourceError("Wikipedia đối chiếu: extlinks không hợp lệ")
            for link in links:
                if isinstance(link, dict) and isinstance(link.get("url"), str):
                    evidence.append(Evidence(link["url"], "", ""))
    else:
        results = query.get("search")
        if not isinstance(results, list):
            raise SourceError("Wikipedia đối chiếu: search không hợp lệ")
        for result in results:
            if not isinstance(result, dict) or not isinstance(result.get("title"), str) or not result["title"].strip():
                continue
            title = clean_text(result["title"])
            if not title:
                continue
            evidence.append(Evidence(_wikipedia_page_url(language, title), title, strip_html(result.get("snippet"))[:300].rstrip()))
    found = []
    seen = {source_host(candidate.url)}
    seen_urls = set()
    for item in evidence:
        raw = clean_text(item.url)
        if raw.startswith("//"):
            raw = "https:" + raw
        url = _safe_url(raw)
        if not url or len(url) > 500:
            continue
        host = source_host(url)
        if not host or is_blocked_domain(url) or (wiki and host in _WIKIMEDIA_DOMAINS) or host in seen or url in seen_urls:
            continue
        if wiki:
            seen.add(host)
        seen_urls.add(url)
        found.append(Evidence(url, clean_text(item.title), clean_text(item.snippet)))
        if len(found) == MAX_EVIDENCE_PER_CANDIDATE:
            break
    return tuple(found)
