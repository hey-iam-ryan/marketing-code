"""Client đọc số liệu YouTube cho Analyst (T023).

Chỉ dùng thư viện chuẩn. Mô-đun **không** đọc tệp key hay biến môi trường: nơi gọi
truyền access token vào; token chỉ đi trong header ``Authorization``, không vào URL,
prompt, ``repr``, log hay thông điệp lỗi. Mọi thông điệp lỗi được thay token bằng
``<oauth-token>``.

Hai nguồn số liệu:

- YouTube Data API v3: ``videos.list`` (tiêu đề + ``statistics``) và ``channels.list``
  (subscriberCount của kênh). Chỉ cần scope ``youtube.readonly``.
- YouTube Analytics API v2: ``reports.query`` theo video (views,
  estimatedMinutesWatched, averageViewDuration, averageViewPercentage,
  subscribersGained, CTR) và theo kênh (estimatedMinutesWatched 365 ngày). Cần scope
  ``yt-analytics.readonly``.

Phân loại lỗi (theo review PR #114):

- 401: ``MetricsAuthError`` (token hết hạn/không hợp lệ). Lượt thu dừng sớm và báo
  ``token_expired``; không đánh dấu checkpoint hoàn tất.
- 403 có ``reason`` là ``forbidden``/``insufficientPermissions``: ghi ``unavailable`` cho
  đúng nhóm số liệu đó (thiếu scope/quyền); không thử lại vô hạn.
- 403 có ``reason`` quota/rate limit: ``MetricsQuotaExhausted`` (dừng lượt thu sớm).
- 429: ``MetricsRateLimited``; 5xx/408 hoặc lỗi mạng: ``MetricsTransient``. Các lỗi này
  không ghi checkpoint, lần chạy sau thử lại.
- Analytics trả 200 nhưng không có dòng dữ liệu: ``pending`` (dữ liệu có độ trễ); collector
  sẽ thử lại tới mốc checkpoint kế tiếp rồi ghi ``no_data``.
- Khi một nhóm số liệu thành ``unavailable``, ``statistics_reason``/``analytics_reason`` giữ
  lý do ngắn đã làm sạch: giai đoạn, mã HTTP và ``error.errors[].reason`` (hoặc
  ``not in response`` khi phản hồi 200 thiếu video). Không chứa token, header hay thân phản hồi.

Transport có cùng dạng với ``youtube_channel.py``::

    transport(method, url, headers, body, timeout) -> (status, headers, body)

OAuth refresh: ``access_token_for_run`` đọc **tên** biến ``YOUTUBE_REFRESH_TOKEN``,
``YOUTUBE_CLIENT_ID``, ``YOUTUBE_CLIENT_SECRET`` và đổi refresh token thành access token
một lần cho mỗi lượt chạy qua ``https://oauth2.googleapis.com/token``. Không in token,
client secret hay thân phản hồi.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from oauth_refresh import OAuthRefreshError, refresh_access_token

DEFAULT_API_BASE = "https://www.googleapis.com"
DEFAULT_ANALYTICS_BASE = "https://youtubeanalytics.googleapis.com"
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_REASON_CHARS = 120

STATUS_OK = "ok"
STATUS_UNAVAILABLE = "unavailable"
STATUS_PENDING = "pending"
STATUS_NO_DATA = "no_data"
STATUS_TOKEN_EXPIRED = "token_expired"

ENV_ACCESS_TOKEN = "YOUTUBE_ANALYST_ACCESS_TOKEN"
ENV_REFRESH_TOKEN = "YOUTUBE_REFRESH_TOKEN"
ENV_CLIENT_ID = "YOUTUBE_CLIENT_ID"
ENV_CLIENT_SECRET = "YOUTUBE_CLIENT_SECRET"

VIDEO_METRICS = (
    "views",
    "estimatedMinutesWatched",
    "averageViewDuration",
    "averageViewPercentage",
    "subscribersGained",
)
CTR_METRIC = "videoThumbnailImpressionsClickRate"
REVENUE_METRIC = "estimatedRevenue"

# transport(method, url, headers, body, timeout) -> (status, headers, body).
Transport = Callable[
    [str, str, Mapping[str, str], Optional[bytes], float],
    Tuple[int, Mapping[str, str], bytes],
]

_TRANSIENT_HTTP_CODES = frozenset({408, 429})
_UNAVAILABLE_HTTP_CODES = frozenset({400, 403, 404, 410})
# Lý do 403 lâu dài: thiếu scope/quyền, hoặc API chưa bật trong dự án Google Cloud. Lỗi kiểu
# mới của Google đặt lý do trong ``error.details[].reason`` (vd. ACCESS_TOKEN_SCOPE_INSUFFICIENT).
_SCOPE_FORBIDDEN_REASONS = frozenset({
    "forbidden",
    "insufficientPermissions",
    "ACCESS_TOKEN_SCOPE_INSUFFICIENT",
    "SERVICE_DISABLED",
    "accessNotConfigured",
})
_QUOTA_REASONS = frozenset(
    {
        "quotaExceeded",
        "rateLimitExceeded",
        "userRateLimitExceeded",
        "dailyLimitExceeded",
    }
)


class MetricsTransient(Exception):
    """Lỗi tạm thời của API: bỏ qua lượt này, lần chạy sau thử lại."""


class MetricsAuthError(MetricsTransient):
    """401: token hết hạn/không hợp lệ; dừng lượt thu sớm để báo token_expired."""


class MetricsQuotaExhausted(MetricsTransient):
    """403 quota: dừng lượt thu sớm, không thử dồn trong cùng lượt."""


class MetricsRateLimited(MetricsTransient):
    """429: dừng lượt thu sớm, lần chạy sau thử lại theo lịch."""


@dataclass(frozen=True)
class OAuthToken:
    """Access token cho một lượt chạy; ``refreshed`` chỉ để chẩn đoán, không chứa token."""

    access_token: str
    refreshed: bool = False

    def __repr__(self) -> str:
        return f"OAuthToken(refreshed={self.refreshed!r})"

    __str__ = __repr__


@dataclass(frozen=True)
class VideoMetrics:
    """Số liệu một video tại một checkpoint; ``None`` nghĩa là không có/không đọc được."""

    title: Optional[str] = None
    views: Optional[int] = None
    likes: Optional[int] = None
    comments: Optional[int] = None
    minutes_watched: Optional[float] = None
    average_view_duration: Optional[float] = None
    average_view_percentage: Optional[float] = None
    subscribers_gained: Optional[int] = None
    ctr: Optional[float] = None
    revenue: Optional[float] = None
    statistics_status: str = STATUS_OK
    analytics_status: str = STATUS_OK
    ctr_status: str = STATUS_UNAVAILABLE
    revenue_status: str = STATUS_UNAVAILABLE
    statistics_reason: Optional[str] = None
    analytics_reason: Optional[str] = None


@dataclass(frozen=True)
class ChannelMetrics:
    subscribers: Optional[int] = None
    watch_minutes: Optional[float] = None
    statistics_status: str = STATUS_OK
    analytics_status: str = STATUS_OK

    @property
    def usable(self) -> bool:
        return self.subscribers is not None or self.watch_minutes is not None


def _urllib_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: Optional[bytes],
    timeout: float,
) -> Tuple[int, Mapping[str, str], bytes]:
    """Gửi request bằng urllib; trả cả mã lỗi HTTP thay vì ném để phân loại."""
    request = urllib.request.Request(
        url, data=body, headers=dict(headers), method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), dict(response.headers), response.read(
                MAX_RESPONSE_BYTES + 1
            )
    except urllib.error.HTTPError as exc:
        with exc:
            return int(exc.code), dict(exc.headers or {}), exc.read(MAX_RESPONSE_BYTES + 1)


def access_token_for_run(
    env: Mapping[str, str],
    *,
    transport: Optional[Transport] = None,
    token_uri: str = DEFAULT_TOKEN_URI,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> OAuthToken:
    """Lấy access token cho một lượt chạy; refresh một lần nếu đủ biến môi trường.

    Thứ tự: nếu có đủ ``YOUTUBE_REFRESH_TOKEN`` + ``YOUTUBE_CLIENT_ID`` +
    ``YOUTUBE_CLIENT_SECRET`` thì gọi token endpoint; lỗi refresh mà vẫn có access token
    tĩnh thì dùng access token đó. Không có gì thì ném ``MetricsAuthError`` chỉ nêu tên
    biến. Không in hay nối thân phản hồi của token endpoint.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    static = _env_text(env, ENV_ACCESS_TOKEN)
    refresh_token = _env_text(env, ENV_REFRESH_TOKEN)
    client_id = _env_text(env, ENV_CLIENT_ID)
    client_secret = _env_text(env, ENV_CLIENT_SECRET)

    if refresh_token and client_id and client_secret:
        try:
            token = _refresh_access_token(
                refresh_token,
                client_id,
                client_secret,
                transport=transport or _urllib_transport,
                token_uri=token_uri,
                timeout=timeout,
            )
            return OAuthToken(access_token=token, refreshed=True)
        except MetricsAuthError:
            if static:
                return OAuthToken(access_token=static, refreshed=False)
            raise
    if static:
        return OAuthToken(access_token=static, refreshed=False)
    raise MetricsAuthError(
        "thiếu "
        + ENV_ACCESS_TOKEN
        + " hoặc bộ "
        + ENV_REFRESH_TOKEN
        + "/"
        + ENV_CLIENT_ID
        + "/"
        + ENV_CLIENT_SECRET
        + " (chỉ tên biến; xem docs/credentials.md)"
    )


