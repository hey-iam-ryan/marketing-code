"""Kiểm chứng tình tiết: chỉ giữ fact có ≥ 2 nguồn khác tên miền (T030, design mục 6.3).

Quy tắc tên miền dùng chung với ``scripts/scene_script.py`` (``domains.source_key``):
scheme-less vẫn lấy host, bỏ ``www.``, bỏ cổng, chữ thường. Nguồn không phải web (không
có dấu chấm trong host) không được tính là một nguồn độc lập.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from content.domains import distinct_hosts

MIN_SOURCES = 2


@dataclass(frozen=True)
class Fact:
    """Một tình tiết và các nguồn công khai của nó."""

    text: str
    sources: tuple[str, ...]


def is_verified(fact: Fact) -> bool:
    """Fact đủ điều kiện vào kịch bản khi có ít nhất 2 nguồn khác tên miền."""
    return len(distinct_hosts(fact.sources)) >= MIN_SOURCES


def verified_facts(facts: Iterable[Fact]) -> tuple[Fact, ...]:
    """Giữ lại các fact đủ 2 nguồn, giữ nguyên thứ tự."""
    return tuple(fact for fact in facts if is_verified(fact))


def source_summary(fact: Fact) -> str:
    """Chuỗi ngắn để in cho Giám đốc: tên miền độc lập, không in toàn bộ URL dài."""
    hosts = sorted(distinct_hosts(fact.sources))
    return ", ".join(hosts) if hosts else "(không có nguồn web)"


def check_facts(facts: Sequence[Fact]) -> tuple[Fact, ...]:
    """Bí danh rõ nghĩa cho ``verified_facts`` khi dùng ở pipeline."""
    return verified_facts(facts)
