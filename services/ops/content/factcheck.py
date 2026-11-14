"""Kiểm chứng tình tiết: chỉ giữ fact có ≥ 2 nguồn khác tên miền (T030, design mục 6.3).

Quy tắc tên miền dùng chung với ``scripts/scene_script.py`` (``domains.source_key``):
scheme-less vẫn lấy host, bỏ ``www.``, bỏ cổng, chữ thường. Nguồn không phải web (không
có dấu chấm trong host) không được tính là một nguồn độc lập; đây là quy tắc **chặt hơn**
scene_script, vốn vẫn đếm chuỗi tên không phải URL như một "nguồn".

Tên miền con cùng một tên miền đăng ký được tính là một nguồn, theo quy tắc ước lượng
trong ``domains.source_host``. Ngoài quy tắc cấu trúc ≥ 2 tên miền, fact chỉ được giữ khi
**ít nhất một tên miền khai báo trùng tên miền của ứng viên** (``candidate_url``), tránh
fact có hai host bịa hoàn toàn. Trong pipeline, source còn phải khớp URL ứng viên hoặc
references do code lấy cho đúng ứng viên; URL ngoài allowlist bị loại trước khi đếm host.
"""
from __future__ import annotations

import urllib.parse
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from content.domains import distinct_hosts, source_host

MIN_SOURCES = 2


@dataclass(frozen=True)
class Fact:
    """Một tình tiết và các nguồn công khai của nó."""

    text: str
    sources: tuple[str, ...]


def normalize_source_url(source: str) -> str | None:
    """Chuẩn hóa khác biệt URL vô hại trước khi so với allowlist của ứng viên.

    Bỏ ``www.``, cổng mặc định, dấu ``/`` cuối và fragment; host về IDNA chữ thường.
    Trả ``None`` cho URL không phải http/https, có credentials hoặc host/cổng không hợp lệ.
    """
    if not isinstance(source, str) or not source.strip():
        return None
    try:
        parsed = urllib.parse.urlsplit(source.strip())
        scheme = parsed.scheme.casefold()
        host = (parsed.hostname or "").rstrip(".").casefold()
        if (
            scheme not in {"http", "https"}
            or not host
            or parsed.username is not None
            or parsed.password is not None
        ):
            return None
        host = host.encode("idna").decode("ascii")
        if host.startswith("www."):
            host = host[4:]
        port = parsed.port
    except (UnicodeError, ValueError):
        return None

    if ":" in host:  # IPv6 trong authority phải có ngoặc vuông.
        host = f"[{host}]"
    if port is not None and port != (443 if scheme == "https" else 80):
        host = f"{host}:{port}"
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((scheme, host, path, parsed.query, ""))


def restrict_fact_sources(fact: Fact, allowed_sources: Sequence[str]) -> Fact:
    """Bỏ URL do model khai không nằm trong tập URL code đã lấy cho chính ứng viên."""
    allowed: dict[str, str] = {}
    for source in allowed_sources:
        normalized = normalize_source_url(source)
        if normalized is not None:
            allowed.setdefault(normalized, source.strip())

    filtered: list[str] = []
    seen: set[str] = set()
    for source in fact.sources:
        normalized = normalize_source_url(source)
        if normalized is None or normalized not in allowed or normalized in seen:
            continue
        seen.add(normalized)
        filtered.append(allowed[normalized])
    return Fact(text=fact.text, sources=tuple(filtered))


def is_verified(fact: Fact, *, candidate_url: str | None = None) -> bool:
    """Fact đủ điều kiện vào kịch bản khi có ≥ 2 tên miền và không phải hai host bịa.

    Khi truyền ``candidate_url``, fact phải có ít nhất một tên miền trùng ứng viên;
    nhờ vậy fact chỉ có hai tên miền do model tự nghĩ ra sẽ bị loại.
    """
    hosts = distinct_hosts(fact.sources)
    if len(hosts) < MIN_SOURCES:
        return False
    if candidate_url is None:
        return True
    candidate_host = source_host(candidate_url)
    return bool(candidate_host) and candidate_host in hosts


def verified_facts(
    facts: Iterable[Fact],
    *,
    candidate_url: str | None = None,
    allowed_sources: Sequence[str] | None = None,
) -> tuple[Fact, ...]:
    """Giữ lại các fact đủ điều kiện, giữ nguyên thứ tự."""
    candidates = (
        (restrict_fact_sources(fact, allowed_sources) for fact in facts)
        if allowed_sources is not None
        else facts
    )
    return tuple(
        fact for fact in candidates if is_verified(fact, candidate_url=candidate_url)
    )


def source_summary(fact: Fact) -> str:
    """Chuỗi ngắn để in cho Giám đốc: tên miền độc lập, không in toàn bộ URL dài."""
    hosts = sorted(distinct_hosts(fact.sources))
    return ", ".join(hosts) if hosts else "(không có nguồn web)"


def check_facts(
    facts: Sequence[Fact],
    *,
    candidate_url: str | None = None,
    allowed_sources: Sequence[str] | None = None,
) -> tuple[Fact, ...]:
    """Bí danh rõ nghĩa cho ``verified_facts`` khi dùng ở pipeline."""
    return verified_facts(
        facts, candidate_url=candidate_url, allowed_sources=allowed_sources
    )
