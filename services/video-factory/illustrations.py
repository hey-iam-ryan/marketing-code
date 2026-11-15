#!/usr/bin/env python3
"""Manifest tài nguyên nhân vật/Lottie và lọc file composition thật sự dùng.

Manifest ``kit/media-manifest.json`` là nguồn sự thật cho tên, đường dẫn, nguồn và
giấy phép của từng nhân vật, biểu cảm và hoạt hình. File SVG/Lottie của bên thứ ba
được tải **lúc build image** (Dockerfile ghim URL + sha256); repo chỉ giữ manifest,
animation JSON tự soạn và file giấy phép tải kèm. Worker dùng module này để ghi
``report.json`` mục ``illustrations``: chỉ file composition tham chiếu mới được liệt kê.

Chỉ dùng thư viện chuẩn; không đọc mạng.
"""
from __future__ import annotations

import html.parser
import json
import posixpath
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

import static_check

MANIFEST_NAME = "media-manifest.json"
LOCAL_SOURCE = "marketing-code"
REF_ATTRS = frozenset({"src", "href", "poster", "data", "data-lottie"})
CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)([^'\")]*?)\1\s*\)", re.IGNORECASE)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_HEX_REVISION_RE = re.compile(r"^[0-9a-f]{40}$")


class MediaError(Exception):
    """Manifest thiếu/sai hoặc không đọc được."""


class _ReferenceParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[str] = []
        self.classes: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            key = name.casefold()
            if not value:
                continue
            if key in REF_ATTRS:
                self.refs.append(value)
            elif key == "style":
                self.refs.extend(match.group(2) for match in CSS_URL_RE.finditer(value))
            elif key == "class":
                self.classes.update(value.split())


def _references(composition_html: str) -> tuple[list[str], set[str]]:
    parser = _ReferenceParser()
    parser.feed(str(composition_html or ""))
    parser.close()
    normalized: list[str] = []
    for raw in parser.refs:
        value, code = static_check.normalize_reference(raw, allow_relative_kit=True)
        if value is not None and not code:
            normalized.append(value)
    return normalized, parser.classes


def _safe_kit_path(value: object, field: str) -> str:
    path = str(value or "").strip()
    if not path.startswith("kit/"):
        raise MediaError(f"{field} phải nằm dưới kit/: {path!r}")
    parts = posixpath.normpath(path).split("/")
    if ".." in parts or path != posixpath.normpath(path):
        raise MediaError(f"{field} không an toàn: {path!r}")
    return path


def _source_index(sources: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    index: dict[str, Mapping[str, Any]] = {}
    for source in sources:
        source_id = str(source.get("id") or "").strip()
        if not source_id:
            raise MediaError("source thiếu id")
        if source_id in index:
            raise MediaError(f"source id bị trùng: {source_id}")
        for key in ("name", "license", "attribution"):
            if not source.get(key):
                raise MediaError(f"source {source_id!r} thiếu {key}")
        if source_id != LOCAL_SOURCE:
            for key in ("url", "revision", "license_url", "license_file", "license_sha256"):
                if not source.get(key):
                    raise MediaError(f"source {source_id!r} thiếu {key}")
            if not _HEX_REVISION_RE.match(str(source["revision"])):
                raise MediaError(f"source {source_id!r} có revision không phải sha 40 ký tự")
            if not _SHA256_RE.match(str(source["license_sha256"])):
                raise MediaError(f"source {source_id!r} có license_sha256 sai")
        index[source_id] = source
    return index


def load_manifest(kit_dir: str | Path | None = None) -> dict[str, Any]:
    """Đọc và kiểm tra cấu trúc tối thiểu của ``kit/media-manifest.json``."""
    root = Path(kit_dir) if kit_dir is not None else Path(__file__).resolve().parent / "kit"
    path = root / MANIFEST_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MediaError(f"không đọc được {path}: {exc}") from None
    if not isinstance(data, dict):
        raise MediaError(f"{path} phải là object JSON")
    if data.get("version") != 1:
        raise MediaError(f"{path} phải có version 1")
    sources = data.get("sources")
    files = data.get("files")
    player = data.get("player")
    if not isinstance(sources, list) or not sources:
        raise MediaError(f"{path} thiếu sources")
    if not isinstance(files, list) or not files:
        raise MediaError(f"{path} thiếu files")
    if not isinstance(player, dict):
        raise MediaError(f"{path} thiếu player")
    index = _source_index([source for source in sources if isinstance(source, Mapping)])
    seen: set[str] = set()
    for item in files:
        if not isinstance(item, Mapping):
            raise MediaError("files phải là object")
        item_id = str(item.get("id") or "").strip()
        if not item_id:
            raise MediaError("file thiếu id")
        if item_id in seen:
            raise MediaError(f"file id bị trùng: {item_id}")
        seen.add(item_id)
        source_id = str(item.get("source") or "").strip()
        if source_id != LOCAL_SOURCE and source_id not in index:
            raise MediaError(f"{item_id}: source {source_id!r} không có trong sources")
        for key in ("kind", "css_class", "description", "use_when"):
            if not item.get(key):
                raise MediaError(f"{item_id} thiếu {key}")
        _safe_kit_path(item.get("path"), f"{item_id}.path")
        if source_id != LOCAL_SOURCE:
            for key in ("download_url", "sha256"):
                if not item.get(key):
                    raise MediaError(f"{item_id} thiếu {key}")
            if not _SHA256_RE.match(str(item["sha256"])):
                raise MediaError(f"{item_id} có sha256 sai")
        elif item.get("license") != "project-owned":
            raise MediaError(f"{item_id}: file tự soạn phải có license project-owned")
    player_path = _safe_kit_path(player.get("path"), "player.path")
    if player_path != "kit/vendor/lottie.min.js":
        raise MediaError("player.path phải là kit/vendor/lottie.min.js")
    if str(player.get("source") or "") not in index:
        raise MediaError("player.source không có trong sources")
    for key in ("download_url", "boot"):
        if not player.get(key):
            raise MediaError(f"player thiếu {key}")
    if not _SHA256_RE.match(str(player.get("sha256") or "")):
        raise MediaError("player.sha256 sai")
    return data


def _entry_report(item: Mapping[str, Any], sources: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    source_id = str(item.get("source") or "")
    if source_id == LOCAL_SOURCE:
        return {
            "file": item["path"],
            "kind": item["kind"],
            "id": item["id"],
            "source": str(item.get("source_name") or "Marketing Code"),
            "source_url": "",
            "license": str(item.get("license") or "project-owned"),
            "license_file": "",
            "license_url": "",
            "attribution": str(item.get("attribution") or ""),
        }
    source = sources[source_id]
    return {
        "file": item["path"],
        "kind": item["kind"],
        "id": item["id"],
        "source": str(source["name"]),
        "source_url": str(source["url"]),
        "license": str(source["license"]),
        "license_file": str(source["license_file"]),
        "license_url": str(source["license_url"]),
        "attribution": str(source["attribution"]),
    }


def used_media(
    composition_html: str,
    manifest: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Liệt kê nhân vật/biểu cảm/Lottie/player mà composition tham chiếu.

    Nhận diện theo đường dẫn trong ``src``/``data-lottie``/``url()`` và theo
    ``css_class`` (trường hợp composition chỉ dùng class của kit). Trả danh sách
    đã sắp xếp, mỗi phần tử có ``file``, ``kind``, ``id``, nguồn và giấy phép.
    """
    refs, classes = _references(composition_html)
    ref_set = set(refs)
    sources = _source_index(
        [source for source in manifest.get("sources", []) if isinstance(source, Mapping)]
    )
    found: list[dict[str, Any]] = []
    for item in manifest.get("files", []):
        if not isinstance(item, Mapping):
            continue
        path = str(item.get("path") or "")
        absolute = "/opt/video-factory/" + path
        if path not in ref_set and absolute not in ref_set and item.get("css_class") not in classes:
            continue
        found.append(_entry_report(item, sources))
    player = manifest.get("player")
    if isinstance(player, Mapping):
        path = str(player.get("path") or "")
        if path in ref_set or "/opt/video-factory/" + path in ref_set:
            source = sources[str(player.get("source"))]
            found.append(
                {
                    "file": path,
                    "kind": "lottie-player",
                    "id": str(player.get("id") or "lottie-player"),
                    "source": str(source["name"]),
                    "source_url": str(source["url"]),
                    "license": str(source["license"]),
                    "license_file": str(source["license_file"]),
                    "license_url": str(source["license_url"]),
                    "attribution": str(source["attribution"]),
                }
            )
    return sorted(found, key=lambda item: (item["file"], item["id"]))


__all__ = [
    "LOCAL_SOURCE",
    "MANIFEST_NAME",
    "MediaError",
    "load_manifest",
    "used_media",
]
