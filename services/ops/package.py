"""Hợp đồng gói nội dung: đọc/ghi/kiểm tra ``manifest.json``, ``package_hash`` và kho ``/packages``.

Chỉ dùng thư viện chuẩn. Không có mạng, không đọc bí mật, không gọi LLM.

Mỗi gói là một thư mục ``<content_id>/`` trong kho gói (biến môi trường
``PACKAGES_ROOT``, mặc định ``/packages``; trong Compose là volume ``content-data``).
``content_id`` theo dạng ``<channel>-<số>`` (ví dụ ``vn-0001``, ``en-0001``) và là khóa
của ``ops_queue``. ``manifest.json`` version 1 giữ ``files`` (mỗi file một digest
``sha256:...``), ``state`` (``draft | script_approved | packaged | approved``) và
``package_hash``.

``package_hash`` là sha256 trên danh sách ``files`` **đã sắp xếp**, không gồm ``state``.
Nhờ vậy Ops tính lại được từ file thật trên đĩa (``current_hash_of``) và phát hiện file
bị đổi sau khi duyệt; ``ops_queue.publish_due`` dùng lại cơ chế kiểm tra hash lần hai.

Lỗi được phân biệt bằng ngoại lệ con của ``PackageError``: ``ManifestError`` (manifest
sai), ``MissingFileError`` (thiếu file/manifest), ``InvalidContentIdError``
(``content_id`` sai dạng) và ``UnsafePathError`` (khóa ``files`` tuyệt đối, chứa ``..``
hoặc thoát khỏi thư mục gói).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping

try:
    import grp
except ImportError:  # Windows: không có nhóm POSIX, bỏ qua sửa quyền kho gói
    grp = None  # type: ignore[assignment]

MANIFEST_NAME = "manifest.json"
REPORT_NAME = "report.json"
MANIFEST_VERSION = 1
PACKAGE_STATES = frozenset({"draft", "script_approved", "packaged", "approved"})
# Gói quá hạn giữ lại hai file này để tra cứu, xóa phần còn lại (media, caption).
RETAINED_ON_RETENTION = (MANIFEST_NAME, REPORT_NAME)

PACKAGES_ROOT_ENV = "PACKAGES_ROOT"
RETENTION_DAYS_ENV = "PACKAGE_RETENTION_DAYS"
DEFAULT_PACKAGES_ROOT = Path("/packages")
DEFAULT_RETENTION_DAYS = 14
# GID cố định của nhóm dùng chung với Video Factory (Dockerfile hai image hardcode 10010).
SHARED_GID = 10010
SHARED_UMASK = 0o002
SHARED_DIR_MODE = 0o2775
SHARED_FILE_MODE = 0o664
SHARED_DIR_BITS = stat.S_IRGRP | stat.S_IWGRP | stat.S_IXGRP | stat.S_ISGID
SECONDS_PER_DAY = 86400.0

# channel không có allow-list: thêm kênh mới chỉ cần dùng đúng dạng id, không sửa code.
_CONTENT_ID_RE = re.compile(
    r"^(?P<channel>[a-z][a-z0-9]*)-(?P<number>[0-9]{1,9})$", re.ASCII
)
_CHANNEL_RE = re.compile(r"^[a-z][a-z0-9]*$", re.ASCII)
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)


class PackageError(Exception):
    """Lỗi gói nội dung; lớp cha cho mọi lỗi có thể báo cho người vận hành."""


class ManifestError(PackageError):
    """``manifest.json`` sai hợp đồng hoặc không đọc/ghi được."""


class MissingFileError(PackageError):
    """Thiếu file trong gói (manifest hoặc file được khai trong ``files``)."""


class InvalidContentIdError(PackageError):
    """``content_id`` không theo dạng ``<channel>-<số>``."""


class UnsafePathError(PackageError):
    """Khóa trong ``files`` không phải đường dẫn tương đối an toàn trong gói."""


class FileTooLargeError(PackageError):
    """File trong gói vượt giới hạn kích thước mà nơi dùng cho phép."""


def packages_root(root: str | os.PathLike[str] | None = None) -> Path:
    """Trả thư mục kho gói: tham số truyền vào, hoặc ``PACKAGES_ROOT``, mặc định ``/packages``."""
    if root is None:
        configured = os.environ.get(PACKAGES_ROOT_ENV)
        return Path(configured) if configured else DEFAULT_PACKAGES_ROOT
    return Path(root)


def retention_days_from_env(environ: Mapping[str, str] | None = None) -> int:
    """Đọc ``PACKAGE_RETENTION_DAYS`` (mặc định 14); giá trị sai thì báo lỗi rõ ràng."""
    source = os.environ if environ is None else environ
    raw = source.get(RETENTION_DAYS_ENV)
    if raw is None or not str(raw).strip():
        return DEFAULT_RETENTION_DAYS
    try:
        days = int(str(raw).strip())
    except ValueError as exc:
        raise ValueError(
            f"{RETENTION_DAYS_ENV} phải là số nguyên >= 0, nhận {raw!r}"
        ) from exc
    if days < 0:
        raise ValueError(f"{RETENTION_DAYS_ENV} phải là số nguyên >= 0, nhận {days}")
    return days


def shared_gid_from_env(environ: Mapping[str, str] | None = None) -> int | None:
    """GID của nhóm dùng chung (cố định ``SHARED_GID``); ``None`` nếu host không có nhóm.

    ``environ`` được giữ cho chỗ gọi/test truyền môi trường; GID không còn đọc từ biến
    môi trường (Dockerfile hai image và compose cố định 10010). Trên CI/macOS nhóm này
    thường không tồn tại: trả ``None`` để nơi gọi bỏ qua ``chgrp`` thay vì làm hỏng
    khởi động.
    """
    del environ
    if grp is None:
        return None
    try:
        if not 0 <= SHARED_GID <= 2**31 - 1:
            return None
        grp.getgrgid(SHARED_GID)
    except (KeyError, OverflowError, ValueError, OSError):
        return None
    return SHARED_GID


def _share_directory(path: str | os.PathLike[str], st: os.stat_result, gid: int | None) -> None:
    """Chỉ sửa mục do user hiện tại sở hữu: chgrp (nếu có nhóm) và bật group rwx + setgid.

    Kiểm tra lại ``lstat`` ngay trước khi đổi quyền: mục đã bị thay (khác ``st_dev``/
    ``st_ino``) hoặc thành symlink thì bỏ qua. Lỗi trên ``chown`` không chặn ``chmod``.
    """
    try:
        current = os.lstat(path)
    except OSError as exc:
        logging.warning('Kho gói dùng chung: bỏ qua %s (%s)', path, exc)
        return
    if stat.S_ISLNK(current.st_mode) or (
        (current.st_dev, current.st_ino) != (st.st_dev, st.st_ino)
    ):
        return
    if current.st_uid != os.geteuid():
        return
    if gid is not None and current.st_gid != gid:
        try:
            os.chown(path, -1, gid, follow_symlinks=False)
        except OSError as exc:
            logging.warning('Kho gói dùng chung: không đổi được nhóm %s (%s)', path, exc)
    mode = stat.S_IMODE(current.st_mode)
    wanted = mode | SHARED_DIR_BITS
    if wanted != mode:
        try:
            os.chmod(path, wanted)
        except OSError as exc:
            logging.warning('Kho gói dùng chung: không đổi được quyền %s (%s)', path, exc)


def _ensure_shared_store(
    root: str | os.PathLike[str] | None, environ: Mapping[str, str] | None
) -> None:
    os.umask(SHARED_UMASK)
    source = os.environ if environ is None else environ
    configured = root if root is not None else source.get(PACKAGES_ROOT_ENV)
    base = Path(configured) if configured else DEFAULT_PACKAGES_ROOT
    gid = shared_gid_from_env(source)
    try:
        root_stat = os.lstat(base)
    except FileNotFoundError:
        return
    except OSError as exc:
        logging.warning('Kho gói dùng chung: bỏ qua sửa quyền %s (%s)', base, exc)
        return
    if not stat.S_ISDIR(root_stat.st_mode):
        return
    if root_stat.st_uid != os.geteuid() and not os.access(base, os.W_OK):
        logging.warning(
            'Kho gói %s không thuộc user hiện tại và không ghi được; kiểm tra PACKAGES_ROOT',
            base,
        )
    _share_directory(base, root_stat, gid)
    with os.scandir(base) as entries:
        for entry in entries:
            try:
                entry_stat = entry.stat(follow_symlinks=False)
            except OSError as exc:
                logging.warning('Kho gói dùng chung: bỏ qua %s (%s)', entry.path, exc)
                continue
            if stat.S_ISDIR(entry_stat.st_mode):
                _share_directory(entry.path, entry_stat, gid)


def ensure_shared_store(
    root: str | os.PathLike[str] | None = None,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Chuẩn bị kho gói để Ops và Video Factory cùng đọc/ghi (volume đã tồn tại).

    Đặt ``umask 002`` cho tiến trình, rồi trên kho gói và các thư mục gói cấp 1 do user
    hiện tại sở hữu: chgrp sang nhóm chung ``SHARED_GID`` (bỏ qua nếu nhóm không tồn
    tại) và bật group rwx + setgid để mục mới thừa hưởng group. Không đi theo symlink,
    không đệ quy ra ngoài ``root``; lỗi trên từng mục được ghi log và bỏ qua. Hàm này
    không bao giờ ném ngoại lệ để không chặn khởi động Ops. Trên hệ không có quyền sở
    hữu POSIX (Windows, khi chạy test cục bộ) hàm không làm gì.
    """
    if not hasattr(os, "geteuid"):
        return
    try:
        _ensure_shared_store(root, environ)
    except Exception as exc:  # noqa: BLE001 - không được chặn khởi động Ops
        logging.warning('Kho gói dùng chung: bỏ qua sửa quyền (%s)', exc)


