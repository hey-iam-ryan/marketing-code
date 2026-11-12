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
  subscribersGained) và theo kênh (estimatedMinutesWatched 365 ngày). Cần scope
  ``yt-analytics.readonly``.

Phân loại lỗi:

- 401/403/404 hoặc 400: ghi trạng thái ``unavailable`` cho nhóm số liệu đó. Thiếu scope
  không làm sập lượt thu và **không** thử lại vô hạn.
- 408/429/5xx hoặc lỗi mạng: ném ``MetricsTransient``; checkpoint **không** được ghi và
  lần chạy sau thử lại (checkpoint vẫn chỉ ghi một lần khi thành công).
- Phản hồi 2xx nhưng JSON hỏng: coi là tạm thời, thử lại sau.

Transport có cùng dạng với ``youtube_channel.py``::

    transport(method, url, headers, body, timeout) -> (status, headers, body)
"""
from __future__ import annotations

import datetime as dt
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

DEFAULT_API_BASE = "https://www.googleapis.com"
DEFAULT_ANALYTICS_BASE = "https://youtubeanalytics.googleapis.com"
DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

STATUS_OK = "ok"
STATUS_UNAVAILABLE = "unavailable"

VIDEO_METRICS = (
    "views",
    "estimatedMinutesWatched",
    "averageViewDuration",
    "averageViewPercentage",
    "subscribersGained",
)

# transport(method, url, headers, body, timeout) -> (status, headers, body).
Transport = Callable[
    [str, str, Mapping[str, str], Optional[bytes], float],
    Tuple[int, Mapping[str, str], bytes],
]

_TRANSIENT_HTTP_CODES = frozenset({408, 429})
_UNAVAILABLE_HTTP_CODES = frozenset({400, 401, 403, 404, 410})


class MetricsTransient(Exception):
    """Lỗi tạm thời của API: bỏ qua lượt này, lần chạy sau thử lại."""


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
    statistics_status: str = STATUS_OK
    analytics_status: str = STATUS_OK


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
    ) -> None:
        if not isinstance(access_token, str) or not access_token.strip():
            raise ValueError("access_token không được rỗng")
        if not isinstance(api_base, str) or not api_base.strip():
            raise ValueError("api_base không được rỗng")
        if not isinstance(analytics_base, str) or not analytics_base.strip():
            raise ValueError("analytics_base không được rỗng")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds phải > 0")
        self._token = access_token.strip()
        self._api_base = api_base.rstrip("/")
        self._analytics_base = analytics_base.rstrip("/")
        self._timeout = float(timeout_seconds)
        self._transport = transport or _urllib_transport

    def __repr__(self) -> str:
        return (
            f"YoutubeMetricsClient(api_base={self._api_base!r},"
            f" analytics_base={self._analytics_base!r})"
        )

    __str__ = __repr__

    def fetch_video(
        self, video_id: str, published_at: float, captured_at: float
    ) -> VideoMetrics:
        """Đọc ``videos.list`` + báo cáo Analytics của một video tại ``captured_at``."""
        _require_text("video_id", video_id)
        _require_epoch("published_at", published_at)
        _require_epoch("captured_at", captured_at)
        title, views, likes, comments, stats_status = self._fetch_statistics(video_id)
        analytics = self._fetch_video_analytics(video_id, published_at, captured_at)
        return VideoMetrics(
            title=title,
            views=views,
            likes=likes,
            comments=comments,
            minutes_watched=analytics[0],
            average_view_duration=analytics[1],
            average_view_percentage=analytics[2],
            subscribers_gained=analytics[3],
            statistics_status=stats_status,
            analytics_status=analytics[4],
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
    ) -> Tuple[Optional[str], Optional[int], Optional[int], Optional[int], str]:
        query = urllib.parse.urlencode(
            {"part": "snippet,statistics", "id": video_id, "maxResults": "1"}
        )
        status, data = self._get("đọc thống kê video", f"{self._api_base}/youtube/v3/videos?{query}")
        if status != 200:
            return None, None, None, None, _status_for(status)
        items = data.get("items")
        if not isinstance(items, list) or not items or not isinstance(items[0], dict):
            return None, None, None, None, STATUS_UNAVAILABLE
        item = items[0]
        snippet = item.get("snippet")
        title = None
        if isinstance(snippet, dict) and isinstance(snippet.get("title"), str):
            title = _clean_title(snippet["title"])
        statistics = item.get("statistics")
        if not isinstance(statistics, dict):
            return title, None, None, None, STATUS_UNAVAILABLE
        return (
            title,
            _parse_int(statistics.get("viewCount")),
            _parse_int(statistics.get("likeCount")),
            _parse_int(statistics.get("commentCount")),
            STATUS_OK,
        )

    def _fetch_channel_statistics(self) -> Tuple[Optional[int], str]:
        query = urllib.parse.urlencode({"part": "statistics", "mine": "true"})
        status, data = self._get(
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
    ]:
        query = urllib.parse.urlencode(
            {
                "ids": "channel==MINE",
                "startDate": _utc_date(published_at),
                "endDate": _utc_date(captured_at),
                "metrics": ",".join(VIDEO_METRICS),
                "filters": f"video=={video_id}",
            }
        )
        status, data = self._get(
            "đọc Analytics video",
            f"{self._analytics_base}/v2/reports?{query}",
        )
        if status != 200:
            return None, None, None, None, _status_for(status)
        row = _first_report_row(data)
        if row is None:
            return None, None, None, None, STATUS_OK
        return (
            _parse_float(row.get("estimatedMinutesWatched")),
            _parse_float(row.get("averageViewDuration")),
            _parse_float(row.get("averageViewPercentage")),
            _parse_int(row.get("subscribersGained")),
            STATUS_OK,
        )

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
        status, data = self._get(
            "đọc Analytics kênh",
            f"{self._analytics_base}/v2/reports?{query}",
        )
        if status != 200:
            return None, _status_for(status)
        row = _first_report_row(data)
        if row is None:
            return None, STATUS_OK
        return _parse_float(row.get("estimatedMinutesWatched")), STATUS_OK

    # ------------------------------------------------------------------ HTTP

    def _get(self, stage: str, url: str) -> Tuple[int, dict]:
        """Gọi API; trả ``(status, body)`` hoặc ném ``MetricsTransient``."""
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
        if status in _TRANSIENT_HTTP_CODES or status >= 500:
            raise MetricsTransient(self._safe(f"{stage}: HTTP {status}, thử lại sau"))
        if len(raw) > MAX_RESPONSE_BYTES:
            raise MetricsTransient(self._safe(f"{stage}: phản hồi quá lớn"))
        if not 200 <= status < 300:
            return status, {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise MetricsTransient(
                self._safe(f"{stage}: phản hồi không phải JSON hợp lệ")
            ) from None
        if not isinstance(data, dict):
            raise MetricsTransient(self._safe(f"{stage}: phản hồi không phải object JSON"))
        return 200, data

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
    # Mã lạ (3xx, 4xx khác) không nên thử lại vô hạn: ghi unavailable cho checkpoint.
    return STATUS_UNAVAILABLE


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


def _require_text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} phải là chuỗi không rỗng")


def _require_epoch(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} phải là số epoch giây")