def _refresh_access_token(
    refresh_token: str,
    client_id: str,
    client_secret: str,
    *,
    transport: Transport,
    token_uri: str,
    timeout: float,
) -> str:
    """Đổi refresh token qua helper dùng chung; mọi lỗi thành ``MetricsAuthError``.

    Analyst coi mọi lỗi refresh là ``token_expired`` (dừng lượt, báo Giám đốc); thông
    điệp của ``oauth_refresh`` chỉ nêu mã HTTP/tên kiểu ngoại lệ nên không lộ token.
    """
    try:
        refreshed = refresh_access_token(
            refresh_token,
            client_id,
            client_secret,
            transport=transport,
            token_uri=token_uri,
            timeout=timeout,
        )
    except OAuthRefreshError as exc:
        raise MetricsAuthError(str(exc)) from None
    return refreshed.access_token


class YoutubeMetricsClient:
    """Đọc số liệu video và kênh; token không bao giờ xuất hiện trong ``repr``/lỗi."""

    def __init__(
        self,
        access_token: str,
        *,
        transport: Optional[Transport] = None,
        api_base: str = DEFAULT_API_BASE,
        analytics_base: str = DEFAULT_ANALYTICS_BASE,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        revenue_enabled: bool = False,
    ) -> None:
        if not isinstance(access_token, str) or not access_token.strip():
            raise ValueError("access_token không được rỗng")
        if not isinstance(api_base, str) or not api_base.strip():
            raise ValueError("api_base không được rỗng")
        if not isinstance(analytics_base, str) or not analytics_base.strip():
            raise ValueError("analytics_base không được rỗng")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds phải > 0")
        if not isinstance(revenue_enabled, bool):
            raise ValueError("revenue_enabled phải là true/false")
        self._token = access_token.strip()
        self._api_base = api_base.rstrip("/")
        self._analytics_base = analytics_base.rstrip("/")
        self._timeout = float(timeout_seconds)
        self._transport = transport or _urllib_transport
        self._revenue_enabled = revenue_enabled

    def __repr__(self) -> str:
        return (
            f"YoutubeMetricsClient(api_base={self._api_base!r},"
            f" analytics_base={self._analytics_base!r},"
            f" revenue_enabled={self._revenue_enabled!r})"
        )

    __str__ = __repr__

    def fetch_video(
        self, video_id: str, published_at: float, captured_at: float
    ) -> VideoMetrics:
        """Đọc ``videos.list`` + Analytics của một video tại ``captured_at``."""
        _require_text("video_id", video_id)
        _require_epoch("published_at", published_at)
        _require_epoch("captured_at", captured_at)
        (
            title,
            views,
            likes,
            comments,
            stats_status,
            stats_reason,
        ) = self._fetch_statistics(video_id)
        analytics = self._fetch_video_analytics(video_id, published_at, captured_at)
        ctr, ctr_status = self._fetch_video_ctr(video_id, published_at, captured_at)
        revenue, revenue_status = self._fetch_video_revenue(
            video_id, published_at, captured_at
        )
        return VideoMetrics(
            title=title,
            views=views,
            likes=likes,
            comments=comments,
            minutes_watched=analytics[0],
            average_view_duration=analytics[1],
            average_view_percentage=analytics[2],
            subscribers_gained=analytics[3],
            ctr=ctr,
            revenue=revenue,
            statistics_status=stats_status,
            analytics_status=analytics[4],
            ctr_status=ctr_status,
            revenue_status=revenue_status,
            statistics_reason=stats_reason,
            analytics_reason=analytics[5],
        )

    def fetch_channel(self, captured_at: float) -> ChannelMetrics:
        """Đọc số người đăng ký hiện tại và số phút xem 365 ngày của kênh."""
        _require_epoch("captured_at", captured_at)
        subscribers, stats_status = self._fetch_channel_statistics()
        watch_minutes, analytics_status = self._fetch_channel_analytics(captured_at)
        return ChannelMetrics(
            subscribers=subscribers,
            watch_minutes=watch_minutes,
            statistics_status=stats_status,
            analytics_status=analytics_status,
        )

    # ------------------------------------------------------------------ Data API

    def _fetch_statistics(
        self, video_id: str
    ) -> Tuple[
        Optional[str], Optional[int], Optional[int], Optional[int], str, Optional[str]
    ]:
        query = urllib.parse.urlencode(
            {"part": "snippet,statistics", "id": video_id}
        )
        status, data, reason = self._get(
            "đọc thống kê video",
            f"{self._api_base}/youtube/v3/videos?{query}",
            reason_stage="statistics",
        )
        if status != 200:
            return None, None, None, None, _status_for(status), reason
        items = data.get("items")
        if not isinstance(items, list) or not items or not isinstance(items[0], dict):
            return (
                None,
                None,
                None,
                None,
                STATUS_UNAVAILABLE,
                _missing_reason("statistics"),
            )
        item = items[0]
        snippet = item.get("snippet")
        title = None
        if isinstance(snippet, dict) and isinstance(snippet.get("title"), str):
            title = _clean_title(snippet["title"])
        statistics = item.get("statistics")
        if not isinstance(statistics, dict):
            return (
                title,
                None,
                None,
                None,
                STATUS_UNAVAILABLE,
                _missing_reason("statistics"),
            )
        return (
            title,
            _parse_int(statistics.get("viewCount")),
            _parse_int(statistics.get("likeCount")),
            _parse_int(statistics.get("commentCount")),
            STATUS_OK,
            None,
        )

    def _fetch_channel_statistics(self) -> Tuple[Optional[int], str]:
        query = urllib.parse.urlencode({"part": "statistics", "mine": "true"})
        status, data, _reason = self._get(
            "đọc thống kê kênh", f"{self._api_base}/youtube/v3/channels?{query}"
        )
        if status != 200:
            return None, _status_for(status)
        items = data.get("items")
        if not isinstance(items, list) or not items or not isinstance(items[0], dict):
            return None, STATUS_UNAVAILABLE
        statistics = items[0].get("statistics")
        if not isinstance(statistics, dict):
            return None, STATUS_UNAVAILABLE
        return _parse_int(statistics.get("subscriberCount")), STATUS_OK

    # ------------------------------------------------------------------ Analytics

    def _fetch_video_analytics(
        self, video_id: str, published_at: float, captured_at: float
    ) -> Tuple[
        Optional[float],
        Optional[float],
        Optional[float],
        Optional[int],
        str,
        Optional[str],
    ]:
        query = self._analytics_query(
            published_at,
            captured_at,
            ",".join(VIDEO_METRICS),
            video_id=video_id,
        )
        status, data, reason = self._get(
            "đọc Analytics video",
            f"{self._analytics_base}/v2/reports?{query}",
            reason_stage="analytics",
        )
        if status != 200:
            return None, None, None, None, _status_for(status), reason
        row = _first_report_row(data)
        if row is None:
            # Analytics có độ trễ 24–72 h; chưa có dòng không có nghĩa là checkpoint xong.
            return None, None, None, None, STATUS_PENDING, None
        return (
            _parse_float(row.get("estimatedMinutesWatched")),
            _parse_float(row.get("averageViewDuration")),
            _parse_float(row.get("averageViewPercentage")),
            _parse_int(row.get("subscribersGained")),
            STATUS_OK,
            None,
        )

    def _fetch_video_ctr(
        self, video_id: str, published_at: float, captured_at: float
    ) -> Tuple[Optional[float], str]:
        query = self._analytics_query(
            published_at, captured_at, CTR_METRIC, video_id=video_id
        )
        status, data, _reason = self._get(
            "đọc CTR video", f"{self._analytics_base}/v2/reports?{query}"
        )
        if status != 200:
            return None, _status_for(status)
        row = _first_report_row(data)
        if row is None:
            # CTR là chỉ số phụ: không có dữ liệu thì ghi unavailable, không giữ checkpoint.
            return None, STATUS_UNAVAILABLE
        return _parse_float(row.get(CTR_METRIC)), STATUS_OK

    def _fetch_video_revenue(
        self, video_id: str, published_at: float, captured_at: float
    ) -> Tuple[Optional[float], str]:
        if not self._revenue_enabled:
            # Mặc định tắt: cần scope monetary riêng; ghi unavailable có chủ đích.
            return None, STATUS_UNAVAILABLE
        query = self._analytics_query(
            published_at, captured_at, REVENUE_METRIC, video_id=video_id
        )
        status, data, _reason = self._get(
            "đọc doanh thu video", f"{self._analytics_base}/v2/reports?{query}"
        )
        if status != 200:
            return None, _status_for(status)
        row = _first_report_row(data)
        if row is None:
            # Doanh thu là chỉ số phụ: không có dữ liệu thì ghi unavailable.
            return None, STATUS_UNAVAILABLE
        return _parse_float(row.get(REVENUE_METRIC)), STATUS_OK

    def _fetch_channel_analytics(
        self, captured_at: float
    ) -> Tuple[Optional[float], str]:
        end_date = dt.datetime.fromtimestamp(captured_at, dt.timezone.utc).date()
        start_date = end_date - dt.timedelta(days=364)
        query = urllib.parse.urlencode(
            {
                "ids": "channel==MINE",
                "startDate": start_date.isoformat(),
                "endDate": end_date.isoformat(),
                "metrics": "estimatedMinutesWatched",
            }
        )
        status, data, _reason = self._get(
            "đọc Analytics kênh",
            f"{self._analytics_base}/v2/reports?{query}",
        )
        if status != 200:
            return None, _status_for(status)
        row = _first_report_row(data)
        if row is None:
            return None, STATUS_PENDING
        return _parse_float(row.get("estimatedMinutesWatched")), STATUS_OK

    def _analytics_query(
        self,
        published_at: float,
        captured_at: float,
        metrics: str,
        *,
        video_id: str,
    ) -> str:
        return urllib.parse.urlencode(
            {
                "ids": "channel==MINE",
                "startDate": _utc_date(published_at),
                "endDate": _utc_date(captured_at),
                "metrics": metrics,
                "filters": f"video=={video_id}",
            }
        )

    # ------------------------------------------------------------------ HTTP

    def _get(
        self, stage: str, url: str, *, reason_stage: Optional[str] = None
    ) -> Tuple[int, dict, str]:
        """Gọi API; trả ``(status, body, reason)`` hoặc ném lỗi đã phân loại.

        ``reason`` chỉ có giá trị khi phản hồi không dùng được nhưng không phải lỗi tạm
        thời: chuỗi ngắn đã làm sạch nêu ``reason_stage`` (statistics/analytics), mã HTTP
        và ``error.errors[].reason``. Không chứa token, header hay thân phản hồi.
        """
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        try:
            status, _response_headers, raw = self._transport(
                "GET", url, headers, None, self._timeout
            )
        except Exception as exc:
            # Bắt mọi ngoại lệ của transport: thông điệp gốc có thể chứa header/token.
            raise MetricsTransient(
                self._safe(f"{stage}: lỗi mạng ({type(exc).__name__})")
            ) from None
        if isinstance(status, bool) or not isinstance(status, int):
            raise MetricsTransient(self._safe(f"{stage}: mã HTTP không hợp lệ"))
        if len(raw) > MAX_RESPONSE_BYTES:
            raise MetricsTransient(self._safe(f"{stage}: phản hồi quá lớn"))

        if status == 401:
            raise MetricsAuthError(
                self._safe(f"{stage}: HTTP 401, token hết hạn hoặc không hợp lệ")
            )
        if status == 429:
            raise MetricsRateLimited(
                self._safe(f"{stage}: HTTP 429, dừng lượt này và thử lại sau")
            )
        if status >= 500 or status == 408:
            raise MetricsTransient(self._safe(f"{stage}: HTTP {status}, thử lại sau"))
        if status == 403:
            reasons = _error_reasons(raw)
            if reasons & _QUOTA_REASONS:
                raise MetricsQuotaExhausted(
                    self._safe(f"{stage}: HTTP 403 hết hạn mức, dừng lượt này")
                )
            if reasons & _SCOPE_FORBIDDEN_REASONS:
                return status, {}, self._reason(reason_stage or stage, status, raw)
            # 403 không rõ là thiếu scope: coi là tạm thời để không bỏ checkpoint oan; kèm mã lý
            # do của API (chỉ mã đã kiểm dạng) để người vận hành biết phải sửa gì.
            codes = ", ".join(sorted(code for code in reasons if _API_CODE_RE.fullmatch(code)))
            raise MetricsTransient(
                self._safe(
                    f"{stage}: HTTP 403 không rõ nguyên nhân"
                    + (f" ({codes})" if codes else "")
                    + ", thử lại sau"
                )
            )
        if not 200 <= status < 300:
            return status, {}, self._reason(reason_stage or stage, status, raw)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise MetricsTransient(
                self._safe(f"{stage}: phản hồi không phải JSON hợp lệ")
            ) from None
        if not isinstance(data, dict):
            raise MetricsTransient(self._safe(f"{stage}: phản hồi không phải object JSON"))
        return 200, data, ""

    def _reason(self, stage: str, status: int, raw: bytes) -> str:
        """Lý do ngắn đã làm sạch cho trạng thái ``unavailable``."""
        detail = _first_error_reason(raw)
        text = f"{stage}: HTTP {status}"
        if detail:
            text = f"{text} {detail}"
        return _sanitize_reason(self._safe(text))

    def _safe(self, message: str) -> str:
        token = self._token
        if token:
            message = message.replace(f"Bearer {token}", "<oauth-token>")
            message = message.replace(token, "<oauth-token>")
        return message


