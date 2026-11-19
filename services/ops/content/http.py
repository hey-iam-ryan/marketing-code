"""Một hàm HTTP nhỏ, injectable, dùng chung cho mọi lời gọi mạng của gói ``content``.

Chỉ dùng thư viện chuẩn. Test truyền transport giả nên **không có lời gọi mạng nào**
trong bộ test. Chữ ký::

    transport(method, url, headers, data, timeout, max_bytes) -> (status, body_bytes)

``max_bytes`` được truyền xuống transport để giới hạn thân phản hồi tại nguồn: API văn bản
mặc định 2 MB, còn ``assets-fetch`` truyền 25 MB. **Không tự động theo redirect**: transport
thật dùng ``NoRedirectHandler`` nên mọi 3xx được trả về và ``fetch_bytes`` coi là lỗi; nhờ
vậy không có chuyện chuyển ``Authorization`` sang host khác. OpenRouter cũng không được
theo redirect (client kiểm tra đúng HTTP 200).

Không hàm nào ở đây ghi log, in hay đưa header vào thông điệp lỗi: key OpenRouter chỉ
nằm trong header ``Authorization`` và không bao giờ xuất hiện trong ``HttpError``.

``fetch_*`` nhận thêm ``deadline`` (giây, tính từ lúc gọi) là hạn cứng cho cả lời gọi:
transport thật đọc thân theo khối và bỏ dở khi quá hạn, nên phản hồi nhỏ giọt không thể
vượt ngân sách thời gian của nơi gọi (ví dụ một lượt lấy trend).
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any, Callable, Optional, Tuple

DEFAULT_TIMEOUT_SECONDS = 20.0
# Giới hạn thân phản hồi để một feed/API lạ không làm ngốn bộ nhớ.
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
# Đọc theo khối để kiểm tra hạn giữa các lần đọc; một khối 64 KiB đủ lớn để không chậm.
READ_CHUNK_BYTES = 64 * 1024
_clock = time.monotonic
_DEADLINE: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "content_http_deadline", default=None
)
# User-Agent mô tả ứng dụng, không có thông tin cá nhân; Wikimedia yêu cầu header này.
USER_AGENT = "marketing-code-content/1.0 (story sourcing)"
WIKIMEDIA_MIN_INTERVAL_SECONDS = 6.5
WIKIMEDIA_RETRY_DELAYS_SECONDS = (20.0, 60.0)

# transport(method, url, headers, data, timeout, max_bytes) -> (http_status, body).
Transport = Callable[
    [str, str, Mapping[str, str], Optional[bytes], float, int], Tuple[int, bytes]
]


class HttpError(Exception):
    """Lời gọi HTTP thất bại (mạng, mã lỗi, thân quá lớn hoặc không đọc được)."""


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Không theo redirect: trả None để urllib ném ``HTTPError`` mang mã 3xx."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


_OPENER = urllib.request.build_opener(NoRedirectHandler)


def _display_url(url: str) -> str:
    """URL để báo lỗi, bỏ query để không vô tình in tham số nhạy cảm."""
    return url.split("?", 1)[0]


@contextlib.contextmanager
def deadline_scope(seconds: float | None):
    """Đặt hạn cứng (giây, tính từ bây giờ) cho các lượt đọc của transport thật trong khối.

    ``None`` không đặt hạn. Dùng cho lời gọi transport không đi qua ``fetch_bytes``
    (ví dụ đổi OAuth token) vẫn phải chịu chung ngân sách thời gian.
    """
    absolute = None if seconds is None else _clock() + float(seconds)
    token = _DEADLINE.set(absolute)
    try:
        yield
    finally:
        _DEADLINE.reset(token)


def _read_body(url: str, response: Any, max_bytes: int, deadline: float | None) -> bytes:
    """Đọc thân theo khối; quá hạn tuyệt đối thì dừng ngay thay vì chờ hết phản hồi."""
    read = getattr(response, "read1", None) or response.read
    chunks: list[bytes] = []
    total = 0
    while total <= max_bytes:
        if deadline is not None and _clock() >= deadline:
            raise HttpError(f"{_display_url(url)}: hết thời gian đọc phản hồi")
        chunk = read(min(READ_CHUNK_BYTES, max_bytes + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


def _urllib_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    data: bytes | None,
    timeout: float,
    max_bytes: int,
) -> tuple[int, bytes]:
    """Gửi request bằng urllib; trả cả mã lỗi HTTP thay vì ném để nơi gọi phân loại."""
    deadline = _DEADLINE.get()
    request = urllib.request.Request(url, data=data, headers=dict(headers), method=method)
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            body = _read_body(url, response, max_bytes, deadline)
            if len(body) > max_bytes:
                raise HttpError(
                    f"{method} {_display_url(url)} trả thân lớn hơn {max_bytes} byte"
                )
            return int(response.status), body
    except urllib.error.HTTPError as exc:
        with exc:
            return int(exc.code), _read_body(url, exc, max_bytes, deadline)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        # Không kèm ngoại lệ gốc: thông điệp của nó có thể chứa URL/header của request.
        reason = getattr(exc, "reason", None)
        detail = f": {reason}" if isinstance(reason, str) and reason else ""
        raise HttpError(f"{method} {_display_url(url)} lỗi mạng{detail}") from None


def default_transport() -> Transport:
    """Transport thật bằng urllib; test luôn truyền transport giả thay vì gọi hàm này."""
    return _urllib_transport


def wikimedia_throttled(
    transport: Transport,
    *,
    min_interval: float = WIKIMEDIA_MIN_INTERVAL_SECONDS,
    retry_delays: tuple[float, ...] = WIKIMEDIA_RETRY_DELAYS_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Transport:
    """Giãn nhịp và thử lại 429 cho Wikimedia API trong một lượt chạy."""
    last_sent: float | None = None

    def wrapped(method, url, headers, data, timeout, max_bytes):
        nonlocal last_sent
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower()
        is_api = host == "api.wikimedia.org" or (
            host.endswith((".wikipedia.org", ".wikimedia.org"))
            and parsed.path == "/w/api.php"
        )
        if not is_api:
            return transport(method, url, headers, data, timeout, max_bytes)

        for attempt in range(len(retry_delays) + 1):
            if last_sent is not None:
                remaining = min_interval - (clock() - last_sent)
                if remaining > 0:
                    sleep(remaining)
            last_sent = clock()
            result = transport(method, url, headers, data, timeout, max_bytes)
            if result[0] != 429 or attempt == len(retry_delays):
                return result
            sleep(retry_delays[attempt])

    return wrapped


def gdelt_throttled(
    transport: Transport,
    *,
    min_interval: float = 5.5,
    retry_delay: float = 10.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Transport:
    """Giãn nhịp GDELT; thử lại một lần khi bị giới hạn (HTTP 429 hoặc 200 trả văn bản)."""
    last_sent: float | None = None

    def wrapped(method, url, headers, data, timeout, max_bytes):
        nonlocal last_sent
        if (urllib.parse.urlsplit(url).hostname or "").lower() != "api.gdeltproject.org":
            return transport(method, url, headers, data, timeout, max_bytes)
        for attempt in range(2):
            if last_sent is not None:
                remaining = min_interval - (clock() - last_sent)
                if remaining > 0:
                    sleep(remaining)
            last_sent = clock()
            result = transport(method, url, headers, data, timeout, max_bytes)
            status, body = result
            limited = status == 429 or (
                status == 200 and isinstance(body, (bytes, bytearray))
                and not body.lstrip().startswith(b"{")
            )
            if not limited or attempt:
                return result
            sleep(retry_delay)
        return result

    return wrapped


def fetch_bytes(
    transport: Transport,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    data: bytes | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int | None = MAX_RESPONSE_BYTES,
    deadline: float | None = None,
) -> bytes:
    """Gọi transport và trả thân phản hồi khi HTTP 2xx; ném ``HttpError`` cho mã khác.

    ``max_bytes`` được chuyển tiếp xuống transport; ``None`` dùng mức mặc định 2 MB.
    ``deadline`` (giây, tính từ lúc gọi) là hạn cứng cho cả lời gọi: transport thật dừng
    đọc khi quá hạn. Không theo redirect: 3xx bị coi là lỗi.
    """
    if not callable(transport):
        raise ValueError("transport phải là hàm gọi được")
    if not isinstance(method, str) or not method.strip():
        raise ValueError("method không được rỗng")
    if not isinstance(url, str) or not url.strip():
        raise ValueError("url không được rỗng")
    if timeout <= 0:
        raise ValueError("timeout phải > 0")
    if max_bytes is None:
        effective_max = MAX_RESPONSE_BYTES
    elif isinstance(max_bytes, int) and not isinstance(max_bytes, bool) and max_bytes > 0:
        effective_max = max_bytes
    else:
        raise ValueError("max_bytes phải là số nguyên > 0")
    if deadline is not None:
        if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
            raise ValueError("deadline phải là số giây > 0")
        if not math.isfinite(float(deadline)) or float(deadline) <= 0:
            raise ValueError("deadline phải là số giây > 0")
        scope = deadline_scope(float(deadline))
    else:
        scope = contextlib.nullcontext()

    try:
        with scope:
            status, body = transport(
                method.strip().upper(),
                url,
                dict(headers or {}),
                data,
                float(timeout),
                effective_max,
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
    if len(body) > effective_max:
        raise HttpError(
            f"{_display_url(url)} trả {len(body)} byte, vượt giới hạn {effective_max} byte"
        )
    return body


def fetch_text(
    transport: Transport,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int | None = MAX_RESPONSE_BYTES,
    deadline: float | None = None,
) -> str:
    """Tải văn bản UTF-8; lỗi giải mã được báo rõ thay vì trả chuỗi rác."""
    body = fetch_bytes(
        transport,
        "GET",
        url,
        headers=headers,
        timeout=timeout,
        max_bytes=max_bytes,
        deadline=deadline,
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
    deadline: float | None = None,
) -> Any:
    """Tải và giải mã JSON; lỗi JSON được báo rõ để nơi gọi không đoán dữ liệu."""
    text = fetch_text(
        transport,
        url,
        headers=headers,
        timeout=timeout,
        max_bytes=max_bytes,
        deadline=deadline,
    )
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise HttpError(
            f"{_display_url(url)} trả JSON không hợp lệ: {exc.msg} tại dòng {exc.lineno}"
        ) from None
