"""Kiểm chứng tình tiết: chỉ giữ fact có ≥ 2 nguồn khác tên miền (T030, design mục 6.3).

Quy tắc tên miền dùng chung với ``scripts/scene_script.py`` (``domains.source_key``):
scheme-less vẫn lấy host, bỏ ``www.``, bỏ cổng, chữ thường. Nguồn không phải web (không
có dấu chấm trong host) không được tính là một nguồn độc lập; đây là quy tắc **chặt hơn**
scene_script, vốn vẫn đếm chuỗi tên không phải URL như một "nguồn".

Tên miền con cùng một tên miền đăng ký được tính là một nguồn, theo quy tắc ước lượng
trong ``domains.source_host``. Ngoài quy tắc cấu trúc ≥ 2 tên miền, fact chỉ được giữ khi
**ít nhất một tên miền khai báo trùng tên miền của ứng viên** (``candidate_url``), tránh
fact có hai host bịa hoàn toàn. Nguồn thứ hai vẫn do model khai; Giám đốc kiểm lại khi duyệt kịch bản.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from content.domains import distinct_hosts, source_host

MIN_SOURCES = 2


@dataclass(frozen=True)
class Fact:
    """Một tình tiết và các nguồn công khai của nó."""

    text: str
    sources: tuple[str, ...]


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
    facts: Iterable[Fact], *, candidate_url: str | None = None
) -> tuple[Fact, ...]:
    """Giữ lại các fact đủ điều kiện, giữ nguyên thứ tự."""
    return tuple(
        fact for fact in facts if is_verified(fact, candidate_url=candidate_url)
    )


def source_summary(fact: Fact) -> str:
    """Chuỗi ngắn để in cho Giám đốc: tên miền độc lập, không in toàn bộ URL dài."""
    hosts = sorted(distinct_hosts(fact.sources))
    return ", ".join(hosts) if hosts else "(không có nguồn web)"


def check_facts(
    facts: Sequence[Fact], *, candidate_url: str | None = None
) -> tuple[Fact, ...]:
    """Bí danh rõ nghĩa cho ``verified_facts`` khi dùng ở pipeline."""
    return verified_facts(facts, candidate_url=candidate_url)
