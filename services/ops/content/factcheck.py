"""Kiểm chứng tình tiết: chỉ giữ fact có ≥ 2 nguồn khác tên miền (T030, design mục 6.3).

Quy tắc tên miền dùng chung với ``scripts/scene_script.py`` (``domains.source_key``):
scheme-less vẫn lấy host, bỏ ``www.``, bỏ cổng, chữ thường. Nguồn không phải web (không
có dấu chấm trong host) không được tính là một nguồn độc lập; đây là quy tắc **chặt hơn**
scene_script, vốn vẫn đếm chuỗi tên không phải URL như một "nguồn".

Tên miền con cùng một tên miền đăng ký được tính là một nguồn, theo quy tắc ước lượng
trong ``domains.source_host``. Ngoài quy tắc cấu trúc ≥ 2 tên miền, fact chỉ được giữ khi
**ít nhất một tên miền khai báo trùng tên miền của ứng viên** (``candidate_url``), tránh
fact có hai host bịa hoàn toàn. Khi có danh sách URL đã lấy, chỉ những URL đó được tính;
Giám đốc kiểm lại nội dung khi duyệt.

URL chỉ là tín hiệu xu hướng (YouTube watch, permalink Reddit, Google Trends explore) bị
loại khỏi nguồn và khỏi host ứng viên; chúng chỉ nâng thứ hạng, không kiểm chứng nội dung.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from content.domains import distinct_hosts, source_host
from content.policy import is_verification_source

MIN_SOURCES = 2


@dataclass(frozen=True)
class Fact:
    """Một tình tiết và các nguồn công khai của nó."""

    text: str
    sources: tuple[str, ...]


def normalize_source(url: str) -> str:
    """Chuẩn hóa biến thể URL nhưng giữ nguyên đường dẫn, query và cổng."""
    raw = url.strip()
    if raw.startswith("//"):
        raw = "https:" + raw
    try:
        parsed = urlsplit(raw)
        if (
            parsed.scheme.casefold() not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            return ""
        host = parsed.hostname.casefold()
        if host.startswith("www."):
            host = host[4:]
        if ":" in host:
            host = f"[{host}]"
        if parsed.port is not None:
            host += f":{parsed.port}"
        return urlunsplit(("https", host, parsed.path.rstrip("/"), parsed.query, ""))
    except ValueError:
        return ""


def _article_sources(fact: Fact) -> Fact:
    """Bỏ URL chỉ là tín hiệu xu hướng (YouTube, Reddit, Google Trends...)."""
    return Fact(
        fact.text,
        tuple(source for source in fact.sources if is_verification_source(source)),
    )


def _allowed_fact(fact: Fact, allowed_sources: Iterable[str]) -> Fact:
    allowed = {}
    for source in allowed_sources:
        if not is_verification_source(source):
            continue
        key = normalize_source(source)
        if key:
            allowed.setdefault(key, source)
    sources = tuple(
        allowed[key] for source in fact.sources
        if (key := normalize_source(source)) in allowed
    )
    return Fact(fact.text, sources)


def is_verified(
    fact: Fact, *, candidate_url: str | None = None, allowed_sources: Iterable[str] | None = None
) -> bool:
    """Kiểm tra hai tên miền và host ứng viên, tùy chọn giới hạn URL đã lấy.

    URL trend (YouTube watch, permalink Reddit, Google Trends explore) không bao giờ là
    nguồn kiểm chứng. Ứng viên chỉ có URL trend không bị bắt host phải trùng; khi đó
    fact cần đủ hai host bài báo/tài liệu thật trong allow-list.
    """
    if allowed_sources is not None:
        fact = _allowed_fact(fact, allowed_sources)
    fact = _article_sources(fact)
    hosts = distinct_hosts(fact.sources)
    if len(hosts) < MIN_SOURCES:
        return False
    if candidate_url is None or not is_verification_source(candidate_url):
        return True
    candidate_host = source_host(candidate_url)
    return bool(candidate_host) and candidate_host in hosts


def verified_facts(
    facts: Iterable[Fact], *, candidate_url: str | None = None,
    allowed_sources: Iterable[str] | None = None,
) -> tuple[Fact, ...]:
    """Giữ fact đủ điều kiện; khi có allow-list trả URL gốc đã lấy.

    URL trend bị loại khỏi nguồn trả về dù có allow-list hay không.
    """
    if allowed_sources is None:
        checked = (_article_sources(fact) for fact in facts)
    else:
        allowed = tuple(allowed_sources)
        checked = (_allowed_fact(fact, allowed) for fact in facts)
    return tuple(fact for fact in checked if is_verified(fact, candidate_url=candidate_url))


def source_summary(fact: Fact) -> str:
    """Chuỗi ngắn để in cho Giám đốc: tên miền độc lập, không in toàn bộ URL dài."""
    hosts = sorted(distinct_hosts(fact.sources))
    return ", ".join(hosts) if hosts else "(không có nguồn web)"


def check_facts(
    facts: Sequence[Fact], *, candidate_url: str | None = None,
    allowed_sources: Iterable[str] | None = None,
) -> tuple[Fact, ...]:
    """Bí danh rõ nghĩa cho ``verified_facts`` khi dùng ở pipeline."""
    return verified_facts(facts, candidate_url=candidate_url, allowed_sources=allowed_sources)
