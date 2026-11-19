"""Client đăng video lên YouTube Data API v3 cho Publisher (T014).

Chỉ dùng thư viện chuẩn. Mô-đun này **không** đọc tệp key hay biến môi trường: nơi gọi
truyền access token OAuth vào (refresh token đọc ngoài repo, quyền 600); việc làm mới
token cũng do nơi gọi. Token được cắt khoảng trắng đầu/cuối khi lưu, không được giữ trong
``repr``/``str`` và bị thay bằng ``<oauth-token>`` trong mọi thông điệp lỗi để không lộ ra
log. Ngoại lệ lạ từ ``load_video`` hoặc từ việc đọc tệp được đổi thành ``PermanentError``
chỉ nêu tên kiểu; lỗi mạng không nối ngoại lệ gốc vào ``__cause__``/``__context__``.

Luồng đăng: khởi tạo phiên **resumable upload** (``videos.insert`` với
``uploadType=resumable``, nhận ``Location``) rồi ``PUT`` toàn bộ tệp lên ``Location`` đó.
Khóa chống trùng được ghi vào **description** dưới dạng ``[ops-key: <khóa>]`` và
``find_by_key`` tra lại qua ``search.list`` (``forMine=true``) rồi xác minh đúng dấu
khóa trong ``videos.list`` — nhờ vậy tiến trình chết giữa chừng không đăng lặp.

Mặc định ``privacyStatus=private`` (tiêu chí T014: đăng thử video riêng tư). POC T004
(Q5: video đăng từ project chưa audit có bị khóa riêng tư không) **chưa có kết luận**,
nên ``public`` bị chặn trừ khi nơi gọi bật rõ ràng ``allow_public=True``.

T075: khi payload có ``publish_at`` (RFC 3339 UTC do hàng đợi chọn từ lịch đăng), client
gửi ``status.publishAt`` **và** luôn dùng ``privacyStatus=private`` — YouTube chỉ nhận
hẹn giờ cho video riêng tư và tự chuyển công khai đúng mốc. ``delete`` gỡ một video đã
hẹn khi Giám đốc hủy trước giờ đăng.

Tham chiếu: ``docs/design-phong-marketing-ai.md`` mục 7 và mục 9 Phase 3.

Ví dụ::

    channel = YoutubeChannel(
        access_token=token,                       # nơi gọi tự làm mới
        load_video=lambda content_id: store.video(content_id),   # -> Video
    )
    queue.publish_due(time.time(), channel, current_hash_of)
"""
from __future__ import annotations

import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from ops_queue import PermanentError, TransientError

DEFAULT_API_BASE = "https://www.googleapis.com"
DEFAULT_TIMEOUT_SECONDS = 120.0
# Xóa một video là lời gọi ngắn; không dùng chung timeout tải lên 120 giây.
DEFAULT_DELETE_TIMEOUT_SECONDS = 15.0
DEFAULT_PRIVACY_STATUS = "private"
DEFAULT_CATEGORY_ID = "22"  # People & Blogs
DEFAULT_MIME_TYPE = "video/mp4"
DEFAULT_MAX_UPLOAD_BYTES = 256 * 1024 * 1024
DEFAULT_SEARCH_MAX_RESULTS = 10

MAX_TITLE_LENGTH = 100
MAX_DESCRIPTION_LENGTH = 5000
MAX_TAG_LENGTH = 100
MAX_TAGS_TOTAL_LENGTH = 500
MAX_SEARCH_RESULTS = 50

PRIVACY_PRIVATE = "private"
PRIVACY_UNLISTED = "unlisted"
PRIVACY_PUBLIC = "public"
_ALLOWED_PRIVACY = (PRIVACY_PRIVATE, PRIVACY_UNLISTED, PRIVACY_PUBLIC)

KEY_MARKER_OPEN = "[ops-key: "
KEY_MARKER_CLOSE = "]"

