#!/usr/bin/env python3
"""Server check ``youtube``: kênh YouTube còn đăng được không. Chỉ đọc.

Chạy NGAY TRÊN SERVER; ``scripts/server-check-ssh.sh`` (gọi từ
``.github/workflows/server-check.yml`` với ``check: youtube``) chép file này vào
file tạm trên server rồi chạy ``python3 <file> <tag> <timeout_s> <keep>``.

Trong **container ops đang chạy**, check:

- Làm mới access token bằng đúng đường code có sẵn (``oauth_refresh`` — đường
  ``runner._YoutubeTokens`` dùng), không tự đọc/ghi credential mới. Lỗi OAuth chỉ
  báo mã (``invalid_grant``, ...) và mã HTTP, không báo thân phản hồi.
- Gọi **một lần**
  ``GET /youtube/v3/channels?part=status,snippet&mine=true`` qua client có sẵn
  (``youtube_channel``), chỉ in ``id``, ``snippet.title`` và các trường
  ``status.privacyStatus``, ``isLinked``, ``longUploadsStatus``, ``madeForKids``.
  Với 403, in ``error.errors[].reason`` và một thông điệp ngắn đã làm sạch để phân
  biệt tài khoản bị đình chỉ, hết hạn mức hay lỗi xác thực.
- Đếm job ``failed``/``sent`` của hàng đợi ``YOUTUBE_TARGET`` (mặc định
  ``youtube-main``) bằng ``ops_status.collect_status`` (SQLite mở ``mode=ro``);
  không đọc được thì bỏ qua, không làm hỏng kết luận chính.
- In một dòng kết luận: ✅ upload nên chạy được · ❌ tài khoản bị đình chỉ ·
  ❌ token không hợp lệ · ⚠️ không rõ.

Không tải video lên, không đổi hàng đợi, không in token, client secret, refresh
token, header ``Authorization`` hay thân phản hồi thô. Thiếu credential →
"chưa cấu hình", mã thoát 0.

File này chạy ở hai nơi, cùng một nội dung: trên host (chế độ mặc định, gọi
``docker compose exec`` trong thư mục deploy) và trong container ops (``--probe``,
đọc env của Ops). Chỉ thư viện chuẩn ở cấp module; ``oauth_refresh``,
``youtube_channel`` và ``ops_status`` được import bên trong hàm để host/test không
cần chúng.

Tham chiếu: ``services/ops/runner.py`` (``_YoutubeTokens``),
``services/ops/oauth_refresh.py``, ``services/ops/youtube_channel.py``
(``_call``, ``_error_details``), ``services/ops/ops_status.py`` và
``scripts/server-check-ssh.sh``.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

PROBE_PREFIX = "YOUTUBE_PROBE "
PROBE_FLAG = "--probe"
CHANNELS_PATH = "/youtube/v3/channels?part=status,snippet&mine=true"
DEFAULT_TARGET = "youtube-main"
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_EXEC_TIMEOUT_SECONDS = 120.0

YOUTUBE_CLIENT_ID_ENV = "YOUTUBE_CLIENT_ID"
YOUTUBE_CLIENT_SECRET_ENV = "YOUTUBE_CLIENT_SECRET"
YOUTUBE_REFRESH_TOKEN_ENV = "YOUTUBE_REFRESH_TOKEN"
YOUTUBE_TARGET_ENV = "YOUTUBE_TARGET"
CREDENTIAL_ENVS = (
    YOUTUBE_CLIENT_ID_ENV,
    YOUTUBE_CLIENT_SECRET_ENV,
    YOUTUBE_REFRESH_TOKEN_ENV,
)
STATUS_FIELDS = ("privacyStatus", "isLinked", "longUploadsStatus", "madeForKids")
QUEUE_STATES = ("failed", "sent")
_OAUTH_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,59}$")
_CONTROL_CATEGORIES = frozenset({"Cc", "Cf"})
_REDACTIONS = (
    (re.compile(r"(?i)\bbearer\s+\S+"), "Bearer [ẩn]"),
    (re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{8,}\b"), "[token]"),
    (re.compile(r"\bya29\.[A-Za-z0-9._-]+"), "[token]"),
    (re.compile(r"\b1//[A-Za-z0-9._-]{10,}"), "[token]"),
    (re.compile(r"\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{10,}\b"), "[token]"),
    (
        re.compile(
            r"(?i)\b([A-Za-z0-9_.-]*(?:secret|token|key|password)"
            r"[A-Za-z0-9_.-]*)[\"']?\s*[=:]\s*"
            r"(?:\"[^\"]*\"|'[^']*'|[^\s\"',}]+)"
        ),
        r"\1 [ẩn]",
    ),
    (
        re.compile(
            r"(?<![A-Za-z0-9_~+/=-])[A-Za-z0-9_~+/=-]{32,}"
            r"(?![A-Za-z0-9_~+/=-])"
        ),
        "[token]",
    ),
)
_SUSPENDED_MARKERS = ("suspended", "đình chỉ", "tạm ngưng")
_QUOTA_MARKERS = (
    "quotaexceeded",
    "ratelimitexceeded",
    "userratelimitexceeded",
    "dailylimitexceeded",
    "resource_exhausted",
    "quota",
)
_AUTH_MARKERS = (
    "insufficientpermissions",
    "autherror",
    "forbidden",
    "accessnotconfigured",
)


# ------------------------------------------------------------------ làm sạch dữ liệu


def _strip_control_characters(text: str) -> str:
    """Đổi mọi ký tự điều khiển (Cc) và định dạng (Cf) thành khoảng trắng."""
    return "".join(
        " " if unicodedata.category(char) in _CONTROL_CATEGORIES else char
        for char in text
    )


def sanitize_text(value: object, *, limit: int = 200) -> str:
    """Bỏ ký tự điều khiển, token/secret và header khỏi một giá trị trước khi in."""
    text = _strip_control_characters("" if value is None else str(value))
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    text = " ".join(text.split())
    return text[:limit]


def _clean_field(value: object, *, limit: int) -> str | None:
    if not isinstance(value, (str, int, float, bool)):
        return None
    text = sanitize_text(value, limit=limit)
    return text or None


# ------------------------------------------------------------------ chạy trong container


def missing_credentials(env: Mapping[str, str]) -> list[str]:
    """Tên các biến YouTube còn thiếu (không bao giờ là giá trị)."""
    missing: list[str] = []
    for name in CREDENTIAL_ENVS:
        value = env.get(name)
        if not isinstance(value, str) or not value.strip():
            missing.append(name)
    return missing


def oauth_error_code(raw: object) -> str | None:
    """Mã lỗi OAuth (``invalid_grant``, ...) từ thân phản hồi; không trả gì khác."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > 2 * 1024 * 1024:
        return None
    try:
        data = json.loads(bytes(raw).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, Mapping):
        return None
    code = data.get("error")
    if isinstance(code, str) and _OAUTH_CODE_RE.fullmatch(code.strip()):
        return code.strip()
    return None


