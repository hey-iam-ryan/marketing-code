"""Client đăng Telegram Channel cho Publisher (T016).

Chỉ dùng thư viện chuẩn. Mô-đun này **không** đọc tệp key hay biến môi trường: nơi gọi
truyền bot token và chat_id vào (Phase 3 lấy từ ``ops.env`` ngoài repo, quyền 600).
Token không được giữ trong ``repr``/``str`` và được thay bằng ``<bot-token>`` trong mọi
thông điệp lỗi để không lộ ra log.

Telegram **không** có API tra cứu bài theo khóa chống trùng. Vì vậy ``find_by_key`` trả
``None`` trừ khi nơi gọi truyền một hàm tra cứu riêng; xem mục giới hạn trong README.
Chỉ đăng chữ ở v1; media chưa hỗ trợ.

Tham chiếu: ``docs/design-phong-marketing-ai.md`` mục 7 (Telegram Channel: bot Hermes
đăng trực tiếp) và mục 9 Phase 3.

Ví dụ::

    channel = TelegramChannel(
        bot_token=token,
        chat_id="@kenh_thu_nghiem",
        load_text=lambda content_id: store.read(content_id)["text"],
    )
    queue.publish_due(time.time(), channel, current_hash_of)
"""
from __future__ import annotations

import json
import secrets
import socket
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping

from ops_queue import PermanentError, TransientError

DEFAULT_API_BASE = "https://api.telegram.org"
DEFAULT_TIMEOUT_SECONDS = 15.0
MAX_TEXT_LENGTH = 4096
MAX_MEDIA_CAPTION_LENGTH = 1024

# transport(url, data, timeout) -> (http_status, body). Cho phép test không gọi mạng.
Transport = Callable[[str, bytes, float], tuple[int, bytes]]


def _multipart_content_type(data: bytes) -> str | None:
    """Content-Type cho body multipart do ``_encode_multipart`` tạo; ``None`` nếu JSON."""
    if not data.startswith(b"--"):
        return None
    first_line = data.split(b"\r\n", 1)[0]
    boundary = first_line[2:]
    if not boundary or b"\r" in boundary or b"\n" in boundary:
        return None
    return "multipart/form-data; boundary=" + boundary.decode("ascii", "replace")


def _urllib_transport(url: str, data: bytes, timeout: float) -> tuple[int, bytes]:
    """Gửi POST bằng urllib; trả cả mã lỗi HTTP thay vì ném để phân loại.

    Body JSON dùng ``application/json``; body multipart (bắt đầu bằng ``--``) tự khai
    boundary của nó trong Content-Type.
    """
    content_type = _multipart_content_type(data) or "application/json"
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": content_type},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        with exc:
            return int(exc.code), exc.read()


def _redact(message: str, bot_token: str) -> str:
    """Thay token bằng nhãn cố định trong mọi thông điệp lỗi."""
    return message.replace(bot_token, "<bot-token>")


def utf16_length(text: str) -> int:
    """Độ dài theo đơn vị mã UTF-16 — đơn vị Telegram dùng cho giới hạn 4096."""
    if not isinstance(text, str):
        raise TypeError("text phải là chuỗi")
    return len(text.encode("utf-16-le")) // 2


def truncate_utf16(text: str, limit: int) -> str:
    """Cắt ``text`` còn tối đa ``limit`` đơn vị UTF-16, thêm dấu ``…`` khi bị cắt.

    Không tách đôi cặp surrogate: ký tự ngoài BMP (emoji) tính 2 đơn vị và được giữ
    nguyên hoặc bỏ cả ký tự.
    """
    if not isinstance(text, str):
        raise TypeError("text phải là chuỗi")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError("limit phải là số nguyên >= 0")
    if utf16_length(text) <= limit:
        return text
    marker = "…"
    budget = limit - utf16_length(marker)
    if budget < 0:
        return ""
    kept: list[str] = []
    used = 0
    for char in text:
        width = 2 if ord(char) > 0xFFFF else 1
        if used + width > budget:
            break
        kept.append(char)
        used += width
    return "".join(kept) + marker