# Khóa chống trùng đi vào description rồi được tra lại từ kết quả tìm kiếm, nên chỉ
# cho phép ký tự an toàn; ký tự lạ (khoảng trắng, ngoặc, xuống dòng) bị từ chối.
_SAFE_KEY_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "0123456789:_.-"
)
# Khóa bắt đầu bằng tiền tố của dấu khóa sẽ tạo dấu khóa nhập nhằng khi tra lại.
_KEY_MARKER_PREFIX = "ops-key:"

# Lý do 403 được coi là tạm thời: hết hạn mức hoặc lỗi phía Google, thử lại có ý nghĩa.
_TRANSIENT_HTTP_REASONS = frozenset(
    {
        "quotaExceeded",
        "rateLimitExceeded",
        "userRateLimitExceeded",
        "dailyLimitExceeded",
        "backendError",
        "internalError",
        "RESOURCE_EXHAUSTED",
        "UNAVAILABLE",
        "INTERNAL",
    }
)

# transport(method, url, headers, body, timeout) -> (http_status, headers, body).
# Cho phép test chạy hoàn toàn cục bộ, không gọi mạng.
Transport = Callable[
    [str, str, Mapping[str, str], bytes | None, float],
    tuple[int, Mapping[str, str], bytes],
]

# publishAt phải là RFC 3339 UTC (hàng đợi đã quy đổi từ giờ Việt Nam); YouTube từ chối
# mốc đã qua hoặc thiếu múi giờ, nên kiểm trước khi gọi mạng.
_RFC3339_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _urllib_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: bytes | None,
    timeout: float,
) -> tuple[int, Mapping[str, str], bytes]:
    """Gửi request bằng urllib; trả cả mã lỗi HTTP thay vì ném để phân loại."""
    request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        with exc:
            return int(exc.code), dict(exc.headers or {}), exc.read()


def key_marker(key: str) -> str:
    """Dấu khóa chống trùng ghi trong description của video đã đăng."""
    return f"{KEY_MARKER_OPEN}{key}{KEY_MARKER_CLOSE}"


@dataclass(frozen=True)
class Video:
    """Nội dung video đã được duyệt, do nơi gọi đọc theo ``content_id``.

    ``file_path`` là tệp video cục bộ; mô-đun tự đọc byte khi tải lên. Nội dung không
    hợp lệ được kiểm tra lúc đăng và báo ``PermanentError`` (không gọi mạng).

    ``contains_synthetic_media`` là nhãn **theo từng video**: bật khi video dùng giọng đọc
    hoặc hình ảnh tổng hợp (manifest ``ai_disclosure.synthetic_voice`` hoặc
    ``synthetic_images``). Nó được OR với tham số cùng tên của ``YoutubeChannel``.
    """

    file_path: str
    title: str
    description: str = ""
    tags: Sequence[str] = ()
    mime_type: str = DEFAULT_MIME_TYPE
    made_for_kids: bool = False
    contains_synthetic_media: bool = False


