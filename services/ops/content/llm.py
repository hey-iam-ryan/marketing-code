"""Client chat OpenRouter dùng chung cho mọi vai trò LLM của gói ``content`` (T030, T032).

Chỉ model có hậu tố ``:free`` được chấp nhận: ngân sách 0 USD, không có chuỗi dự phòng
trả phí. Key và tên model chỉ đọc từ **tên biến môi trường**; key chỉ đi trong header
``Authorization``, không vào prompt, log, ``repr`` hay thông điệp lỗi.

Lớp ``ChatClient`` giữ phần vận chuyển HTTP, kiểm tra model miễn phí, đếm request và
phân loại lỗi hạn mức. ``content.scoring`` dùng lại lớp này cho vai trò ``cheap``;
``content.run_text`` dùng cho ``writer-vn`` và ``reviewer``.

Phân loại lỗi hạn mức: HTTP 402/429, phản hồi báo hết quota/rate limit, hoặc chạm trần
request của lượt chạy đều thành ``QuotaExhausted`` (``BudgetExceeded`` là con của nó).
Nơi gọi dừng job, không gọi thêm và không rơi sang model trả phí.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from typing import Any

from content.http import (
    DEFAULT_TIMEOUT_SECONDS,
    MAX_RESPONSE_BYTES,
    Transport,
    default_transport,
)

ENV_API_KEY = "OPENROUTER_API_KEY"
DEFAULT_API_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MAX_REQUESTS = 2
MAX_TEXT_REQUESTS_LIMIT = 10
ENV_TEXT_MAX_REQUESTS = "TEXT_LLM_MAX_REQUESTS"

# Vai trò -> tên biến môi trường chứa model id (chỉ tên, không bao giờ giá trị key).
ROLE_MODEL_ENVS = {
    "writer-vn": "MODEL_WRITER_VN",
    "reviewer": "MODEL_REVIEWER",
    "cheap": "MODEL_CHEAP",
    "motion": "MODEL_MOTION",
}
# Trần request mỗi vai trò cho dây chuyền chữ: writer cần 1 lần viết + 2 lần sửa lỗi +
# 1 lần sửa theo Brand Guard; reviewer cần chấm lần đầu + chấm lại sau khi sửa.
DEFAULT_ROLE_MAX_REQUESTS = {"writer-vn": 4, "reviewer": 4, "cheap": DEFAULT_MAX_REQUESTS, "motion": 3}

_QUOTA_HINTS = re.compile(
    r"quota|rate[ -]?limit|free-models-per-day|insufficient[ _-]credit|exhaust",
    re.IGNORECASE,
)


class LLMError(Exception):
    """Lỗi cấu hình, gọi model hoặc đầu ra model không dùng được."""


class ModelConfigError(LLMError):
    """Thiếu key/tên model, model không miễn phí hoặc cấu hình vai trò sai."""


class ModelError(LLMError):
    """Lời gọi OpenRouter thất bại (mạng, HTTP, phản hồi không đọc được)."""


class ModelOutputError(LLMError):
    """Đầu ra không phải JSON đúng schema (kể cả bị chỉ dẫn trong dữ liệu điều khiển)."""


class QuotaExhausted(LLMError):
    """Hết hạn mức free (HTTP 402/429, quota, hoặc trần request); phải dừng job."""


class BudgetExceeded(QuotaExhausted):
    """Đã chạm trần số request của lượt chạy; giữ nguyên ngân sách 0 USD."""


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


def _validate_max_requests(value: object, *, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ModelConfigError(f"{name} phải là số nguyên")
    if not 1 <= value <= MAX_TEXT_REQUESTS_LIMIT:
        raise ModelConfigError(f"{name} phải trong khoảng 1–{MAX_TEXT_REQUESTS_LIMIT}")
    return value


def _max_requests_from_env(
    env: Mapping[str, str], default: int, *, name: str = ENV_TEXT_MAX_REQUESTS
) -> int:
    raw = str(env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ModelConfigError(f"{name} phải là số nguyên") from None
    return _validate_max_requests(value, name=name)


class ChatClient:
    """Một vai trò chat completion: model ``:free``, trần request, key không rò rỉ."""

    def __init__(
        self,
        transport: Transport,
        *,
        api_key: str,
        model: str,
        api_url: str = DEFAULT_API_URL,
        max_requests: int = DEFAULT_MAX_REQUESTS,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        role: str = "llm",
        reasoning_effort: str | None = "low",
    ) -> None:
        if not callable(transport):
            raise ValueError("transport phải là hàm gọi được")
        if not isinstance(api_key, str) or not api_key.strip():
            raise ModelConfigError(f"thiếu {ENV_API_KEY}")
        if not isinstance(model, str) or not model.strip():
            raise ModelConfigError(f"thiếu tên model cho vai trò {role}")
        model = model.strip()
        if not model.casefold().endswith(":free"):
            raise ModelConfigError(
                f"model của vai trò {role} phải là model miễn phí có hậu tố ':free' "
                "(ngân sách 0 USD, không có dự phòng trả phí)"
            )
        self._max_requests = _validate_max_requests(max_requests, name="max_requests")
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
        self._reasoning_effort = reasoning_effort
        self._requests = 0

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
    ) -> str:
        """Gọi một lượt với system + user; trả nội dung chữ của model."""
        return self.reply(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=max_tokens,
            temperature=temperature,
        )

    def reply(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int = 2000,
        temperature: float = 0.0,
    ) -> str:
        """Gọi một lượt chat; tăng bộ đếm ngay trước khi gọi mạng."""
        if not messages:
            raise ValueError("messages không được rỗng")
        if self._requests >= self._max_requests:
            raise BudgetExceeded(
                f"vai trò {self._role} đã dùng hết {self._max_requests} request của lượt chạy; "
                "dừng để giữ ngân sách 0 USD"
            )
        self._requests += 1
        payload = {
            "model": self._model,
            "messages": [dict(message) for message in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if self._reasoning_effort is not None:
            payload["reasoning"] = {"effort": self._reasoning_effort, "exclude": True}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        try:
            status, raw = self._transport(
                "POST",
                self._api_url,
                headers,
                body,
                self._timeout,
                MAX_RESPONSE_BYTES,
            )
        except Exception as exc:
            # Không kèm ngoại lệ gốc: transport có thể giữ header (chứa key) trong thông điệp.
            raise ModelError(f"lỗi mạng khi gọi OpenRouter: {type(exc).__name__}") from None
        if status in (402, 429):
            raise QuotaExhausted(
                f"vai trò {self._role} gặp HTTP {status}: hết hạn mức model free; "
                "dừng, không gọi tầng trả phí"
            )
        if status != 200:
            if _raw_quota_hint(raw):
                raise QuotaExhausted(
                    f"vai trò {self._role} gặp HTTP {status} báo hết hạn mức model free; "
                    "dừng, không gọi tầng trả phí"
                )
            raise ModelError(f"OpenRouter trả HTTP {status}")
        if not isinstance(raw, (bytes, bytearray)):
            raise ModelError("OpenRouter trả thân không phải bytes")
        try:
            envelope = json.loads(bytes(raw).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ModelError("phản hồi OpenRouter không phải JSON hợp lệ") from None
        if not isinstance(envelope, dict):
            raise ModelError("phản hồi OpenRouter không phải object JSON")
        if envelope.get("error"):
            if _is_quota_error(envelope.get("error")):
                raise QuotaExhausted(
                    f"vai trò {self._role} báo hết hạn mức model free; "
                    "dừng, không gọi tầng trả phí"
                )
            raise ModelError("OpenRouter báo lỗi cho request")
        try:
            choice = envelope["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ModelError("phản hồi OpenRouter thiếu choices[0].message.content") from None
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
            raise ModelError(
                f"model dùng hết max_tokens{count}; hãy tăng ngân sách hoặc đổi model"
            )
        if not isinstance(content, str):
            raise ModelError("nội dung model không phải chuỗi")
        return content


def model_vendor(model: str) -> str:
    """Hãng của model: phần trước dấu ``/`` đầu tiên trong model id (bỏ hậu tố ``:free``).

    Model id phải là slug của OpenRouter, ví dụ ``meta-llama/llama-3.3-70b-instruct:free``;
    tiền tố ``openrouter/`` không phải tên hãng nên sẽ bị từ chối như một cấu hình sai.
    """
    text = model.strip() if isinstance(model, str) else ""
    if text.casefold().endswith(":free"):
        text = text[: -len(":free")]
    if "/" not in text:
        return ""
    return text.split("/", 1)[0].strip().casefold()


def ensure_distinct_vendors(writer_model: str, reviewer_model: str) -> None:
    """Từ chối chạy khi writer-vn và reviewer cùng hãng model (Brand Guard phải khác hãng)."""
    writer_vendor = model_vendor(writer_model)
    reviewer_vendor = model_vendor(reviewer_model)
    if not writer_vendor or not reviewer_vendor:
        raise ModelConfigError(
            "model phải có dạng <hãng>/<model>:free để xác định hãng; "
            f"nhận writer-vn={writer_model!r}, reviewer={reviewer_model!r}"
        )
    if writer_vendor == reviewer_vendor:
        raise ModelConfigError(
            "writer-vn và reviewer phải khác hãng model: cả hai thuộc "
            f"'{writer_vendor}'. Đổi MODEL_WRITER_VN hoặc MODEL_REVIEWER "
            "(phần trước dấu '/' phải khác nhau)"
        )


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
    api_key = str(env.get(ENV_API_KEY) or "").strip()
    model = str(env.get(model_env) or "").strip()
    if not api_key:
        raise ModelConfigError(f"thiếu {ENV_API_KEY} (đặt trong ops.env ngoài repo, quyền 600)")
    if not model:
        raise ModelConfigError(
            f"thiếu {model_env} (model OpenRouter dạng <hãng>/<model>:free)"
        )
    cap = (
        _max_requests_from_env(env, DEFAULT_ROLE_MAX_REQUESTS[role])
        if max_requests is None
        else _validate_max_requests(max_requests, name="max_requests")
    )
    return ChatClient(
        transport or default_transport(),
        api_key=api_key,
        model=model,
        max_requests=cap,
        role=role,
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
