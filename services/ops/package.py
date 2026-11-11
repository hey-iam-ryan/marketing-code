"""Hợp đồng gói nội dung: ``manifest.json``, ``package_hash`` và hạn giữ gói.

Mỗi gói là một thư mục ``/packages/<content_id>/`` trong volume ``content-data`` dùng
chung giữa Ops và Video Factory. ``manifest.json`` liệt kê các file của gói kèm sha256
nội dung và ``package_hash``; đây là ranh giới chung của dây chuyền (phase 01 của plan
``261110-2204-end-to-end-content-video-pipeline``).

Chỉ dùng thư viện chuẩn. Mô-đun này không gọi mạng, không đọc bí mật và không dùng LLM.
Tên kênh (``channel``) là chuỗi chữ thường bất kỳ (``vn``, ``en``, …) nên thêm kênh mới
không phải sửa code.

Công thức hash:

- mỗi file: ``sha256:<hex>`` của nội dung.
- ``package_hash``: sha256 của danh sách ``files`` đã sắp xếp theo đường dẫn, mỗi dòng
  ``<đường dẫn>\\0<sha256:<hex>>\\n``. ``state`` và các trường khác không tham gia hash.
- ``current_hash_of`` tính lại từ **file thật trên đĩa**, nên file bị đổi sau khi duyệt
  làm hash lệch và ``OpsQueue.publish_due`` không đăng.

Ví dụ::

    store = PackageStore("/packages")
    manifest = store.create_manifest(
        "vn-0001", channel="vn", files=["video.mp4", "captions.srt"]
    )
    approve_package(queue, "vn-0001", "youtube-main", run_at=time.time(), store=store)
    queue.publish_due(time.time(), platform, store.current_hash_of)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

MANIFEST_NAME = "manifest.json"
REPORT_NAME = "report.json"
DEFAULT_ROOT = "/packages"
HASH_PREFIX = "sha256:"
STATES = ("draft", "script_approved", "packaged", "approved")
DEFAULT_RETENTION_DAYS = 30
SECONDS_PER_DAY = 86400.0

_CONTENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_CHANNEL_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class PackageError(Exception):
    """Lỗi chung của gói nội dung."""


class ManifestError(PackageError):
    """``manifest.json`` thiếu trường, sai kiểu hoặc không tự nhất quán."""


class PackageNotFound(PackageError):
    """Không có thư mục gói hoặc không có ``manifest.json``."""


class PackageFileMissing(PackageError):
    """Manifest liệt kê một file nhưng file không có trên đĩa."""


class QueueLike(Protocol):
    """Phần tối thiểu của ``OpsQueue`` mà mô-đun này cần."""

    def approve(
        self, content_id: str, account: str, content_hash: str, run_at: float
    ) -> Any: ...


def hash_bytes(data: bytes) -> str:
    """Trả ``sha256:<hex>`` của một chuỗi byte."""
    return HASH_PREFIX + hashlib.sha256(data).hexdigest()


def hash_file(path: str | Path) -> str:
    """Trả ``sha256:<hex>`` của nội dung file; đọc theo khối để không nạp cả video."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return HASH_PREFIX + digest.hexdigest()


def package_hash_of_files(files: Mapping[str, str]) -> str:
    """Hash ổn định của ánh xạ ``files`` (đường dẫn tương đối -> ``sha256:...``)."""
    parts = []
    for rel in sorted(files):
        parts.append(f"{rel}\0{files[rel]}\n")
    return hash_bytes("".join(parts).encode("utf-8"))


