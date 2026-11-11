"""Một hàm HTTP nhỏ, injectable, dùng chung cho mọi lời gọi mạng của gói ``content``.

Chỉ dùng thư viện chuẩn. Test truyền transport giả nên **không có lời gọi mạng nào**
trong bộ test. Chữ ký giống client Facebook/YouTube của service Ops::

    transport(method, url, headers, data, timeout) -> (status, body_bytes)

Không hàm nào ở đây ghi log, in hay đưa header vào thông điệp lỗi: key OpenRouter chỉ
nằm trong header ``Authorization`` và không bao giờ xuất hiện trong ``HttpError``.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any, Callable, Optional, Tuple

DEFAULT_TIMEOUT_SECONDS = 20.0
# Giới hạn thân phản hồi để một feed/API lạ không làm ngốn bộ nhớ. Ảnh Commons lớn hơn
# mức này bị từ chối; nơi gọi tự đặt giới hạn riêng khi tải tài nguyên.
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

# transport(method, url, headers, data, timeout) -> (http_status, body). Cho phép test
# không gọi mạng và kiểm chứng được key chỉ nằm trong header.
Transport = Callable[
    [str, str, Mapping[str, str], Optional[bytes], float], Tuple[int, bytes]
]


class HttpError(Exception):
    """Lời gọi HTTP thất bại (mạng, mã lỗi, thân quá lớn hoặc không đọc được)."""


def _display_url(url: str) -> str:
    """URL để báo lỗi, bỏ query để không vô tình in tham số nhạy cảm."""
    return url.split("?", 1)[0]


def _urllib_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    data: bytes | None,
    timeout: float,
) -> tuple[int, bytes]:
    """Gửi request bằng urllib; trả cả mã lỗi HTTP thay vì ném để nơi gọi phân loại."""
    request = urllib.request.Request(url, data=data, headers=dict(headers), method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise HttpError(
                    f"{method} {_display_url(url)} trả thân lớn hơn {MAX_RESPONSE_BYTES} byte"
                )
            return int(response.status), body
    except urllib.error.HTTPError as exc:
        with exc:
            return int(exc.code), exc.read(MAX_RESPONSE_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        # Không kèm ngoại lệ gốc: thông điệp của nó có thể chứa URL/header của request.
        reason = getattr(exc, "reason", None)
        detail = f": {reason}" if isinstance(reason, str) and reason else ""
        raise HttpError(f"{method} {_display_url(url)} lỗi mạng{detail}") from None


def default_transport() -> Transport:
    """Transport thật bằng urllib; test luôn truyền transport giả thay vì gọi hàm này."""
    return _urllib_transport


def fetch_bytes(
    transport: Transport,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    data: bytes | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int | None = MAX_RESPONSE_BYTES,
) -> bytes:
    """Gọi transport và trả thân phản hồi khi HTTP 2xx; ném ``HttpError`` cho mã khác."""
    if not callable(transport):
        raise ValueError("transport phải là hàm gọi được")
    if not isinstance(method, str) or not method.strip():
        raise ValueError("method không được rỗng")
    if not isinstance(url, str) or not url.strip():
        raise ValueError("url không được rỗng")
    if timeout <= 0:
        raise ValueError("timeout phải > 0")

    try:
        status, body = transport(
            method.strip().upper(), url, dict(headers or {}), data, float(timeout)
        )
    except HttpError:
        raise
    except Exception as exc:
        # Không kèm ngoại lệ gốc: transport giả/urllib có thể giữ header (chứa key) trong thông điệp.
        raise HttpError(
            f"lỗi mạng khi gọi {_display_url(url)}: {type(exc).__name__}"
        ) from None
    if not isinstance(status, int) or isinstance(status, bool):
        raise HttpError(f"transport trả mã HTTP không hợp lệ cho {_display_url(url)}")
    if not 200 <= status < 300:
        raise HttpError(f"{method.upper()} {_display_url(url)} trả HTTP {status}")
    if not isinstance(body, (bytes, bytearray)):
        raise HttpError(f"transport trả thân không phải bytes cho {_display_url(url)}")
    body = bytes(body)
    if max_bytes is not None and len(body) > max_bytes:
        raise HttpError(
            f"{_display_url(url)} trả {len(body)} byte, vượt giới hạn {max_bytes} byte"
        )
    return body


def fetch_text(
    transport: Transport,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int | None = MAX_RESPONSE_BYTES,
) -> str:
    """Tải văn bản UTF-8; lỗi giải mã được báo rõ thay vì trả chuỗi rác."""
    body = fetch_bytes(
        transport, "GET", url, headers=headers, timeout=timeout, max_bytes=max_bytes
    )
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HttpError(f"{_display_url(url)} không phải UTF-8 hợp lệ: {exc.reason}") from None


def fetch_json(
    transport: Transport,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int | None = MAX_RESPONSE_BYTES,
) -> Any:
    """Tải và giải mã JSON; lỗi JSON được báo rõ để nơi gọi không đoán dữ liệu."""
    text = fetch_text(
        transport, url, headers=headers, timeout=timeout, max_bytes=max_bytes
    )
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise HttpError(
            f"{_display_url(url)} trả JSON không hợp lệ: {exc.msg} tại dòng {exc.lineno}"
        ) from None
