"""Chuẩn hóa tên miền nguồn, giữ đúng ngữ nghĩa của ``scripts/scene_script.py``.

``scene_script._source_key`` là nguồn sự thật cho quy tắc "≥ 2 nguồn khác tên miền"
(design mục 6.3). Gói ``content`` không import được script đó (script cần PyYAML và
không nằm trên ``sys.path`` của service Ops), nên hàm dưới đây chép **nguyên ngữ nghĩa**:
bỏ scheme nếu thiếu, bỏ ``www.``, bỏ cổng qua ``urllib.parse.hostname``, chữ thường,
bỏ dấu chấm cuối. Test đối chiếu trực tiếp với ``scene_script._source_key``.
"""
from __future__ import annotations

import ipaddress
import re
import urllib.parse


def source_key(source: str) -> str:
    """Tên miền chuẩn hóa của nguồn; nguồn không phải URL thì lấy chuỗi đã chuẩn hóa."""
    raw = source.strip()
    try:
        parsed = urllib.parse.urlparse(raw)
        if not parsed.netloc:
            # Nguồn không có scheme như "example.org/a": thêm "//" để lấy host thay vì cả đường dẫn.
            parsed = urllib.parse.urlparse("//" + raw.lstrip("/"))
        host = (parsed.hostname or "").rstrip(".")
    except ValueError:
        host = ""
    if host.startswith("www."):
        host = host[4:]
    return host or re.sub(r"\s+", " ", raw.casefold()).strip()


def registrable_domain(host: str) -> str:
    """Ước lượng tên miền đăng ký, không dùng danh sách public suffix.

    Với ccTLD hai chữ cái và nhãn cấp hai phổ biến, giữ ba nhãn cuối.
    """
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return host
    labels = host.split(".")
    common_second_levels = {"co", "com", "org", "net", "gov", "edu", "ac", "ne", "or", "go"}
    count = 2
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in common_second_levels:
        count = 3
    return ".".join(labels[-count:])


def source_host(source: str) -> str:
    """Tên miền dùng để đếm nguồn độc lập, hoặc ``""`` nếu không phải nguồn web.

    ``source_key`` giữ nguyên chuỗi với nguồn không phải URL (ví dụ "theo lời kể");
    những giá trị đó không được tính là một tên miền. Host phải có dấu chấm hoặc là IP.
    """
    key = source_key(source)
    if not key or any(ch.isspace() for ch in key):
        return ""
    if "." not in key:
        try:
            ipaddress.ip_address(key)
        except ValueError:
            return ""
    return registrable_domain(key)


def distinct_hosts(sources: list[str] | tuple[str, ...]) -> set[str]:
    """Tập tên miền độc lập của danh sách nguồn (bỏ nguồn không phải web)."""
    return {host for host in (source_host(source) for source in sources) if host}