def _refresh_token(
    env: Mapping[str, str],
    *,
    transport: Callable[..., tuple[int, Mapping[str, str], bytes]] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[dict[str, Any], str | None]:
    """Đổi refresh token thành access token; trả (thông tin công khai, token).

    Token chỉ nằm ở giá trị trả thứ hai để nơi gọi dùng cho **một** lời gọi API,
    không được đưa vào báo cáo. Thông tin công khai chỉ có mã lỗi/cờ trạng thái.
    """
    import oauth_refresh

    info: dict[str, Any] = {
        "checked": True,
        "ok": False,
        "expires_in": None,
        "http_status": None,
        "error_code": None,
        "kind": None,
    }
    missing = missing_credentials(env)
    if missing:
        info["kind"] = "missing"
        return info, None

    captured: dict[str, Any] = {}
    base = transport if transport is not None else oauth_refresh.default_transport()

    def recording(
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        request_timeout: float,
    ) -> tuple[int, Mapping[str, str], bytes]:
        status, response_headers, raw = base(
            method, url, headers, body, request_timeout
        )
        captured["status"] = status
        captured["raw"] = raw
        return status, response_headers, raw

    try:
        refreshed = oauth_refresh.refresh_access_token(
            env[YOUTUBE_REFRESH_TOKEN_ENV],
            env[YOUTUBE_CLIENT_ID_ENV],
            env[YOUTUBE_CLIENT_SECRET_ENV],
            transport=recording,
            timeout=timeout,
        )
    except oauth_refresh.OAuthRefreshError as exc:
        status = captured.get("status")
        info["http_status"] = (
            status
            if isinstance(status, int) and not isinstance(status, bool)
            else None
        )
        info["error_code"] = oauth_error_code(captured.get("raw"))
        info["kind"] = (
            "transient"
            if isinstance(exc, oauth_refresh.OAuthRefreshTransientError)
            else "permanent"
        )
        return info, None

    info["ok"] = True
    info["expires_in"] = refreshed.expires_in
    return info, refreshed.access_token


def _fetch_channel(
    access_token: str,
    *,
    transport: Callable[..., tuple[int, Mapping[str, str], bytes]] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Gọi ``channels.list`` một lần; chỉ trả các trường được phép in."""
    import youtube_channel

    result: dict[str, Any] = {
        "checked": True,
        "http_status": None,
        "id": None,
        "title": None,
        "status": {},
        "reasons": [],
        "message": None,
        "empty": False,
        "error": None,
    }
    try:
        client = youtube_channel.YoutubeChannel(
            access_token=access_token,
            load_video=lambda _content_id: None,
            transport=transport,
            timeout_seconds=timeout,
        )
        status, _headers, raw = client._call(
            "đọc trạng thái kênh",
            "GET",
            CHANNELS_PATH,
            {"Authorization": f"Bearer {access_token}"},
            None,
        )
    except Exception as exc:  # TransientError (mạng) hoặc lỗi dựng client
        result["error"] = type(exc).__name__
        return result

    if isinstance(status, bool) or not isinstance(status, int):
        result["error"] = "mã HTTP không hợp lệ"
        return result
    result["http_status"] = status

    if 200 <= status < 300:
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, AttributeError):
            result["error"] = "phản hồi không phải JSON hợp lệ"
            return result
        items = payload.get("items") if isinstance(payload, Mapping) else None
        if not isinstance(items, list) or not items:
            result["empty"] = True
            return result
        item = items[0] if isinstance(items[0], Mapping) else {}
        snippet = item.get("snippet")
        snippet = snippet if isinstance(snippet, Mapping) else {}
        status_raw = item.get("status")
        status_raw = status_raw if isinstance(status_raw, Mapping) else {}
        result["id"] = _clean_field(item.get("id"), limit=80)
        result["title"] = _clean_field(snippet.get("title"), limit=200)
        status_fields: dict[str, Any] = {}
        for name in STATUS_FIELDS:
            if name not in status_raw:
                continue
            value = status_raw[name]
            if isinstance(value, bool):
                status_fields[name] = value
            elif isinstance(value, str):
                cleaned = sanitize_text(value, limit=40)
                if cleaned:
                    status_fields[name] = cleaned
        result["status"] = status_fields
        return result

    message, reasons = youtube_channel._error_details(raw)
    result["reasons"] = [
        reason
        for reason in (sanitize_text(item, limit=80) for item in reasons)
        if reason
    ][:10]
    if isinstance(message, str) and message.strip():
        result["message"] = sanitize_text(message, limit=200)
    return result


def _queue_target(env: Mapping[str, str]) -> str:
    raw_target = env.get(YOUTUBE_TARGET_ENV)
    return (raw_target.strip() if isinstance(raw_target, str) else "") or DEFAULT_TARGET


def _read_target_queue(
    env: Mapping[str, str], now: float | None = None
) -> dict[str, Any]:
    """Đọc đúng DB của hàng đợi đích; DB hàng đợi khác hỏng không ảnh hưởng."""
    import ops_status

    target = _queue_target(env)
    queues = ops_status.configured_queues(env)
    if target not in queues:
        return {"queues": {}}
    conn = ops_status.open_readonly(queues[target])
    if conn is None:
        return {
            "queues": {
                target: {"present": False, "paused": False, "counts": {}}
            }
        }
    try:
        moment = time.time() if now is None else float(now)
        return {"queues": {target: ops_status._read_queue(conn, moment)}}
    finally:
        conn.close()


def _queue_report(
    env: Mapping[str, str],
    *,
    now: float | None = None,
    collector: Callable[[Mapping[str, str], float], dict] | None = None,
) -> dict[str, Any]:
    """Đếm ``failed``/``sent`` của hàng đợi YouTube bằng ``ops_status`` (chỉ đọc)."""
    target = _queue_target(env)
    report: dict[str, Any] = {
        "target": target,
        "configured": None,
        "present": False,
        "paused": False,
        "counts": None,
        "error": None,
    }
    try:
        read = collector if collector is not None else _read_target_queue
        data = read(env, time.time() if now is None else float(now))
        queues = data.get("queues") if isinstance(data, Mapping) else None
        if not isinstance(queues, Mapping):
            report["error"] = "ops_status không trả về danh sách hàng đợi"
            return report
        entry = queues.get(target)
        if not isinstance(entry, Mapping):
            report["configured"] = False
            return report
        report["configured"] = True
        counts_raw = entry.get("counts")
        counts_raw = counts_raw if isinstance(counts_raw, Mapping) else {}
        counts: dict[str, int] = {}
        for state in QUEUE_STATES:
            value = counts_raw.get(state, 0)
            counts[state] = (
                int(value)
                if isinstance(value, int) and not isinstance(value, bool)
                else 0
            )
        report["present"] = bool(entry.get("present"))
        report["paused"] = bool(entry.get("paused"))
        report["counts"] = counts
    except Exception as exc:
        report["error"] = sanitize_text(
            f"{type(exc).__name__}: {exc}", limit=160
        )
    return report


def run_probe(
    env: Mapping[str, str],
    *,
    refresh_transport: Callable[..., tuple[int, Mapping[str, str], bytes]] | None = None,
    api_transport: Callable[..., tuple[int, Mapping[str, str], bytes]] | None = None,
    queue_collector: Callable[[Mapping[str, str], float], dict] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Thu thập dữ liệu chỉ đọc; mọi giá trị bí mật bị loại khỏi kết quả."""
    missing = missing_credentials(env)
    report: dict[str, Any] = {
        "configured": not missing,
        "missing": missing,
        "token": {"checked": False, "ok": False},
        "channel": {"checked": False},
        "queue": None,
    }
    if not missing:
        token_info, access_token = _refresh_token(
            env, transport=refresh_transport
        )
        report["token"] = token_info
        if access_token is not None:
            report["channel"] = _fetch_channel(
                access_token, transport=api_transport
            )
            access_token = ""
    report["queue"] = _queue_report(
        env, now=now, collector=queue_collector
    )
    return report


def probe_main() -> int:
    """Chế độ ``--probe`` trong container ops: in đúng một dòng JSON đã làm sạch."""
    try:
        data = run_probe(dict(os.environ))
    except Exception as exc:
        data = {"configured": None, "error": type(exc).__name__}
    print(PROBE_PREFIX + json.dumps(data, ensure_ascii=False))
    return 0


# ------------------------------------------------------------------ kết luận và báo cáo


def verdict(report: Mapping[str, Any]) -> str:
    """Một dòng kết luận cho Giám đốc."""
    if report.get("error"):
        return "⚠️ không rõ (kiểm tra trong container ops lỗi)"
    if report.get("configured") is False:
        return "⚠️ chưa cấu hình YouTube (thiếu credential trong Ops)"
    token = report.get("token")
    token = token if isinstance(token, Mapping) else {}
    if not token.get("ok"):
        if (
            token.get("kind") == "permanent"
            and token.get("http_status") in (400, 401)
        ):
            return "❌ token không hợp lệ (cần cấp lại quyền)"
        return "⚠️ không rõ (làm mới access token thất bại)"
    channel = report.get("channel")
    channel = channel if isinstance(channel, Mapping) else {}
    status = channel.get("http_status")
    if channel.get("error"):
        if status is None:
            return "⚠️ không rõ (lỗi mạng khi gọi YouTube)"
        return f"⚠️ không rõ (phản hồi YouTube không dùng được, HTTP {status})"
    if status == 401:
        return "❌ token không hợp lệ (YouTube từ chối xác thực)"
    if status == 403:
        blob = " ".join(
            [str(item) for item in channel.get("reasons") or ()]
            + [str(channel.get("message") or "")]
        ).casefold()
        if any(marker in blob for marker in _SUSPENDED_MARKERS):
            return "❌ tài khoản YouTube đang bị đình chỉ (upload sẽ hỏng)"
        if any(marker in blob for marker in _QUOTA_MARKERS):
            return "⚠️ không rõ (YouTube báo hết hạn mức, thử lại sau)"
        if any(marker in blob for marker in _AUTH_MARKERS):
            return "❌ token hoặc quyền YouTube không hợp lệ (kiểm tra scope/API)"
        return "⚠️ không rõ (YouTube từ chối HTTP 403)"
    if isinstance(status, int) and not isinstance(status, bool) and 200 <= status < 300:
        if channel.get("id"):
            return "✅ upload nên chạy được"
        return "⚠️ không rõ (không thấy kênh của tài khoản này)"
    if isinstance(status, int) and not isinstance(status, bool):
        return f"⚠️ không rõ (YouTube trả HTTP {status})"
    return "⚠️ không rõ (không gọi được YouTube)"


def _yes_no(value: object) -> str:
    if value is True:
        return "có"
    if value is False:
        return "không"
    return "không rõ"


def _format_token(token: Mapping[str, Any], missing: Sequence[str]) -> str:
    if missing:
        return "chưa cấu hình (thiếu " + ", ".join(f"`{name}`" for name in missing) + ")"
    if not token.get("checked"):
        return "chưa chạy"
    if token.get("ok"):
        expires = token.get("expires_in")
        if isinstance(expires, (int, float)) and not isinstance(expires, bool):
            return f"✅ OK (access token sống ~{int(expires)} giây)"
        return "✅ OK (không rõ thời hạn access token)"
    status = token.get("http_status")
    parts = ["❌ thất bại"]
    if isinstance(status, int) and not isinstance(status, bool):
        parts.append(f"HTTP {status}")
    code = token.get("error_code")
    if isinstance(code, str) and code:
        parts.append(f"mã OAuth `{sanitize_text(code, limit=60)}`")
    if token.get("kind") == "transient":
        parts.append("lỗi tạm thời")
    return " · ".join(parts)


def _format_channel(channel: Mapping[str, Any], missing: Sequence[str]) -> list[str]:
    lines: list[str] = []
    status = channel.get("http_status")
    if not channel.get("checked"):
        if missing:
            return ["- Gọi `channels.list`: chưa gọi (chưa cấu hình credential)."]
        return ["- Gọi `channels.list`: chưa chạy (dừng ở bước làm mới token)."]
    if status is None:
        detail = channel.get("error") or "không rõ"
        return [f"- Gọi `channels.list`: ❌ không có mã HTTP ({sanitize_text(detail, limit=80)})."]
    if isinstance(status, bool) or not isinstance(status, int):
        return ["- Gọi `channels.list`: ❌ mã HTTP không hợp lệ."]
    lines.append(f"- Gọi `channels.list`: HTTP {status}")
    if channel.get("error"):
        lines.append(f"- ❌ {sanitize_text(channel.get('error'), limit=120)}")
    if channel.get("empty"):
        lines.append("- ⚠️ Tài khoản chưa có kênh YouTube nào (`items` rỗng).")
    if channel.get("id") or channel.get("title"):
        title = sanitize_text(channel.get("title") or "(không có tiêu đề)", limit=200)
        channel_id = sanitize_text(channel.get("id") or "(không có id)", limit=80)
        lines.append(f"- Kênh: **{title}** · id `{channel_id}`")
    fields = channel.get("status")
    if isinstance(fields, Mapping) and fields:
        lines.append(
            "- `status`: "
            + " · ".join(
                f"`{sanitize_text(name, limit=40)}`="
                f"{_yes_no(value) if isinstance(value, bool) else sanitize_text(value, limit=40)}"
                for name, value in fields.items()
            )
        )
    reasons = channel.get("reasons")
    if isinstance(reasons, (list, tuple)) and reasons:
        lines.append(
            "- Lý do API (`error.errors[].reason` / `error.status`): "
            + ", ".join(f"`{sanitize_text(item, limit=80)}`" for item in reasons)
        )
    message = channel.get("message")
    if isinstance(message, str) and message:
        lines.append(f"- Thông điệp API (đã làm sạch): {sanitize_text(message, limit=200)}")
    return lines


def _format_queue(queue: object) -> str:
    if not isinstance(queue, Mapping):
        return "- Hàng đợi YouTube: bỏ qua (không đọc được `ops_status`)."
    target = sanitize_text(queue.get("target") or DEFAULT_TARGET, limit=40)
    if queue.get("error"):
        return (
            f"- Hàng đợi `{target}`: ⚠️ không đọc được:"
            f" {sanitize_text(queue.get('error'), limit=160)}."
        )
    if queue.get("configured") is False:
        return (
            f"- Hàng đợi `{target}`: chưa cấu hình (không có trong"
            " `OPS_REPORT_QUEUES`/`APPROVAL_TARGET_QUEUES`)."
        )
    if not queue.get("present"):
        return f"- Hàng đợi `{target}`: chưa có DB (chưa đăng lần nào)."
    counts = queue.get("counts")
    counts = counts if isinstance(counts, Mapping) else {}
    parts: list[str] = []
    for state in QUEUE_STATES:
        value = counts.get(state, 0)
        parts.append(
            f"{state}="
            f"{value if isinstance(value, int) and not isinstance(value, bool) else 0}"
        )
    suffix = " · đang tạm dừng" if queue.get("paused") else ""
    return f"- Hàng đợi `{target}`: " + " · ".join(parts) + suffix


def format_report(report: Mapping[str, Any]) -> str:
    """Báo cáo Markdown; không chứa token, secret hay thân phản hồi thô."""
    token = report.get("token")
    token = token if isinstance(token, Mapping) else {}
    missing = report.get("missing")
    missing = (
        [
            sanitize_text(item, limit=60)
            for item in missing
            if sanitize_text(item, limit=60)
        ]
        if isinstance(missing, (list, tuple))
        else []
    )
    lines = [f"### Kênh YouTube: {verdict(report)}", ""]
    lines.append(f"- Làm mới access token: {_format_token(token, missing)}")
    channel = report.get("channel")
    channel = channel if isinstance(channel, Mapping) else {}
    lines.extend(_format_channel(channel, missing))
    lines.append(_format_queue(report.get("queue")))
    if report.get("error"):
        lines.append(
            f"- ❌ Probe trong container ops lỗi: {sanitize_text(report.get('error'), limit=80)}"
        )
    lines.extend(
        [
            "",
            "_Kiểm tra chỉ đọc: không tải video lên, không đổi hàng đợi, không in"
            " token/client secret/refresh token/header Authorization hay thân phản hồi thô._",
        ]
    )
    return "\n".join(lines)


# ------------------------------------------------------------------ chạy trên server


def _run(
    args: Sequence[str],
    *,
    cwd: Path,
    stdin: str | None = None,
    timeout: float = 90.0,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            list(args),
            cwd=str(cwd),
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(list(args), 124, "", type(exc).__name__)


def _running_ops(docker: str, infra: Path) -> tuple[bool, str | None]:
    proc = _run(
        [docker, "compose", "ps", "-q", "--status", "running", "ops"], cwd=infra
    )
    if proc.returncode != 0:
        return False, f"docker compose ps lỗi: {sanitize_text(proc.stderr, limit=160)}"
    return bool(proc.stdout.strip()), None


def _run_probe_in_ops(
    infra: Path,
    *,
    docker: str = "docker",
    source: str | None = None,
    timeout: float = DEFAULT_EXEC_TIMEOUT_SECONDS,
) -> tuple[dict[str, Any] | None, str | None]:
    running, error = _running_ops(docker, infra)
    if error is not None:
        return None, error
    if not running:
        return None, "container ops không chạy"
    if source is None:
        try:
            source = Path(__file__).read_text(encoding="utf-8")
        except OSError:
            return None, "không đọc được mã nguồn của check"
    proc = _run(
        [docker, "compose", "exec", "-T", "ops", "python3", "-", PROBE_FLAG],
        cwd=infra,
        stdin=source,
        timeout=timeout,
    )
    data = parse_probe_output(proc.stdout)
    if data is None:
        detail = sanitize_text(proc.stderr, limit=200) or "không có kết quả"
        return None, f"probe trong ops lỗi (mã {proc.returncode}): {detail}"
    return data, None


def parse_probe_output(stdout: object) -> dict[str, Any] | None:
    """Lấy dòng ``YOUTUBE_PROBE <json>`` cuối cùng do probe in ra."""
    if not isinstance(stdout, str):
        return None
    for line in reversed(stdout.splitlines()):
        if not line.startswith(PROBE_PREFIX):
            continue
        try:
            data = json.loads(line[len(PROBE_PREFIX):])
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None
    return None


def _print_report(body: str) -> None:
    print("=====REPORT-BEGIN=====")
    print(body)
    print("=====REPORT-END=====")


def _print_fail(message: str) -> None:
    print("=====REPORT-BEGIN=====")
    print(f"### Kênh YouTube: ❌ {sanitize_text(message, limit=200)}")
    print("=====REPORT-END=====")


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    run_in_ops: Callable[..., tuple[dict[str, Any] | None, str | None]] | None = None,
) -> int:
    """Chạy check; 0 khi có kết luận (kể cả "chưa cấu hình"), 1 khi không chạy được."""
    args = list(sys.argv[1:] if argv is None else argv)
    if PROBE_FLAG in args:
        return probe_main()

    environment = dict(os.environ) if env is None else dict(env)
    deploy_dir = Path(
        environment.get("DEPLOY_DIR") or "~/marketing-deploy"
    ).expanduser()
    infra = deploy_dir / "current" / "infra"
    if not infra.is_dir():
        _print_fail(f"không thấy bản deploy hiện tại ở {deploy_dir}")
        return 1

    runner = run_in_ops if run_in_ops is not None else _run_probe_in_ops
    data, error = runner(infra, docker=environment.get("DOCKER", "docker"))
    if data is None:
        _print_fail(error or "không đọc được kết quả từ container ops")
        return 1
    _print_report(format_report(data))
    if data.get("error"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
