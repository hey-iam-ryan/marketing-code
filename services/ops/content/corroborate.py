"""Lấy URL đối chiếu từ Wikipedia Action API, không tải nội dung trang đích."""
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Sequence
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


_STOPWORDS = frozenset("the and for with from that this have has had was were are but not its their into over after before says said new will amid about more than they them who what when where how his her our out one two as at by in of on or to a an is it be".split())
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_REF_OPEN = re.compile(r"<ref\b[^<>]*>", re.IGNORECASE)
_REF_CLOSE = re.compile(r"</ref\s*>", re.IGNORECASE)
_REF_NAME = re.compile(r"\bname\s*=\s*(?:\"([^\"]+)\"|'([^']+)'|([^\s/>]+))", re.IGNORECASE)
_URL = re.compile(r"https?://[^\s\]<>|}]+", re.IGNORECASE)


def _words(text: str, minimum: int) -> set[str]:
    return {word.casefold() for word in _WORD.findall(text)
            if len(word) >= minimum and word.casefold() not in _STOPWORDS}


def _plain_context(text: str) -> str:
    # Strip nested templates in one pass, including malformed unclosed templates.
    output = []
    depth = 0
    i = 0
    while i < len(text):
        pair = text[i:i + 2]
        if pair == "{{":
            depth += 1
            i += 2
        elif pair == "}}" and depth:
            depth -= 1
            i += 2
        else:
            if not depth:
                output.append(text[i])
            i += 1
    text = "".join(output)
    text = re.sub(r"\[\[([^\[\]]+)\]\]", lambda m: m.group(1).split("|")[-1], text)
    text = re.sub(r"'{2,3}", "", text)
    return clean_text(strip_html(text))[-300:]


def _ref_target(body: str) -> tuple[str, str]:
    if re.search(r"{{\s*cite\b", body, re.IGNORECASE):
        url = re.search(r"(?:{{[^|{}]*|\|)\s*url\s*=\s*([^|{}\n]+)", body, re.IGNORECASE)
        title = re.search(r"(?:{{[^|{}]*|\|)\s*title\s*=\s*([^|{}\n]+)", body, re.IGNORECASE)
        if url:
            return url.group(1).strip(), title.group(1).strip() if title else ""
    link = re.search(r"\[(https?://[^\s\]]+)(?:\s+([^\]]*))?\]", body, re.IGNORECASE)
    if link:
        return link.group(1), (link.group(2) or "").strip()
    url = _URL.search(body)
    return (url.group(0), "") if url else ("", "")


def _wikitext_references(text: str) -> list[tuple[str, str, str]]:
    references = []
    named: dict[str, tuple[str, str]] = {}
    position = 0
    previous_end = 0
    for _ in range(500):
        match = _REF_OPEN.search(text, position)
        if not match:
            break
        tag = match.group(0)
        name_match = _REF_NAME.search(tag)
        name = next((part for part in name_match.groups() if part is not None), "") if name_match else ""
        if tag.rstrip().endswith("/>"):
            end = match.end()
            target = named.get(name, ("", ""))
        else:
            close = _REF_CLOSE.search(text, match.end())
            if not close:
                break
            body_end = close.start()
            end = close.end()
            target = _ref_target(text[match.end():body_end])
            if name and target[0]:
                named[name] = target
        segment = text[previous_end:match.start()]
        boundary = max(segment.rfind(". ") + 2 if ". " in segment else 0,
                       segment.rfind("\n") + 1)
        if target[0]:
            references.append((*target, _plain_context(segment[boundary:])))
        previous_end = end
        position = end
    return references


def _proper_words(title: str) -> set[str]:
    words = list(_WORD.finditer(title))
    return {match.group().casefold() for match in words[1:]
            if len(match.group()) >= 3 and match.group()[0].isupper()
            and match.group().casefold() not in _STOPWORDS}


def _rss_evidence(candidate: Candidate, pool: Sequence[Candidate]) -> list[Evidence]:
    words = _words(candidate.title, 3)
    proper = _proper_words(candidate.title)
    matches = []
    for item in pool:
        if source_host(item.url) == source_host(candidate.url):
            continue
        common = words & _words(item.title, 3)
        if len(common) >= 2 and proper & _proper_words(item.title) & common:
            matches.append((len(common), item))
    matches.sort(key=lambda match: -match[0])
    evidence = []
    seen = {source_host(candidate.url)}
    for _, item in matches:
        url = _safe_url(item.url)
        host = source_host(url) if url else ""
        if not host or host in seen or len(url) > 500 or is_blocked_domain(url):
            continue
        seen.add(host)
        evidence.append(Evidence(url, item.title, item.summary[:300]))
        if len(evidence) == 3:
            break
    return evidence


def evidence_for(transport: Transport, candidate: Candidate, *, language: str, timeout: float,
                 pool: Sequence[Candidate] = ()) -> tuple[Evidence, ...]:
    wiki = source_host(candidate.url) == "wikipedia.org"
    params = {"action": "query", "format": "json", "formatversion": "2"}
    if wiki:
        path = urllib.parse.urlparse(candidate.url).path
        if not path.startswith("/wiki/") or not path[6:]:
            raise SourceError("URL Wikipedia không có tên trang")
        params.update(titles=urllib.parse.unquote(path[6:]).replace("_", " "),
                      prop="revisions", rvprop="content", rvslots="main")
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
    evidence = [] if wiki else _rss_evidence(candidate, pool)
    if wiki:
        pages = query.get("pages")
        if not isinstance(pages, list) or not pages or not isinstance(pages[0], dict):
            raise SourceError("Wikipedia đối chiếu: pages không hợp lệ")
        page = pages[0]
        if "missing" in page:
            return ()
        try:
            revisions = page["revisions"]
            content = revisions[0]["slots"]["main"]["content"]
            if not isinstance(content, str):
                raise TypeError
        except (KeyError, IndexError, TypeError):
            raise SourceError("Wikipedia đối chiếu: content không hợp lệ") from None
        terms = _words(candidate.title + " " + candidate.summary, 4)
        references = _wikitext_references(content)
        references.sort(key=lambda ref: -len(terms & _words(ref[2], 4)))
        evidence.extend(Evidence(*ref) for ref in references)
    else:
        results = query.get("search")
        if not isinstance(results, list):
            raise SourceError("Wikipedia đối chiếu: search không hợp lệ")
        for result in results:
            if not isinstance(result, dict) or not isinstance(result.get("title"), str) or not result["title"].strip():
                continue
            title = clean_text(result["title"])
            if title:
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
