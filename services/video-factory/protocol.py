#!/usr/bin/env python3
"""Giao thức file giữa Ops và Video Factory trong ``/packages/<id>/``.

Luồng giọng trước: Ops ghi ``voice.request``; worker tạo giọng từng câu vào ``voice/``,
ghi ``voice.json`` (thời lượng đo từ WAV) rồi ``voice.done`` hoặc ``voice.failed``. Ops
dùng thời lượng đó viết ``composition.html`` + ``render.request``. Worker Video
Factory lấy **một** yêu cầu mỗi lần, ghi ``video.mp4``, ``captions.srt``,
``report.json`` bằng tên tạm rồi ``os.replace``, cuối cùng ghi ``render.done`` hoặc
``render.failed``. Chỉ ``render.done`` mới là hoàn tất; file dở dang không bao giờ
được tính là xong.

Mọi thao tác ghi đều từ chối symlink và đường dẫn thoát khỏi thư mục gói. Chỉ dùng
thư viện chuẩn.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping

REQUEST_NAME = "render.request"
DONE_NAME = "render.done"
FAILED_NAME = "render.failed"
INPROGRESS_NAME = ".render.inprogress"
COMPOSITION_NAME = "composition.html"
SCRIPT_NAME = "script.yaml"
TIMING_NAME = "timing.json"
VIDEO_NAME = "video.mp4"
CAPTIONS_NAME = "captions.srt"
REPORT_NAME = "report.json"
VOICE_REQUEST_NAME = "voice.request"
VOICE_DONE_NAME = "voice.done"
VOICE_FAILED_NAME = "voice.failed"
VOICE_MANIFEST_NAME = "voice.json"
VOICE_DIR_NAME = "voice"
# Lượt tạo hình AI (image-factory, T045): chạy song song với lượt giọng nên có marker riêng.
IMAGE_REQUEST_NAME = "image.request"
IMAGE_DONE_NAME = "images.done"
IMAGE_FAILED_NAME = "images.failed"
IMAGE_MANIFEST_NAME = "images.json"
IMAGE_INPROGRESS_NAME = ".image.inprogress"
ASSETS_DIR_NAME = "assets"
MAX_IMAGES_PER_REQUEST = 24
MAX_IMAGE_PROMPT_CHARS = 600

CONTENT_ID_RE = re.compile(r"^[a-z][a-z0-9]*-[0-9]{1,9}$", re.ASCII)
SCENE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$", re.ASCII)
REQUEST_VERSION = 1


class ProtocolError(Exception):
    """Yêu cầu dựng sai hoặc đường dẫn không an toàn."""


class UnsafePathError(ProtocolError):
    """Đường dẫn là symlink hoặc thoát khỏi thư mục gói."""


def validate_content_id(content_id: str) -> str:
    if not isinstance(content_id, str) or not CONTENT_ID_RE.fullmatch(content_id):
        raise ProtocolError(
            f"content_id không hợp lệ: {content_id!r}; phải theo dạng <channel>-<số>, "
            "ví dụ 'vn-0001'"
        )
    return content_id


def package_dir(root: str | os.PathLike[str], content_id: str) -> Path:
    validate_content_id(content_id)
    base = Path(root)
    directory = base / content_id
    try:
        base_resolved = base.resolve()
        resolved = directory.resolve()
    except OSError as exc:
        raise UnsafePathError(f"không kiểm tra được thư mục gói: {exc}") from None
    if resolved != base_resolved and base_resolved not in resolved.parents:
        raise UnsafePathError(f"thư mục gói thoát khỏi kho gói: {content_id}")
    if directory.is_symlink():
        raise UnsafePathError(f"thư mục gói là symlink, từ chối: {content_id}")
    return directory


def safe_file(
    root: str | os.PathLike[str],
    content_id: str,
    name: str,
    *,
    must_exist: bool = False,
) -> Path:
    """Một file trực tiếp trong gói; từ chối ``..``, đường dẫn tuyệt đối và symlink."""
    if not isinstance(name, str) or not name or "/" in name or "\\" in name or "\x00" in name:
        raise UnsafePathError(f"tên file trong gói không hợp lệ: {name!r}")
    if name in {".", ".."}:
        raise UnsafePathError(f"tên file trong gói không hợp lệ: {name!r}")
    directory = package_dir(root, content_id)
    path = directory / name
    if path.is_symlink():
        raise UnsafePathError(f"file gói là symlink, từ chối: {name}")
    if path.exists() and not path.is_file():
        raise UnsafePathError(f"đường dẫn file gói không phải file: {name}")
    base = directory.resolve()
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise UnsafePathError(f"không kiểm tra được file {name!r}: {exc}") from None
    if resolved != base and base not in resolved.parents:
        raise UnsafePathError(f"file gói thoát khỏi thư mục gói: {name}")
    if must_exist and not path.is_file():
        raise ProtocolError(f"thiếu file bắt buộc trong gói: {name}")
    return path


def _allowed_existing_parent(path: Path) -> None:
    parent = path.parent
    if parent.is_symlink():
        raise UnsafePathError(f"thư mục đích là symlink, từ chối: {parent}")


def atomic_write_bytes(path: str | os.PathLike[str], data: bytes, *, mode: int = 0o644) -> Path:
    target = Path(path)
    if target.is_symlink():
        raise UnsafePathError(f"file đích là symlink, từ chối: {target.name}")
    _allowed_existing_parent(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        tmp.chmod(mode)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target


def atomic_write_text(path: str | os.PathLike[str], text: str) -> Path:
    return atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: str | os.PathLike[str], payload: Mapping[str, Any]) -> Path:
    body = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    return atomic_write_text(path, body)


def read_json(path: str | os.PathLike[str]) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ProtocolError(f"thiếu file: {Path(path).name}") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"không đọc được JSON {Path(path).name}: {exc}") from None


def acquire_inprogress(directory: Path, name: str = INPROGRESS_NAME) -> tuple[Path, bool]:
    """Tạo marker đang dựng; marker cũ nghĩa là lần chạy trước bị tắt giữa chừng.

    Mỗi loại worker có một marker riêng (``name``) và chỉ một tiến trình mỗi loại, nên marker
    cũ luôn là stale: xóa rồi làm lại. Trả ``(marker, resumed)``.
    """
    marker = directory / name
    resumed = marker.exists()
    if resumed:
        if marker.is_dir() and not marker.is_symlink():
            raise UnsafePathError("marker đang dựng là thư mục, từ chối")
        marker.unlink(missing_ok=True)
    atomic_write_text(marker, json.dumps({"pid": os.getpid()}, sort_keys=True) + "\n")
    return marker, resumed


def release_inprogress(marker: Path) -> None:
    try:
        marker.unlink(missing_ok=True)
    except OSError:
        pass


def _locked_directory(directory: Path):
    import contextlib
    import fcntl

    @contextlib.contextmanager
    def lock():
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)
    return lock()


def claim_inprogress(directory: Path, name: str, owner: str, stale_after_s: float) -> tuple[Path, bool] | None:
    """Claim một marker; serialize việc thu hồi để hai worker không cùng nhận lại."""
    import time

    marker = directory / name
    with _locked_directory(directory):
        resumed = False
        try:
            info = marker.lstat()
        except FileNotFoundError:
            pass
        else:
            if marker.is_symlink() or not marker.is_file():
                raise UnsafePathError("marker đang dựng không phải file thường, từ chối")
            try:
                current_owner = json.loads(marker.read_text(encoding="utf-8")).get("owner")
            except (OSError, UnicodeDecodeError, ValueError, AttributeError):
                current_owner = None
            if current_owner != owner and time.time() - info.st_mtime <= stale_after_s:
                return None
            marker.unlink()
            resumed = True
        try:
            fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o664)
        except FileExistsError:
            return None
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"owner": owner, "pid": os.getpid()}, handle)
        return marker, resumed


def _owns_inprogress_unlocked(marker: Path, owner: str) -> bool:
    try:
        return (not marker.is_symlink() and marker.is_file()
                and json.loads(marker.read_text(encoding="utf-8")).get("owner") == owner)
    except (OSError, UnicodeDecodeError, ValueError, AttributeError):
        return False


def owns_inprogress(marker: Path, owner: str) -> bool:
    try:
        with _locked_directory(marker.parent):
            return _owns_inprogress_unlocked(marker, owner)
    except OSError:
        return False


def touch_inprogress(marker: Path, owner: str) -> bool:
    try:
        with _locked_directory(marker.parent):
            if not _owns_inprogress_unlocked(marker, owner):
                return False
            os.utime(marker, None, follow_symlinks=False)
            return True
    except OSError:
        return False


def release_owned_inprogress(marker: Path, owner: str) -> None:
    """Chỉ nhả marker còn thuộc worker này; giữ nguyên API Video Factory."""
    try:
        with _locked_directory(marker.parent):
            if marker.is_symlink() or not marker.is_file():
                return
            if json.loads(marker.read_text(encoding="utf-8")).get("owner") == owner:
                marker.unlink(missing_ok=True)
    except (OSError, UnicodeDecodeError, ValueError, AttributeError):
        pass


def _mtime_ns(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _is_pending(directory: Path, request_name: str, done_name: str, failed_name: str) -> bool:
    request = directory / request_name
    if request.is_symlink() or not request.is_file():
        return False
    request_time = _mtime_ns(request)
    if request_time is None:
        return False
    for marker in (done_name, failed_name):
        marker_time = _mtime_ns(directory / marker)
        if marker_time is not None and request_time <= marker_time:
            return False
    return True


def request_is_pending(directory: Path) -> bool:
    """Có yêu cầu dựng mới chưa hoàn tất.

    ``render.done``/``render.failed`` chỉ thắng khi cũ hơn hoặc bằng ``render.request``;
    request mới hơn (Ops ghi sau khi sửa/preset) phải được dựng lại, nếu không marker
    cũ sẽ che mất yêu cầu mới.
    """
    return _is_pending(directory, REQUEST_NAME, DONE_NAME, FAILED_NAME)


def voice_request_is_pending(directory: Path) -> bool:
    """Có yêu cầu tạo giọng mới chưa hoàn tất (cùng quy tắc mtime với yêu cầu dựng)."""
    return _is_pending(directory, VOICE_REQUEST_NAME, VOICE_DONE_NAME, VOICE_FAILED_NAME)


def image_request_is_pending(directory: Path) -> bool:
    """Có yêu cầu tạo hình mới chưa hoàn tất (cùng quy tắc mtime với yêu cầu dựng)."""
    return _is_pending(directory, IMAGE_REQUEST_NAME, IMAGE_DONE_NAME, IMAGE_FAILED_NAME)


def list_image_packages(root: str | os.PathLike[str]) -> list[str]:
    """Các gói có yêu cầu tạo hình đang chờ, sắp xếp tăng dần; bỏ qua symlink."""
    return _list_pending(root, image_request_is_pending)


def list_request_packages(root: str | os.PathLike[str]) -> list[str]:
    """Các gói có yêu cầu dựng đang chờ, sắp xếp tăng dần; bỏ qua symlink."""
    return _list_pending(root, request_is_pending)


def list_voice_packages(root: str | os.PathLike[str]) -> list[str]:
    """Các gói có yêu cầu tạo giọng đang chờ, sắp xếp tăng dần; bỏ qua symlink."""
    return _list_pending(root, voice_request_is_pending)


def _list_pending(root: str | os.PathLike[str], is_pending: Callable[[Path], bool]) -> list[str]:
    base = Path(root)
    try:
        entries = list(base.iterdir())
    except FileNotFoundError:
        return []
    except NotADirectoryError:
        raise ProtocolError(f"kho gói không phải thư mục: {base}") from None
    found = []
    for entry in entries:
        if entry.is_symlink() or not entry.is_dir():
            continue
        if not CONTENT_ID_RE.fullmatch(entry.name):
            continue
        if is_pending(entry):
            found.append(entry.name)
    return sorted(found)


def read_request(root: str | os.PathLike[str], content_id: str) -> dict[str, Any]:
    directory = package_dir(root, content_id)
    path = safe_file(root, content_id, REQUEST_NAME, must_exist=True)
    payload = read_json(path)
    if not isinstance(payload, dict):
        raise ProtocolError("render.request phải là object JSON")
    version = payload.get("version")
    if version != REQUEST_VERSION:
        raise ProtocolError(f"render.request version phải bằng {REQUEST_VERSION}")
    if payload.get("content_id") not in (None, content_id):
        raise ProtocolError("content_id trong render.request không khớp thư mục gói")
    for key in ("composition", "script"):
        value = payload.get(key)
        if value is not None and not isinstance(value, str):
            raise ProtocolError(f"'{key}' trong render.request phải là chuỗi")
    if not directory.is_dir():
        raise ProtocolError(f"thư mục gói không tồn tại: {content_id}")
    return payload


def read_voice_request(root: str | os.PathLike[str], content_id: str) -> dict[str, Any]:
    """Đọc ``voice.request``: cùng version và kiểm tra ``content_id``/``script`` như yêu cầu dựng."""
    directory = package_dir(root, content_id)
    path = safe_file(root, content_id, VOICE_REQUEST_NAME, must_exist=True)
    payload = read_json(path)
    if not isinstance(payload, dict):
        raise ProtocolError("voice.request phải là object JSON")
    if payload.get("version") != REQUEST_VERSION:
        raise ProtocolError(f"voice.request version phải bằng {REQUEST_VERSION}")
    if payload.get("content_id") not in (None, content_id):
        raise ProtocolError("content_id trong voice.request không khớp thư mục gói")
    for key in ("script", "voice"):
        value = payload.get(key)
        if value is not None and not isinstance(value, str):
            raise ProtocolError(f"'{key}' trong voice.request phải là chuỗi")
    if not directory.is_dir():
        raise ProtocolError(f"thư mục gói không tồn tại: {content_id}")
    return payload


def read_image_request(root: str | os.PathLike[str], content_id: str) -> dict[str, Any]:
    """Đọc và kiểm chặt ``image.request``: danh sách ``images`` gồm ``scene_id``, ``prompt``, ``seed``.

    Trả payload với ``images`` đã chuẩn hóa. Tên file hình suy ra từ ``scene_id``
    (``assets/ai-<scene_id>.png``), nên Ops không chọn được đường dẫn ghi.
    """
    directory = package_dir(root, content_id)
    path = safe_file(root, content_id, IMAGE_REQUEST_NAME, must_exist=True)
    payload = read_json(path)
    if not isinstance(payload, dict):
        raise ProtocolError("image.request phải là object JSON")
    if payload.get("version") != REQUEST_VERSION:
        raise ProtocolError(f"image.request version phải bằng {REQUEST_VERSION}")
    if payload.get("content_id") not in (None, content_id):
        raise ProtocolError("content_id trong image.request không khớp thư mục gói")
    script_hash = payload.get("script_hash")
    if script_hash is not None and not isinstance(script_hash, str):
        raise ProtocolError("'script_hash' trong image.request phải là chuỗi")
    if "budget_seconds" in payload:
        budget = payload["budget_seconds"]
        if isinstance(budget, bool) or not isinstance(budget, int) or not 1 <= budget <= 3600:
            raise ProtocolError("budget_seconds phải là số nguyên 1..3600")
    images = payload.get("images")
    if not isinstance(images, list) or not images:
        raise ProtocolError("image.request phải có danh sách 'images' không rỗng")
    if len(images) > MAX_IMAGES_PER_REQUEST:
        raise ProtocolError(f"image.request có quá {MAX_IMAGES_PER_REQUEST} hình")
    clean: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in images:
        if not isinstance(item, dict):
            raise ProtocolError("mỗi hình trong image.request phải là object")
        scene_id, prompt, seed = item.get("scene_id"), item.get("prompt"), item.get("seed")
        if not isinstance(scene_id, str) or not SCENE_ID_RE.fullmatch(scene_id):
            raise ProtocolError(f"scene_id không hợp lệ: {scene_id!r}")
        if scene_id in seen:
            raise ProtocolError(f"scene_id bị lặp: {scene_id}")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ProtocolError(f"prompt của cảnh {scene_id} phải là chuỗi không rỗng")
        if len(prompt) > MAX_IMAGE_PROMPT_CHARS:
            raise ProtocolError(f"prompt của cảnh {scene_id} dài quá {MAX_IMAGE_PROMPT_CHARS} ký tự")
        if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**32:
            raise ProtocolError(f"seed của cảnh {scene_id} phải là số nguyên 0..2^32-1")
        seen.add(scene_id)
        clean.append({"scene_id": scene_id, "prompt": prompt.strip(), "seed": seed})
    if not directory.is_dir():
        raise ProtocolError(f"thư mục gói không tồn tại: {content_id}")
    return {**payload, "images": clean}


def image_asset_name(scene_id: str) -> str:
    """Tên file hình AI của một cảnh, tương đối với thư mục gói."""
    if not isinstance(scene_id, str) or not SCENE_ID_RE.fullmatch(scene_id):
        raise ProtocolError(f"scene_id không hợp lệ: {scene_id!r}")
    return f"{ASSETS_DIR_NAME}/ai-{scene_id}.png"
