"""Đường dẫn an toàn và ghi file nguyên tử cho các bước gói nội dung ở ``content``.

Cùng quy tắc với ``content.text_pipeline``: từ chối thư mục gói là symlink, từ chối file
đích là symlink hoặc trỏ ra ngoài thư mục gói. Chỉ dùng thư viện chuẩn, không đọc bí mật.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Iterable, Mapping

import package


def checked_package_dir(out_root: str | Path, content_id: str) -> Path:
    """Trả thư mục gói trong kho; từ chối symlink hoặc đường dẫn thoát khỏi kho."""
    root = package.packages_root(out_root).resolve()
    directory = root / content_id
    if directory.is_symlink():
        raise package.UnsafePathError(
            f"thư mục gói là symlink, từ chối: {directory}"
        )
    if directory.exists():
        if not directory.is_dir():
            raise package.UnsafePathError(
                f"đường dẫn gói không phải thư mục: {directory}"
            )
        resolved = directory.resolve()
        if resolved != root and root not in resolved.parents:
            raise package.UnsafePathError(
                f"thư mục gói thoát khỏi kho gói: {directory}"
            )
    return directory


def checked_subdir(directory: Path, name: str) -> Path:
    """Trả thư mục con (ví dụ ``captions``); từ chối symlink hoặc thoát khỏi gói."""
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise package.UnsafePathError(f"tên thư mục con không hợp lệ: {name!r}")
    path = directory / name
    if path.is_symlink():
        raise package.UnsafePathError(
            f"thư mục gói là symlink, từ chối ghi: {name}"
        )
    if path.exists() and not path.is_dir():
        raise package.UnsafePathError(f"đường dẫn không phải thư mục: {name}")
    base = directory.resolve()
    resolved = path.resolve()
    if resolved != base and base not in resolved.parents:
        raise package.UnsafePathError(f"thư mục thoát khỏi gói: {name}")
    return path


def checked_target(directory: Path, relpath: str) -> Path:
    """Trả đường dẫn file đích trong gói; từ chối symlink hoặc thoát khỏi gói."""
    package._validate_relpath(relpath)
    base = directory.resolve()
    path = directory / relpath
    if path.is_symlink():
        raise package.UnsafePathError(f"file gói là symlink, từ chối ghi: {relpath}")
    if path.exists() and not path.is_file():
        raise package.UnsafePathError(f"đường dẫn file gói không phải file: {relpath}")
    resolved = path.resolve()
    if resolved != base and base not in resolved.parents:
        raise package.UnsafePathError(f"file gói thoát khỏi thư mục gói: {relpath}")
    return path


def stage_bytes(path: Path, data: bytes) -> Path:
    """Ghi dữ liệu vào file tạm cùng thư mục; trả đường dẫn tạm chưa thay file đích."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        tmp.chmod(0o644)
        return tmp
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_files_atomically(files: Mapping[Path, bytes]) -> None:
    """Ghi nhiều file nguyên tử; lỗi giữa chừng thì khôi phục nội dung cũ."""
    previous: dict[Path, bytes | None] = {}
    staged: dict[Path, Path] = {}
    try:
        for path, data in files.items():
            previous[path] = path.read_bytes() if path.exists() else None
            staged[path] = stage_bytes(path, data)
        for path in files:
            os.replace(staged.pop(path), path)
    except BaseException:
        for path, old in previous.items():
            try:
                if old is None:
                    path.unlink(missing_ok=True)
                else:
                    tmp = stage_bytes(path, old)
                    os.replace(tmp, path)
            except OSError:
                pass
        for temp in staged.values():
            temp.unlink(missing_ok=True)
        raise


