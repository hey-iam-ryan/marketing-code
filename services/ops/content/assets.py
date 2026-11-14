"""Tài nguyên có giấy phép: tải tự động từ Wikimedia Commons và kiểm tra sidecar thủ công.

Chính sách (design mục 6.1, plan 261110-2211 phase 02 mục 4–5):

- **Tự động** chỉ tải từ Wikimedia Commons khi metadata có giấy phép thuộc nhóm cho phép
  (public domain/CC0, CC BY, CC BY-SA), từ chối mọi biến thể NC/ND, và ghi lại ``source`` +
  ``license``. CC BY/CC BY-SA bắt buộc có tác giả (credit).
- **Không bao giờ** tự động tải từ YouTube, TikTok, Facebook, X/Twitter — kể cả tên miền
  con và link rút gọn (``youtu.be``, ``t.co``, ``fb.watch``, ``vm.tiktok.com``).
- Tài nguyên khác do người vận hành đặt vào ``<gói>/assets/`` kèm sidecar ``assets.yaml``
  (hoặc ``assets.json``); ``validate_assets`` kiểm tra nguồn, giấy phép và sự tồn tại của file.

Chỉ thư viện chuẩn. PyYAML chỉ được import khi đọc/ghi sidecar YAML (repo đã dùng PyYAML
cho ``scripts/``; ``assets.json`` là lựa chọn không cần thư viện ngoài, nhưng
``assets-fetch`` luôn cần PyYAML khi tạo sidecar mới). Không theo redirect; kích thước
kiểm trên byte thật của thumbnail tải về.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import tempfile
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from content.http import (
    DEFAULT_TIMEOUT_SECONDS,
    USER_AGENT,
    HttpError,
    Transport,
    fetch_bytes,
    fetch_json,
)
from content.policy import BLOCKED_DOMAINS, hostname, is_blocked_domain
from content.textutil import clean_text

COMMONS_API_URL = "https://commons.wikimedia.org/w/api.php"
WIKIMEDIA_DOWNLOAD_HOSTS = frozenset({"upload.wikimedia.org", "commons.wikimedia.org"})
DEFAULT_MAX_BYTES = 25 * 1024 * 1024
DEFAULT_QUERY_LIMIT = 5
MAX_SOURCE_CHARS = 2000
MAX_CREDIT_CHARS = 500

# Danh mục giấy phép giống ``scripts/scene_script.py`` (LICENSES + LICENSE_ALIASES).
LICENSES = frozenset(
    {"public-domain", "cc-by", "cc-by-sa", "licensed", "press-kit", "fair-use-claim"}
)
LICENSE_ALIASES = {
    "cc by 4.0": "cc-by",
    "cc by": "cc-by",
    "cc by-sa": "cc-by-sa",
    "cc by-sa 4.0": "cc-by-sa",
    "cc0": "public-domain",
    "public domain": "public-domain",
    "pd": "public-domain",
    "pexels license": "licensed",
    "pixabay license": "licensed",
    "press kit": "press-kit",
    "fair use": "fair-use-claim",
    "fair use claim": "fair-use-claim",
}
AUTO_LICENSES = frozenset({"public-domain", "cc-by", "cc-by-sa"})
ALLOWED_MIMES = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/gif",
        "video/webm",
        "video/ogg",
    }
)
_SIDECAR_NAMES = ("assets.yaml", "assets.json")


class AssetError(Exception):
    """Lỗi tài nguyên: nguồn bị chặn, giấy phép không hợp lệ, tải/ghi thất bại."""


class BlockedSourceError(AssetError):
    """Tên miền nằm trong danh sách cấm tải tự động."""


class LicenseError(AssetError):
    """Không có giấy phép thuộc nhóm được tự động tải."""


def require_downloadable(url: str) -> str:
    """Trả host nếu được phép tải tự động; ném ``BlockedSourceError`` nếu bị chặn."""
    if not isinstance(url, str) or not url.strip():
        raise AssetError("URL tài nguyên không được rỗng")
    host = hostname(url)
    if not host:
        raise AssetError(f"URL tài nguyên không có host hợp lệ: {url.split('?')[0]!r}")
    if is_blocked_domain(host):
        raise BlockedSourceError(
            f"từ chối tải tự động từ tên miền bị chặn: {host} (YouTube/TikTok/Facebook/X)"
        )
    if urllib.parse.urlparse(url).scheme.casefold() != "https":
        raise AssetError("URL tài nguyên phải dùng HTTPS")
    return host


def normalize_license(value: str) -> str:
    """Ánh xạ giá trị giấy phép thực tế về danh mục, giữ nguyên giá trị lạ."""
    if not isinstance(value, str):
        raise AssetError("giấy phép phải là chuỗi")
    text = clean_text(value)
    folded = text.casefold()
    if folded in LICENSE_ALIASES:
        return LICENSE_ALIASES[folded]
    if folded in LICENSES:
        return folded
    return text


def map_commons_license(value: str) -> str | None:
    """Ánh xạ ``LicenseShortName`` của Commons về danh mục; ``None`` nếu không tự động được.

    Chỉ chấp nhận public domain/CC0, CC BY và CC BY-SA. Mọi biến thể **NC** (NonCommercial)
    hoặc **ND** (NoDerivs) — kể cả ``BY-NC``, ``BY-ND``, ``BY-NC-SA``, ``BY-NC-ND``,
    ``BY-SA-NC`` — đều bị từ chối, không bao giờ tải tự động.
    """
    text = clean_text(value).casefold()
    if not text:
        return None
    normalized = re.sub(r"[^a-z0-9]+", " ", text).strip()
    tokens = normalized.split()
    if (
        "noncommercial" in normalized
        or "non commercial" in normalized
        or re.search(r"\bno\s*deriv", normalized)
        or "nc" in tokens
        or "nd" in tokens
    ):
        return None
    if (
        "public domain" in normalized
        or normalized in {"pd", "cc0", "cc zero", "no restrictions"}
        or normalized.startswith("pd ")
        or "cc0" in tokens
    ):
        return "public-domain"
    if "by" in tokens and "sa" in tokens:
        return "cc-by-sa"
    if "by" in tokens:
        return "cc-by"
    return None


def _extmetadata_value(info: Mapping[str, Any], key: str) -> str:
    metadata = info.get("extmetadata")
    if not isinstance(metadata, Mapping):
        return ""
    entry = metadata.get(key)
    if not isinstance(entry, Mapping):
        return ""
    value = entry.get("value")
    if not isinstance(value, str):
        return ""
    return clean_text(html.unescape(re.sub(r"<[^>]*>", " ", value)))


def _safe_relpath(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AssetError("'file' phải là đường dẫn tương đối không rỗng")
    if "\x00" in value or "\\" in value:
        raise AssetError(f"'file' không hợp lệ: {value!r}")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise AssetError(f"'file' phải nằm trong thư mục assets, không dùng '..': {value!r}")
    return value


@dataclass(frozen=True)
class CommonsAsset:
    """Tài nguyên đã tải từ Commons cùng metadata giấy phép để ghi vào sidecar."""

    file: str
    source: str
    license: str
    license_name: str
    author: str
    download_url: str

    def record(self) -> dict[str, Any]:
        """Bản ghi để ghi vào ``assets.yaml`` (nguồn + giấy phép + dấu tự động)."""
        return {
            "file": self.file,
            "source": self.source,
            "license": self.license,
            "license_name": self.license_name,
            "credit": self.author,
            "auto": True,
        }


def _pages(payload: Any) -> list[Mapping[str, Any]]:
    if not isinstance(payload, Mapping):
        raise AssetError("Commons trả phản hồi không phải object JSON")
    query = payload.get("query")
    if not isinstance(query, Mapping):
        return []
    pages = query.get("pages")
    if isinstance(pages, list):
        found = [page for page in pages if isinstance(page, Mapping)]
    elif isinstance(pages, Mapping):
        found = [page for page in pages.values() if isinstance(page, Mapping)]
    else:
        return []
    found.sort(key=lambda page: page.get("index", 0) if isinstance(page.get("index"), int) else 0)
    return found


def _headers() -> dict[str, str]:
    """Cùng User-Agent mô tả ứng dụng cho Commons API và tệp tải về."""
    return {"User-Agent": USER_AGENT}


def _file_page(title: str) -> str:
    name = title.partition(":")[2] or title
    return f"https://commons.wikimedia.org/wiki/File:{urllib.parse.quote(name.replace(' ', '_'), safe='')}"


def _unique_destination(directory: Path, name: str) -> Path:
    candidate = directory / name
    stem, suffix = candidate.stem, candidate.suffix
    counter = 2
    while candidate.exists():
        candidate = directory / f"{stem}-{counter}{suffix}"
        counter += 1
    return candidate


def _safe_file_name(url: str, mime: str) -> str:
    basename = urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", basename).strip(".-") or "asset"
    if not Path(cleaned).suffix:
        extension = {
            "image/jpeg": ".jpg",
            "image/png": ".png",
            "image/webp": ".webp",
            "image/gif": ".gif",
            "video/webm": ".webm",
            "video/ogg": ".ogv",
        }.get(mime, "")
        cleaned += extension
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
    return f"{digest}-{cleaned}"


def _write_atomic(directory: Path, path: Path, data: bytes) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=".asset.", suffix=".tmp", dir=directory)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        tmp.chmod(0o644)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _download_url(info: Mapping[str, Any], mime: str) -> str:
    """Ưu tiên ảnh thu nhỏ (thumburl) nếu vẫn nằm trên hạ tầng Wikimedia."""
    original = str(info.get("url", "")).strip()
    thumb = info.get("thumburl")
    if mime.startswith("image/") and isinstance(thumb, str):
        thumb = thumb.strip()
        if thumb and hostname(thumb) in WIKIMEDIA_DOWNLOAD_HOSTS:
            return thumb
    return original


def fetch_commons_asset(
    transport: Transport,
    destination: str | os.PathLike[str],
    query: str,
    *,
    limit: int = DEFAULT_QUERY_LIMIT,
    max_bytes: int = DEFAULT_MAX_BYTES,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> CommonsAsset:
    """Tìm và tải một tệp Commons có giấy phép tự động cho phép vào ``destination``.

    Chỉ chấp nhận tệp ảnh/video trong ``ALLOWED_MIMES``, metadata giấy phép ánh xạ được
    về ``public-domain``/``cc-by``/``cc-by-sa``, và URL tải nằm trên hạ tầng Wikimedia.
    """
    if not isinstance(query, str) or not query.strip():
        raise AssetError("query không được rỗng")
    if len(query) > 200:
        raise AssetError("query tối đa 200 ký tự")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise AssetError("limit phải là số nguyên >= 1")
    if max_bytes < 1:
        raise AssetError("max_bytes phải > 0")

    params = urllib.parse.urlencode(
        {
            "action": "query",
            "format": "json",
            "formatversion": "2",
            "generator": "search",
            "gsrnamespace": "6",
            "gsrsearch": query.strip(),
            "gsrlimit": str(limit),
            "prop": "imageinfo",
            "iiprop": "url|mime|size|extmetadata",
            "iiurlwidth": "1600",
        }
    )
    try:
        payload = fetch_json(
            transport,
            f"{COMMONS_API_URL}?{params}",
            headers=_headers(),
            timeout=timeout,
        )
    except HttpError as exc:
        raise AssetError(f"Commons API: {exc}") from None

    license_candidates = 0
    download_errors: list[str] = []
    chosen: tuple[CommonsAsset, bytes] | None = None
    for page in _pages(payload):
        imageinfo = page.get("imageinfo")
        if not isinstance(imageinfo, list) or not imageinfo or not isinstance(imageinfo[0], Mapping):
            continue
        info = imageinfo[0]
        mime = str(info.get("mime", "")).casefold()
        if mime not in ALLOWED_MIMES:
            continue
        license_name = _extmetadata_value(info, "LicenseShortName")
        license_key = map_commons_license(license_name)
        if license_key not in AUTO_LICENSES:
            continue
        author = _extmetadata_value(info, "Artist")
        if license_key in {"cc-by", "cc-by-sa"} and not author:
            # CC BY/CC BY-SA bắt buộc ghi công; không có tác giả thì bỏ ứng viên.
            continue
        download_url = _download_url(info, mime)
        if not download_url:
            continue
        try:
            host = require_downloadable(download_url)
        except AssetError:
            continue
        if host not in WIKIMEDIA_DOWNLOAD_HOSTS:
            continue
        license_candidates += 1
        title = str(page.get("title", ""))
        source = str(info.get("descriptionurl", "")).strip() or _file_page(title)
        # Kích thước kiểm trên byte thật của tệp/thumbnail sẽ tải, không dùng "size" gốc.
        try:
            data = fetch_bytes(
                transport,
                "GET",
                download_url,
                headers=_headers(),
                timeout=timeout,
                max_bytes=max_bytes,
            )
        except HttpError as exc:
            download_errors.append(str(exc))
            continue
        chosen = (
            CommonsAsset(
                file=_safe_file_name(download_url, mime),
                source=source,
                license=license_key,
                license_name=license_name,
                author=author,
                download_url=download_url,
            ),
            data,
        )
        break

    if chosen is None:
        if license_candidates:
            detail = download_errors[-1] if download_errors else "không tải được tệp"
            raise AssetError(f"không tải được tệp Commons phù hợp: {detail}")
        raise LicenseError(
            "không tìm thấy tệp Commons phù hợp với giấy phép tự động "
            f"(chỉ nhận: {', '.join(sorted(AUTO_LICENSES))})"
        )

    asset, data = chosen
    directory = Path(destination)
    directory.mkdir(parents=True, exist_ok=True)
    file_name = _unique_destination(directory, asset.file).name
    _write_atomic(directory, directory / file_name, data)
    return CommonsAsset(
        file=file_name,
        source=asset.source,
        license=asset.license,
        license_name=asset.license_name,
        author=asset.author,
        download_url=asset.download_url,
    )


def _yaml_module():
    try:
        import yaml  # type: ignore[import-not-found]
    except ImportError:
        raise AssetError(
            "đọc/ghi sidecar YAML cần PyYAML (repo đã dùng cho scripts/); "
            "hoặc dùng sidecar assets.json"
        ) from None
    return yaml


def _all_sidecars(package_dir: Path) -> list[Path]:
    """Mọi sidecar tồn tại, theo thứ tự ưu tiên YAML rồi JSON."""
    found: list[Path] = []
    seen: set[Path] = set()
    for name in _SIDECAR_NAMES:
        for candidate in (package_dir / "assets" / name, package_dir / name):
            if candidate.is_file() and candidate not in seen:
                seen.add(candidate)
                found.append(candidate)
    return found


def _sidecar_path(package_dir: Path) -> Path | None:
    found = _all_sidecars(package_dir)
    if len(found) > 1:
        raise AssetError(
            "có cả assets.yaml và assets.json trong gói; chỉ giữ một sidecar"
        )
    return found[0] if found else None


def _load_sidecar(path: Path) -> list[Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AssetError(f"không đọc được sidecar {path}: {exc}") from None
    try:
        if path.suffix.casefold() == ".json":
            payload = json.loads(text)
        else:
            payload = _yaml_module().safe_load(text)
    except Exception as exc:
        raise AssetError(f"sidecar {path.name} không hợp lệ: {exc}") from None
    if payload is None:
        return []
    if isinstance(payload, Mapping) and isinstance(payload.get("assets"), list):
        return payload["assets"]
    if isinstance(payload, list):
        return payload
    raise AssetError(f"sidecar {path.name} phải có danh sách 'assets'")


def _write_sidecar(path: Path, entries: list[Any]) -> None:
    if path.suffix.casefold() == ".json":
        payload = json.dumps({"assets": entries}, ensure_ascii=False, indent=2) + "\n"
    else:
        yaml = _yaml_module()
        payload = yaml.safe_dump(
            {"assets": entries}, sort_keys=False, allow_unicode=True, default_flow_style=False
        )
    directory = path.parent
    fd, tmp_name = tempfile.mkstemp(prefix=".assets.", suffix=".tmp", dir=directory)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        tmp.chmod(0o644)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def record_auto_asset(
    package_dir: str | os.PathLike[str],
    asset: CommonsAsset,
    *,
    sidecar_name: str = "assets.yaml",
) -> Path:
    """Ghi/cập nhật sidecar của tài nguyên tự động, giữ đúng định dạng đang có.

    Nếu gói đã có ``assets.json`` thì cập nhật JSON; nếu có ``assets.yaml`` thì cập nhật
    YAML; nếu chưa có thì tạo ``assets.yaml`` (cần PyYAML). Có cả hai là lỗi để người vận
    hành chọn một định dạng.
    """
    directory = Path(package_dir) / "assets"
    directory.mkdir(parents=True, exist_ok=True)
    existing = _all_sidecars(Path(package_dir))
    if len(existing) > 1:
        raise AssetError("có cả assets.yaml và assets.json trong gói; chỉ giữ một sidecar")
    path = existing[0] if existing else directory / sidecar_name
    entries = _load_sidecar(path) if path.is_file() else []
    record = asset.record()
    if any(isinstance(entry, Mapping) and entry.get("file") == record["file"] for entry in entries):
        return path
    entries = [*entries, record]
    _write_sidecar(path, entries)
    return path


@dataclass
class AssetReport:
    """Kết quả kiểm tra sidecar tài nguyên thủ công."""

    sidecar: str
    assets: tuple[dict[str, Any], ...] = ()
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "sidecar": self.sidecar,
            "assets": list(self.assets),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


def validate_assets(package_dir: str | os.PathLike[str]) -> AssetReport:
    """Kiểm tra sidecar và file trong ``<gói>/assets/``; không sửa gì trên đĩa."""
    package = Path(package_dir)
    errors: list[str] = []
    warnings: list[str] = []
    assets_dir = package / "assets"
    if not package.is_dir():
        return AssetReport(str(package), errors=(f"không thấy thư mục gói: {package}",))
    try:
        path = _sidecar_path(package)
    except AssetError as exc:
        return AssetReport(str(assets_dir), errors=(str(exc),))
    if path is None:
        return AssetReport(
            str(assets_dir),
            errors=(
                "thiếu sidecar tài nguyên (assets/assets.yaml hoặc assets.json); "
                "mỗi tài nguyên phải ghi source và license",
            ),
        )
    try:
        entries = _load_sidecar(path)
    except AssetError as exc:
        return AssetReport(str(path), errors=(str(exc),))

    validated: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    base = assets_dir.resolve()
    for index, entry in enumerate(entries):
        where = f"assets[{index}]"
        if not isinstance(entry, Mapping):
            errors.append(f"{where}: mỗi mục phải là mapping")
            continue
        unknown = set(entry) - {"file", "source", "license", "credit", "note", "license_name", "auto"}
        if unknown:
            warnings.append(f"{where}: bỏ qua khóa lạ: {', '.join(sorted(unknown))}")
        try:
            relpath = _safe_relpath(entry.get("file"))
        except AssetError as exc:
            errors.append(f"{where}: {exc}")
            continue
        if relpath in seen_files:
            errors.append(f"{where}: file bị khai trùng: {relpath!r}")
            continue
        seen_files.add(relpath)

        file_path = assets_dir / relpath
        try:
            resolved = file_path.resolve()
        except OSError as exc:
            errors.append(f"{where}: không kiểm tra được file {relpath!r}: {exc}")
            continue
        if resolved != base and base not in resolved.parents:
            errors.append(f"{where}: file thoát khỏi thư mục assets: {relpath!r}")
            continue
        if not resolved.is_file():
            errors.append(f"{where}: thiếu file trong assets: {relpath!r}")
            continue

        source = entry.get("source")
        if isinstance(source, str):
            source = clean_text(source)
        if not isinstance(source, str) or not source or len(source) > MAX_SOURCE_CHARS:
            errors.append(f"{where}.source phải là chuỗi 1–{MAX_SOURCE_CHARS} ký tự")
        elif is_blocked_domain(source):
            warnings.append(
                f"{where}: nguồn thuộc tên miền bị chặn tải tự động ({hostname(source)}); "
                "chỉ chấp nhận khi người vận hành tự đặt file và Giám đốc duyệt"
            )
        if isinstance(source, str):
            entry = {**entry, "source": source}

        license_raw = entry.get("license")
        license_key: str | None = None
        if not isinstance(license_raw, str) or not clean_text(license_raw):
            errors.append(f"{where}.license phải là chuỗi không rỗng")
        else:
            license_key = normalize_license(license_raw)
            if license_key not in LICENSES:
                errors.append(
                    f"{where}.license {license_raw!r} không có trong danh mục: "
                    f"{', '.join(sorted(LICENSES))}"
                )
            elif license_key == "fair-use-claim":
                warnings.append(
                    f"{where}: dùng lập luận sử dụng hợp lý; Giám đốc phải duyệt từng tài nguyên"
                )
            entry = {**entry, "license": license_key}

        credit = entry.get("credit")
        if isinstance(credit, str):
            credit = clean_text(credit)
            entry = {**entry, "credit": credit}
        if credit is not None and (
            not isinstance(credit, str) or len(credit) > MAX_CREDIT_CHARS
        ):
            errors.append(f"{where}.credit phải là chuỗi tối đa {MAX_CREDIT_CHARS} ký tự")
        elif license_key in {"cc-by", "cc-by-sa"} and (
            not isinstance(credit, str) or not credit.strip()
        ):
            errors.append(
                f"{where}.credit bắt buộc với {license_key}: phải ghi công tác giả"
            )
        validated.append(dict(entry))

    return AssetReport(
        sidecar=str(path),
        assets=tuple(validated),
        errors=tuple(errors),
        warnings=tuple(warnings),
    )
