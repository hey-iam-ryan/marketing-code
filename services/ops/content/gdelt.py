"""Tìm nguồn đối chiếu qua GDELT DOC, không tải trang đích."""
from __future__ import annotations

import urllib.parse
from dataclasses import dataclass

from content.http import HttpError, Transport, fetch_json
from content.policy import hostname
from content.sources import _TITLE_WORD, SourceError, _clean, _headers, _safe_url, title_words

GDELT_API = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_EXCLUDED_DOMAINS = frozenset({
    "baijiahao.baidu.com", "medium.com", "substack.com", "blogspot.com", "wordpress.com",
    "tumblr.com", "quora.com", "pinterest.com", "linkedin.com", "instagram.com",
    "reddit.com", "prnewswire.com", "globenewswire.com", "businesswire.com",
    "einpresswire.com", "miragenews.com", "newswire.com", "openpr.com",
})


@dataclass(frozen=True)
class Article:
    url: str
    title: str


def excluded_domain(url: str) -> bool:
    host = hostname(url)
    return any(host == domain or host.endswith("." + domain) for domain in GDELT_EXCLUDED_DOMAINS)


def search_articles(transport: Transport, title: str, *, timeout: float,
                    max_records: int = 25, timespan: str = "7d") -> list[Article]:
    allowed = title_words(title)
    tokens = _TITLE_WORD.findall(title)
    proper = {word.casefold() for word in tokens[1:] if word[:1].isupper()}
    ordered = dict.fromkeys(word.casefold() for word in tokens
                            if len(word) >= 4 and word.casefold() in allowed)
    # Ưu tiên tên riêng (thực thể chính), sau đó giữ thứ tự xuất hiện trong tiêu đề.
    words = sorted(ordered, key=lambda word: word not in proper)[:6]
    if len(words) < 2:
        return []
    params = {"query": " ".join(words), "mode": "artlist", "format": "json",
              "maxrecords": max_records, "timespan": timespan, "sort": "hybridrel"}
    url = f"{GDELT_API}?{urllib.parse.urlencode(params)}"
    try:
        payload = fetch_json(transport, url, headers=_headers(), timeout=timeout)
    except HttpError as exc:
        raise SourceError(f"GDELT: {exc}") from None
    if not isinstance(payload, dict):
        raise SourceError("GDELT: phản hồi không hợp lệ")
    articles = payload.get("articles", [])
    if not isinstance(articles, list):
        raise SourceError("GDELT: articles không hợp lệ")
    result = []
    for item in articles:
        if not isinstance(item, dict) or not isinstance(item.get("title"), str):
            continue
        url = _safe_url(item.get("url"))
        title = _clean(item["title"], 300)
        if url and title:
            result.append(Article(url, title))
    return result