def validate_manifest(manifest: Mapping[str, Any]) -> None:
    """Kiểm tra cấu trúc manifest; ném ``ManifestError`` với lý do cụ thể.

    Không đọc file trên đĩa và không giới hạn danh sách kênh: ``channel`` chỉ cần là
    chuỗi chữ thường, nên ``en`` hợp lệ ngay mà không sửa code.
    """
    if not isinstance(manifest, Mapping):
        raise ManifestError("manifest phải là object JSON")

    version = manifest.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ManifestError("version phải là số nguyên >= 1")

    content_id = manifest.get("content_id")
    if not isinstance(content_id, str) or not _CONTENT_ID_RE.match(content_id):
        raise ManifestError(
            "content_id phải là chuỗi an toàn cho tên thư mục, ví dụ 'vn-0001'"
        )

    channel = manifest.get("channel")
    if not isinstance(channel, str) or not _CHANNEL_RE.match(channel):
        raise ManifestError(
            "channel phải là chuỗi chữ thường (ví dụ 'vn', 'en'), không dùng danh sách cố định"
        )

    output_format = manifest.get("format")
    if not isinstance(output_format, str) or not output_format.strip():
        raise ManifestError("format phải là chuỗi không rỗng, ví dụ 'short'")

    state = manifest.get("state")
    if state not in STATES:
        raise ManifestError(f"state phải là một trong: {', '.join(STATES)}")

    files = manifest.get("files")
    if not isinstance(files, Mapping):
        raise ManifestError("files phải là object JSON (đường dẫn -> sha256)")
    for rel, digest in files.items():
        _check_relative_path(rel)
        if not isinstance(digest, str) or not _HASH_RE.match(digest):
            raise ManifestError(f"files[{rel!r}] phải là chuỗi 'sha256:<64 hex>'")

    targets = manifest.get("targets")
    if targets is not None:
        if not isinstance(targets, list) or any(
            not isinstance(target, str) or not target.strip() for target in targets
        ):
            raise ManifestError("targets phải là danh sách chuỗi không rỗng")

    ai_disclosure = manifest.get("ai_disclosure")
    if ai_disclosure is not None:
        if not isinstance(ai_disclosure, Mapping):
            raise ManifestError("ai_disclosure phải là object JSON")
        for key in ("synthetic_voice", "synthetic_images"):
            if key in ai_disclosure and not isinstance(ai_disclosure[key], bool):
                raise ManifestError(f"ai_disclosure.{key} phải là true/false")

    brand_guard = manifest.get("brand_guard")
    if brand_guard is not None:
        if not isinstance(brand_guard, Mapping):
            raise ManifestError("brand_guard phải là object JSON")
        if "passed" in brand_guard and not isinstance(brand_guard["passed"], bool):
            raise ManifestError("brand_guard.passed phải là true/false")
        if "score" in brand_guard and (
            not isinstance(brand_guard["score"], (int, float))
            or isinstance(brand_guard["score"], bool)
        ):
            raise ManifestError("brand_guard.score phải là số")

    package_hash = manifest.get("package_hash")
    if package_hash is not None:
        if not isinstance(package_hash, str) or not _HASH_RE.match(package_hash):
            raise ManifestError("package_hash phải là chuỗi 'sha256:<64 hex>'")
        expected = package_hash_of_files(files)
        if package_hash != expected:
            raise ManifestError(
                "package_hash không khớp danh sách files; tính lại bằng write_manifest"
            )


def read_manifest(package_dir: str | Path) -> dict[str, Any]:
    """Đọc và kiểm tra ``manifest.json`` của một thư mục gói."""
    directory = Path(package_dir)
    path = directory / MANIFEST_NAME
    if not path.is_file():
        raise PackageNotFound(f"không có {MANIFEST_NAME} trong gói {directory.name!r}")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ManifestError(
            f"không đọc được {MANIFEST_NAME} của gói {directory.name!r}: {exc}"
        ) from None
    try:
        manifest = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ManifestError(
            f"{MANIFEST_NAME} của gói {directory.name!r} không phải JSON hợp lệ: "
            f"{exc.msg} (dòng {exc.lineno})"
        ) from None
    if not isinstance(manifest, dict):
        raise ManifestError(f"{MANIFEST_NAME} của gói {directory.name!r} phải là object JSON")
    validate_manifest(manifest)
    if manifest["content_id"] != directory.name:
        raise ManifestError(
            f"content_id {manifest['content_id']!r} không khớp tên thư mục {directory.name!r}"
        )
    return manifest


def compute_package_hash(
    package_dir: str | Path, manifest: Mapping[str, Any] | None = None
) -> str:
    """Tính hash hiện tại từ nội dung thật của các file manifest liệt kê.

    Thiếu bất kỳ file nào trong ``files`` -> ``PackageFileMissing`` nêu rõ đường dẫn,
    để không bao giờ đăng một gói đã hỏng hoặc bị xóa dở.
    """
    directory = Path(package_dir)
    if manifest is None:
        manifest = read_manifest(directory)
    else:
        validate_manifest(manifest)
    actual: dict[str, str] = {}
    for rel in manifest["files"]:
        path = _resolve_relative(directory, rel)
        if not path.is_file():
            raise PackageFileMissing(
                f"thiếu file {rel!r} trong gói {directory.name!r} "
                "(manifest.json liệt kê nhưng không có trên đĩa)"
            )
        actual[rel] = hash_file(path)
    return package_hash_of_files(actual)