# Artifact của lượt giọng (worker Video Factory) không thuộc nội dung gói và không được
# vào ``manifest.files``/``package_hash``: chúng đổi mỗi lần chạy lại TTS.
VOICE_ARTIFACT_NAMES = frozenset(
    {"voice.request", "voice.done", "voice.failed", "voice.json"}
)
VOICE_DIR_NAME = "voice"
# T070 slice 2: kế hoạch cảnh chuẩn hóa (Ops ghi cùng composition) và nhận xét của Đạo
# diễn dựng cho bản dựng hiện tại. Cả hai là artifact của lượt dựng, không phải nội dung
# Giám đốc duyệt, nên không được làm đổi ``package_hash`` khi Đạo diễn chạy lại.
SCENE_PLAN_NAME = "scene_plan.json"
DIRECTOR_NAME = "director.json"
# Bản sao trước Đạo diễn dựng, ghi trong cùng lô với composition/plan/request mới để một
# lượt dựng lại lỗi có thể trả về đúng bản cũ. Cũng là artifact của lượt dựng.
PRE_DIRECTOR_COMPOSITION_NAME = "composition.pre-director.html"
PRE_DIRECTOR_SCENE_PLAN_NAME = "scene_plan.pre-director.json"
PRE_DIRECTOR_REQUEST_NAME = "render.request.pre-director"
PRE_DIRECTOR_BACKUP_NAMES = frozenset(
    {
        PRE_DIRECTOR_COMPOSITION_NAME,
        PRE_DIRECTOR_SCENE_PLAN_NAME,
        PRE_DIRECTOR_REQUEST_NAME,
    }
)
DIRECTOR_ARTIFACT_NAMES = frozenset({SCENE_PLAN_NAME, DIRECTOR_NAME}) | frozenset(
    PRE_DIRECTOR_BACKUP_NAMES
)
WORKER_ARTIFACT_NAMES = VOICE_ARTIFACT_NAMES | DIRECTOR_ARTIFACT_NAMES
# Khóa trong ``scene_plan.json`` ghim composition mà kế hoạch được dựng cùng (T070 slice 2);
# Đạo diễn chỉ áp beat khi digest còn khớp composition hiện tại.
COMPOSITION_DIGEST_KEY = "composition_sha256"


def composition_digest(html: str) -> str:
    """Digest ``sha256:`` trên byte UTF-8 của composition (cùng dạng digest kịch bản)."""
    if not isinstance(html, str):
        raise TypeError("composition phải là chuỗi")
    return "sha256:" + hashlib.sha256(html.encode("utf-8")).hexdigest()


def scan_package_relpaths(directory: Path) -> list[str]:
    """Liệt kê file thật trong gói, bỏ manifest, file tạm, artifact giọng/Đạo diễn.

    Bỏ mọi đường dẫn có thành phần bắt đầu bằng ``.`` (thư mục làm việc tạm như
    ``.voice-work-*``/``.render-work-*``) và các artifact của worker: ``voice.request``,
    ``voice.done``, ``voice.failed``, ``voice.json`` cùng cả thư mục ``voice/``,
    ``scene_plan.json``/``director.json`` và ba bản sao ``*.pre-director.*`` (T070 slice 2).
    Đây là artifact của worker, không phải nội dung Giám đốc duyệt, nên không được làm đổi
    ``package_hash``.
    """
    if directory.is_symlink():
        raise package.UnsafePathError(f"thư mục gói là symlink, từ chối: {directory}")
    if not directory.is_dir():
        raise package.MissingFileError(f"không có thư mục gói: {directory}")
    relpaths: list[str] = []
    for path in sorted(directory.rglob("*")):
        relpath = path.relative_to(directory).as_posix()
        if path.is_symlink():
            raise package.UnsafePathError(
                f"file/thư mục trong gói là symlink, từ chối: {relpath}"
            )
        if path.is_dir():
            continue
        if not path.is_file():
            raise package.UnsafePathError(
                f"mục trong gói không phải file thường: {relpath}"
            )
        if relpath == package.MANIFEST_NAME:
            continue
        if any(part.startswith(".") for part in relpath.split("/")):
            continue
        if relpath in WORKER_ARTIFACT_NAMES or relpath.startswith(VOICE_DIR_NAME + "/"):
            continue
        relpaths.append(relpath)
    return relpaths


def require_relpaths(directory: Path, names: Iterable[str]) -> dict[str, Path]:
    """Kiểm tra các file bắt buộc tồn tại, không symlink, và trả ``{relpath: path}``."""
    found: dict[str, Path] = {}
    for name in names:
        path = checked_target(directory, name)
        if not path.is_file():
            raise package.MissingFileError(f"thiếu file trong gói: {name}")
        found[name] = path
    return found
