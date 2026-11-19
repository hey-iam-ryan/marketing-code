"""Client chat dùng chung cho các vai trò LLM của gói ``content`` (T030, T032).

Mặc định chỉ nhận model OpenRouter ``:free``; dây chuyền chữ có thể chọn OpenCode Go.
Key và tên model chỉ đọc từ **tên biến môi trường**; key chỉ đi trong header
``Authorization``, không vào prompt, log, ``repr`` hay thông điệp lỗi.

Lớp ``ChatClient`` giữ phần vận chuyển HTTP, kiểm tra model theo provider, đếm request và
phân loại lỗi hạn mức. ``content.scoring`` dùng lại lớp này cho vai trò ``cheap``;
``content.run_text`` dùng cho ``writer-vn`` và ``reviewer``.

Phân loại lỗi hạn mức: HTTP 402/429, phản hồi báo hết quota/rate limit, hoặc chạm trần
request của lượt chạy đều thành ``QuotaExhausted`` (``BudgetExceeded`` là con của nó).
Nơi gọi dừng job, không gọi thêm và không dùng model dự phòng.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from content.http import (
    MAX_RESPONSE_BYTES,
    USER_AGENT,
    Transport,
    default_transport,
)

ENV_API_KEY = "OPENROUTER_API_KEY"
# Sinh kịch bản dài (hàng nghìn token) mất hơn mốc 20 giây dùng cho fetch nguồn.
LLM_TIMEOUT_SECONDS = 180.0
LONG_OUTPUT_TIMEOUT_SECONDS = 600.0
ENV_TEXT_PROVIDER = "TEXT_LLM_PROVIDER"
# T052: provider riêng cho vai trò motion (kế hoạch cảnh JSON). Tách khỏi dây chuyền chữ
# để Ops có thể chạy motion trên OpenCode Go trong khi writer/reviewer vẫn OpenRouter.
ENV_MOTION_PROVIDER = "MOTION_LLM_PROVIDER"
# T063: provider riêng cho vai trò frame-review. Mặc định OpenCode Go vì đó là model
# vision đã qua POC; để trống cũng là opencode-go (khác motion).
ENV_FRAME_REVIEW_PROVIDER = "FRAME_REVIEW_LLM_PROVIDER"
DEFAULT_FRAME_REVIEW_PROVIDER = "opencode-go"
# T070 slice 2: provider riêng cho vai trò render-director (Đạo diễn dựng). Cùng model
# vision đã qua POC của T063; để trống cũng là opencode-go.
ENV_RENDER_DIRECTOR_PROVIDER = "RENDER_DIRECTOR_LLM_PROVIDER"
DEFAULT_RENDER_DIRECTOR_PROVIDER = "opencode-go"
DEFAULT_API_URL = "https://openrouter.ai/api/v1/chat/completions"
PROVIDERS = {
    "openrouter": {
        "key_env": ENV_API_KEY,
        "url": DEFAULT_API_URL,
        "require_free": True,
        "reasoning": True,
        "session_header": None,
        "models": None,
    },
    "opencode-go": {
        "key_env": "OPENCODE_API_KEY",
        "url": "https://opencode.ai/inference/go/openai/v1/chat/completions",
        "require_free": False,
        "reasoning": False,
        # Cổng OpenCode Go từ chối request thiếu header phiên (400 MissingSessionID).
        "session_header": "x-opencode-session",
        "models": frozenset({
            "deepseek-v4.1-flash", "deepseek-v4-pro", "glm-5.3-flash", "glm-5.3",
            "glm-5.2", "kimi-k3.1-pro", "kimi-k3", "kimi-k2.7-code", "qwen3.8-max",
            "qwen3.8-flash", "qwen3.7-plus",
        }),
    },
}
DEFAULT_MAX_REQUESTS = 2
MAX_TEXT_REQUESTS_LIMIT = 10
ENV_TEXT_MAX_REQUESTS = "TEXT_LLM_MAX_REQUESTS"
# Review frame gửi một request cho mỗi frame và tối đa một lượt hỏi lại: trần rộng hơn
# dây chuyền chữ nhưng vẫn có hạn cứng để một video không đốt bao nhiêu request cũng được.
MAX_FRAME_REVIEW_REQUESTS = 24
ENV_FRAME_REVIEW_MAX_REQUESTS = "FRAME_REVIEW_MAX_REQUESTS"
# Đạo diễn dựng xem tối đa 8 cảnh, mỗi cảnh một ảnh ghép và tối đa một lượt hỏi lại,
# nên trần 24 request là hạn cứng rộng hơn nhu cầu thực (8 cảnh × 2 = 16).
MAX_RENDER_DIRECTOR_REQUESTS = 24

# Vai trò -> tên biến môi trường chứa model id (chỉ tên, không bao giờ giá trị key).
ROLE_MODEL_ENVS = {
    "writer-vn": "MODEL_WRITER_VN",
    "reviewer": "MODEL_REVIEWER",
    "cheap": "MODEL_CHEAP",
    "motion": "MODEL_MOTION",
    "frame-review": "MODEL_FRAME_REVIEW",
    "render-director": "MODEL_RENDER_DIRECTOR",
}
# Trần request mỗi vai trò cho dây chuyền chữ: writer cần 1 lần viết + 2 lần sửa lỗi +
# 1 lần sửa theo Brand Guard; reviewer cần chấm lần đầu + chấm lại sau khi sửa.
# frame-review: 9 frame mặc định, mỗi frame tối đa 2 request (lần đầu + hỏi lại).
# render-director: 8 cảnh mặc định, mỗi cảnh tối đa 2 request (lần đầu + hỏi lại).
DEFAULT_ROLE_MAX_REQUESTS = {
    "writer-vn": 4,
    "reviewer": 4,
    "cheap": DEFAULT_MAX_REQUESTS,
    "motion": 3,
    "frame-review": 18,
    "render-director": 16,
}
# Vai trò có biến trần request riêng; vai trò khác dùng TEXT_LLM_MAX_REQUESTS như trước.
ROLE_MAX_REQUESTS_ENVS = {"frame-review": ENV_FRAME_REVIEW_MAX_REQUESTS}

_QUOTA_HINTS = re.compile(
    r"quota|rate[ -]?limit|free-models-per-day|insufficient[ _-]credit|exhaust",
    re.IGNORECASE,
)
# T059: thông điệp lỗi của provider được làm sạch trước khi vào ModelError: bỏ ký tự điều
# khiển, gộp khoảng trắng, tối đa 200 ký tự. Chỉ đọc ``error.message``; không bao giờ đọc
# header, key hay thân request.
MAX_PROVIDER_ERROR_CHARS = 200
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class LLMError(Exception):
    """Lỗi cấu hình, gọi model hoặc đầu ra model không dùng được."""


class ModelConfigError(LLMError):
    """Thiếu key/tên model, model không hợp lệ hoặc cấu hình vai trò sai."""


class ModelError(LLMError):
    """Lời gọi model thất bại (mạng, HTTP, phản hồi không đọc được)."""


class ModelOutputError(LLMError):
    """Đầu ra không phải JSON đúng schema (kể cả bị chỉ dẫn trong dữ liệu điều khiển)."""


class QuotaExhausted(LLMError):
    """Hết hạn mức (HTTP 402/429, quota, hoặc trần request); phải dừng job."""


class BudgetExceeded(QuotaExhausted):
    """Đã chạm trần số request của lượt chạy."""


def json_data_text(value: object) -> str:
    """JSON an toàn để nhúng vào prompt: escape ``<``/``>`` nên không thể đóng khối dữ liệu."""
    text = json.dumps(value, ensure_ascii=False, indent=2)
    return text.replace("<", "\\u003c").replace(">", "\\u003e")


def extract_json_text(content: str) -> Any:
    """Nhận JSON trần hoặc đúng một khối ```json ...```; ngoài ra từ chối."""
    text = content.strip()
    if not text:
        raise ModelOutputError("model trả nội dung rỗng")
    if text.startswith("```"):
        lines = text.splitlines()
        if (
            len(lines) < 3
            or lines[0].strip().casefold() not in {"```", "```json"}
            or lines[-1].strip() != "```"
        ):
            raise ModelOutputError("khối markdown không đúng dạng ```json ... ```")
        text = "\n".join(lines[1:-1]).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ModelOutputError(
            "model trả nội dung không phải JSON hợp lệ "
            f"({exc.msg} tại dòng {exc.lineno})"
        ) from None


# Content part ảnh chỉ nhận data URI của ảnh mà code cắt ra (JPEG/PNG/WebP). Không nhận
# URL mạng: review frame không bao giờ tải ảnh từ Internet.
_ALLOWED_IMAGE_PREFIXES = (
    "data:image/jpeg;base64,",
    "data:image/png;base64,",
    "data:image/webp;base64,",
)
_ALLOWED_IMAGE_DETAILS = frozenset({"low", "high", "auto"})


def _normalise_content(content: object, *, index: int) -> object:
    """Giữ nguyên content chuỗi; kiểm và sao chép danh sách content part của OpenAI.

    Chỉ nhận ``text`` và ``image_url`` với data URI ảnh. Thông điệp lỗi chỉ nêu vị trí,
    không chép nội dung/URL/bytes ảnh, để ảnh và key không bao giờ vào log.
    """
    if isinstance(content, str):
        return content
    if not isinstance(content, (list, tuple)):
        raise ValueError(
            f"messages[{index}].content phải là chuỗi hoặc danh sách content part"
        )
    if not content:
        raise ValueError(f"messages[{index}].content không được rỗng")
    parts: list[dict[str, object]] = []
    for part_index, part in enumerate(content):
        where = f"messages[{index}].content[{part_index}]"
        if not isinstance(part, Mapping):
            raise ValueError(f"{where} phải là object")
        kind = part.get("type")
        if kind == "text":
            text = part.get("text")
            if not isinstance(text, str):
                raise ValueError(f"{where}.text phải là chuỗi")
            parts.append({"type": "text", "text": text})
        elif kind == "image_url":
            image = part.get("image_url")
            if not isinstance(image, Mapping):
                raise ValueError(f"{where}.image_url phải là object")
            url = image.get("url")
            if not isinstance(url, str) or not url.startswith(_ALLOWED_IMAGE_PREFIXES):
                raise ValueError(
                    f"{where}.image_url.url phải là data URI ảnh JPEG, PNG hoặc WebP"
                )
            entry: dict[str, object] = {"url": url}
            detail = image.get("detail")
            if detail is not None:
                if not isinstance(detail, str) or detail not in _ALLOWED_IMAGE_DETAILS:
                    raise ValueError(f"{where}.image_url.detail phải là low, high hoặc auto")
                entry["detail"] = detail
            parts.append({"type": "image_url", "image_url": entry})
        else:
            raise ValueError(f"{where}.type phải là 'text' hoặc 'image_url'")
    return parts


def _normalise_messages(
    messages: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    """Sao chép message và chuẩn hoá content; content chuỗi giữ nguyên hành vi cũ."""
    result: list[dict[str, object]] = []
    for index, message in enumerate(messages):
        if not isinstance(message, Mapping):
            raise ValueError(f"messages[{index}] phải là object")
        item = dict(message)
        item["content"] = _normalise_content(message.get("content"), index=index)
        result.append(item)
    return result


def _is_quota_error(error: object) -> bool:
    """Nhận diện lỗi hạn mức trong object ``error`` của OpenRouter mà không in nội dung."""
    parts: list[str] = []
    stack: list[object] = [error]
    while stack:
        item = stack.pop()
        if isinstance(item, Mapping):
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        elif isinstance(item, str):
            parts.append(item)
        elif isinstance(item, int) and item in (402, 429):
            return True
    return bool(_QUOTA_HINTS.search(" ".join(parts)))


def _raw_quota_hint(raw: object) -> bool:
    """Đọc thân phản hồi lỗi để nhận diện quota; không ném và không in nội dung."""
    if not isinstance(raw, (bytes, bytearray)):
        return False
    try:
        payload = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    if isinstance(payload, Mapping):
        return _is_quota_error(payload.get("error") or payload)
    return _is_quota_error(payload)


def _clean_provider_text(value: str) -> str:
    """Bỏ ký tự điều khiển, gộp khoảng trắng và cắt còn tối đa 200 ký tự."""
    text = _CONTROL_CHARS.sub(" ", value)
    return " ".join(text.split())[:MAX_PROVIDER_ERROR_CHARS]


_TOKEN_LIKE = re.compile(r"[A-Za-z0-9_-]{32,}")


def _redact_secrets(text: str, api_key: str) -> str:
    """Che key của chính client và mọi chuỗi dài giống token trong thông điệp provider.

    Provider hoặc proxy có thể lặp lại key/thân request trong ``error.message``; thông điệp
    lỗi đi ra stderr, log và báo cáo Server check nên không được mang key.
    """
    if not text:
        return text
    if api_key:
        text = text.replace(api_key, "[đã che]")
    return _TOKEN_LIKE.sub("[đã che]", text)


def _provider_error_message(raw: object) -> str:
    """Đọc ``error.message`` trong thân JSON của provider; dạng khác trả chuỗi rỗng.

    Chỉ nhận object ``error`` có ``message`` dạng chuỗi. ``error`` dạng chuỗi có thể là key
    hoặc nội dung không an toàn nên không bao giờ được chép vào thông điệp lỗi.
    """
    if not isinstance(raw, (bytes, bytearray)):
        return ""
    try:
        payload = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return ""
    if not isinstance(payload, Mapping):
        return ""
    error = payload.get("error")
    if not isinstance(error, Mapping):
        return ""
    message = error.get("message")
    if not isinstance(message, str):
        return ""
    return _clean_provider_text(message)


# T059 follow-up: OpenRouter trả 404 với thông điệp này khi model tồn tại nhưng không
# endpoint nào hỗ trợ response_format (JSON mode). Marker so khớp không phân biệt hoa thường.
_NO_ENDPOINT_PARAMETERS_MARKER = (
    "no endpoints found that can handle the requested parameters"
)


# Chỉ vai trò ``cheap`` (stories/scoring) được gửi lại không JSON mode: các vai trò có hạn giờ
# theo cảnh/frame (frame-review, render-director, motion) không được nhân đôi thời gian chờ.
_JSON_MODE_FALLBACK_ROLES = frozenset({"cheap"})


def _json_mode_unsupported(raw: object) -> bool:
    """404 của OpenRouter báo không endpoint nào nhận tham số của request (JSON mode)."""
    return _NO_ENDPOINT_PARAMETERS_MARKER in _provider_error_message(raw).casefold()


def _request_limit(role: str) -> int:
    """Trần cứng số request của một vai trò (frame-review cần nhiều hơn dây chuyền chữ)."""
    if role == "frame-review":
        return MAX_FRAME_REVIEW_REQUESTS
    if role == "render-director":
        return MAX_RENDER_DIRECTOR_REQUESTS
    return MAX_TEXT_REQUESTS_LIMIT


def _validate_max_requests(
    value: object, *, name: str, limit: int = MAX_TEXT_REQUESTS_LIMIT
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ModelConfigError(f"{name} phải là số nguyên")
    if not 1 <= value <= limit:
        raise ModelConfigError(f"{name} phải trong khoảng 1–{limit}")
    return value


def _max_requests_from_env(
    env: Mapping[str, str],
    default: int,
    *,
    name: str = ENV_TEXT_MAX_REQUESTS,
    limit: int = MAX_TEXT_REQUESTS_LIMIT,
) -> int:
    raw = str(env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ModelConfigError(f"{name} phải là số nguyên") from None
    return _validate_max_requests(value, name=name, limit=limit)


class ChatClient:
    """Một vai trò chat completion: kiểm tra model, trần request, key không rò rỉ."""

    def __init__(
        self,
        transport: Transport,
        *,
        api_key: str,
        model: str,
        api_url: str | None = None,
        max_requests: int = DEFAULT_MAX_REQUESTS,
        timeout: float = LLM_TIMEOUT_SECONDS,
        role: str = "llm",
        reasoning_effort: str | None = "low",
        provider: str = "openrouter",
    ) -> None:
        if not callable(transport):
            raise ValueError("transport phải là hàm gọi được")
        if not isinstance(provider, str) or provider not in PROVIDERS:
            raise ModelConfigError(f"{ENV_TEXT_PROVIDER} phải là openrouter hoặc opencode-go")
        config = PROVIDERS[provider]
        if not isinstance(api_key, str) or not api_key.strip():
            raise ModelConfigError(f"thiếu {config['key_env']}")
        if not isinstance(model, str) or not model.strip():
            raise ModelConfigError(f"thiếu tên model cho vai trò {role}")
        model = model.strip()
        if config["require_free"] and not model.casefold().endswith(":free"):
            raise ModelConfigError(
                f"model của vai trò {role} ({ROLE_MODEL_ENVS.get(role, role)}) "
                "phải là model miễn phí có hậu tố ':free' "
                "(ngân sách 0 USD, không có dự phòng trả phí)"
            )
        if config["models"] is not None and model not in config["models"]:
            raise ModelConfigError(
                f"model của vai trò {role} ({ROLE_MODEL_ENVS.get(role, role)}) "
                "không được OpenCode Go cho phép"
            )
        self._max_requests = _validate_max_requests(
            max_requests, name="max_requests", limit=_request_limit(role)
        )
        if api_url is None:
            api_url = config["url"]
        if not isinstance(api_url, str) or not api_url.strip():
            raise ValueError("api_url không được rỗng")
        if timeout <= 0:
            raise ValueError("timeout phải > 0")
        if reasoning_effort is not None and (
            not isinstance(reasoning_effort, str)
            or reasoning_effort not in ("low", "medium", "high")
        ):
            raise ModelConfigError("reasoning_effort phải là low, medium, high hoặc None")

        self._api_key = api_key.strip()
        self._model = model
        self._api_url = api_url.strip()
        self._timeout = float(timeout)
        self._transport = transport
        self._role = role
        self._provider = provider
        self._provider_name = "OpenRouter" if provider == "openrouter" else "OpenCode Go"
        self._send_reasoning = config["reasoning"]
        self._session_header = config["session_header"]
        self._session_id = str(uuid.uuid4()) if self._session_header else None
        self._reasoning_effort = reasoning_effort
        self._requests = 0
        # Sau một lần OpenRouter báo không endpoint nào nhận JSON mode, client này không gửi
        # response_format nữa để không phí request vào cùng một 404.
        self._json_mode_disabled = False

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(role={self._role!r}, model={self._model!r}, "
            f"requests={self._requests}/{self._max_requests})"
        )

    __str__ = __repr__

    @property
    def model(self) -> str:
        return self._model

    @property
    def role(self) -> str:
        return self._role

    @property
    def requests_used(self) -> int:
        return self._requests

    @property
    def remaining_requests(self) -> int:
        return self._max_requests - self._requests

    def complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int = 2000,
        temperature: float = 0.0,
        response_format: Mapping[str, object] | None = None,
        timeout: float | None = None,
    ) -> str:
        """Gọi một lượt với system + user; trả nội dung chữ của model."""
        return self.reply(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=max_tokens,
            temperature=temperature,
            response_format=response_format,
            timeout=timeout,
        )

    def reply(
        self,
        messages: Sequence[Mapping[str, object]],
        *,
        max_tokens: int | None = 2000,
        temperature: float = 0.0,
        response_format: Mapping[str, object] | None = None,
        timeout: float | None = None,
    ) -> str:
        """Gọi một lượt chat; tăng bộ đếm ngay trước khi gọi mạng.

        ``content`` của mỗi message có thể là chuỗi (hành vi cũ) hoặc danh sách content
        part kiểu OpenAI ``text`` + ``image_url`` (data URI ảnh do code cắt ra) cho các
        vai trò vision. Ảnh và key không bao giờ vào ``repr`` hay thông điệp lỗi.

        ``timeout`` là hạn **riêng của lời gọi này** (ví dụ phần ngân sách còn lại của
        bước review frame). Nó chỉ siết thêm: timeout hiệu dụng là giá trị nhỏ hơn giữa
        nó và timeout transport của client, nên không lời gọi nào vượt ngân sách nơi gọi.

        Khi OpenRouter trả 404 báo không endpoint nào nhận ``response_format`` (JSON mode),
        lời gọi được gửi lại **một lần** không JSON mode; lần gửi lại tính vào trần request.
        """
        if not messages:
            raise ValueError("messages không được rỗng")
        effective_timeout = self._timeout
        if timeout is not None:
            if (
                isinstance(timeout, bool)
                or not isinstance(timeout, (int, float))
                or not math.isfinite(float(timeout))
                or float(timeout) <= 0
            ):
                raise ValueError("timeout phải là số giây > 0")
            effective_timeout = min(self._timeout, float(timeout))
        normalised = _normalise_messages(messages)
        if self._requests >= self._max_requests:
            budget = "giữ ngân sách 0 USD" if self._provider == "openrouter" else "giữ trần request"
            raise BudgetExceeded(
                f"vai trò {self._role} đã dùng hết {self._max_requests} request của lượt chạy; "
                f"dừng để {budget}"
            )
        self._requests += 1
        if self._json_mode_disabled:
            response_format = None
        payload = self._build_payload(
            normalised,
            max_tokens=max_tokens,
            temperature=temperature,
            response_format=response_format,
        )
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            # Cloudflare của OpenCode chặn User-Agent mặc định của urllib (lỗi 1010).
            "User-Agent": USER_AGENT,
        }
        if self._session_header:
            headers[self._session_header] = self._session_id
        quota = "model free" if self._provider == "openrouter" else "OpenCode Go"
        stop = "không gọi tầng trả phí" if self._provider == "openrouter" else "không gọi dự phòng"
        json_mode_fallback_used = False
        while True:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            try:
                status, raw = self._transport(
                    "POST",
                    self._api_url,
                    headers,
                    body,
                    effective_timeout,
                    MAX_RESPONSE_BYTES,
                )
            except Exception as exc:
                # Không kèm ngoại lệ gốc: transport có thể giữ header (chứa key) trong thông điệp.
                raise ModelError(f"lỗi mạng khi gọi {self._provider_name}: {type(exc).__name__}") from None
            if status in (402, 429):
                raise QuotaExhausted(
                    f"vai trò {self._role} gặp HTTP {status}: hết hạn mức {quota}; dừng, {stop}"
                )
            if status != 200:
                if _raw_quota_hint(raw):
                    raise QuotaExhausted(
                        f"vai trò {self._role} gặp HTTP {status} báo hết hạn mức {quota}; dừng, {stop}"
                    )
                # T059: nêu provider, model và thông điệp thật của provider để phân biệt lỗi
                # model id/đường dẫn với lỗi tham số; không kết luận JSON mode là nguyên nhân.
                message = (
                    f"vai trò {self._role} gặp HTTP {status} từ {self._provider_name} "
                    f"(model {_clean_provider_text(self._model)})"
                )
                detail = _redact_secrets(_provider_error_message(raw), self._api_key)
                if detail:
                    message += f": {detail}"
                if (
                    status == 404
                    and response_format is not None
                    and not json_mode_fallback_used
                ):
                    message += (
                        "; một khả năng: model không tồn tại hoặc không hỗ trợ "
                        "response_format (JSON mode) hay tham số khác của request"
                    )
                # T059 follow-up: model free tồn tại nhưng không endpoint nào nhận JSON mode.
                # Gửi lại một lần đúng request không response_format, tính vào trần request.
                if (
                    status == 404
                    and response_format is not None
                    and not json_mode_fallback_used
                    and self._provider == "openrouter"
                    and self._role in _JSON_MODE_FALLBACK_ROLES
                    and _json_mode_unsupported(raw)
                    and self._requests < self._max_requests
                ):
                    logging.getLogger(__name__).warning(
                        "vai trò %s: OpenRouter 404 vì không endpoint nào nhận JSON mode "
                        "(model %s); gửi lại một lần không response_format",
                        self._role,
                        _clean_provider_text(self._model),
                    )
                    self._requests += 1
                    json_mode_fallback_used = True
                    self._json_mode_disabled = True
                    payload = self._build_payload(
                        normalised,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        response_format=None,
                    )
                    continue
                raise ModelError(message)
            if not isinstance(raw, (bytes, bytearray)):
                raise ModelError(f"{self._provider_name} trả thân không phải bytes")
            try:
                envelope = json.loads(bytes(raw).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ModelError(f"phản hồi {self._provider_name} không phải JSON hợp lệ") from None
            if not isinstance(envelope, dict):
                raise ModelError(f"phản hồi {self._provider_name} không phải object JSON")
            if envelope.get("error"):
                if _is_quota_error(envelope.get("error")):
                    raise QuotaExhausted(
                        f"vai trò {self._role} báo hết hạn mức {quota}; dừng, {stop}"
                    )
                raise ModelError(f"{self._provider_name} báo lỗi cho request")
            try:
                choice = envelope["choices"][0]
                content = choice["message"]["content"]
            except (KeyError, IndexError, TypeError):
                raise ModelError(f"phản hồi {self._provider_name} thiếu choices[0].message.content") from None
            if (
                (not isinstance(content, str) or not content.strip())
                and choice.get("finish_reason") == "length"
            ):
                usage = envelope.get("usage")
                details = usage.get("completion_tokens_details") if isinstance(usage, dict) else None
                reasoning_tokens = details.get("reasoning_tokens") if isinstance(details, dict) else None
                count = (
                    f" (reasoning_tokens: {reasoning_tokens})"
                    if type(reasoning_tokens) is int and reasoning_tokens >= 0
                    else ""
                )
                if max_tokens is None:
                    raise ModelError(f"model chạm giới hạn đầu ra của provider{count}; hãy đổi model")
                raise ModelError(
                    f"model dùng hết max_tokens{count}; hãy tăng ngân sách hoặc đổi model"
                )
            if not isinstance(content, str):
                raise ModelError("nội dung model không phải chuỗi")
            return content

    def _build_payload(
        self,
        messages: Sequence[Mapping[str, object]],
        *,
        max_tokens: int | None,
        temperature: float,
        response_format: Mapping[str, object] | None,
    ) -> dict[str, object]:
        """Thân request chat; JSON mode kèm ``provider.require_parameters`` như cũ."""
        payload: dict[str, object] = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if self._send_reasoning and self._reasoning_effort is not None:
            payload["reasoning"] = {"effort": self._reasoning_effort, "exclude": True}
        if response_format is not None:
            payload["response_format"] = dict(response_format)
            if self._provider == "openrouter":
                payload["provider"] = {"require_parameters": True}
        return payload


def model_vendor(model: str) -> str:
    """Hãng là phần trước ``/`` hoặc chuỗi chữ cái đầu của model OpenCode Go."""
    text = model.strip() if isinstance(model, str) else ""
    if text.casefold().endswith(":free"):
        text = text[: -len(":free")]
        if "/" not in text:
            return ""
    if "/" in text:
        return text.split("/", 1)[0].strip().casefold()
    match = re.match(r"[a-zA-Z]+", text)
    return match.group().casefold() if match else ""


def ensure_distinct_vendors(writer_model: str, reviewer_model: str) -> None:
    """Từ chối chạy khi writer-vn và reviewer cùng hãng model (Brand Guard phải khác hãng)."""
    writer_vendor = model_vendor(writer_model)
    reviewer_vendor = model_vendor(reviewer_model)
    if not writer_vendor or not reviewer_vendor:
        raise ModelConfigError(
            "không xác định được hãng từ model; "
            f"nhận writer-vn={writer_model!r}, reviewer={reviewer_model!r}"
        )
    if writer_vendor == reviewer_vendor:
        raise ModelConfigError(
            "writer-vn và reviewer phải khác hãng model: cả hai thuộc "
            f"'{writer_vendor}'. Đổi MODEL_WRITER_VN hoặc MODEL_REVIEWER "
            "(hãng của hai model phải khác nhau)"
        )


def _provider_from_env(role: str, env: Mapping[str, str]) -> str:
    """Provider của vai trò: writer/reviewer theo TEXT, motion theo MOTION, frame-review riêng.

    Biến rỗng là **mặc định** của vai trò: ``openrouter`` cho writer/reviewer/motion
    (đúng như ``infra/secrets/ops.env.example`` giao) và ``opencode-go`` cho
    ``frame-review``/``render-director`` (model vision đã qua POC). Chỉ giá trị khác rỗng
    và không hợp lệ mới là lỗi cấu hình.
    """
    if role in ("writer-vn", "reviewer"):
        name, default = ENV_TEXT_PROVIDER, "openrouter"
    elif role == "motion":
        name, default = ENV_MOTION_PROVIDER, "openrouter"
    elif role == "frame-review":
        name, default = ENV_FRAME_REVIEW_PROVIDER, DEFAULT_FRAME_REVIEW_PROVIDER
    elif role == "render-director":
        name, default = ENV_RENDER_DIRECTOR_PROVIDER, DEFAULT_RENDER_DIRECTOR_PROVIDER
    else:
        return "openrouter"
    provider = (env.get(name) or "").strip() or default
    if provider not in PROVIDERS:
        raise ModelConfigError(f"{name} phải là openrouter hoặc opencode-go")
    return provider


def role_client_from_env(
    role: str,
    transport: Transport | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    max_requests: int | None = None,
) -> ChatClient:
    """Dựng client cho một vai trò từ **tên biến môi trường**; không đọc file key."""
    if role not in ROLE_MODEL_ENVS:
        raise ValueError(f"vai trò không hỗ trợ: {role!r}")
    env = os.environ if environ is None else environ
    model_env = ROLE_MODEL_ENVS[role]
    provider = _provider_from_env(role, env)
    key_env = PROVIDERS[provider]["key_env"]
    api_key = str(env.get(key_env) or "").strip()
    model = str(env.get(model_env) or "").strip()
    if not api_key:
        raise ModelConfigError(f"thiếu {key_env} (đặt trong ops.env ngoài repo, quyền 600)")
    if not model:
        hint = "model OpenRouter dạng <hãng>/<model>:free" if provider == "openrouter" else "model OpenCode Go"
        raise ModelConfigError(f"thiếu {model_env} ({hint})")
    limit = _request_limit(role)
    cap = (
        _max_requests_from_env(
            env,
            DEFAULT_ROLE_MAX_REQUESTS[role],
            name=ROLE_MAX_REQUESTS_ENVS.get(role, ENV_TEXT_MAX_REQUESTS),
            limit=limit,
        )
        if max_requests is None
        else _validate_max_requests(max_requests, name="max_requests", limit=limit)
    )
    return ChatClient(
        transport or default_transport(),
        api_key=api_key,
        model=model,
        max_requests=cap,
        timeout=LONG_OUTPUT_TIMEOUT_SECONDS if role in {"writer-vn", "motion"} else LLM_TIMEOUT_SECONDS,
        role=role,
        provider=provider,
    )


def build_text_clients(
    transport: Transport | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    max_requests: int | None = None,
) -> dict[str, ChatClient]:
    """Dựng writer-vn + reviewer và kiểm tra khác hãng trước khi gọi model."""
    env = os.environ if environ is None else environ
    writer = role_client_from_env(
        "writer-vn", transport, environ=env, max_requests=max_requests
    )
    reviewer = role_client_from_env(
        "reviewer", transport, environ=env, max_requests=max_requests
    )
    ensure_distinct_vendors(writer.model, reviewer.model)
    return {"writer-vn": writer, "reviewer": reviewer}
