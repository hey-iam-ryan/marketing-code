"""Kênh yêu cầu gửi lại duyệt giữa ``ops-mcp`` và Ops.

``ops-mcp`` không được ghi vào ``ops-data`` hay DB duyệt: nó chỉ ghi **một tệp yêu cầu
nhỏ** vào volume dùng chung, chứa đúng ``content_id`` đã kiểm dạng ``<channel>-<số>``.
Ops đọc yêu cầu mỗi nhịp, tự quyết định có gửi lại hay không, rồi ghi một tệp trả lời
ngắn. Không có nội dung tự do nào đi qua kênh này và không có đường nào để duyệt bài.

Tên tệp: ``<content_id>.<16 hex>.json``; tệp trả lời:
``<content_id>.<16 hex>.result.json``. Ghi bằng ``os.replace`` để Ops không bao giờ đọc
tệp dở dang. Chỉ thư viện chuẩn.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import secrets
import time
from dataclasses import dataclass

import package

MIN_INTERVAL_SECONDS = 120.0
REQUEST_MAX_AGE_SECONDS = 60.0
# Ops xử lý yêu cầu trong thread callback khoảng 1 giây, nhưng một lượt còn đọc
# getUpdates (timeout Bot API tới 15 giây) trước khi xử lý; chờ 30 giây là quá một
# nhịp cộng biên an toàn, và hết giờ vẫn trả "đang xử lý" thay vì báo thất bại.
REPLY_TIMEOUT_SECONDS = 30.0
REPLY_PENDING_TEXT = "Ops đang xử lý, kiểm tra lại sau ít giây."
POLL_INTERVAL_SECONDS = 0.05
EXPIRE_REASON_DIRECTOR_RESEND = "director_resend"
RESEND_DIR_ENV = "APPROVAL_RESEND_DIR"
MAX_REQUEST_BYTES = 4096
ORPHAN_REPLY_MAX_AGE_SECONDS = 300.0

_REQUEST_NAME_RE = re.compile(
    r"^(?P<content_id>[a-z][a-z0-9]{0,63}-[0-9]{1,9})\."
    r"(?P<request_id>[0-9a-f]{16})\.json$",
    re.ASCII,
)
_REPLY_NAME_RE = re.compile(
    r"^[a-z][a-z0-9]{0,63}-[0-9]{1,9}\.[0-9a-f]{16}\.result\.json$",
    re.ASCII,
)
_REQUEST_ID_BYTES = 8
MAX_REPLY_ERROR_CHARS = 500


class ResendChannelError(Exception):
    """Yêu cầu gửi lại không hợp lệ, hoặc Ops không trả lời."""


@dataclass(frozen=True)
class PendingRequest:
    """Một tệp yêu cầu đã thấy trên volume; ``request_id`` lấy từ tên tệp."""

    content_id: str
    request_id: str
    path: pathlib.Path


@dataclass(frozen=True)
class ResendReply:
    """Trả lời của Ops: ``ok`` kèm lỗi an toàn khi không gửi lại được.

    ``pending`` nghĩa là ops-mcp hết giờ chờ trước khi Ops trả lời; yêu cầu vẫn có
    thể đang được xử lý, nên Hermes báo "kiểm tra lại" chứ không báo thất bại.
    """

    ok: bool
    error: str | None = None
    pending: bool = False


def open_request(
    root: str | os.PathLike[str], content_id: object
) -> PendingRequest:
    """Ghi một tệp yêu cầu chỉ chứa ``content_id`` đã kiểm dạng và trả về nó.

    Không nhận câu chữ, đường dẫn hay mã lạ: ``content_id`` do Hermes truyền vào
    nhưng phải khớp ``package.validate_content_id`` và dạng tên tệp ở đây.
    """
    content_id = _validated(content_id)
    directory = pathlib.Path(root)
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ResendChannelError(
            "Không mở được thư mục yêu cầu gửi lại duyệt."
        ) from exc
    request_id = secrets.token_hex(_REQUEST_ID_BYTES)
    request = PendingRequest(
        content_id=content_id,
        request_id=request_id,
        path=directory / f"{content_id}.{request_id}.json",
    )
    _atomic_write(request.path, json.dumps({"content_id": content_id}))
    return request


def submit(
    root: str | os.PathLike[str],
    content_id: object,
    *,
    timeout: float = REPLY_TIMEOUT_SECONDS,
    clock=time.monotonic,
    sleep=time.sleep,
) -> ResendReply:
    """Ghi yêu cầu rồi chờ Ops trả lời trong ``timeout`` giây."""
    request = open_request(root, content_id)
    return wait_for_reply(
        root, request, timeout=timeout, clock=clock, sleep=sleep
    )


def pending_requests(root: str | os.PathLike[str]) -> tuple[PendingRequest, ...]:
    """Các tệp yêu cầu đúng dạng trong thư mục; bỏ qua mọi tệp khác.

    Tệp lớn hơn ``MAX_REQUEST_BYTES`` bị bỏ qua: yêu cầu hợp lệ chỉ chứa một khóa
    ``content_id``, nên tệp lớn là rác hoặc mối đe dọa, không phải yêu cầu.
    """
    directory = pathlib.Path(root)
    try:
        entries = list(os.scandir(directory))
    except FileNotFoundError:
        return ()
    except OSError:
        return ()
    requests: list[PendingRequest] = []
    for entry in entries:
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            if entry.stat(follow_symlinks=False).st_size > MAX_REQUEST_BYTES:
                continue
        except OSError:
            continue
        match = _REQUEST_NAME_RE.fullmatch(entry.name)
        if match is None:
            continue
        requests.append(
            PendingRequest(
                content_id=match.group("content_id"),
                request_id=match.group("request_id"),
                path=pathlib.Path(entry.path),
            )
        )
    return tuple(sorted(requests, key=lambda item: item.path.name))


def read_request(request: PendingRequest) -> str:
    """Đọc tệp yêu cầu; chỉ nhận đúng một khóa ``content_id`` khớp tên tệp."""
    try:
        with request.path.open("rb") as handle:
            chunk = handle.read(MAX_REQUEST_BYTES + 1)
    except OSError as exc:
        raise ResendChannelError(
            "Không đọc được yêu cầu gửi lại duyệt."
        ) from exc
    if len(chunk) > MAX_REQUEST_BYTES:
        raise ResendChannelError("Yêu cầu gửi lại duyệt quá lớn.")
    try:
        raw = chunk.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ResendChannelError(
            "Yêu cầu gửi lại duyệt không hợp lệ."
        ) from exc
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise ResendChannelError(
            "Yêu cầu gửi lại duyệt không hợp lệ."
        ) from exc
    if (
        not isinstance(payload, dict)
        or set(payload) != {"content_id"}
        or payload.get("content_id") != request.content_id
    ):
        raise ResendChannelError("Yêu cầu gửi lại duyệt không hợp lệ.")
    return request.content_id


def discard_request(request: PendingRequest) -> None:
    """Bỏ tệp yêu cầu trước khi xử lý để nhịp sau không xử lý lại."""
    try:
        request.path.unlink(missing_ok=True)
    except OSError:
        pass


def reply_path(
    root: str | os.PathLike[str], request: PendingRequest
) -> pathlib.Path:
    return pathlib.Path(root) / (
        f"{request.content_id}.{request.request_id}.result.json"
    )


def write_reply(
    root: str | os.PathLike[str],
    request: PendingRequest,
    *,
    ok: bool,
    error: str | None = None,
) -> None:
    """Ghi câu trả lời ngắn cho ``ops-mcp``; lỗi luôn là chữ do Ops viết."""
    payload: dict[str, object] = {"ok": bool(ok)}
    if not ok:
        text = " ".join(str(error or "").split())
        payload["error"] = text[:MAX_REPLY_ERROR_CHARS] or "Không gửi lại được."
    _atomic_write(reply_path(root, request), json.dumps(payload, ensure_ascii=False))


def wait_for_reply(
    root: str | os.PathLike[str],
    request: PendingRequest,
    *,
    timeout: float = REPLY_TIMEOUT_SECONDS,
    clock=time.monotonic,
    sleep=time.sleep,
) -> ResendReply:
    """Chờ Ops trả lời; hết giờ thì trả trạng thái "đang xử lý".

    Không bao giờ trả ``ok`` khi chưa có câu trả lời của Ops, nên Hermes không thể
    báo Giám đốc rằng đã gửi lại khi Ops không chạy. Hết giờ **không** xóa tệp yêu
    cầu: Ops có thể vẫn đọc và xử lý nó sau đó; Hermes chỉ báo kiểm tra lại.
    """
    deadline = clock() + max(0.0, float(timeout))
    result = reply_path(root, request)
    while True:
        if result.exists():
            try:
                return _read_reply(result)
            finally:
                _unlink(result)
        if clock() >= deadline:
            break
        sleep(POLL_INTERVAL_SECONDS)
    return ResendReply(ok=False, error=REPLY_PENDING_TEXT, pending=True)


def cleanup_orphan_replies(
    root: str | os.PathLike[str],
    *,
    now: float | None = None,
    max_age: float = ORPHAN_REPLY_MAX_AGE_SECONDS,
) -> int:
    """Xóa tệp ``.result.json`` mồ côi cũ hơn ``max_age``; trả số tệp đã xóa.

    Tệp trả lời thường được ops-mcp đọc rồi xóa ngay; tệp còn lại nghĩa là tiến
    trình đó đã chết. Chỉ xóa tệp đúng dạng trong thư mục yêu cầu, không đụng tệp
    yêu cầu hay rác khác.
    """
    directory = pathlib.Path(root)
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return 0
    reference = time.time() if now is None else float(now)
    removed = 0
    for entry in entries:
        if _REPLY_NAME_RE.fullmatch(entry.name) is None:
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            age = reference - float(entry.stat(follow_symlinks=False).st_mtime)
        except OSError:
            continue
        if age <= max_age:
            continue
        try:
            os.unlink(entry.path)
        except OSError:
            continue
        removed += 1
    return removed


def is_stale(request: PendingRequest, now: float | None = None) -> bool:
    """Tệp yêu cầu cũ hơn ``REQUEST_MAX_AGE_SECONDS`` (hoặc đã biến mất).

    Mặc định so với giờ thật của máy, vì mốc ``now`` của Ops trong test có thể là
    thời điểm giả; tham số ``now`` chỉ dùng khi nơi gọi muốn kiểm tra tường minh.
    """
    try:
        modified = request.path.stat().st_mtime
    except OSError:
        return True
    reference = time.time() if now is None else float(now)
    return reference - float(modified) > REQUEST_MAX_AGE_SECONDS


def _validated(content_id: object) -> str:
    if not isinstance(content_id, str):
        raise package.InvalidContentIdError(
            "content_id không đúng định dạng vn-NNNN"
        )
    try:
        value = package.validate_content_id(content_id)
    except package.InvalidContentIdError:
        raise
    if _REQUEST_NAME_RE.fullmatch(f"{value}.0123456789abcdef.json") is None:
        raise package.InvalidContentIdError(
            "content_id quá dài; phải theo dạng <channel>-<số>"
        )
    return value


def _read_reply(path: pathlib.Path) -> ResendReply:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ResendChannelError(
            "Ops trả lời yêu cầu gửi lại không hợp lệ."
        ) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("ok"), bool):
        raise ResendChannelError(
            "Ops trả lời yêu cầu gửi lại không hợp lệ."
        )
    ok = bool(payload["ok"])
    if ok:
        return ResendReply(ok=True)
    error = payload.get("error")
    if not isinstance(error, str) or not error.strip():
        error = "Không gửi lại được yêu cầu duyệt."
    return ResendReply(ok=False, error=error[:MAX_REPLY_ERROR_CHARS])


def _atomic_write(path: pathlib.Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    except BaseException:
        _unlink(temporary)
        raise


def _unlink(path: pathlib.Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