class YoutubeChannel:
    """Cài đặt ``Platform`` của ``ops_queue`` bằng YouTube Data API v3."""

    def __init__(
        self,
        access_token: str,
        load_video: Callable[[str], Video],
        *,
        api_base: str = DEFAULT_API_BASE,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        delete_timeout_seconds: float = DEFAULT_DELETE_TIMEOUT_SECONDS,
        transport: Transport | None = None,
        privacy_status: str = DEFAULT_PRIVACY_STATUS,
        allow_public: bool = False,
        category_id: str = DEFAULT_CATEGORY_ID,
        max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
        search_max_results: int = DEFAULT_SEARCH_MAX_RESULTS,
        notify_subscribers: bool = False,
        contains_synthetic_media: bool = False,
    ) -> None:
        if not isinstance(access_token, str) or not access_token.strip():
            raise ValueError("access_token không được rỗng")
        if not callable(load_video):
            raise ValueError("load_video phải là hàm gọi được")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds phải > 0")
        if delete_timeout_seconds <= 0:
            raise ValueError("delete_timeout_seconds phải > 0")
        if max_upload_bytes <= 0:
            raise ValueError("max_upload_bytes phải > 0")
        if not 1 <= search_max_results <= MAX_SEARCH_RESULTS:
            raise ValueError(f"search_max_results phải trong 1..{MAX_SEARCH_RESULTS}")
        if privacy_status not in _ALLOWED_PRIVACY:
            raise ValueError(
                "privacy_status phải là một trong " + ", ".join(_ALLOWED_PRIVACY)
            )
        if privacy_status == PRIVACY_PUBLIC and not allow_public:
            raise ValueError(
                "chưa đăng công khai: POC T004 (Q5) chưa có kết luận;"
                " dùng privacy_status='private'/'unlisted' hoặc bật allow_public=True có chủ đích"
            )
        if not isinstance(category_id, str) or not category_id.strip():
            raise ValueError("category_id không được rỗng")
        if not isinstance(contains_synthetic_media, bool):
            raise ValueError("contains_synthetic_media phải là true/false")

        self._token = access_token.strip()
        self._load_video = load_video
        self._api_base = api_base.rstrip("/")
        self._timeout = float(timeout_seconds)
        self._delete_timeout = float(delete_timeout_seconds)
        self._transport = transport or _urllib_transport
        self._privacy = privacy_status
        self._category_id = category_id
        self._max_upload_bytes = int(max_upload_bytes)
        self._search_max_results = int(search_max_results)
        self._notify_subscribers = bool(notify_subscribers)
        self._contains_synthetic_media = contains_synthetic_media

    def __repr__(self) -> str:
        return (
            f"YoutubeChannel(api_base={self._api_base!r},"
            f" privacy_status={self._privacy!r})"
        )

    # ---------------------------------------------------------------- tra chống trùng

    def find_by_key(self, key: str) -> str | None:
        """Trả ``video_id`` của bài đã đăng cho khóa này, ngược lại ``None``.

        Tra bằng ``search.list`` (``forMine=true``, chỉ video của kênh đang xác thực)
        rồi xác minh dấu ``[ops-key: <khóa>]`` trong description qua ``videos.list``,
        nên kết quả tìm kiếm mờ (khớp một phần) không bị coi là trùng.
        """
        self._require_key(key)
        term = key.split("::", 1)[1] if "::" in key else key
        query = urllib.parse.urlencode(
            {
                "part": "snippet",
                "q": term,
                "forMine": "true",
                "type": "video",
                "order": "date",
                "maxResults": str(self._search_max_results),
            }
        )
        found = self._get("tìm bài đã đăng", f"/youtube/v3/search?{query}")
        video_ids = _search_video_ids(found)
        if not video_ids:
            return None

        detail_query = urllib.parse.urlencode(
            {"part": "snippet", "id": ",".join(video_ids), "maxResults": str(len(video_ids))}
        )
        detail = self._get("đọc mô tả video đã đăng", f"/youtube/v3/videos?{detail_query}")
        marker = key_marker(key)
        for item in _items(detail):
            if not isinstance(item, dict):
                continue
            snippet = item.get("snippet")
            if not isinstance(snippet, dict):
                continue
            description = snippet.get("description")
            video_id = item.get("id")
            if isinstance(description, str) and marker in description and isinstance(video_id, str):
                return video_id
        return None

    # ---------------------------------------------------------------- đăng bài

    def publish(self, key: str, payload: Mapping[str, str]) -> str:
        """Tải video lên và trả ``video_id``; ném TransientError/PermanentError khi lỗi.

        ``payload["publish_at"]`` (tùy chọn, RFC 3339 UTC) biến lần tải lên thành hẹn
        giờ: video vào kênh ở trạng thái riêng tư và YouTube tự công khai đúng mốc.
        """
        self._require_key(key)
        content_id = payload.get("content_id", "")
        if not isinstance(content_id, str) or not content_id.strip():
            raise PermanentError("payload thiếu content_id")
        publish_at = _publish_at_value(content_id, payload.get("publish_at"))

        video = self._load_video_safely(content_id)
        if not isinstance(video, Video):
            raise PermanentError(f"nội dung {content_id} không phải Video")
        metadata, mime_type, body = self._prepare(
            content_id, key, video, publish_at=publish_at
        )

        location = self._start_session(metadata, mime_type, len(body))
        return self._upload(location, body, mime_type)

    def delete(self, video_id: str) -> None:
        """Xóa một video đã tải lên (dùng khi hủy lịch trước giờ đăng).

        ``404`` được coi là thành công: video đã không còn trên kênh, mục tiêu đã đạt.
        Lỗi khác phân loại như mọi lời gọi khác; nơi gọi chỉ được đánh dấu đã hủy sau
        khi lời gọi này trả về bình thường.
        """
        if not isinstance(video_id, str) or not video_id.strip():
            raise PermanentError("mã video YouTube rỗng")
        query = urllib.parse.urlencode({"id": video_id.strip()})
        status, response_headers, raw = self._call(
            "xóa video đã hẹn",
            "DELETE",
            f"/youtube/v3/videos?{query}",
            {"Authorization": f"Bearer {self._token}"},
            None,
            timeout=self._delete_timeout,
        )
        if status == 404:
            return
        self._check("xóa video đã hẹn", status, response_headers, raw)

    def _load_video_safely(self, content_id: str) -> object:
        """Gọi ``load_video`` và biến mọi ngoại lệ lạ thành lỗi hẳn.

        Thông điệp chỉ nêu **tên kiểu** ngoại lệ (không nêu nội dung): lỗi của hàm
        đọc nội dung không được làm sập ``publish_due`` và không được mang token ra log.
        Ngoại lệ đã là ``TransientError``/``PermanentError`` của hàng đợi thì giữ nguyên
        loại, chỉ làm sạch thông điệp.
        """
        error: Exception
        try:
            return self._load_video(content_id)
        except TransientError as exc:
            error = TransientError(self._safe(str(exc)))
        except PermanentError as exc:
            error = PermanentError(self._safe(str(exc)))
        except Exception as exc:
            error = PermanentError(
                self._safe(
                    f"không đọc được nội dung {content_id} ({type(exc).__name__})"
                )
            )
        # Ném ngoài khối except: ngoại lệ gốc không đi theo __context__, nên token
        # trong thông điệp gốc không xuất hiện trong traceback.
        raise error from None

    def _prepare(
        self,
        content_id: str,
        key: str,
        video: Video,
        *,
        publish_at: str | None = None,
    ) -> tuple[dict[str, object], str, bytes]:
        """Kiểm tra nội dung (lỗi hẳn) rồi đọc tệp video; không gọi mạng."""
        if not isinstance(video.contains_synthetic_media, bool):
            raise PermanentError(
                f"video {content_id} có contains_synthetic_media không phải true/false"
            )
        title = video.title if isinstance(video.title, str) else ""
        if not title.strip():
            raise PermanentError(f"video {content_id} thiếu tiêu đề")
        if len(title) > MAX_TITLE_LENGTH:
            raise PermanentError(
                f"tiêu đề video {content_id} dài {len(title)} ký tự,"
                f" vượt giới hạn YouTube {MAX_TITLE_LENGTH}"
            )

        base_description = video.description if isinstance(video.description, str) else ""
        description = _with_marker(base_description, key)
        if len(description) > MAX_DESCRIPTION_LENGTH:
            raise PermanentError(
                f"mô tả video {content_id} dài {len(description)} ký tự,"
                f" vượt giới hạn YouTube {MAX_DESCRIPTION_LENGTH}"
            )

        tags = _clean_tags(content_id, video.tags)
        mime_type = (
            video.mime_type
            if isinstance(video.mime_type, str) and video.mime_type.strip()
            else DEFAULT_MIME_TYPE
        )

        body = self._read_file(content_id, video.file_path)

        metadata: dict[str, object] = {
            "snippet": {
                "title": title,
                "description": description,
                "tags": list(tags),
                "categoryId": self._category_id,
            },
            "status": {
                "privacyStatus": self._privacy,
                "selfDeclaredMadeForKids": bool(video.made_for_kids),
            },
        }
        status = metadata["status"]
        assert isinstance(status, dict)
        if publish_at is not None:
            # Hẹn giờ chỉ hợp lệ với video riêng tư; YouTube tự chuyển công khai đúng mốc.
            status["privacyStatus"] = PRIVACY_PRIVATE
            status["publishAt"] = publish_at
        if video.contains_synthetic_media or self._contains_synthetic_media:
            status["containsSyntheticMedia"] = True
        return metadata, mime_type, body

    def _read_file(self, content_id: str, file_path: object) -> bytes:
        if not isinstance(file_path, str) or not file_path.strip():
            raise PermanentError(f"video {content_id} thiếu đường dẫn tệp")
        failure = ""
        try:
            with open(file_path, "rb") as handle:
                body = handle.read(self._max_upload_bytes + 1)
        except Exception as exc:
            # Chỉ tên kiểu: thông điệp của ngoại lệ gốc có thể chứa đường dẫn/token.
            failure = f"không đọc được tệp video của {content_id} ({type(exc).__name__})"
        if failure:
            # Ném ngoài khối except để không nối ngoại lệ gốc vào traceback.
            raise PermanentError(failure) from None
        if not body:
            raise PermanentError(f"tệp video của {content_id} rỗng")
        if len(body) > self._max_upload_bytes:
            raise PermanentError(
                f"tệp video của {content_id} lớn hơn giới hạn"
                f" {self._max_upload_bytes} byte của client này"
            )
        return body

    def _start_session(
        self, metadata: Mapping[str, object], mime_type: str, size: int
    ) -> str:
        """Khởi tạo phiên resumable upload và trả URL tải lên (``Location``)."""
        query = urllib.parse.urlencode(
            {
                "uploadType": "resumable",
                "part": "snippet,status",
                # Video thử riêng tư không nên đánh thức người đăng ký.
                "notifySubscribers": "true" if self._notify_subscribers else "false",
            }
        )
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": mime_type,
            "X-Upload-Content-Length": str(size),
        }
        body = json.dumps(metadata, ensure_ascii=False).encode("utf-8")
        status, response_headers, raw = self._call(
            "khởi tạo phiên tải lên", "POST", f"/upload/youtube/v3/videos?{query}", headers, body
        )
        self._check("khởi tạo phiên tải lên", status, response_headers, raw)

        location = _header(response_headers, "location")
        if not location:
            raise PermanentError(
                self._safe("khởi tạo phiên tải lên: phản hồi thiếu Location")
            )
        if not location.startswith("https://"):
            # Không gửi byte video tới địa chỉ không phải HTTPS.
            raise PermanentError(
                self._safe("khởi tạo phiên tải lên: Location không phải HTTPS")
            )
        return location

    def _upload(self, location: str, body: bytes, mime_type: str) -> str:
        """Tải toàn bộ tệp lên ``Location`` và trả ``video_id``."""
        headers = {"Content-Type": mime_type, "Content-Length": str(len(body))}
        status, response_headers, raw = self._call(
            "tải video lên", "PUT", location, headers, body, absolute=True
        )
        if status == 308:
            # Đã gửi đủ byte nhưng Google chưa nhận xong; lần thử lại mở phiên mới.
            raise TransientError(
                self._safe("tải video lên: chưa hoàn tất (HTTP 308), sẽ thử lại")
            )
        if status in (404, 410):
            # Phiên resumable upload đã mất/hết hạn; lần thử lại mở phiên mới.
            raise TransientError(
                self._safe(
                    f"tải video lên: phiên tải lên không còn (HTTP {status}), sẽ thử lại"
                )
            )
        data = self._check("tải video lên", status, response_headers, raw)
        video_id = data.get("id")
        if not isinstance(video_id, str) or not video_id.strip():
            raise PermanentError(self._safe("tải video lên: phản hồi thiếu video id"))
        return video_id

    # ---------------------------------------------------------------- HTTP

    def _get(self, stage: str, path: str) -> dict:
        status, response_headers, raw = self._call(
            stage, "GET", path, {"Authorization": f"Bearer {self._token}"}, None
        )
        return self._check(stage, status, response_headers, raw)

    def _call(
        self,
        stage: str,
        method: str,
        url_or_path: str,
        headers: Mapping[str, str],
        body: bytes | None,
        *,
        absolute: bool = False,
        timeout: float | None = None,
    ) -> tuple[int, Mapping[str, str], bytes]:
        url = url_or_path if absolute else f"{self._api_base}{url_or_path}"
        message = ""
        try:
            return self._transport(
                method, url, headers, body, self._timeout if timeout is None else timeout
            )
        except (
            urllib.error.URLError,
            TimeoutError,
            socket.timeout,
            ConnectionError,
            OSError,
        ) as exc:
            # Chỉ tên kiểu: thông điệp của ngoại lệ mạng có thể chứa URL/token.
            message = self._safe(f"{stage}: lỗi mạng ({type(exc).__name__})")
        # Ném ngoài khối except để không nối ngoại lệ gốc vào __context__/__cause__:
        # token trong thông điệp gốc không đi theo traceback.
        raise TransientError(message) from None

    def _check(
        self,
        stage: str,
        status: int,
        response_headers: Mapping[str, str],
        raw: bytes,
    ) -> dict:
        """Phân loại phản hồi: 2xx trả JSON, còn lại ném lỗi tạm thời/hẳn."""
        message, reasons = _error_details(raw)
        detail = f" - {message}" if message else ""

        if 200 <= status < 300:
            if not raw.strip():
                # Khởi tạo phiên resumable upload trả 200 với thân rỗng + Location.
                return {}
            try:
                data = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                data = None
            if not isinstance(data, dict):
                raise PermanentError(
                    self._safe(f"{stage}: phản hồi không phải JSON hợp lệ")
                )
            return data

        if status == 408:
            # Yêu cầu bị hết thời gian phía Google: thử lại có ý nghĩa.
            raise TransientError(self._safe(f"{stage}: HTTP 408, thử lại sau{detail}"))
        if status == 429:
            raise TransientError(self._safe(f"{stage}: HTTP 429, thử lại sau{detail}"))
        if status >= 500:
            raise TransientError(self._safe(f"{stage}: HTTP {status}{detail}"))
        if status == 403 and any(reason in _TRANSIENT_HTTP_REASONS for reason in reasons):
            raise TransientError(
                self._safe(f"{stage}: HTTP 403 hết hạn mức/tạm thời{detail}")
            )
        raise PermanentError(self._safe(f"{stage}: HTTP {status}{detail}"))

    def _require_key(self, key: str) -> None:
        """Khóa do hàng đợi truyền vào: khóa hỏng là lỗi của một job, không phải của tiến trình."""
        if not isinstance(key, str) or not key.strip():
            raise PermanentError("khóa chống trùng rỗng")
        if key != key.strip():
            raise PermanentError("khóa chống trùng có khoảng trắng ở đầu/cuối")
        if any(char not in _SAFE_KEY_CHARS for char in key):
            raise PermanentError(
                "khóa chống trùng chứa ký tự không an toàn"
                " (chỉ cho phép chữ, số, :, _, -, .)"
            )
        if key.lower().startswith(_KEY_MARKER_PREFIX):
            raise PermanentError(
                f"khóa chống trùng trùng tiền tố dấu khóa '{_KEY_MARKER_PREFIX}'"
            )

    def _safe(self, message: str) -> str:
        token = self._token
        if token:
            message = message.replace(f"Bearer {token}", "<oauth-token>")
            message = message.replace(token, "<oauth-token>")
        return message


