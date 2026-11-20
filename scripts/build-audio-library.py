#!/usr/bin/env python3
"""Dựng thư viện nhạc nền và hiệu ứng có giấy phép từ Wikimedia Commons.

Đọc catalog đã commit (tiêu đề file Commons + vai trò), truy vấn API Commons để lấy
URL tải, giấy phép và tác giả, chỉ nhận public domain/CC0/CC BY/CC BY-SA, rồi tải
file vào ``music/`` và ``effects/`` cùng ``manifest.json`` phiên bản 1 cho
Video Factory.

Chạy:
  python3 scripts/build-audio-library.py --catalog templates/audio-library.catalog.json \\
      --out /srv/marketing/audio [--dry-run]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import sys
import tempfile
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

SCRIPTS = pathlib.Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path.insert(0, str(ROOT / "services" / "ops"))
sys.path.insert(0, str(ROOT / "services" / "video-factory"))
sys.path.insert(0, str(SCRIPTS))

from content.assets import (  # noqa: E402
    AUTO_LICENSES,
    COMMONS_API_URL,
    WIKIMEDIA_DOWNLOAD_HOSTS,
    AssetError,
    _extmetadata_value,
    _file_page,
    map_commons_license,
    require_downloadable,
)
from content.textutil import (  # noqa: E402
    commons_file_source,
    credit_license_label,
    sanitize_credit_text,
)
from content.http import (  # noqa: E402
    DEFAULT_TIMEOUT_SECONDS,
    USER_AGENT,
    HttpError,
    Transport,
    default_transport,
    fetch_bytes,
    fetch_json,
    wikimedia_throttled,
)
from audio_mixer import SUPPORTED_AUDIO_SUFFIXES  # noqa: E402
import scene_script  # noqa: E402

CATALOG_VERSION = 1
MANIFEST_VERSION = 1
MANIFEST_NAME = "manifest.json"
MAX_AUDIO_BYTES = 20 * 1024 * 1024
AUDIO_MIMES = frozenset({"application/ogg"})
MUSIC_ROLES = frozenset(scene_script.AUDIO_MOODS) | {"default"}
EFFECT_ROLES = frozenset(scene_script.AUDIO_EFFECTS) - {"none"}
ATTRIBUTED_LICENSES = frozenset({"cc-by", "cc-by-sa"})


class CatalogError(ValueError):
    """Catalog không hợp lệ hoặc thiếu vai trò bắt buộc."""


class _Rejected(Exception):
    """Một mục bị bỏ qua; ``reason`` được báo cho người vận hành."""


class _Transient(_Rejected):
    """Lỗi mạng tạm thời; có thể giữ file đã nhận của lần chạy trước."""


@dataclass(frozen=True)
class CatalogEntry:
    section: str
    title: str
    role: str
    reason: str


@dataclass(frozen=True)
class Catalog:
    checked: str
    music: tuple[CatalogEntry, ...]
    effects: tuple[CatalogEntry, ...]


@dataclass(frozen=True)
class RejectedAsset:
    title: str
    role: str
    reason: str


@dataclass(frozen=True)
class AcceptedAsset:
    title: str
    section: str
    role: str
    relative_path: str
    manifest_entry: Mapping[str, Any]


@dataclass(frozen=True)
class BuildResult:
    accepted: tuple[AcceptedAsset, ...]
    rejected: tuple[RejectedAsset, ...]
    manifest: Mapping[str, Any]
    dry_run: bool
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Resolved:
    entry: CatalogEntry
    download_url: str
    source: str
    license: str
    license_name: str
    attribution: str
    title: str
    suffix: str


def _mapping(value: object) -> Mapping[str, Any] | None:
    return value if isinstance(value, Mapping) else None


def _slug(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().casefold()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", text, flags=re.ASCII):
        return None
    return text


def _parse_entries(
    document: Mapping[str, Any], section: str, roles: frozenset[str]
) -> tuple[CatalogEntry, ...]:
    raw_entries = document.get(section)
    if not isinstance(raw_entries, list) or not raw_entries:
        raise CatalogError(f"'{section}' phải là danh sách không rỗng")
    entries: list[CatalogEntry] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_entries):
        item = _mapping(raw)
        if item is None:
            raise CatalogError(f"{section}[{index}] phải là mapping")
        title = item.get("title")
        role = item.get("role")
        reason = item.get("reason")
        if (
            not isinstance(title, str)
            or not title.strip().startswith("File:")
            or len(title.strip()) <= len("File:")
            or any(char in title for char in "\r\n\x00")
        ):
            raise CatalogError(f"{section}[{index}].title phải là tiêu đề 'File:...' trên Commons")
        if not isinstance(role, str) or role not in roles:
            allowed = ", ".join(sorted(roles))
            raise CatalogError(
                f"{section}[{index}].role '{role}' không hợp lệ; chọn một trong: {allowed}"
            )
        if role in seen:
            raise CatalogError(f"{section}[{index}].role '{role}' bị trùng")
        if (
            not isinstance(reason, str)
            or not reason.strip()
            or any(char in reason for char in "\r\n")
        ):
            raise CatalogError(f"{section}[{index}].reason phải là một dòng không rỗng")
        seen.add(role)
        entries.append(CatalogEntry(section, title.strip(), role, reason.strip()))
    missing = sorted(roles - seen)
    if missing:
        raise CatalogError(f"{section} thiếu vai trò bắt buộc: {', '.join(missing)}")
    return tuple(entries)


def load_catalog(path: str | os.PathLike[str]) -> Catalog:
    """Đọc và kiểm tra catalog; ném ``CatalogError`` khi thiếu hoặc sai vai trò."""
    try:
        text = pathlib.Path(path).read_text(encoding="utf-8")
        document = json.loads(text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CatalogError(f"không đọc được catalog: {exc}") from None
    root = _mapping(document)
    if root is None:
        raise CatalogError("catalog phải là object JSON")
    version = root.get("version")
    if isinstance(version, bool) or version != CATALOG_VERSION:
        raise CatalogError(f"catalog version phải là {CATALOG_VERSION}")
    checked = root.get("checked")
    if not isinstance(checked, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", checked.strip()):
        raise CatalogError("'checked' phải là ngày kiểm tra dạng YYYY-MM-DD")
    return Catalog(
        checked=checked.strip(),
        music=_parse_entries(root, "music", MUSIC_ROLES),
        effects=_parse_entries(root, "effects", EFFECT_ROLES),
    )


def _display_title(title: str, author: str) -> str:
    name = sanitize_credit_text(title, limit=240, fallback="")
    if name.casefold().startswith("file:"):
        name = name[len("File:") :]
    name = pathlib.PurePosixPath(name).stem
    name = sanitize_credit_text(name.replace("_", " "), fallback="")
    if name.casefold() in {"unknown", "untitled"}:
        return ""
    suffix = f" by {author}"
    if author and name.casefold().endswith(suffix.casefold()):
        name = name[: -len(suffix)].strip()
    return name


def _safe_relative(value: object) -> str | None:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        return None
    path = pathlib.PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        return None
    if path.suffix.casefold() not in SUPPORTED_AUDIO_SUFFIXES:
        return None
    return path.as_posix()


def _previous_manifest(out: pathlib.Path) -> dict[tuple[str, str], Mapping[str, Any]]:
    path = out / MANIFEST_NAME
    if path.is_symlink() or not path.is_file():
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(document, Mapping) or document.get("version") != MANIFEST_VERSION:
        return {}
    previous: dict[tuple[str, str], Mapping[str, Any]] = {}
    for section in ("music", "effects"):
        entries = document.get(section)
        if not isinstance(entries, list):
            continue
        for raw in entries:
            item = _mapping(raw)
            if item is None:
                continue
            role = _slug(item.get("mood" if section == "music" else "kind"))
            if role is None or _safe_relative(item.get("file")) is None:
                continue
            previous[(section, role)] = item
    return previous


def _fallback(
    previous: Mapping[tuple[str, str], Mapping[str, Any]],
    out: pathlib.Path,
    entry: CatalogEntry,
) -> AcceptedAsset | None:
    item = previous.get((entry.section, entry.role))
    if item is None:
        return None
    relative_path = _safe_relative(item.get("file"))
    source = item.get("source")
    license_value = item.get("license")
    if (
        relative_path is None
        or not isinstance(source, str)
        or not source.strip()
        or not isinstance(license_value, str)
        or not license_value.strip()
    ):
        return None
    target = out.joinpath(*pathlib.PurePosixPath(relative_path).parts)
    if target.is_symlink() or not target.is_file():
        return None
    sha256 = _sha256_file(target)
    recorded = item.get("sha256")
    if sha256 is None or (isinstance(recorded, str) and recorded and recorded != sha256):
        return None
    manifest_entry = dict(item)
    manifest_entry["sha256"] = sha256
    title = manifest_entry.get("title")
    if not isinstance(title, str) or not title.strip():
        manifest_entry["title"] = pathlib.PurePosixPath(relative_path).stem
        title = manifest_entry["title"]
    return AcceptedAsset(
        title=str(title),
        section=entry.section,
        role=entry.role,
        relative_path=relative_path,
        manifest_entry=manifest_entry,
    )


def _commons_imageinfo(transport: Transport, title: str) -> Mapping[str, Any]:
    params = urllib.parse.urlencode(
        {
            "action": "query",
            "format": "json",
            "formatversion": "2",
            "prop": "imageinfo",
            "iiprop": "url|mime|size|extmetadata",
            "titles": title,
        }
    )
    try:
        payload = fetch_json(
            transport,
            f"{COMMONS_API_URL}?{params}",
            headers={"User-Agent": USER_AGENT},
            timeout=DEFAULT_TIMEOUT_SECONDS,
        )
    except HttpError as exc:
        raise _Transient(f"Commons API lỗi: {exc}") from None
    query = _mapping(payload.get("query")) if isinstance(payload, Mapping) else None
    raw_pages = query.get("pages") if query is not None else None
    if isinstance(raw_pages, Mapping):
        pages = list(raw_pages.values())
    elif isinstance(raw_pages, list):
        pages = raw_pages
    else:
        pages = []
    page = next((item for item in pages if isinstance(item, Mapping)), None)
    if page is None or page.get("missing") is True:
        raise _Rejected("không tìm thấy trang file trên Commons")
    imageinfo = page.get("imageinfo")
    if not isinstance(imageinfo, list) or not imageinfo:
        raise _Rejected("Commons không trả imageinfo cho file")
    info = _mapping(imageinfo[0])
    if info is None:
        raise _Rejected("Commons trả imageinfo không hợp lệ")
    return info


def _resolve(transport: Transport, entry: CatalogEntry, max_bytes: int) -> _Resolved:
    info = _commons_imageinfo(transport, entry.title)
    mime = str(info.get("mime", "")).strip().casefold()
    if not (mime.startswith("audio/") or mime in AUDIO_MIMES):
        raise _Rejected(f"định dạng '{mime or 'không rõ'}' không phải audio")
    license_name = _extmetadata_value(info, "LicenseShortName")
    license_key = map_commons_license(license_name)
    if license_key not in AUTO_LICENSES:
        raise _Rejected(
            f"giấy phép '{license_name or 'không rõ'}' không được chấp nhận "
            f"(chỉ nhận: {', '.join(sorted(AUTO_LICENSES))})"
        )
    if entry.section == "effects" and license_key == "cc-by-sa":
        raise _Rejected("CC BY-SA chỉ được dùng cho nhạc nền, không dùng cho hiệu ứng")
    author = sanitize_credit_text(_extmetadata_value(info, "Artist"), fallback="")
    if author.casefold() == "unknown":
        author = ""
    if license_key in ATTRIBUTED_LICENSES and not author:
        raise _Rejected(f"giấy phép {license_key} bắt buộc có tác giả để ghi công")
    download_url = str(info.get("url", "")).strip()
    if not download_url:
        raise _Rejected("Commons không trả URL tải")
    try:
        host = require_downloadable(download_url)
    except AssetError as exc:
        raise _Rejected(str(exc)) from None
    if host not in WIKIMEDIA_DOWNLOAD_HOSTS:
        raise _Rejected(f"host tải '{host}' không phải Wikimedia")
    suffix = pathlib.PurePosixPath(
        urllib.parse.unquote(urllib.parse.urlparse(download_url).path)
    ).suffix.casefold()
    if suffix not in SUPPORTED_AUDIO_SUFFIXES:
        raise _Rejected(f"đuôi '{suffix or 'không rõ'}' không được hỗ trợ")
    size = info.get("size")
    if isinstance(size, int) and not isinstance(size, bool) and size > max_bytes:
        raise _Rejected(f"kích thước {size} byte vượt giới hạn {max_bytes} byte")
    source = _file_page(entry.title)
    if not commons_file_source(source):
        raise _Rejected("không dựng được URL trang file Commons hợp lệ")
    title = _display_title(entry.title, author)
    if not title:
        raise _Rejected("thiếu tiêu đề hợp lệ sau khi làm sạch")
    return _Resolved(
        entry=entry,
        download_url=download_url,
        source=source,
        license=license_key,
        license_name=credit_license_label(license_key, license_name),
        attribution=author or "Unknown",
        title=title,
        suffix=suffix,
    )


def _sha256_file(path: pathlib.Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _prepare_directory(root: pathlib.Path, directory: pathlib.Path) -> None:
    for path in (root, directory):
        if path.is_symlink():
            raise OSError(f"thư mục đích là symlink: {path}")
    directory.mkdir(parents=True, exist_ok=True)


def _write_atomic(path: pathlib.Path, data: bytes) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        tmp.chmod(0o644)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _download(transport: Transport, resolved: _Resolved, max_bytes: int) -> bytes:
    try:
        data = fetch_bytes(
            transport,
            "GET",
            resolved.download_url,
            headers={"User-Agent": USER_AGENT},
            timeout=DEFAULT_TIMEOUT_SECONDS,
            max_bytes=max_bytes,
        )
    except HttpError as exc:
        raise _Transient(f"tải file lỗi: {exc}") from None
    if not data:
        raise _Rejected("file tải về rỗng")
    if len(data) > max_bytes:
        raise _Rejected(f"kích thước {len(data)} byte vượt giới hạn {max_bytes} byte")
    return data


def _accept(
    resolved: _Resolved,
    *,
    out: pathlib.Path,
    transport: Transport,
    max_bytes: int,
    dry_run: bool,
) -> AcceptedAsset:
    entry = resolved.entry
    relative_path = pathlib.PurePosixPath(entry.section, f"{entry.role}{resolved.suffix}").as_posix()
    target = out.joinpath(*pathlib.PurePosixPath(relative_path).parts)
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise _Rejected(f"đích {relative_path} không phải file thường")
    existing_sha = _sha256_file(target) if target.is_file() else None
    sha256 = ""
    if not dry_run:
        data = _download(transport, resolved, max_bytes)
        sha256 = hashlib.sha256(data).hexdigest()
        _prepare_directory(out, target.parent)
        if existing_sha != sha256:
            _write_atomic(target, data)
    manifest_entry = {
        "file": relative_path,
        "mood" if entry.section == "music" else "kind": entry.role,
        "source": resolved.source,
        "license": resolved.license,
        "license_name": resolved.license_name,
        "title": resolved.title,
        "attribution": resolved.attribution,
        "sha256": sha256,
    }
    return AcceptedAsset(
        title=entry.title,
        section=entry.section,
        role=entry.role,
        relative_path=relative_path,
        manifest_entry=manifest_entry,
    )


def build_library(
    catalog: Catalog,
    out: str | os.PathLike[str],
    *,
    transport: Transport,
    dry_run: bool = False,
    max_bytes: int = MAX_AUDIO_BYTES,
) -> BuildResult:
    """Tải các mục hợp lệ và ghi manifest; trả về cả mục đã nhận và bị từ chối."""
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise ValueError("max_bytes phải là số nguyên > 0")
    destination = pathlib.Path(out)
    previous = _previous_manifest(destination)
    accepted: list[AcceptedAsset] = []
    rejected: list[RejectedAsset] = []
    warnings: list[str] = []
    for entry in (*catalog.music, *catalog.effects):
        try:
            resolved = _resolve(transport, entry, max_bytes)
            accepted.append(
                _accept(
                    resolved,
                    out=destination,
                    transport=transport,
                    max_bytes=max_bytes,
                    dry_run=dry_run,
                )
            )
        except _Transient as exc:
            fallback = _fallback(previous, destination, entry)
            if fallback is None:
                rejected.append(RejectedAsset(entry.title, entry.role, str(exc)))
                continue
            accepted.append(fallback)
            warnings.append(
                f"giữ file cũ cho {entry.section}/{entry.role} sau lỗi mạng: {exc}"
            )
        except _Rejected as exc:
            rejected.append(RejectedAsset(entry.title, entry.role, str(exc)))

    manifest: dict[str, Any] = {"version": MANIFEST_VERSION, "music": [], "effects": []}
    for asset in accepted:
        manifest[asset.section].append(dict(asset.manifest_entry))
    if not dry_run and accepted:
        _prepare_directory(destination, destination)
        payload = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
        manifest_path = destination / MANIFEST_NAME
        current = None
        if manifest_path.is_file() and not manifest_path.is_symlink():
            try:
                current = manifest_path.read_text(encoding="utf-8")
            except OSError:
                current = None
        if current != payload:
            _write_atomic(manifest_path, payload.encode("utf-8"))
    elif not dry_run:
        manifest_path = destination / MANIFEST_NAME
        if manifest_path.is_symlink() or manifest_path.is_file():
            manifest_path.unlink(missing_ok=True)
    return BuildResult(tuple(accepted), tuple(rejected), manifest, dry_run, tuple(warnings))


def main(argv: list[str] | None = None, *, transport: Transport | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--catalog", required=True, type=pathlib.Path)
    parser.add_argument("--out", required=True, type=pathlib.Path)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="chỉ in kế hoạch, không tải hay ghi file",
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=MAX_AUDIO_BYTES,
        help=f"giới hạn mỗi file tải về (mặc định {MAX_AUDIO_BYTES} byte)",
    )
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        catalog = load_catalog(args.catalog)
    except CatalogError as exc:
        print(f"❌ Catalog: {exc}")
        return 1
    try:
        result = build_library(
            catalog,
            args.out,
            transport=transport or wikimedia_throttled(default_transport()),
            dry_run=args.dry_run,
            max_bytes=args.max_bytes,
        )
    except (OSError, ValueError) as exc:
        print(f"❌ Không dựng được thư viện: {exc}")
        return 1

    prefix = "KẾ HOẠCH" if result.dry_run else "ĐÃ NHẬN"
    for asset in result.accepted:
        print(
            f"{prefix} {asset.relative_path} <- {asset.title} "
            f"({asset.manifest_entry['license']})"
        )
    for warning in result.warnings:
        print(f"CẢNH BÁO {warning}")
    for rejected in result.rejected:
        print(f"BỎ QUA {rejected.title} [{rejected.role}]: {rejected.reason}")
    print(
        f"Tổng: nhận {len(result.accepted)}, bỏ qua {len(result.rejected)}"
        + (" (dry-run, không ghi gì)" if result.dry_run else "")
    )
    return 1 if result.rejected else 0


if __name__ == "__main__":
    sys.exit(main())
