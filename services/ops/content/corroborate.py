"""Lấy URL đối chiếu từ Wikipedia Action API, không tải nội dung trang đích."""
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass

from content.domains import source_host
from content.http import HttpError, Transport, fetch_json
from content.gdelt import excluded_domain, search_articles
from content.policy import is_blocked_domain, is_verification_source
from content.sources import (Candidate, SourceError, WIKIPEDIA_API_BASE, _headers, _safe_url,
                             TITLE_STOPWORDS, _wikipedia_page_url, same_event, strip_html, title_words)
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


_STOPWORDS = TITLE_STOPWORDS
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_REF_OPEN = re.compile(r"<ref\b[^<>]*>", re.IGNORECASE)
_REF_CLOSE = re.compile(r"</ref\s*>", re.IGNORECASE)
_REF_NAME = re.compile(r"\bname\s*=\s*(?:\"([^\"]+)\"|'([^']+)'|([^\s/>]+))", re.IGNORECASE)
_URL = re.compile(r"https?://[^\s\]<>|}]{1,493}(?![^\s\]<>|}])", re.IGNORECASE)


def _words(text: str, minimum: int) -> set[str]:
    return {word.casefold() for word in _WORD.findall(text)
            if len(word) >= minimum and word.casefold() not in _STOPWORDS}


def _plain_context(text: str) -> str:
    # Strip nested templates in one pass, including malformed unclosed templates.
    output = []
    depth = 0
    file_depth = 0
    i = 0
    while i < len(text):
        pair = text[i:i + 2]
        if not depth and not file_depth and pair == "[[" and text[i + 2:i + 8].lower().startswith(("file:", "image:")):
            file_depth = 1
            i += 2
        elif file_depth and text[i] == "\n":
            # An unclosed file link must not swallow the rest of the paragraph.
            file_depth = 0
        elif file_depth and pair == "[[":
            file_depth += 1
            i += 2
        elif file_depth and pair == "]]":
            file_depth -= 1
            i += 2
        elif file_depth:
            i += 1
        elif pair == "{{":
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
    body = body[:4000]
    if re.search(r"{{\s*cite\b", body, re.IGNORECASE):
        fields = {}
        for part in body.split("|")[1:]:
            key, separator, value = part.partition("=")
            if separator and key.strip().casefold() in {"url", "title"}:
                fields.setdefault(key.strip().casefold(), value.split("}", 1)[0].split("\n", 1)[0].strip())
        if fields.get("url"):
            return ((fields["url"], fields.get("title", "")[:300])
                    if len(fields["url"]) <= 500 else ("", ""))
    link = re.search(r"\[(https?://[^\s\]<>|}]{1,493})(?:[^\S\r\n]{1,40}([^\]\r\n]{0,300}))?\]", body, re.IGNORECASE)
    if link and len(link.group(1)) <= 500:
        return link.group(1), (link.group(2) or "").strip()
    url = _URL.search(body)
    return (url.group(0), "") if url and len(url.group(0)) <= 500 else ("", "")


def _wikitext_references(text: str) -> list[tuple[str, str, str]]:
    references = []
    named: dict[str, tuple[str, str]] = {}
    position = 0
    previous_end = 0
    previous_context = ""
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
            next_open = _REF_OPEN.search(text, match.end())
            close = _REF_CLOSE.search(text, match.end(), next_open.start() if next_open else len(text))
            if not close:
                position = match.end()
                continue
            body_end = close.start()
            end = close.end()
            target = _ref_target(text[match.end():body_end])
            if name and target[0]:
                named[name] = target
        segment = text[previous_end:match.start()]
        boundary = max(segment.rfind(". ") + 2 if ". " in segment else 0,
                       segment.rfind("\n") + 1)
        context = _plain_context(segment[boundary:])
        # Refs separated only by markup or punctuation cite the same sentence.
        if (previous_context and not any(char.isalnum() for char in context)
                and "\n" not in segment):
            context = previous_context
        if target[0]:
            references.append((*target, context))
        previous_context = context
        previous_end = end
        position = end
    return references


def _rss_evidence(candidate: Candidate, pool: Sequence[Candidate]) -> list[Evidence]:
    words = title_words(candidate.title)
    matches = []
    for item in pool:
        if source_host(item.url) == source_host(candidate.url):
            continue
        common = words & title_words(item.title)
        if same_event(candidate.title, item.title):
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
                 pool: Sequence[Candidate] = (), gdelt_enabled: bool = True,
                 warnings: list[str] | None = None) -> tuple[Evidence, ...]:
    wiki = source_host(candidate.url) == "wikipedia.org"
    evidence = [] if wiki else _rss_evidence(candidate, pool)
    errors = []
    if not wiki and not evidence and gdelt_enabled:
        try:
            articles = search_articles(transport, candidate.title, timeout=timeout)
            seen = {source_host(candidate.url)}
            for article in articles:
                host = source_host(article.url)
                if (not host or host in seen or len(article.url) > 500
                        or excluded_domain(article.url) or not is_verification_source(article.url)
                        or not same_event(candidate.title, article.title)):
                    continue
                seen.add(host)
                evidence.append(Evidence(article.url, article.title, ""))
                if len(evidence) == 3:
                    break
        except SourceError as exc:
            errors.append(str(exc))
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
        if not isinstance(payload, dict) or not isinstance(payload.get("query"), dict):
            raise SourceError("Wikipedia đối chiếu: thiếu query")
        query = payload["query"]
        if not wiki and not isinstance(query.get("search"), list):
            raise SourceError("Wikipedia đối chiếu: search không hợp lệ")
    except (HttpError, SourceError) as exc:
        error = f"Wikipedia đối chiếu: {exc}" if isinstance(exc, HttpError) else str(exc)
        if wiki:
            raise SourceError(error) from None
        errors.append(error)
        query = {"search": []}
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
    if errors:
        if not found:
            raise SourceError("; ".join(errors))
        if warnings is not None:
            warnings.extend(errors)
    return tuple(found)