def validate_content_id(content_id: str) -> str:
    """Kiểm tra ``content_id`` dạng ``<channel>-<số>``; trả lại giá trị nếu hợp lệ."""
    if not isinstance(content_id, str) or not content_id:
        raise InvalidContentIdError("content_id phải là chuỗi không rỗng")
    if not _CONTENT_ID_RE.fullmatch(content_id):
        # Không chép giá trị nhận được: content_id có thể đến từ brief hoặc Internet.
        raise InvalidContentIdError(
            "content_id không đúng định dạng vn-NNNN; phải theo dạng <channel>-<số>, "
            "ví dụ 'vn-0001' hoặc 'en-0001' (channel chỉ gồm a-z, 0-9, bắt đầu bằng chữ)"
        )
    return content_id


def _validate_relpath(relpath: object) -> str:
    """Chỉ nhận đường dẫn POSIX tương đối, đã chuẩn hóa và nằm trong gói."""
    if not isinstance(relpath, str) or not relpath:
        raise UnsafePathError("khóa trong 'files' phải là đường dẫn tương đối không rỗng")
    if "\x00" in relpath or "\\" in relpath:
        raise UnsafePathError(f"đường dẫn file không hợp lệ: {relpath!r}")
    path = PurePosixPath(relpath)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise UnsafePathError(
            "đường dẫn file phải nằm trong gói, không dùng '..' hay đường dẫn tuyệt đối: "
            f"{relpath!r}"
        )
    if str(path) != relpath:
        raise UnsafePathError(
            f"đường dẫn file phải ở dạng chuẩn (không './', '//' hay '/' cuối): {relpath!r}"
        )
    return relpath