def write_manifest(
    package_dir: str | Path,
    manifest: Mapping[str, Any],
    *,
    files: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Ghi ``manifest.json`` nguyên tử, tính lại sha256 từng file và ``package_hash``.

    ``files`` thay danh sách file của gói; bỏ trống thì tính lại đúng các đường dẫn đã
    có trong ``manifest['files']``. Không ghi nếu thiếu file hoặc manifest không hợp lệ.
    """
    directory = Path(package_dir)
    if not directory.is_dir():
        raise PackageNotFound(f"không có thư mục gói {directory.name!r}")

    data = dict(manifest)
    if files is not None:
        listed = list(files)
    else:
        existing = data.get("files")
        if not isinstance(existing, Mapping):
            raise ManifestError("files phải là object JSON (đường dẫn -> sha256)")
        listed = list(existing)
    data["files"] = _hash_listed_files(directory, listed)
    data["package_hash"] = package_hash_of_files(data["files"])
    validate_manifest(data)
    if data["content_id"] != directory.name:
        raise ManifestError(
            f"content_id {data['content_id']!r} không khớp tên thư mục {directory.name!r}"
        )
    _write_json_atomic(directory / MANIFEST_NAME, data)
    return data


class PackageStore:
    """Cổng đọc/ghi gói trong một thư mục gốc (mặc định ``/packages``)."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = (
            Path(root)
            if root is not None
            else Path(os.environ.get("PACKAGES_DIR", DEFAULT_ROOT))
        )

    def package_dir(self, content_id: str) -> Path:
        if not isinstance(content_id, str) or not _CONTENT_ID_RE.match(content_id):
            raise ManifestError(f"content_id không hợp lệ: {content_id!r}")
        return self.root / content_id

    def read_manifest(self, content_id: str) -> dict[str, Any]:
        return read_manifest(self.package_dir(content_id))

    def write_manifest(
        self,
        content_id: str,
        manifest: Mapping[str, Any],
        *,
        files: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        return write_manifest(self.package_dir(content_id), manifest, files=files)

    def create_manifest(
        self,
        content_id: str,
        *,
        channel: str,
        files: Iterable[str] = (),
        format: str = "short",
        state: str = STATES[0],
        **fields: Any,
    ) -> dict[str, Any]:
        """Tạo gói mới (nếu chưa có) và ghi manifest từ các file đang có trên đĩa."""
        if "files" in fields or "package_hash" in fields:
            raise ManifestError("files và package_hash do package.py tính, không truyền vào")
        directory = self.package_dir(content_id)
        directory.mkdir(parents=True, exist_ok=True)
        manifest = {
            "version": 1,
            "content_id": content_id,
            "channel": channel,
            "format": format,
            "state": state,
        }
        manifest.update(fields)
        return write_manifest(directory, manifest, files=files)

    def current_hash_of(self, content_id: str) -> str | None:
        """Hash hiện tại của gói cho ``OpsQueue.publish_due``.

        Trả ``None`` khi không có thư mục gói hoặc ``manifest.json`` (hàng đợi coi là
        lệch hash và không đăng). Ném ``PackageFileMissing`` nếu manifest liệt kê file
        đã mất, để lỗi nêu đúng đường dẫn thay vì đăng một gói hỏng.
        """
        directory = self.package_dir(content_id)
        if not (directory / MANIFEST_NAME).is_file():
            return None
        return compute_package_hash(directory)

    def require_hash_of(self, content_id: str) -> str:
        """Hash hiện tại để duyệt; ném lỗi rõ nếu gói hoặc file cần thiết không có."""
        return compute_package_hash(self.package_dir(content_id))

    def list_packages(self) -> list[str]:
        """Content_id của các thư mục có ``manifest.json``, theo thứ tự tên."""
        if not self.root.is_dir():
            return []
        return sorted(
            entry.name
            for entry in self.root.iterdir()
            if entry.is_dir() and (entry / MANIFEST_NAME).is_file()
        )

    def prune_published(
        self,
        sent_at_of: Callable[[str], float | None],
        *,
        now: float | None = None,
        retention_days: int | None = None,
    ) -> list[str]:
        """Xóa media của gói đã gửi xong quá hạn giữ; giữ manifest và report.

        ``sent_at_of(content_id)`` trả mốc epoch khi **mọi** job của nội dung đã ``sent``
        (xem ``OpsQueue.sent_at_of``) hoặc ``None`` nếu còn job chưa xong. Chỉ các file
        nằm trong ``files`` bị xóa; ``manifest.json`` và ``report.json`` luôn được giữ.
        Trả danh sách content_id đã xử lý. Gói có manifest hỏng bị bỏ qua, không xóa.
        """
        current = time.time() if now is None else float(now)
        days = (
            retention_days_from_env()
            if retention_days is None
            else _require_retention_days(retention_days)
        )
        window = days * SECONDS_PER_DAY
        pruned: list[str] = []
        for content_id in self.list_packages():
            sent_at = sent_at_of(content_id)
            if sent_at is None or current - float(sent_at) < window:
                continue
            directory = self.package_dir(content_id)
            try:
                manifest = read_manifest(directory)
            except PackageError:
                continue
            for rel in sorted(manifest["files"]):
                if PurePosixPath(rel).name in (MANIFEST_NAME, REPORT_NAME):
                    continue
                try:
                    _resolve_relative(directory, rel).unlink()
                except FileNotFoundError:
                    continue
            _remove_empty_dirs(directory)
            pruned.append(content_id)
        return pruned


def approve_package(
    queue: QueueLike,
    content_id: str,
    account: str,
    run_at: float,
    *,
    store: PackageStore | None = None,
) -> Any:
    """Duyệt gói: lấy ``package_hash`` hiện tại từ manifest rồi gọi ``OpsQueue.approve``."""
    package_store = PackageStore() if store is None else store
    return queue.approve(
        content_id, account, package_store.require_hash_of(content_id), run_at
    )


def retention_days_from_env(
    env: Mapping[str, str] | None = None,
    *,
    default: int = DEFAULT_RETENTION_DAYS,
) -> int:
    """Đọc ``PACKAGE_RETENTION_DAYS``; trống hoặc thiếu thì dùng ``default``."""
    source = os.environ if env is None else env
    raw = source.get("PACKAGE_RETENTION_DAYS")
    if raw is None or not str(raw).strip():
        return _require_retention_days(default)
    try:
        days = int(str(raw).strip())
    except ValueError:
        raise ValueError(
            f"PACKAGE_RETENTION_DAYS phải là số nguyên >= 0, nhận được {raw!r}"
        ) from None
    return _require_retention_days(days)


def _require_retention_days(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"retention_days phải là số nguyên >= 0, nhận được {value!r}")
    return value


def _check_relative_path(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ManifestError("files: đường dẫn phải là chuỗi không rỗng")
    if "\\" in value:
        raise ManifestError(f"files: dùng dấu '/' trong đường dẫn, không dùng '\\\\': {value!r}")
    pure = PurePosixPath(value)
    if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
        raise ManifestError(f"files: đường dẫn không an toàn: {value!r}")
    if str(pure) != value:
        raise ManifestError(
            f"files: đường dẫn phải ở dạng chuẩn '{pure}', nhận được {value!r}"
        )
    return value


def _resolve_relative(directory: Path, rel: str) -> Path:
    _check_relative_path(rel)
    return directory.joinpath(*PurePosixPath(rel).parts)


def _hash_listed_files(directory: Path, listed: Iterable[str]) -> dict[str, str]:
    hashed: dict[str, str] = {}
    for rel in listed:
        _check_relative_path(rel)
        path = _resolve_relative(directory, rel)
        if not path.is_file():
            raise PackageFileMissing(
                f"thiếu file {rel!r} trong gói {directory.name!r}"
            )
        hashed[rel] = hash_file(path)
    return dict(sorted(hashed.items()))


def _write_json_atomic(path: Path, data: Mapping[str, Any]) -> None:
    """Ghi tệp tạm cùng thư mục rồi ``os.replace`` để không để lại manifest dở dang."""
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    handle = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    )
    tmp_path = Path(handle.name)
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        # Manifest không chứa bí mật và phải đọc được từ container khác dùng chung volume.
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        raise


def _remove_empty_dirs(directory: Path) -> None:
    for dirpath, _dirnames, _filenames in os.walk(directory, topdown=False):
        current = Path(dirpath)
        if current == directory:
            continue
        try:
            current.rmdir()
        except OSError:
            continue
