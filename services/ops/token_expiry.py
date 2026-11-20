"""Cảnh báo hạn token cho Dispatcher (việc định kỳ bằng code, không dùng LLM).

Chỉ dùng thư viện chuẩn. Mô-đun này **không** đọc tệp key, **không** giữ hay in giá trị
token: nơi gọi chỉ truyền tên token và mốc hết hạn (epoch giây). Việc gửi tin do nơi gọi
cung cấp qua hàm ``send``; ở đây không có client Telegram và không gọi mạng.

Tham chiếu: ``docs/design-phong-marketing-ai.md`` mục 4.4 và 7.8 (Dispatcher báo trước
khi token Google/Meta/X hết hạn, gửi Telegram bằng bot token của Hermes).

Ví dụ::

    state = AlertState.load("token_state.json")
    run_check(tokens, now=time.time(), state=state, send=telegram_send)
    state.save("token_state.json")
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import pathlib
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

DAY_SECONDS = 86_400.0
DEFAULT_WARN_BEFORE = (7 * int(DAY_SECONDS), 1 * int(DAY_SECONDS))
DEFAULT_REPEAT_AFTER = 24 * 3_600.0

_STATE_VERSION = 1
_KEY_SEPARATOR = "\x00"


class AlertLevel(str, Enum):
    """Mức của một cảnh báo token."""

    WARN = "warn"
    EXPIRED = "expired"
    UNKNOWN = "unknown"


_LEVEL_ORDER = {AlertLevel.EXPIRED: 0, AlertLevel.WARN: 1, AlertLevel.UNKNOWN: 2}


class AlertSendError(RuntimeError):
    """Gửi cảnh báo thất bại.

    Trạng thái ``AlertState`` **không** được đánh dấu cho các cảnh báo trong lượt này,
    nên lần chạy sau sẽ báo lại. Ngoại lệ gốc nằm trong ``__cause__``.
    """


@dataclass(frozen=True)
class TokenInfo:
    """Một token do nơi gọi truyền vào: chỉ tên và hạn, tuyệt đối không có giá trị token.

    ``expires_at`` là epoch giây; ``None`` nghĩa là chưa rõ hạn.
    """

    name: str
    expires_at: float | None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("name phải là chuỗi không rỗng")
        if self.expires_at is None:
            return
        if isinstance(self.expires_at, bool) or not isinstance(
            self.expires_at, (int, float)
        ):
            raise TypeError("expires_at phải là số epoch giây hoặc None")
        value = float(self.expires_at)
        if not math.isfinite(value):
            raise ValueError("expires_at phải là số hữu hạn (epoch giây)")
        object.__setattr__(self, "expires_at", value)


@dataclass(frozen=True)
class TokenAlert:
    """Một cảnh báo đã đánh giá cho một token.

    ``seconds_remaining`` âm hoặc bằng 0 khi đã hết hạn; ``None`` khi chưa rõ hạn.
    ``threshold_seconds`` chỉ có với mức ``warn``.
    """

    name: str
    level: AlertLevel
    expires_at: float | None
    seconds_remaining: float | None
    threshold_seconds: float | None = None

    def state_key(self) -> str:
        """Khóa trạng thái ổn định cho cặp (token, ngưỡng) hoặc (token, mức)."""
        if self.level is AlertLevel.WARN:
            return f"{self.name}{_KEY_SEPARATOR}warn{_KEY_SEPARATOR}{self.threshold_seconds!r}"
        return f"{self.name}{_KEY_SEPARATOR}{self.level.value}"


@dataclass
class AlertState:
    """Bộ nhớ chống báo lặp, lưu/đọc được qua JSON.

    ``sent``: khóa cảnh báo -> epoch giây lần gửi gần nhất.
    ``expiry``: tên token -> hạn đã thấy lần trước (dùng để phát hiện gia hạn).
    """

    sent: dict[str, float] = field(default_factory=dict)
    expiry: dict[str, float | None] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Biểu diễn JSON-safe của trạng thái."""
        return {
            "version": _STATE_VERSION,
            "sent": dict(self.sent),
            "expiry": dict(self.expiry),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertState":
        """Dựng lại trạng thái từ mapping; từ chối dữ liệu sai kiểu/phiên bản lạ."""
        if not isinstance(data, Mapping):
            raise TypeError("dữ liệu trạng thái phải là mapping")
        version = data.get("version", _STATE_VERSION)
        if version != _STATE_VERSION:
            raise ValueError(f"phiên bản trạng thái không hỗ trợ: {version!r}")
        sent_raw = data.get("sent", {})
        expiry_raw = data.get("expiry", {})
        if not isinstance(sent_raw, Mapping) or not isinstance(expiry_raw, Mapping):
            raise TypeError("sent và expiry phải là mapping")

        sent: dict[str, float] = {}
        for key, value in sent_raw.items():
            if not isinstance(key, str):
                raise TypeError("khóa trong sent phải là chuỗi")
            sent[key] = _require_number("sent", value)

        expiry: dict[str, float | None] = {}
        for key, value in expiry_raw.items():
            if not isinstance(key, str):
                raise TypeError("khóa trong expiry phải là chuỗi")
            expiry[key] = None if value is None else _require_number("expiry", value)

        return cls(sent=sent, expiry=expiry)

    def to_json(self) -> str:
        """Chuỗi JSON của trạng thái (chỉ có tên token và mốc thời gian)."""
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> "AlertState":
        """Đọc trạng thái từ chuỗi JSON."""
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSON trạng thái không hợp lệ: {exc}") from exc
        return cls.from_dict(data)

    def save(self, path: str | pathlib.Path) -> None:
        """Ghi trạng thái ra tệp UTF-8 một cách nguyên tử (do nơi gọi chọn đường dẫn).

        Ghi ra tệp tạm cùng thư mục rồi ``os.replace``: nếu tiến trình chết giữa chừng
        thì tệp cũ còn nguyên. Tệp JSON hỏng sẽ làm lượt kiểm tra sau ném lỗi khi đọc
        và việc báo hạn token im lặng ngừng.
        """
        target = pathlib.Path(path)
        fd, tmp_name = tempfile.mkstemp(
            dir=target.parent, prefix=f".{target.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(self.to_json())
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp_name)
            raise

    @classmethod
    def load(cls, path: str | pathlib.Path) -> "AlertState":
        """Đọc trạng thái từ tệp; ném ``FileNotFoundError`` nếu chưa có."""
        text = pathlib.Path(path).read_text(encoding="utf-8")
        return cls.from_json(text)


@dataclass(frozen=True)
class CheckOutcome:
    """Kết quả một lượt ``run_check``."""

    alerts: list[TokenAlert]
    new_alerts: list[TokenAlert]
    message: str | None
    sent: bool


def check_tokens(
    tokens: Iterable[TokenInfo],
    now: float,
    warn_before_seconds: Iterable[float] = DEFAULT_WARN_BEFORE,
) -> list[TokenAlert]:
    """Đánh giá hạn của mọi token và trả cảnh báo, sắp xếp theo độ gấp.

    - ``expired``: hạn đã qua (kể cả đúng mốc ``now``).
    - ``warn``: còn lại trong ngưỡng gần nhất đã vượt; mỗi token tối đa một cảnh báo
      ``warn`` mỗi lượt (ngưỡng chặt nhất), nên tên token không lặp trong tin nhắn.
    - ``unknown``: ``expires_at is None``.

    Thứ tự: hết hạn (quá hạn lâu nhất trước), rồi ``warn`` (ít thời gian còn lại
    trước), rồi ``unknown``.
    """
    now_value = _require_number("now", now)
    thresholds = _normalise_thresholds(warn_before_seconds)
    alerts: list[TokenAlert] = []

    for token in _require_tokens(tokens):
        if token.expires_at is None:
            alerts.append(TokenAlert(token.name, AlertLevel.UNKNOWN, None, None))
            continue
        remaining = token.expires_at - now_value
        if remaining <= 0:
            alerts.append(
                TokenAlert(token.name, AlertLevel.EXPIRED, token.expires_at, remaining)
            )
            continue
        crossed = [threshold for threshold in thresholds if remaining <= threshold]
        if crossed:
            alerts.append(
                TokenAlert(
                    token.name,
                    AlertLevel.WARN,
                    token.expires_at,
                    remaining,
                    min(crossed),
                )
            )

    alerts.sort(key=_urgency_key)
    return alerts


def format_message(alerts: Iterable[TokenAlert]) -> str:
    """Soạn tin nhắn tiếng Anh ngắn cho Telegram.

    Chỉ nêu tên token, thời gian còn lại và việc cần làm; không chứa giá trị token và
    không in mốc hạn thô. Trả chuỗi rỗng khi không có cảnh báo.
    """
    alert_list = list(alerts)
    for alert in alert_list:
        if not isinstance(alert, TokenAlert):
            raise TypeError("mỗi phần tử của alerts phải là TokenAlert")
    if not alert_list:
        return ""

    lines = ["Token expiry warning:"]
    for alert in sorted(alert_list, key=_urgency_key):
        if alert.level is AlertLevel.EXPIRED:
            lines.append(
                f"- {alert.name}: EXPIRED. Renew or re-authorize now."
            )
        elif alert.level is AlertLevel.WARN:
            lines.append(
                f"- {alert.name}: about {format_duration(alert.seconds_remaining)}"
                f" left (threshold {format_duration(alert.threshold_seconds)})."
                " Renew or re-authorize."
            )
        else:
            lines.append(
                f"- {alert.name}: expiry unknown. Check and update the expiry"
                " or re-authorize."
            )
    return "\n".join(lines)


def format_duration(seconds: float) -> str:
    """Đổi số giây thành cụm tiếng Anh gần đúng: ngày, giờ hoặc phút (làm tròn lên)."""
    value = _require_number("seconds", seconds)
    if value >= DAY_SECONDS:
        return _plural(math.ceil(value / DAY_SECONDS), "day")
    if value >= 3_600:
        return _plural(math.ceil(value / 3_600), "hour")
    if value >= 60:
        return _plural(math.ceil(value / 60), "minute")
    return "under 1 minute"


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def run_check(
    tokens: Iterable[TokenInfo],
    now: float,
    state: AlertState,
    send: Callable[[str], None],
    *,
    warn_before_seconds: Iterable[float] = DEFAULT_WARN_BEFORE,
    repeat_after_seconds: float = DEFAULT_REPEAT_AFTER,
) -> CheckOutcome:
    """Kiểm tra token, chỉ gửi cảnh báo mới, cập nhật trạng thái chống lặp.

    Quy tắc:
    - ``warn``/``unknown``: mỗi (token, ngưỡng) hoặc (token, mức) chỉ gửi một lần.
    - ``expired``: gửi một lần, sau đó nhắc lại khi đã qua ``repeat_after_seconds``
      (mặc định 24 giờ).
    - Token được gia hạn (hạn mới xa hơn hạn đã thấy) thì xóa trạng thái cũ của token.
    - Nếu ``send`` ném lỗi: không đánh dấu đã báo và ném ``AlertSendError`` để nơi gọi
      xử lý (lần chạy sau sẽ báo lại).
    """
    if not isinstance(state, AlertState):
        raise TypeError("state phải là AlertState")
    if not callable(send):
        raise TypeError("send phải là hàm gọi được")
    repeat_after = _require_number("repeat_after_seconds", repeat_after_seconds)
    if repeat_after < 0:
        raise ValueError("repeat_after_seconds phải >= 0")

    token_list = _require_tokens(tokens)
    now_value = _require_number("now", now)
    alerts = check_tokens(token_list, now_value, warn_before_seconds)

    for token in token_list:
        _forget_renewed(state, token)

    new_alerts = [
        alert
        for alert in alerts
        if _should_send(state, alert, now_value, repeat_after)
    ]

    # Ghi hạn hiện tại cho mọi token, kể cả token không có cảnh báo, để lần sau phát
    # hiện được gia hạn. Việc này an toàn kể cả khi gửi tin thất bại.
    for token in token_list:
        state.expiry[token.name] = token.expires_at

    if not new_alerts:
        return CheckOutcome(alerts=alerts, new_alerts=[], message=None, sent=False)

    message = format_message(new_alerts)
    try:
        send(message)
    except Exception as exc:
        raise AlertSendError(
            "Gửi cảnh báo token thất bại; trạng thái chưa đánh dấu để lần sau báo lại"
        ) from exc

    for alert in new_alerts:
        state.sent[alert.state_key()] = now_value

    return CheckOutcome(
        alerts=alerts, new_alerts=new_alerts, message=message, sent=True
    )


# --------------------------------------------------------------------- nội bộ


def _urgency_key(alert: TokenAlert) -> tuple[int, float, str]:
    remaining = alert.seconds_remaining
    return (
        _LEVEL_ORDER[alert.level],
        math.inf if remaining is None else remaining,
        alert.name,
    )


def _should_send(
    state: AlertState, alert: TokenAlert, now: float, repeat_after: float
) -> bool:
    last = state.sent.get(alert.state_key())
    if last is None:
        return True
    if alert.level is AlertLevel.EXPIRED:
        return now - last >= repeat_after
    return False


def _forget_renewed(state: AlertState, token: TokenInfo) -> None:
    """Xóa cảnh báo cũ của token khi hạn mới xa hơn hạn đã thấy lần trước."""
    if token.name not in state.expiry:
        return
    previous = state.expiry[token.name]
    current = token.expires_at
    if current is None:
        return
    if previous is None or current > previous:
        prefix = f"{token.name}{_KEY_SEPARATOR}"
        for key in [key for key in state.sent if key.startswith(prefix)]:
            del state.sent[key]


def _normalise_thresholds(value: Iterable[float]) -> tuple[float, ...]:
    if isinstance(value, (str, bytes)) or isinstance(value, (int, float)):
        raise TypeError("warn_before_seconds phải là danh sách số giây")
    try:
        raw = list(value)
    except TypeError as exc:
        raise TypeError("warn_before_seconds phải là danh sách số giây") from exc
    if not raw:
        raise ValueError("warn_before_seconds phải có ít nhất một ngưỡng")

    thresholds: set[float] = set()
    for item in raw:
        seconds = _require_number("ngưỡng", item)
        if seconds <= 0:
            raise ValueError("mỗi ngưỡng phải > 0")
        thresholds.add(seconds)
    return tuple(sorted(thresholds, reverse=True))


def _require_tokens(tokens: Iterable[TokenInfo]) -> list[TokenInfo]:
    if isinstance(tokens, (str, bytes)) or isinstance(tokens, TokenInfo):
        raise TypeError("tokens phải là danh sách TokenInfo")
    try:
        items = list(tokens)
    except TypeError as exc:
        raise TypeError("tokens phải là danh sách TokenInfo") from exc

    names: set[str] = set()
    for item in items:
        if not isinstance(item, TokenInfo):
            raise TypeError("mỗi phần tử của tokens phải là TokenInfo")
        if item.name in names:
            raise ValueError(f"tên token bị trùng: {item.name!r}")
        names.add(item.name)
    return items


def _require_number(label: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} phải là số (int hoặc float)")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} phải là số hữu hạn")
    return result