def compute_package_hash(files: Mapping[str, str]) -> str:
    """Tính ``package_hash`` từ ``{relpath: 'sha256:...'}``, sắp xếp theo relpath.

    Không phụ thuộc thứ tự khóa của dict và không gồm ``state`` hay bất kỳ trường nào
    khác của manifest.
    """
    if not isinstance(files, Mapping):
        raise ManifestError("'files' phải là object JSON {đường dẫn: 'sha256:...'}")
    pairs: list[tuple[str, str]] = []
    for relpath, digest in files.items():
        key = _validate_relpath(relpath)
        if key == MANIFEST_NAME:
            raise ManifestError(
                "'files' không được chứa manifest.json (không thể tự băm manifest)"
            )
        if not isinstance(digest, str) or not _DIGEST_RE.fullmatch(digest):
            raise ManifestError(
                f"'{key}' phải có digest dạng 'sha256:<64 ký tự hex thường>'"
            )
        pairs.append((key, digest))
    canonical = json.dumps(sorted(pairs), ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Kiểm tra manifest version 1 và trả bản sao; khóa lạ được giữ nguyên."""
    if not isinstance(manifest, Mapping):
        raise ManifestError("manifest phải là object JSON")
    data = dict(manifest)

    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version != MANIFEST_VERSION:
        raise ManifestError(f"'version' phải là số nguyên {MANIFEST_VERSION}")

    content_id = data.get("content_id")
    validate_content_id(content_id)
    channel = data.get("channel")
    if not isinstance(channel, str) or not _CHANNEL_RE.fullmatch(channel):
        raise ManifestError(
            "'channel' phải là chuỗi chữ thường a-z/0-9, bắt đầu bằng chữ"
        )
    expected_channel = content_id.partition("-")[0]
    if channel != expected_channel:
        raise ManifestError(
            f"'channel' ({channel!r}) phải khớp phần đầu của content_id "
            f"({expected_channel!r})"
        )

    fmt = data.get("format")
    if not isinstance(fmt, str) or not fmt.strip():
        raise ManifestError("'format' phải là chuỗi không rỗng")

    state = data.get("state")
    if not isinstance(state, str) or state not in PACKAGE_STATES:
        raise ManifestError(
            "'state' phải là một trong: " + ", ".join(sorted(PACKAGE_STATES))
        )

    files = data.get("files")
    if not isinstance(files, Mapping):
        raise ManifestError("'files' phải là object JSON {đường dẫn: 'sha256:...'}")
    computed_hash = compute_package_hash(files)

    package_hash = data.get("package_hash")
    if not isinstance(package_hash, str) or not _DIGEST_RE.fullmatch(package_hash):
        raise ManifestError("'package_hash' phải có dạng 'sha256:<64 ký tự hex thường>'")
    if package_hash != computed_hash:
        raise ManifestError(
            "'package_hash' không khớp với 'files' "
            f"(khai {package_hash[:19]}…, tính lại {computed_hash[:19]}…); "
            "phải tính lại hash sau khi đổi files"
        )

    disclosure = data.get("ai_disclosure")
    if not isinstance(disclosure, Mapping):
        raise ManifestError("'ai_disclosure' phải là object JSON")
    for key in ("synthetic_voice", "synthetic_images"):
        if key in disclosure and not isinstance(disclosure[key], bool):
            raise ManifestError(f"'ai_disclosure.{key}' phải là true/false")
    if "label" in disclosure and not isinstance(disclosure["label"], str):
        raise ManifestError("'ai_disclosure.label' phải là chuỗi")

    guard = data.get("brand_guard")
    if not isinstance(guard, Mapping):
        raise ManifestError("'brand_guard' phải là object JSON")
    if "score" in guard:
        score = guard["score"]
        if isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 5:
            raise ManifestError("'brand_guard.score' phải là số nguyên từ 1 đến 5")
    if "passed" in guard and not isinstance(guard["passed"], bool):
        raise ManifestError("'brand_guard.passed' phải là true/false")

    targets = data.get("targets")
    if not isinstance(targets, list):
        raise ManifestError("'targets' phải là mảng chuỗi")
    seen: set[str] = set()
    for target in targets:
        if not isinstance(target, str) or not target.strip():
            raise ManifestError("'targets' chỉ chứa chuỗi không rỗng")
        if target in seen:
            raise ManifestError(f"'targets' bị trùng: {target!r}")
        seen.add(target)

    return data


def _package_dir(root: str | os.PathLike[str] | None, content_id: str) -> Path:
    validate_content_id(content_id)
    return packages_root(root) / content_id


def _safe_file(package_dir: Path, relpath: str) -> Path:
    """Ghép relpath vào thư mục gói và từ chối mọi đường dẫn thoát ra ngoài (kể cả symlink)."""
    _validate_relpath(relpath)
    base = package_dir.resolve()
    candidate = package_dir / relpath
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise UnsafePathError(
            f"không kiểm tra được đường dẫn file {relpath!r}: {exc}"
        ) from exc
    if resolved != base and base not in resolved.parents:
        raise UnsafePathError(f"đường dẫn file thoát khỏi gói: {relpath!r}")
    return candidate


def _digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except FileNotFoundError as exc:
        raise MissingFileError(f"thiếu file trong gói: {path}") from exc
    except IsADirectoryError as exc:
        raise MissingFileError(f"đường dẫn phải là file, không phải thư mục: {path}") from exc
    except OSError as exc:
        raise MissingFileError(f"không đọc được file trong gói: {path}: {exc}") from exc
    return "sha256:" + digest.hexdigest()


def collect_file_hashes(
    root: str | os.PathLike[str] | None, content_id: str, relpaths: Iterable[str]
) -> dict[str, str]:
    """Đọc file thật trong gói và trả ``{relpath: 'sha256:...'}``; thiếu file thì báo lỗi."""
    package_dir = _package_dir(root, content_id)
    files: dict[str, str] = {}
    for relpath in relpaths:
        key = _validate_relpath(relpath)
        files[key] = _digest_file(_safe_file(package_dir, key))
    return files


def package_hash_from_disk(
    root: str | os.PathLike[str] | None, content_id: str, files: Mapping[str, str]
) -> str:
    """Tính lại ``package_hash`` từ nội dung thật của các file được khai trong ``files``.

    Digest trong ``files`` chỉ dùng để biết danh sách file; hash luôn tính từ byte trên
    đĩa. Thiếu file, file là thư mục hoặc đường dẫn không an toàn đều ném ngoại lệ rõ ràng.
    """
    if not isinstance(files, Mapping):
        raise ManifestError("'files' phải là object JSON {đường dẫn: 'sha256:...'}")
    actual = collect_file_hashes(root, content_id, files.keys())
    return compute_package_hash(actual)


def package_hash_with_bytes(
    root: str | os.PathLike[str] | None,
    content_id: str,
    files: Mapping[str, str],
    relpath: str,
    data: bytes,
) -> str:
    """Tính ``package_hash`` với digest của ``relpath`` lấy từ ``data`` trong bộ nhớ.

    Dùng khi nơi gọi đã đọc một file (ví dụ video trước khi tải lên): hash phản ánh
    đúng byte sẽ dùng chứ không phải byte đang trên đĩa ở thời điểm khác. Các file
    còn lại vẫn đọc từ đĩa. ``relpath`` phải đã được khai trong ``files``.
    """
    if not isinstance(files, Mapping):
        raise ManifestError("'files' phải là object JSON {đường dẫn: 'sha256:...'}")
    key = _validate_relpath(relpath)
    if key not in files:
        raise ManifestError(f"file chưa được khai trong manifest: {key}")
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("data phải là bytes")
    actual = collect_file_hashes(
        root, content_id, (path for path in files if path != key)
    )
    actual[key] = "sha256:" + hashlib.sha256(bytes(data)).hexdigest()
    return compute_package_hash(actual)


def read_manifest(
    root: str | os.PathLike[str] | None, content_id: str
) -> dict[str, Any]:
    """Đọc và kiểm tra ``manifest.json`` của một gói; không kiểm tra file trên đĩa."""
    directory = _package_dir(root, content_id)
    path = directory / MANIFEST_NAME
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise MissingFileError(f"thiếu manifest của gói: {path}") from exc
    except UnicodeDecodeError as exc:
        # Không để ValueError thoát ra: publish_due chỉ chặn job khi nhận None từ current_hash_of.
        raise ManifestError(f"manifest không phải UTF-8 hợp lệ ({path}): {exc.reason}") from exc
    except OSError as exc:
        raise ManifestError(f"không đọc được manifest {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ManifestError(
            f"manifest không phải JSON hợp lệ ({path}): {exc.msg} tại dòng {exc.lineno}"
        ) from exc
    manifest = validate_manifest(data)
    if manifest["content_id"] != content_id:
        raise ManifestError(
            f"content_id trong manifest ({manifest['content_id']!r}) không khớp "
            f"thư mục ({content_id!r})"
        )
    return manifest


def _reject_symlink_path(package_dir: Path, relpath: str) -> None:
    """Từ chối nếu file hoặc thư mục cha nào trên ``relpath`` là symlink."""
    current = package_dir
    for part in PurePosixPath(relpath).parts:
        current = current / part
        if current.is_symlink():
            raise UnsafePathError(
                f"đường dẫn file đi qua symlink, từ chối: {relpath}"
            )


def read_declared_file(
    root: str | os.PathLike[str] | None,
    content_id: str,
    relpath: str,
    *,
    max_bytes: int | None = None,
) -> bytes:
    """Đọc byte của một file đã khai trong gói, qua kiểm tra đường dẫn an toàn.

    Từ chối symlink (kể cả thư mục cha) và mọi đường dẫn thoát khỏi gói bằng
    ``_safe_file``; chỉ nhận file thường. Vượt ``max_bytes`` (nếu có) thì ném
    ``FileTooLargeError`` trước khi đọc để không nạp file quá lớn vào bộ nhớ. Thông
    điệp lỗi chỉ chứa ``relpath`` tương đối, không chứa đường dẫn kho trên đĩa.
    """
    if max_bytes is not None and (
        isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 0
    ):
        raise ValueError("max_bytes phải là số nguyên >= 0 hoặc None")
    package_dir = _package_dir(root, content_id)
    path = _safe_file(package_dir, relpath)
    _reject_symlink_path(package_dir, relpath)
    try:
        status = path.stat()
    except FileNotFoundError as exc:
        raise MissingFileError(f"thiếu file trong gói: {relpath}") from exc
    except OSError as exc:
        raise MissingFileError(
            f"không đọc được file trong gói: {relpath} ({exc.strerror or 'lỗi hệ thống'})"
        ) from exc
    if not stat.S_ISREG(status.st_mode):
        raise MissingFileError(f"đường dẫn phải là file thường: {relpath}")
    if max_bytes is not None and status.st_size > max_bytes:
        raise FileTooLargeError(
            f"file {relpath} của gói {content_id} lớn {status.st_size} byte,"
            f" vượt giới hạn {max_bytes} byte"
        )
    try:
        with path.open("rb") as handle:
            return handle.read()
    except FileNotFoundError as exc:
        raise MissingFileError(f"thiếu file trong gói: {relpath}") from exc
    except OSError as exc:
        raise MissingFileError(
            f"không đọc được file trong gói: {relpath} ({exc.strerror or 'lỗi hệ thống'})"
        ) from exc


def write_manifest(
    root: str | os.PathLike[str] | None,
    content_id: str,
    manifest: Mapping[str, Any],
) -> Path:
    """Ghi ``manifest.json`` (atomic) và luôn tính lại ``package_hash`` từ ``files``."""
    if not isinstance(manifest, Mapping):
        raise ManifestError("manifest phải là object JSON")
    data = dict(manifest)
    files = data.get("files")
    if not isinstance(files, Mapping):
        raise ManifestError("'files' phải là object JSON {đường dẫn: 'sha256:...'}")
    # package_hash là dữ liệu dẫn xuất: nơi gọi không phải tự tính, và hash cũ bị bỏ qua.
    data["package_hash"] = compute_package_hash(files)
    data = validate_manifest(data)
    if data["content_id"] != content_id:
        raise ManifestError(
            f"content_id trong manifest ({data['content_id']!r}) không khớp "
            f"content_id truyền vào ({content_id!r})"
        )

    directory = _package_dir(root, content_id)
    if directory.is_symlink():
        raise ManifestError(f"thư mục gói là symlink, từ chối ghi manifest: {directory}")
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink():
        raise ManifestError(f"thư mục gói là symlink, từ chối ghi manifest: {directory}")
    try:
        # Thư mục gói dùng chung với Video Factory: group ghi + setgid cho mục mới.
        directory.chmod(SHARED_DIR_MODE)
    except OSError:
        # Thư mục đã tồn tại và không do user hiện tại sở hữu: để nguyên quyền.
        pass
    payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".manifest.", suffix=".tmp", dir=directory)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        # Gói dùng chung giữa Ops và Video Factory (khác user): manifest không phải bí mật.
        tmp.chmod(SHARED_FILE_MODE)
        os.replace(tmp, directory / MANIFEST_NAME)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return directory / MANIFEST_NAME


def list_packages(root: str | os.PathLike[str] | None = None) -> list[str]:
    """Liệt kê ``content_id`` đã có ``manifest.json`` trong kho gói, sắp xếp tăng dần."""
    directory = packages_root(root)
    try:
        entries = list(directory.iterdir())
    except FileNotFoundError:
        return []
    except NotADirectoryError as exc:
        raise PackageError(f"đường dẫn kho gói không phải thư mục: {directory}") from exc
    found = [
        entry.name
        for entry in entries
        if entry.is_dir()
        and _CONTENT_ID_RE.fullmatch(entry.name)
        and (entry / MANIFEST_NAME).is_file()
    ]
    return sorted(found)


def current_hash_of(
    content_id: str, root: str | os.PathLike[str] | None = None
) -> str | None:
    """Hash hiện tại của gói, tính lại từ file thật trên đĩa.

    Dùng trực tiếp làm callback cho ``ops_queue.publish_due``:
    ``publish_due(now, platform, package.current_hash_of)`` (kho lấy từ ``PACKAGES_ROOT``),
    hoặc truyền ``root`` khi cần chỉ định kho. Mọi lỗi gói (thiếu manifest/file, manifest
    sai, ``content_id`` sai, đường dẫn không an toàn) trả ``None`` thay vì ném ngoại lệ:
    ``publish_due`` coi ``None`` là lệch hash, đánh job ``failed`` và không gọi nền tảng.
    """
    base = packages_root(root)
    try:
        manifest = read_manifest(base, content_id)
        return package_hash_from_disk(base, content_id, manifest["files"])
    except PackageError:
        return None


@dataclass(frozen=True)
class RetentionPlan:
    """Kế hoạch xóa media của một gói đã gửi quá hạn giữ."""

    content_id: str
    sent_at: float
    expires_at: float
    delete: tuple[str, ...]
    keep: tuple[str, ...]


def plan_retention(
    manifest: Mapping[str, Any],
    *,
    sent_at: float | None,
    now: float,
    retention_days: int = DEFAULT_RETENTION_DAYS,
) -> RetentionPlan | None:
    """Hàm thuần túy: gói đã gửi quá ``retention_days`` ngày thì trả kế hoạch xóa media.

    ``delete`` gồm các file trong ``manifest['files']`` trừ ``manifest.json`` và
    ``report.json``; ``keep`` luôn là hai file đó. ``sent_at=None`` (chưa gửi) trả ``None``.
    So sánh đúng nghĩa "cũ hơn": đúng mốc ``retention_days`` ngày vẫn chưa hết hạn.
    Không đọc/ghi đĩa; nơi gọi tự quyết định thực thi kế hoạch.
    """
    data = validate_manifest(manifest)
    if (
        isinstance(retention_days, bool)
        or not isinstance(retention_days, int)
        or retention_days < 0
    ):
        raise ValueError("retention_days phải là số nguyên >= 0")
    if sent_at is None:
        return None
    try:
        sent = float(sent_at)
        current = float(now)
    except (TypeError, ValueError) as exc:
        raise ValueError("sent_at và now phải là số giây epoch") from exc
    if current <= sent:
        return None
    expires_at = sent + retention_days * SECONDS_PER_DAY
    if current <= expires_at:
        return None
    keep = tuple(sorted(RETAINED_ON_RETENTION))
    delete = tuple(
        sorted(path for path in data["files"] if path not in RETAINED_ON_RETENTION)
    )
    return RetentionPlan(
        content_id=data["content_id"],
        sent_at=sent,
        expires_at=expires_at,
        delete=delete,
        keep=keep,
    )
