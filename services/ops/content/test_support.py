"""Transport giả dùng chung cho test gói ``content``: không mở kết nối mạng nào."""
from __future__ import annotations

import json
from collections.abc import Callable


def json_body(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class FakeTransport:
    """Định tuyến theo tiền tố URL; ghi lại mọi lời gọi để test kiểm chứng header/body."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self._routes: list[tuple[str, int, bytes]] = []

    def add(self, prefix: str, status: int = 200, body: object = b"") -> "FakeTransport":
        if isinstance(body, bytes):
            raw = body
        elif isinstance(body, str):
            raw = body.encode("utf-8")
        else:
            raw = json_body(body)
        self._routes.append((prefix, status, raw))
        return self

    def add_callable(
        self, prefix: str, responder: Callable[[dict[str, object]], tuple[int, bytes]]
    ) -> "FakeTransport":
        counter = {"n": 0}

        def wrapped(call: dict[str, object]) -> tuple[int, bytes]:
            counter["n"] += 1
            return responder(call)

        self._callables = getattr(self, "_callables", [])
        self._callables.append((prefix, wrapped))
        return self

    def __call__(self, method, url, headers, data, timeout, max_bytes):  # noqa: ANN001
        call = {
            "method": method,
            "url": url,
            "headers": dict(headers),
            "body": data,
            "timeout": timeout,
            "max_bytes": max_bytes,
        }
        self.calls.append(call)
        for prefix, responder in getattr(self, "_callables", []):
            if url.startswith(prefix):
                return responder(call)
        for prefix, status, body in self._routes:
            if url.startswith(prefix):
                self.calls[-1]["matched"] = prefix
                return status, body
        return 404, b"not found"


def openrouter_envelope(content: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def openrouter_json(payload: object) -> dict:
    return openrouter_envelope(json.dumps(payload, ensure_ascii=False))