# ------------------------------------------------------------------ tiện ích


def _status_for(http_status: int) -> str:
    if http_status in _UNAVAILABLE_HTTP_CODES:
        return STATUS_UNAVAILABLE
    # Mã lạ (3xx/4xx khác) không nên thử lại vô hạn: ghi unavailable cho checkpoint.
    return STATUS_UNAVAILABLE


def _missing_reason(stage: str) -> str:
    """Lý do khi phản hồi 200 nhưng thiếu đối tượng/khối số liệu cần đọc."""
    return _sanitize_reason(f"{stage}: not in response")


# Lý do API là mã ngắn kiểu ``forbidden``/``videoNotFound``/``PERMISSION_DENIED``; chuỗi khác
# (có thể là token proxy lặp lại) bị bỏ thay vì cắt ngắn, để không lưu nửa token.
_API_CODE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,39}")


def _first_error_reason(raw: bytes) -> str:
    """Lấy ``error.errors[].reason`` rồi ``error.details[].reason`` đầu tiên (fallback ``error.status``)."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return ""
    if not isinstance(data, Mapping):
        return ""
    error = data.get("error")
    if not isinstance(error, Mapping):
        return ""
    for key in ("errors", "details"):
        entries = error.get(key)
        if isinstance(entries, list):
            for entry in entries:
                if isinstance(entry, Mapping):
                    reason = entry.get("reason")
                    if isinstance(reason, str) and _API_CODE_RE.fullmatch(reason.strip()):
                        return reason.strip()
    status = error.get("status")
    if isinstance(status, str) and _API_CODE_RE.fullmatch(status.strip()):
        return status.strip()
    return ""


def _sanitize_reason(text: str, *, limit: int = MAX_REASON_CHARS) -> str:
    """Bỏ ký tự điều khiển, gộp khoảng trắng và cắt ngắn lý do."""
    printable = "".join(ch if ch.isprintable() else " " for ch in text)
    return " ".join(printable.split())[:limit]


def _error_reasons(raw: bytes) -> set[str]:
    """Đọc ``error.errors[].reason`` để phân biệt thiếu scope với quota."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return set()
    if not isinstance(data, Mapping):
        return set()
    error = data.get("error")
    if not isinstance(error, Mapping):
        return set()
    reasons: set[str] = set()
    for key in ("errors", "details"):
        entries = error.get(key)
        if isinstance(entries, list):
            for entry in entries:
                if isinstance(entry, Mapping) and isinstance(entry.get("reason"), str):
                    reasons.add(entry["reason"])
    status = error.get("status")
    if isinstance(status, str):
        reasons.add(status)
    return reasons


def _first_report_row(data: Mapping[str, object]) -> Optional[dict[str, object]]:
    headers = data.get("columnHeaders")
    rows = data.get("rows")
    if not isinstance(headers, list) or not isinstance(rows, list) or not rows:
        return None
    first = rows[0]
    if not isinstance(first, list):
        return None
    result: dict[str, object] = {}
    for index, header in enumerate(headers):
        if not isinstance(header, dict):
            continue
        name = header.get("name")
        if isinstance(name, str) and index < len(first):
            result[name] = first[index]
    return result


def _parse_int(value: object) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return int(text)
    return None


def _parse_float(value: object) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _utc_date(epoch: float) -> str:
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).date().isoformat()


def _clean_title(title: str) -> Optional[str]:
    text = " ".join(title.split())
    return text[:200] if text else None


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()


def _require_text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} phải là chuỗi không rỗng")


def _require_epoch(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} phải là số epoch giây")
