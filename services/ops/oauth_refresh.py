"""Đổi refresh token OAuth của Google thành access token ngắn hạn (dùng chung Analyst + Publisher).

Chỉ dùng thư viện chuẩn. Mô-đun **không** đọc tệp key hay biến môi trường và không tự
quyết định endpoint: nơi gọi truyền ``refresh_token``/``client_id``/``client_secret``,
transport (mặc định ``default_transport()`` dùng urllib), token URI và timeout.

Không in token, client secret hay thân phản hồi: thông điệp lỗi chỉ nêu mã HTTP hoặc
tên kiểu ngoại lệ, và ngoại lệ gốc không được nối vào ``__cause__``/``__context__``.

Phân loại lỗi:

- ``OAuthRefreshTransientError``: mạng, HTTP 408/429/5xx — gọi lại sau (job thử lại).
- ``OAuthRefreshError``: HTTP 400/401 (``invalid_grant``: phải cấp lại quyền), 4xx khác và
  phản hồi không dùng được — dừng, người vận hành phải sửa cấu hình/quyền.

``RefreshedToken.expires_in`` là số giây Google báo token còn sống (thường 3600);
``None`` khi phản hồi không có, và nơi gọi phải coi như **không cache được**.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Optional

DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

# transport(method, url, headers, body, timeout) -> (status, headers, body).
Transport = Callable[
    [str, str, Mapping[str, str], Optional[bytes], float],
    tuple[int, Mapping[str, str], bytes],
]


class OAuthRefreshError(Exception):
    """Lỗi hẳn khi đổi refresh token; thông điệp không chứa bí mật."""


class OAuthRefreshTransientError(OAuthRefreshError):
    """Lỗi tạm thời (mạng, HTTP 408/429/5xx): gọi lại sau sẽ có thể thành công."""


@dataclass(frozen=True)
class RefreshedToken:
    """Access token mới và tuổi thọ Google báo; không chứa bí mật trong ``repr``."""

    access_token: str
    expires_in: float | None = None

    def __repr__(self) -> str:
        return f"RefreshedToken(expires_in={self.expires_in!r})"

    __str__ = __repr__


def _urllib_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: Optional[bytes],
    timeout: float,
) -> tuple[int, Mapping[str, str], bytes]:
    """Gửi request bằng urllib; trả cả mã lỗi HTTP thay vì ném để phân loại."""
    request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), dict(response.headers), response.read(
                MAX_RESPONSE_BYTES + 1
            )
    except urllib.error.HTTPError as exc:
        with exc:
            return int(exc.code), dict(exc.headers or {}), exc.read(MAX_RESPONSE_BYTES + 1)


def default_transport() -> Transport:
    """Transport thật (urllib) cho nơi gọi không tiêm transport trong test."""
    return _urllib_transport


def refresh_access_token(
    refresh_token: str,
    client_id: str,
    client_secret: str,
    *,
    transport: Transport | None = None,
    token_uri: str = DEFAULT_TOKEN_URI,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> RefreshedToken:
    """Đổi refresh token thành access token; lỗi đã phân loại, không lộ bí mật.

    Chỉ đọc **giá trị** do nơi gọi truyền vào (không đọc env), gửi form
    ``grant_type=refresh_token`` và trả ``access_token`` + ``expires_in`` (nếu có).
    """
    for name, value in (
        ("refresh_token", refresh_token),
        ("client_id", client_id),
        ("client_secret", client_secret),
    ):
        if not isinstance(value, str) or not value.strip():
            raise OAuthRefreshError(f"refresh token: thiếu {name}")

    body = urllib.parse.urlencode(
        {
            "client_id": client_id.strip(),
            "client_secret": client_secret.strip(),
            "refresh_token": refresh_token.strip(),
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    }
    send = transport if transport is not None else _urllib_transport

    status: int = 0
    raw: bytes = b""
    failure = ""
    try:
        status, _headers, raw = send("POST", token_uri, headers, body, timeout)
    except Exception as exc:
        # Không nối ngoại lệ gốc: transport có thể giữ header/thân chứa secret.
        failure = f"refresh token: lỗi mạng ({type(exc).__name__})"
    if failure:
        raise OAuthRefreshTransientError(failure) from None

    if isinstance(status, bool) or not isinstance(status, int):
        # Transport lạ trả None/str/bool: giữ hợp đồng lỗi đã phân loại thay vì TypeError.
        raise OAuthRefreshError('refresh token: mã HTTP không hợp lệ')
    if status in (400, 401):
        # invalid_grant: refresh token bị thu hồi/hết hạn hoặc sai client.
        raise OAuthRefreshError(f"refresh token: HTTP {status}; cần cấp lại quyền")
    if status in (408, 429) or status >= 500:
        raise OAuthRefreshTransientError(
            f"refresh token: HTTP {status}; thử lại sau"
        )
    if status != 200:
        raise OAuthRefreshError(f"refresh token: HTTP {status}; cần cấp lại quyền")

    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_RESPONSE_BYTES:
        raise OAuthRefreshError("refresh token: phản hồi không hợp lệ")
    try:
        data = json.loads(bytes(raw).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise OAuthRefreshError("refresh token: phản hồi không phải JSON hợp lệ") from None
    if not isinstance(data, Mapping):
        raise OAuthRefreshError("refresh token: phản hồi không phải object JSON")
    token = data.get("access_token")
    if not isinstance(token, str) or not token.strip():
        raise OAuthRefreshError("refresh token: phản hồi thiếu access_token")
    return RefreshedToken(access_token=token.strip(), expires_in=_expires_in(data))


def _expires_in(data: Mapping[str, object]) -> float | None:
    """Số giây còn sống của token; ``None`` khi thiếu hoặc không dùng được."""
    value = data.get("expires_in")
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    if isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
        return number if number > 0 else None
    return None
