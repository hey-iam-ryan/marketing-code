"""Client đăng bài chữ lên Facebook Page cho Publisher (T015).

Chỉ dùng thư viện chuẩn. Mô-đun này **không** đọc tệp key hay biến môi trường: nơi gọi
truyền Page access token và ``page_id`` vào (Phase 3 lấy từ ``ops.env`` ngoài repo, quyền
600). Meta App ở chế độ Development với Page thử nghiệm là đủ cho tài khoản của chủ dự án
(thiết kế mục 7). Token chỉ đi trong header ``Authorization``, không nằm trong URL hay
body, không xuất hiện trong ``repr``/``str`` và được thay bằng ``<page-token>`` trong mọi
thông điệp lỗi. Chỉ đăng **chữ** ở v1; media chưa hỗ trợ.

Chống trùng: Graph API **không** có khóa idempotency cho ``/{page-id}/feed``. Mặc định
``find_by_key`` đọc feed gần nhất của Page rồi so **đúng** chuỗi chữ; nơi gọi có thể truyền
``lookup`` từ chỉ mục riêng. Khi ``find_by_key`` ném ``TransientError``, hàng đợi giữ job
``queued`` và hỏi lại ở mỗi lượt (không đăng trùng nhưng gọi feed mỗi chu kỳ); nơi gọi nên
đặt ``interval``/``lookup`` phù hợp rate limit. Giới hạn nằm ở mục cuối README của service.

Tham chiếu: ``docs/design-phong-marketing-ai.md`` mục 7 (Publisher) và mục 9 Phase 3.

Ví dụ::

    page = FacebookPage(
        page_token=ops_env["FB_PAGE_TOKEN"],
        page_id=ops_env["FB_PAGE_ID"],
        load_text=lambda content_id: store.read(content_id)["text"],
    )
    queue.publish_due(time.time(), page, current_hash_of)
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from urllib.parse import urlencode, urlsplit

from ops_queue import PermanentError, TransientError

DEFAULT_API_BASE = "https://graph.facebook.com"
# Meta ngừng các phiên bản Graph API cũ theo thời gian; nơi gọi có thể truyền api_version.
DEFAULT_API_VERSION = "v24.0"
DEFAULT_TIMEOUT_SECONDS = 15.0
MAX_TEXT_LENGTH = 63206
DEFAULT_LOOKUP_LIMIT = 25  # số bài gần nhất đọc để chống trùng; Graph API cho tối đa 100

# Chỉ test cục bộ có transport giả mới được dùng http; máy chủ thật trùng tên này rất khó
# và vẫn cần transport giả, nên không mở đường cho token đi qua kết nối không mã hóa.
_HTTP_TEST_HOSTS = frozenset({"localhost", "127.0.0.1"})


# transport(method, url, headers, data, timeout) -> (http_status, body). Cho phép test
# không gọi mạng; nhờ vậy test cũng kiểm chứng được token chỉ nằm trong header.
Transport = Callable[[str, str, Mapping[str, str], bytes | None, float], tuple[int, bytes]]

# Mã lỗi Graph API tạm thời (rate limit / dịch vụ bận). Theo tài liệu Meta: 1, 2 là sự cố
# tạm thời; 4, 17, 32, 341, 613 là các dạng giới hạn tần suất; 80000–80006 là rate limit
# của Instagram/Threads trong cùng hệ Graph. Các mã còn lại coi là lỗi hẳn.
_TRANSIENT_CODES = frozenset({1, 2, 4, 17, 32, 341, 613})
_TRANSIENT_CODE_RANGES = ((80000, 80006),)


def _urllib_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    data: bytes | None,
    timeout: float,
) -> tuple[int, bytes]:
    """Gửi request bằng urllib; trả cả mã lỗi HTTP thay vì ném để phân loại."""
    request = urllib.request.Request(url, data=data, headers=dict(headers), method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        with exc:
            return int(exc.code), exc.read()


class FacebookPage:
    """Cài đặt ``Platform`` của ``ops_queue`` bằng Graph API ``/{page-id}/feed``."""

    def __init__(
        self,
        page_token: str,
        page_id: str,
        load_text: Callable[[str], str],
        *,
        api_base: str = DEFAULT_API_BASE,
        api_version: str = DEFAULT_API_VERSION,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        transport: Transport | None = None,
        lookup: Callable[[str], str | None] | None = None,
        lookup_limit: int = DEFAULT_LOOKUP_LIMIT,
    ) -> None:
        if not isinstance(page_token, str) or not page_token.strip():
            raise ValueError("page_token không được rỗng")
        if not isinstance(page_id, str) or not page_id.strip():
            raise ValueError("page_id không được rỗng")
        if not callable(load_text):
            raise ValueError("load_text phải là hàm gọi được")
        if not isinstance(api_version, str) or not api_version.strip():
            raise ValueError("api_version không được rỗng")
        if not isinstance(api_base, str) or not api_base.strip():
            raise ValueError("api_base không được rỗng")
        base = api_base.rstrip("/")
        parsed_base = urlsplit(base)
        if not parsed_base.netloc:
            raise ValueError("api_base phải có host, ví dụ https://graph.facebook.com")
        if parsed_base.scheme.lower() != "https":
            # Token Page đi trong header, nên production bắt buộc https. Chỉ nới cho test
            # cục bộ: http + localhost/127.0.0.1 + transport giả (không gọi mạng thật).
            if not (
                parsed_base.scheme.lower() == "http"
                and (parsed_base.hostname or "") in _HTTP_TEST_HOSTS
                and transport is not None
            ):
                raise ValueError(
                    "api_base phải là https; http chỉ được dùng cho localhost/127.0.0.1"
                    " khi truyền transport giả"
                )
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds phải > 0")
        if lookup_limit < 1 or lookup_limit > 100:
            raise ValueError("lookup_limit phải trong khoảng 1..100")

        self._token = page_token
        self._page_id = page_id
        self._load_text = load_text
        self._api_base = base
        self._api_version = api_version.strip().strip("/")
        self._timeout = float(timeout_seconds)
        self._transport = transport or _urllib_transport
        self._lookup = lookup
        self._lookup_limit = int(lookup_limit)

    def __repr__(self) -> str:
        return (
            f"FacebookPage(page_id={self._page_id!r}, api_base={self._api_base!r},"
            f" api_version={self._api_version!r})"
        )

    # ------------------------------------------------------------------ chống trùng

    def find_by_key(self, key: str) -> str | None:
        """Trả ``remote_id`` của bài đã đăng cho khóa này, nếu tra được.

        Ưu tiên ``lookup`` do nơi gọi truyền vào (chỉ mục riêng, đáng tin nhất). Nếu không
        có, đọc ``lookup_limit`` bài gần nhất của Page và so **đúng** chuỗi chữ đã duyệt.
        Graph API không có khóa idempotency nên đây chỉ là cách xấp xỉ; xem README.

        Không xác minh được (lỗi tạm thời, feed sai hình dạng) thì ném ``TransientError``
        để hàng đợi giữ job ``queued`` và hỏi lại ở lượt sau, thay vì fail-open về ``None``.
        """
        if self._lookup is not None:
            remote_id = self._lookup(key)
            return None if remote_id is None else str(remote_id)

        content_id = _content_id_from_key(key)
        if content_id is None:
            return None
        try:
            text = self._load_content(content_id)
        except LookupError:
            # Nội dung chưa có trong kho thì cũng không xác minh được; để publish báo lỗi.
            return None
        if not isinstance(text, str) or not text.strip():
            return None

        data = self._call(
            "GET",
            f"{self._page_id}/feed",
            query={"fields": "id,message", "limit": str(self._lookup_limit)},
        )
        posts = data.get("data")
        if not isinstance(posts, list):
            # Phản hồi lạ KHÔNG được fail-open về None: hàng đợi sẽ coi là "chưa có bài"
            # và đăng lại, trong khi bài có thể đã lên Page. Giữ job queued để hỏi lại.
            raise TransientError(
                self._safe(
                    f"GET {self._page_id}/feed: phản hồi feed thiếu danh sách data;"
                    " chưa xác minh được bài đã đăng"
                )
            )
        for post in posts:
            if not isinstance(post, dict) or post.get("message") != text:
                continue
            post_id = post.get("id")
            if isinstance(post_id, str) and post_id.strip():
                return post_id
        return None

    # ------------------------------------------------------------------ đăng bài

    def publish(self, key: str, payload: Mapping[str, str]) -> str:
        """Đăng bài chữ lên Page và trả ``id`` bài viết (``{page-id}_{post-id}``)."""
        content_id = payload.get("content_id", "")
        if not isinstance(content_id, str) or not content_id.strip():
            raise PermanentError("payload thiếu content_id")

        try:
            text = self._load_content(content_id)
        except LookupError as exc:
            raise PermanentError(_load_error_message(content_id, exc)) from None
        if not isinstance(text, str):
            raise PermanentError(f"nội dung {content_id} không phải chuỗi")
        if not text.strip():
            raise PermanentError(f"nội dung {content_id} rỗng")
        if len(text) > MAX_TEXT_LENGTH:
            raise PermanentError(
                f"nội dung {content_id} dài {len(text)} ký tự,"
                f" vượt giới hạn Facebook {MAX_TEXT_LENGTH}"
            )

        data = self._call("POST", f"{self._page_id}/feed", params={"message": text})
        post_id = data.get("id")
        if not isinstance(post_id, str) or not post_id.strip():
            # 2xx mà thiếu/hỏng id: bài CÓ THỂ đã đăng (Graph API không có idempotency).
            # Lỗi tạm thời để lượt sau hỏi find_by_key trước khi gửi lại, không đánh mất bài.
            raise TransientError(
                self._safe(
                    f"POST {self._page_id}/feed: phản hồi thiếu id bài viết;"
                    f" chưa rõ bài của {content_id} đã đăng hay chưa"
                )
            )
        return post_id

    def _load_content(self, content_id: str) -> object:
        """Đọc nội dung; ``LookupError`` giữ nguyên, mọi lỗi lạ thành ``PermanentError``.

        Thông điệp chỉ nêu **tên kiểu** của exception gốc: thông điệp gốc có thể chứa
        đường dẫn kho, nội dung hoặc bí mật. ``from None`` để traceback/``__cause__``
        không mang theo thông điệp đó.
        """
        try:
            return self._load_text(content_id)
        except LookupError:
            raise
        except Exception as exc:  # noqa: BLE001 - mọi lỗi đọc nội dung đều là lỗi hẳn
            raise PermanentError(_load_error_message(content_id, exc)) from None

    # ------------------------------------------------------------------ HTTP

    def _call(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        query: Mapping[str, str] | None = None,
    ) -> dict:
        url = f"{self._api_base}/{self._api_version}/{path.lstrip('/')}"
        if query:
            url = f"{url}?{urlencode(query)}"
        body = None if params is None else json.dumps(params, ensure_ascii=False).encode("utf-8")
        headers = {"Authorization": f"Bearer {self._token}"}
        if body is not None:
            headers["Content-Type"] = "application/json"

        try:
            status, raw = self._transport(method, url, headers, body, self._timeout)
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError, OSError) as exc:
            # ``from None``: traceback gốc có thể mang token trong thông điệp lỗi mạng.
            raise TransientError(
                self._safe(f"{method} {path}: lỗi mạng ({type(exc).__name__})")
            ) from None

        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            data = None

        error = data.get("error") if isinstance(data, dict) else None
        code = _error_code(error)
        if 500 <= status < 600:
            # Mọi HTTP 5xx là lỗi tạm thời, bất kể mã Graph trong body: phản hồi từ
            # hạ tầng/proxy không chứng minh Meta đã từ chối bài.
            detail = f", Graph API lỗi {code}{_subcode(error)}" if code is not None else ""
            raise TransientError(
                self._safe(f"{method} {path}: HTTP {status}{detail}{self._detail(error)}")
            )
        if code is not None:
            # Phân loại theo mã Graph khi HTTP không phải 5xx (Meta có thể trả 400 cho
            # lỗi tạm thời).
            message = self._safe(
                f"{method} {path}: Graph API lỗi {code}{_subcode(error)}{self._detail(error)}"
            )
            if _is_transient_code(code):
                raise TransientError(message)
            raise PermanentError(message)

        if status == 429:
            raise TransientError(self._safe(f"{method} {path}: HTTP 429 (rate limit)"))
        if not 200 <= status < 300:
            raise PermanentError(self._safe(f"{method} {path}: HTTP {status}"))
        if not isinstance(data, dict):
            # 2xx mà body không đọc được: chưa biết nền tảng đã nhận hay chưa, nên thử
            # lại và xác minh bằng find_by_key thay vì kết luận lỗi hẳn.
            raise TransientError(
                self._safe(f"{method} {path}: phản hồi 2xx không phải JSON")
            )
        return data

    def _safe(self, message: str) -> str:
        """Không để token xuất hiện trong log/thông điệp lỗi."""
        return message.replace(self._token, "<page-token>")

    def _detail(self, error: object) -> str:
        """Chỉ lấy ``error.message``, không in nguyên body (body có thể chứa token)."""
        message = error.get("message") if isinstance(error, dict) else None
        if not isinstance(message, str) or not message.strip():
            return ""
        # Che token TRƯỚC khi cắt 300 ký tự: nếu cắt trước, một token vắt qua mốc cắt
        # sẽ chỉ còn tiền tố và không khớp chuỗi cần thay -> lộ tiền tố token.
        text = self._safe(" ".join(message.split()))
        if len(text) > 300:
            text = f"{text[:300]}…"
        return f": {text}"


def _load_error_message(content_id: str, exc: BaseException) -> str:
    """Thông điệp lỗi đọc nội dung: chỉ nêu tên kiểu, không lộ thông điệp gốc."""
    return f"không đọc được nội dung {content_id} ({type(exc).__name__})"


def _content_id_from_key(key: str) -> str | None:
    """Lấy ``content_id`` từ khóa ``job_key`` (``account::content_id``)."""
    if not isinstance(key, str):
        return None
    _, sep, content_id = key.partition("::")
    if not sep or not content_id.strip():
        return None
    return content_id


def _error_code(error: object) -> int | None:
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    if isinstance(code, bool):
        return None
    if isinstance(code, int):
        return code
    if isinstance(code, str) and code.strip().isdigit():
        return int(code.strip())
    return None


def _subcode(error: object) -> str:
    subcode = error.get("error_subcode") if isinstance(error, dict) else None
    if isinstance(subcode, int) and not isinstance(subcode, bool):
        return f", subcode {subcode}"
    return ""


def _is_transient_code(code: int) -> bool:
    if code in _TRANSIENT_CODES:
        return True
    return any(low <= code <= high for low, high in _TRANSIENT_CODE_RANGES)