def _response_error(
    method: str, status: int, raw: bytes, bot_token: str
) -> None:
    """Phân loại mã HTTP/phản hồi Bot API thành ``TransientError``/``PermanentError``."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        data = None
    description = data.get("description") if isinstance(data, dict) else None
    detail = f" - {description}" if isinstance(description, str) and description else ""

    if status == 429:
        retry_after = None
        if isinstance(data, dict):
            parameters = data.get("parameters")
            if isinstance(parameters, dict):
                retry_after = parameters.get("retry_after")
        wait = ""
        wait_value: float | None = None
        if isinstance(retry_after, int) and not isinstance(retry_after, bool):
            wait_value = float(retry_after)
            wait = f", thử lại sau {retry_after}s"
        raise TransientError(
            _redact(f"{method}: HTTP 429{wait}{detail}", bot_token),
            retry_after=wait_value,
        )
    if 500 <= status < 600:
        raise TransientError(_redact(f"{method}: HTTP {status}{detail}", bot_token))
    if not 200 <= status < 300:
        raise PermanentError(_redact(f"{method}: HTTP {status}{detail}", bot_token))
    if not isinstance(data, dict) or not data.get("ok"):
        raise PermanentError(_redact(f"{method}: phản hồi không ok{detail}", bot_token))


def _post_bot_api(
    api_base: str,
    bot_token: str,
    method: str,
    params: Mapping[str, object],
    timeout: float,
    transport: Transport,
) -> dict:
    """Gọi một phương thức Bot API; phân loại lỗi và không để lộ token."""
    url = f"{api_base.rstrip('/')}/bot{bot_token}/{method}"
    body = json.dumps(params, ensure_ascii=False).encode("utf-8")

    try:
        status, raw = transport(url, body, timeout)
    except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError, OSError) as exc:
        raise TransientError(
            _redact(f"{method}: lỗi mạng ({type(exc).__name__})", bot_token)
        ) from exc

    _response_error(method, status, raw, bot_token)
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise PermanentError(_redact(f"{method}: phản hồi không phải JSON", bot_token)) from None


def _form_value(value: object) -> bytes:
    if isinstance(value, bool):
        return b"true" if value else b"false"
    return str(value).encode("utf-8")


def _encode_multipart(
    fields: Mapping[str, object],
    files: Mapping[str, tuple[str, bytes, str]],
) -> bytes:
    """Dựng body multipart/form-data với boundary ngẫu nhiên.

    ``files`` ánh xạ tên field → ``(tên file, byte, content type)``; tên file được lấy
    từ nơi gọi (chỉ basename) và không bao giờ chứa đường dẫn kho.
    """
    boundary = "----marketing-ops-" + secrets.token_hex(16)
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8")
        )
        chunks.append(_form_value(value))
        chunks.append(b"\r\n")
    for name, (filename, payload, content_type) in files.items():
        if not isinstance(payload, bytes):
            raise TypeError("nội dung file tải lên phải là bytes")
        safe_name = str(filename).replace("\\", "_").replace('"', "_")
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            (
                f'Content-Disposition: form-data; name="{name}";'
                f' filename="{safe_name}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(payload)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks)


def _post_bot_api_multipart(
    api_base: str,
    bot_token: str,
    method: str,
    fields: Mapping[str, object],
    files: Mapping[str, tuple[str, bytes, str]],
    timeout: float,
    transport: Transport,
) -> dict:
    """Gọi Bot API bằng multipart/form-data (``sendVideo``); không để lộ token."""
    url = f"{api_base.rstrip('/')}/bot{bot_token}/{method}"
    body = _encode_multipart(fields, files)

    try:
        status, raw = transport(url, body, timeout)
    except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError, OSError) as exc:
        raise TransientError(
            _redact(f"{method}: lỗi mạng ({type(exc).__name__})", bot_token)
        ) from exc

    _response_error(method, status, raw, bot_token)
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise PermanentError(_redact(f"{method}: phản hồi không phải JSON", bot_token)) from None


class TelegramChannel:
    """Cài đặt ``Platform`` của ``ops_queue`` bằng Telegram Bot API ``sendMessage``."""

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        load_text: Callable[[str], str],
        *,
        api_base: str = DEFAULT_API_BASE,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        transport: Transport | None = None,
        lookup: Callable[[str], str | None] | None = None,
    ) -> None:
        if not isinstance(bot_token, str) or not bot_token.strip():
            raise ValueError("bot_token không được rỗng")
        if not isinstance(chat_id, str) or not chat_id.strip():
            raise ValueError("chat_id không được rỗng")
        if not callable(load_text):
            raise ValueError("load_text phải là hàm gọi được")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds phải > 0")

        self._token = bot_token
        self._chat_id = chat_id
        self._load_text = load_text
        self._api_base = api_base.rstrip("/")
        self._timeout = float(timeout_seconds)
        self._transport = transport or _urllib_transport
        self._lookup = lookup

    def __repr__(self) -> str:
        return f"TelegramChannel(chat_id={self._chat_id!r}, api_base={self._api_base!r})"

    def find_by_key(self, key: str) -> str | None:
        """Tra ``remote_id`` nếu nơi gọi cài đặt ``lookup``; mặc định ``None``.

        Bot API không có tra cứu theo khóa, nên mặc định không thể biết bài đã đăng
        hay chưa. Hệ quả: tiến trình chết đúng lúc đang gửi có thể đăng lặp; xem README.
        """
        if self._lookup is None:
            return None
        remote_id = self._lookup(key)
        return None if remote_id is None else str(remote_id)

    def publish(self, key: str, payload: Mapping[str, str]) -> str:
        """Đăng chữ lên channel và trả ``message_id`` dạng chuỗi."""
        content_id = payload.get("content_id", "")
        if not isinstance(content_id, str) or not content_id.strip():
            raise PermanentError("payload thiếu content_id")

        text = self._load_text(content_id)
        if not isinstance(text, str):
            raise PermanentError(f"nội dung {content_id} không phải chuỗi")
        if not text.strip():
            raise PermanentError(f"nội dung {content_id} rỗng")
        if utf16_length(text) > MAX_TEXT_LENGTH:
            raise PermanentError(
                f"nội dung {content_id} dài {utf16_length(text)} đơn vị UTF-16,"
                f" vượt giới hạn Telegram {MAX_TEXT_LENGTH}"
            )

        data = self._post(
            "sendMessage",
            {
                "chat_id": self._chat_id,
                "text": text,
                "disable_web_page_preview": True,
            },
        )
        result = data.get("result")
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if message_id is None:
            raise PermanentError("Telegram trả về ok nhưng thiếu message_id")
        return str(message_id)

    def _post(self, method: str, params: Mapping[str, object]) -> dict:
        return _post_bot_api(
            self._api_base, self._token, method, params, self._timeout, self._transport
        )

    def _safe(self, message: str) -> str:
        return _redact(message, self._token)


class TelegramSender:
    """Gửi một tin nhắn chữ tới chat hoặc topic (dùng cho báo cáo định kỳ).

    Cùng quy ước với ``TelegramChannel``: token do nơi gọi truyền vào, không xuất hiện
    trong ``repr``/``str`` hay thông điệp lỗi, và transport có thể thay bằng hàm giả
    trong test. ``message_thread_id`` là id topic của group dạng forum (topic
    ``#báo-cáo``); bỏ trống khi gửi vào chat thường.
    """

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        *,
        message_thread_id: int | None = None,
        api_base: str = DEFAULT_API_BASE,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        transport: Transport | None = None,
    ) -> None:
        if not isinstance(bot_token, str) or not bot_token.strip():
            raise ValueError("bot_token không được rỗng")
        if not isinstance(chat_id, str) or not chat_id.strip():
            raise ValueError("chat_id không được rỗng")
        if message_thread_id is not None and (
            isinstance(message_thread_id, bool)
            or not isinstance(message_thread_id, int)
            or message_thread_id <= 0
        ):
            raise ValueError("message_thread_id phải là số nguyên > 0 hoặc None")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds phải > 0")

        self._token = bot_token
        self._chat_id = chat_id
        self._thread_id = message_thread_id
        self._api_base = api_base
        self._timeout = float(timeout_seconds)
        self._transport = transport or _urllib_transport

    def __repr__(self) -> str:
        return (
            f"TelegramSender(chat_id={self._chat_id!r},"
            f" message_thread_id={self._thread_id!r})"
        )

    def send(self, text: str, *, reply_to_message_id: int | str | None = None) -> str:
        """Gửi ``text`` và trả ``message_id`` dạng chuỗi.

        ``reply_to_message_id`` nối tin vào một tin gốc trong cùng topic (chuỗi kể
        chuyện); ``allow_sending_without_reply`` để tin gốc bị xóa không làm kẹt cả
        chuỗi. Không đổi hành vi khi tham số bỏ trống.
        """
        if not isinstance(text, str):
            raise ValueError("text phải là chuỗi")
        if not text.strip():
            raise ValueError("text không được rỗng")
        if utf16_length(text) > MAX_TEXT_LENGTH:
            raise ValueError(
                f"text dài {utf16_length(text)} đơn vị UTF-16,"
                f" vượt giới hạn Telegram {MAX_TEXT_LENGTH}"
            )
        reply_to: int | None = None
        if reply_to_message_id is not None:
            if isinstance(reply_to_message_id, bool):
                raise ValueError("reply_to_message_id phải là số nguyên > 0")
            try:
                reply_to = int(str(reply_to_message_id))
            except (TypeError, ValueError):
                raise ValueError(
                    "reply_to_message_id phải là số nguyên > 0"
                ) from None
            if reply_to <= 0 or str(reply_to) != str(reply_to_message_id).strip():
                raise ValueError("reply_to_message_id phải là số nguyên > 0")

        params: dict[str, object] = {
            "chat_id": self._chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if self._thread_id is not None:
            params["message_thread_id"] = self._thread_id
        if reply_to is not None:
            params["reply_to_message_id"] = reply_to
            params["allow_sending_without_reply"] = True

        data = _post_bot_api(
            self._api_base, self._token, "sendMessage", params, self._timeout, self._transport
        )
        result = data.get("result")
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if message_id is None:
            raise PermanentError("Telegram trả về ok nhưng thiếu message_id")
        return str(message_id)

    def get_me(self) -> dict:
        """Thông tin của chính bot (``getMe``); chỉ đọc."""
        data = _post_bot_api(
            self._api_base, self._token, "getMe", {}, self._timeout, self._transport
        )
        result = data.get("result")
        if not isinstance(result, dict):
            raise PermanentError("Telegram trả về ok nhưng thiếu thông tin bot")
        return result

    def member_status(self, user_id: int) -> str:
        """Trạng thái của ``user_id`` trong chat đích (``getChatMember``); chỉ đọc."""
        data = _post_bot_api(
            self._api_base,
            self._token,
            "getChatMember",
            {"chat_id": self._chat_id, "user_id": user_id},
            self._timeout,
            self._transport,
        )
        result = data.get("result")
        status = result.get("status") if isinstance(result, dict) else None
        if not isinstance(status, str):
            raise PermanentError("Telegram trả về ok nhưng thiếu trạng thái thành viên")
        return status