# ------------------------------------------------------------------ tiện ích


def _with_marker(description: str, key: str) -> str:
    """Ghép dấu khóa chống trùng vào cuối mô tả đã duyệt."""
    marker = key_marker(key)
    if not description.strip():
        return marker
    return f"{description.rstrip()}\n\n{marker}"


def _publish_at_value(content_id: str, value: object) -> str | None:
    """Kiểm ``publish_at`` trong payload: RFC 3339 UTC viết hoa ``Z``, hoặc ``None``.

    Thông điệp lỗi chỉ nêu ``content_id`` và dạng mong đợi, không chép giá trị lạ vào log.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise PermanentError(
            f"publish_at của {content_id} phải là chuỗi RFC 3339 UTC"
        )
    text = value.strip()
    if _RFC3339_UTC_RE.fullmatch(text) is None:
        raise PermanentError(
            f"publish_at của {content_id} phải có dạng YYYY-MM-DDTHH:MM:SSZ (UTC)"
        )
    try:
        datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise PermanentError(
            f"publish_at của {content_id} không phải mốc thời gian hợp lệ"
        ) from None
    return text


def _clean_tags(content_id: str, tags: object) -> tuple[str, ...]:
    if tags is None:
        return ()
    if isinstance(tags, str) or not isinstance(tags, Sequence):
        raise PermanentError(f"tag của video {content_id} phải là danh sách chuỗi")
    cleaned: list[str] = []
    for tag in tags:
        if not isinstance(tag, str):
            raise PermanentError(f"tag của video {content_id} phải là chuỗi")
        value = tag.strip()
        if not value:
            continue
        if len(value) > MAX_TAG_LENGTH:
            raise PermanentError(
                f"tag của video {content_id} dài {len(value)} ký tự,"
                f" vượt giới hạn YouTube {MAX_TAG_LENGTH}"
            )
        cleaned.append(value)
    # YouTube tính tổng độ dài cả dấu phẩy nối giữa các tag.
    total = len(",".join(cleaned))
    if total > MAX_TAGS_TOTAL_LENGTH:
        raise PermanentError(
            f"tổng độ dài tag của video {content_id} là {total} ký tự,"
            f" vượt giới hạn YouTube {MAX_TAGS_TOTAL_LENGTH}"
        )
    return tuple(cleaned)


def _header(headers: Mapping[str, str], name: str) -> str | None:
    if not isinstance(headers, Mapping):
        return None
    wanted = name.lower()
    for header_name, value in headers.items():
        if isinstance(header_name, str) and header_name.lower() == wanted:
            return value if isinstance(value, str) else None
    return None


def _items(data: Mapping[str, object]) -> list:
    items = data.get("items")
    return list(items) if isinstance(items, list) else []


def _search_video_ids(data: Mapping[str, object]) -> list[str]:
    ids: list[str] = []
    for entry in _items(data):
        if not isinstance(entry, dict):
            continue
        identifier = entry.get("id")
        # search.list: {"id": {"videoId": "..."}}; videos.list: {"id": "..."}.
        video_id = identifier.get("videoId") if isinstance(identifier, dict) else identifier
        if isinstance(video_id, str) and video_id.strip():
            ids.append(video_id)
    return ids


def _error_details(raw: bytes) -> tuple[str | None, tuple[str, ...]]:
    """Đọc ``error.message`` và các ``reason`` để phân loại lỗi."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, ()
    if not isinstance(data, dict):
        return None, ()
    error = data.get("error")
    if not isinstance(error, dict):
        return None, ()

    message = error.get("message")
    reasons: list[str] = []
    for entry in error.get("errors") or []:
        if isinstance(entry, dict) and isinstance(entry.get("reason"), str):
            reasons.append(entry["reason"])
    google_status = error.get("status")
    if isinstance(google_status, str):
        reasons.append(google_status)
    return (message if isinstance(message, str) else None), tuple(reasons)
