#!/usr/bin/env python3
"""Chẩn đoán nút ✅ Duyệt không được Ops ghi nhận. Chỉ đọc.

Chạy NGAY TRÊN SERVER; ``scripts/server-check-ssh.sh`` (gọi từ
``.github/workflows/server-check.yml`` với ``check: approvals``) chép file này vào
file tạm trên server rồi chạy ``python3 <file> <tag> <timeout_s> <keep>``, nên không
cần deploy trước.

Thu thập, không đổi gì trên server:

- ``getWebhookInfo`` của bot duyệt: webhook có được đặt hay không (**chỉ có/không**),
  ``pending_update_count``, lỗi gần nhất đã làm sạch.
- Hash 10 ký tự đầu SHA-256 của các biến token bot trong **mọi** container đang chạy
  (``ops``, ``ops-mcp``, ``hermes``, ...) và của tiến trình còn giữ token trong
  container ``ops``; cùng hash nghĩa là cùng token. Không in giá trị token.
- Sổ duyệt ``APPROVAL_STATE_DB``: yêu cầu đang chờ (mã ngắn, loại, tuổi), 10 quyết
  định gần nhất (thời gian, hành động, ``content_id``, đúng người duyệt hay không) và
  offset ``getUpdates`` đã lưu.
- 50 dòng log ``ops`` gần nhất trong 72 giờ có callback/getUpdates/duyệt, gộp trùng
  và làm sạch.
- Một dòng kết luận: webhook đang bật, hai tiến trình cùng đọc bot (bỏ qua ``ops-mcp``
  vì chỉ gửi tin), Ops không đọc được tin từ Telegram, chưa thấy callback tới Ops,
  hoặc ổn.

**Không gọi ``getUpdates``** (sẽ tiêu thụ nút bấm của Giám đốc). Không in token, chat
id, hay nội dung tin nhắn. Chỉ dùng thư viện chuẩn; mọi truy vấn SQLite dùng URI
``mode=ro`` và không ghi tệp.

Dùng::

    python3 scripts/approval_diagnostics.py   # trên server, sau khi cd tới thư mục repo

Tham chiếu: ``services/ops/approvals.py`` (vòng đọc callback, offset, bảng sổ duyệt),
``services/ops/ops_status.py`` (cách mở SQLite chỉ đọc) và ``scripts/server-check-ssh.sh``.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

APPROVAL_TOKEN_ENV = "TELEGRAM_CHANNEL_BOT_TOKEN"
OTHER_TOKEN_ENV = "TELEGRAM_BOT_TOKEN"
TOKEN_VARIABLES = (APPROVAL_TOKEN_ENV, OTHER_TOKEN_ENV)
# ops-mcp chỉ gửi tin bằng bot duyệt (``services/ops/script_drafts.py``); deploy chép
# token sang đó nên nó giữ token theo thiết kế. Chỉ container có vòng poll getUpdates
# (ops) mới tranh nút bấm, nên các service này không tính là "tiến trình đọc bot".
SEND_ONLY_SERVICES = frozenset({"ops-mcp"})
PROBE_PREFIX = "APPROVAL_PROBE "
LOG_SINCE = "72h"
LOG_LIMIT = 50
HASH_PREFIX_CHARS = 10
DEFAULT_STATE_DB = "/data/ops-approvals.db"

# Chạy trong từng container đang chạy. Chỉ in TÊN biến và hash rút gọn; giá trị token
# không rời khỏi container. `sh` có ở mọi image; sha256sum có ở Debian/Alpine, còn
# python3 là đường dự phòng.
_TOKEN_HASH_SCRIPT = r"""
for v in TELEGRAM_CHANNEL_BOT_TOKEN TELEGRAM_BOT_TOKEN; do
  eval "val=\${$v-}"
  [ -n "$val" ] || continue
  if command -v sha256sum >/dev/null 2>&1; then
    h=$(printf %s "$val" | sha256sum | cut -c1-10)
  elif command -v python3 >/dev/null 2>&1; then
    h=$(printf %s "$val" | python3 -c 'import hashlib,sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest()[:10])')
  else
    h=unavailable
  fi
  printf '%s=%s\n' "$v" "$h"
done
""".strip()

# Chạy trong container ops: đọc getWebhookInfo (KHÔNG gọi getUpdates), quét /proc để
# biết tiến trình nào còn giữ token duyệt, và đọc sổ duyệt bằng URI mode=ro. Chỉ in dữ
# liệu đã làm sạch; token chỉ được dùng để gọi API và băm, không bao giờ được in.
_OPS_PROBE = r"""
import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from urllib.parse import quote


def clean(value, limit=200):
    text = "" if value is None else str(value)
    for name in ("TELEGRAM_CHANNEL_BOT_TOKEN", "TELEGRAM_BOT_TOKEN"):
        secret = os.environ.get(name, "").strip()
        if secret:
            text = text.replace(secret, "[token]")
    text = re.sub(r"\d{8,10}:[A-Za-z0-9_-]{30,}", "[token]", text)
    text = re.sub(r"\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{10,}\b", "[token]", text)
    text = re.sub(r"(?i)\b(bearer|authorization)\s+\S+", r"\1 [ẩn]", text)
    text = re.sub(r"(?i)\b(chat[_ ]?id)\s*[=:]?\s*-?\d+", r"\1 [ẩn]", text)
    text = re.sub(r"(?i)\b(user id)\s*-?\d+", r"\1 [ẩn]", text)
    text = re.sub(r"\b\d{6,}\b", "[số]", text)
    return " ".join(text.split())[:limit]


enabled = os.environ.get("APPROVAL_ENABLED", "").strip().casefold() in {
    "1", "true", "yes", "on",
}
token = os.environ.get("TELEGRAM_CHANNEL_BOT_TOKEN", "").strip()
result = {
    "approval_enabled": enabled,
    "token_present": bool(token),
    "webhook": {
        "checked": True,
        "url_set": None,
        "pending_update_count": None,
        "last_error_date": None,
        "last_error_message": None,
        "error": None,
    },
    "store": {
        "present": False,
        "path": "",
        "error": None,
        "pending": [],
        "decisions": [],
        "offset": None,
        "approver_ids_invalid": False,
    },
    "processes": [],
}

if not token:
    result["webhook"]["error"] = "thiếu TELEGRAM_CHANNEL_BOT_TOKEN"
else:
    request = urllib.request.Request(
        "https://api.telegram.org/bot" + token + "/getWebhookInfo",
        headers={"User-Agent": "marketing-ops-server-check"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = json.loads(response.read(200_000) or b"{}")
        info = body.get("result") if isinstance(body, dict) else None
        if not isinstance(body, dict) or not body.get("ok") or not isinstance(info, dict):
            result["webhook"]["error"] = "Telegram trả về không ok"
        else:
            url = info.get("url")
            pending = info.get("pending_update_count")
            error_date = info.get("last_error_date")
            error_message = info.get("last_error_message")
            result["webhook"].update(
                url_set=bool(isinstance(url, str) and url.strip()),
                pending_update_count=(
                    int(pending)
                    if isinstance(pending, int) and not isinstance(pending, bool)
                    else None
                ),
                last_error_date=(
                    int(error_date)
                    if isinstance(error_date, int) and not isinstance(error_date, bool)
                    else None
                ),
                last_error_message=(
                    clean(error_message, 200) if error_message else None
                ),
            )
    except urllib.error.HTTPError as exc:
        description = ""
        try:
            payload = json.loads(exc.read(20_000) or b"{}")
            if isinstance(payload, dict):
                description = str(payload.get("description", ""))
        except Exception:
            pass
        detail = "HTTP " + str(exc.code)
        if description:
            detail += ": " + description
        result["webhook"]["error"] = clean(detail, 200)
    except Exception as exc:
        result["webhook"]["error"] = type(exc).__name__

# Tiến trình (ngoài probe này) còn giữ token duyệt trong môi trường: hai tiến trình
# cùng đọc hàng đợi sẽ tranh nút bấm. APPROVAL_PROBE_PROC_ROOT chỉ để kiểm thử.
proc_root = os.environ.get("APPROVAL_PROBE_PROC_ROOT", "").strip() or "/proc"
own_pid = os.getpid()
try:
    proc_entries = os.listdir(proc_root)
except OSError:
    proc_entries = []
for entry in proc_entries:
    if not entry.isdigit():
        continue
    pid = int(entry)
    if pid == own_pid:
        continue
    try:
        with open(os.path.join(proc_root, entry, "environ"), "rb") as handle:
            raw_env = handle.read()
    except OSError:
        continue
    value = b""
    for item in raw_env.split(b"\0"):
        if item.startswith(b"TELEGRAM_CHANNEL_BOT_TOKEN="):
            value = item.split(b"=", 1)[1]
            break
    if not value:
        continue
    name = "?"
    try:
        with open(os.path.join(proc_root, entry, "cmdline"), "rb") as handle:
            argv = [part for part in handle.read(4096).split(b"\0") if part]
        if argv:
            name = os.path.basename(argv[0].decode("utf-8", "replace"))[:40]
    except OSError:
        pass
    result["processes"].append(name + " (pid " + str(pid) + ")")

db_path = os.environ.get("APPROVAL_STATE_DB", "").strip() or "/data/ops-approvals.db"
owner_raw = os.environ.get("TELEGRAM_OWNER_ID", "").strip()
owner_id = int(owner_raw) if owner_raw.isdigit() else None
approver_ids = {owner_id} if owner_id is not None else set()
approver_ids_invalid = False
approvers_raw = os.environ.get("APPROVAL_APPROVER_IDS", "").strip()
if approvers_raw:
    for part in approvers_raw.split(","):
        part = part.strip()
        if (
            not part
            or not part.isascii()
            or not part.isdigit()
            or int(part) <= 0
        ):
            approver_ids_invalid = True
            break
        approver_ids.add(int(part))
store = result["store"]
store["approver_ids_invalid"] = approver_ids_invalid
store["path"] = db_path
store["present"] = os.path.exists(db_path)
if store["present"]:
    try:
        conn = sqlite3.connect(
            "file:" + quote(db_path, safe="/") + "?mode=ro", uri=True, timeout=5
        )
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT short_id, kind, content_id, created_at FROM approval_requests"
            " WHERE state = 'pending' ORDER BY created_at, rowid"
        ).fetchall()
        for row in rows:
            store["pending"].append(
                {
                    "short_id": str(row["short_id"]),
                    "kind": str(row["kind"]),
                    "content_id": str(row["content_id"]),
                    "created_at": float(row["created_at"]),
                }
            )
        rows = conn.execute(
            "SELECT content_id, state, decided_at, decided_by FROM approval_requests"
            " WHERE state IN ('approved','rejected') AND decided_at IS NOT NULL"
            " ORDER BY decided_at DESC, rowid DESC LIMIT 10"
        ).fetchall()
        for row in rows:
            decided_by = row["decided_by"]
            store["decisions"].append(
                {
                    "at": float(row["decided_at"]),
                    "action": str(row["state"]),
                    "content_id": str(row["content_id"]),
                    "authorized": (
                        None
                        if (
                            decided_by is None
                            or not approver_ids
                            or approver_ids_invalid
                        )
                        else int(decided_by) in approver_ids
                    ),
                }
            )
        row = conn.execute(
            "SELECT value FROM approval_meta WHERE key = 'update_offset'"
        ).fetchone()
        if row is not None:
            try:
                store["offset"] = int(row["value"])
            except (TypeError, ValueError):
                store["offset"] = None
        conn.close()
    except Exception as exc:
        store["error"] = clean(exc, 200)

print("APPROVAL_PROBE " + json.dumps(result, ensure_ascii=False))
""".strip()

_REDACTIONS = (
    (re.compile(r"\d{8,10}:[A-Za-z0-9_-]{30,}"), "[token]"),
    (re.compile(r"\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{10,}\b"), "[token]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "[token]"),
    (re.compile(r"(?i)\b(bearer|authorization)\s+\S+"), r"\1 [ẩn]"),
    (re.compile(r"(?i)\b(chat[_ ]?id)\s*[=:]?\s*-?\d+"), r"\1 [ẩn]"),
    (re.compile(r"(?i)\b(user id)\s*-?\d+"), r"\1 [ẩn]"),
    (re.compile(r"\b\d{6,}\b"), "[số]"),
)
_LOG_MARKER = re.compile(r"callback|getupdates|approv|duy[eệ]t|nút duyệt", re.IGNORECASE)
_CALLBACK_MARKERS = (
    "callback",
    "giám đốc duyệt",
    "giám đốc từ chối",
    "nút duyệt từ",
)
# ``approvals.py`` log câu này khi getUpdates lỗi; đây không phải bằng chứng có callback.
_POLL_ERROR_MARKERS = ("không đọc được callback",)
_HASH_RE = re.compile(r"[0-9a-f]{%d}" % HASH_PREFIX_CHARS)


@dataclass(frozen=True)
class TokenHolder:
    """Một container đang giữ một biến token bot; chỉ có hash rút gọn, không có giá trị."""

    service: str
    variable: str
    hash_prefix: str


@dataclass(frozen=True)
class WebhookInfo:
    """Kết quả ``getWebhookInfo`` đã làm sạch (không chứa token/chat id)."""

    checked: bool = False
    url_set: bool | None = None
    pending_update_count: int | None = None
    last_error_date: int | None = None
    last_error_message: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class PendingRequest:
    short_id: str
    content_id: str
    kind: str
    age_seconds: float | None


@dataclass(frozen=True)
class Decision:
    at: float | None
    action: str
    content_id: str
    authorized: bool | None


@dataclass(frozen=True)
class StoreSnapshot:
    present: bool = False
    path: str = ""
    error: str | None = None
    pending: tuple[PendingRequest, ...] = ()
    decisions: tuple[Decision, ...] = ()
    offset: int | None = None
    approver_ids_invalid: bool = False


@dataclass(frozen=True)
class OpsProbe:
    """Dữ liệu đọc trong container ops: cấu hình duyệt, webhook, sổ duyệt, tiến trình."""

    enabled: bool | None = None
    token_present: bool = False
    processes: tuple[str, ...] = ()
    webhook: WebhookInfo = field(default_factory=WebhookInfo)
    store: StoreSnapshot = field(default_factory=StoreSnapshot)
    error: str | None = None


@dataclass(frozen=True)
class Report:
    release: str = ""
    started: str = ""
    health: str = ""
    holders: tuple[TokenHolder, ...] = ()
    ops: OpsProbe = field(default_factory=OpsProbe)
    logs: tuple[str, ...] = ()
    collectors: tuple[str, ...] = ()

    @property
    def duplicate_groups(self) -> dict[str, tuple[TokenHolder, ...]]:
        return duplicate_holder_groups(polling_holders(self.holders))

    @property
    def approval_duplicates(self) -> dict[str, tuple[TokenHolder, ...]]:
        return approval_duplicate_groups(self.holders)

    @property
    def callback_seen(self) -> bool:
        return callback_seen(self.logs)

    @property
    def polling_failed(self) -> bool:
        return polling_failed(self.logs)


# ------------------------------------------------------------------ làm sạch dữ liệu


def sanitize_text(value: object, *, limit: int = 300, home: str | None = None) -> str:
    """Bỏ home, token/key, chat id và user id khỏi một dòng trước khi in."""
    text = "" if value is None else str(value)
    if home:
        text = text.replace(home, "~")
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return " ".join(text.split())[:limit]


def parse_token_holders(service: str, output: str) -> tuple[TokenHolder, ...]:
    """Đọc các dòng ``TÊN_BIẾN=hash`` do probe trong container in ra."""
    holders: list[TokenHolder] = []
    for line in output.splitlines():
        name, sep, digest = line.strip().partition("=")
        if not sep or name not in TOKEN_VARIABLES:
            continue
        digest = digest.strip().lower()
        if not _HASH_RE.fullmatch(digest):
            continue
        holders.append(
            TokenHolder(service=service, variable=name, hash_prefix=digest)
        )
    return tuple(holders)


def duplicate_holder_groups(
    holders: Sequence[TokenHolder],
) -> dict[str, tuple[TokenHolder, ...]]:
    """Nhóm theo hash; chỉ giữ nhóm có từ hai nơi giữ cùng token trở lên."""
    groups: dict[str, list[TokenHolder]] = defaultdict(list)
    for holder in holders:
        groups[holder.hash_prefix].append(holder)
    return {
        digest: tuple(items)
        for digest, items in groups.items()
        if len(items) > 1
    }


def is_send_only(holder: TokenHolder) -> bool:
    """Container chỉ gửi tin bằng bot duyệt, không poll getUpdates."""
    return holder.service in SEND_ONLY_SERVICES


def polling_holders(
    holders: Sequence[TokenHolder],
) -> tuple[TokenHolder, ...]:
    """Các nơi có thể đọc hàng đợi callback (bỏ container chỉ gửi)."""
    return tuple(holder for holder in holders if not is_send_only(holder))


def approval_duplicate_groups(
    holders: Sequence[TokenHolder],
) -> dict[str, tuple[TokenHolder, ...]]:
    """Nhóm trùng có ít nhất một biến token của bot duyệt giữa các nơi poll."""
    return {
        digest: items
        for digest, items in duplicate_holder_groups(
            polling_holders(holders)
        ).items()
        if any(item.variable == APPROVAL_TOKEN_ENV for item in items)
    }


# ------------------------------------------------------------------ đọc dữ liệu probe


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def parse_probe_output(output: str) -> dict[str, Any] | None:
    """Lấy dòng ``APPROVAL_PROBE <json>`` cuối cùng trong stdout của container ops."""
    for line in reversed(output.splitlines()):
        if not line.startswith(PROBE_PREFIX):
            continue
        try:
            data = json.loads(line[len(PROBE_PREFIX):])
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None
    return None


def webhook_from_probe(data: Mapping[str, Any] | None) -> WebhookInfo:
    if not isinstance(data, Mapping):
        return WebhookInfo(error="không đọc được kết quả probe")
    raw = data.get("webhook")
    if not isinstance(raw, Mapping):
        return WebhookInfo(error="probe không trả về getWebhookInfo")
    error = raw.get("error")
    if error:
        return WebhookInfo(checked=True, error=sanitize_text(error, limit=200))
    url_set = raw.get("url_set")
    last_error_message = raw.get("last_error_message")
    return WebhookInfo(
        checked=bool(raw.get("checked", True)),
        url_set=url_set if isinstance(url_set, bool) else None,
        pending_update_count=_int_or_none(raw.get("pending_update_count")),
        last_error_date=_int_or_none(raw.get("last_error_date")),
        last_error_message=(
            sanitize_text(last_error_message, limit=200)
            if isinstance(last_error_message, str) and last_error_message.strip()
            else None
        ),
    )


def store_from_probe(data: Mapping[str, Any] | None, now: float) -> StoreSnapshot:
    if not isinstance(data, Mapping):
        return StoreSnapshot(error="không đọc được kết quả probe")
    raw = data.get("store")
    if not isinstance(raw, Mapping):
        return StoreSnapshot(error="probe không trả về sổ duyệt")

    pending: list[PendingRequest] = []
    for item in raw.get("pending") or ():
        if not isinstance(item, Mapping):
            continue
        created_at = _finite_number(item.get("created_at"))
        pending.append(
            PendingRequest(
                short_id=sanitize_text(item.get("short_id"), limit=40),
                content_id=sanitize_text(item.get("content_id"), limit=80),
                kind=sanitize_text(item.get("kind"), limit=20),
                age_seconds=(
                    None if created_at is None else max(0.0, float(now) - created_at)
                ),
            )
        )

    decisions: list[Decision] = []
    for item in list(raw.get("decisions") or ())[:10]:
        if not isinstance(item, Mapping):
            continue
        authorized = item.get("authorized")
        decisions.append(
            Decision(
                at=_finite_number(item.get("at")),
                action=sanitize_text(item.get("action"), limit=20),
                content_id=sanitize_text(item.get("content_id"), limit=80),
                authorized=authorized if isinstance(authorized, bool) else None,
            )
        )

    offset = raw.get("offset")
    error = raw.get("error")
    return StoreSnapshot(
        present=bool(raw.get("present")),
        path=sanitize_text(raw.get("path"), limit=200),
        error=sanitize_text(error, limit=200) if error else None,
        pending=tuple(pending),
        decisions=tuple(decisions),
        offset=(
            offset
            if isinstance(offset, int) and not isinstance(offset, bool)
            else None
        ),
        approver_ids_invalid=raw.get("approver_ids_invalid") is True,
    )


def ops_probe_from(data: Mapping[str, Any] | None, now: float) -> OpsProbe:
    if not isinstance(data, Mapping):
        return OpsProbe(error="không đọc được kết quả probe từ container ops")
    enabled = data.get("approval_enabled")
    processes_raw = data.get("processes")
    processes = (
        tuple(
            sanitize_text(item, limit=80)
            for item in processes_raw
            if isinstance(item, str)
        )
        if isinstance(processes_raw, list)
        else ()
    )
    return OpsProbe(
        enabled=enabled if isinstance(enabled, bool) else None,
        token_present=bool(data.get("token_present")),
        processes=processes,
        webhook=webhook_from_probe(data),
        store=store_from_probe(data, now),
    )


def summarize_logs(
    raw: str,
    *,
    limit: int = LOG_LIMIT,
    home: str | None = None,
) -> tuple[str, ...]:
    """Lọc, làm sạch, gộp trùng và giữ ``limit`` dòng log mới nhất còn lại."""
    seen: set[str] = set()
    lines: list[str] = []
    for line in raw.splitlines():
        line = re.sub(r"^[^|]*\|\s?", "", line)
        if not _LOG_MARKER.search(line):
            continue
        cleaned = sanitize_text(line, limit=240, home=home)
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        lines.append(cleaned)
    return tuple(lines[-limit:])


def callback_seen(logs: Iterable[str]) -> bool:
    """Có dòng log nào chứng minh một callback đã tới Ops hay chưa."""
    for line in logs:
        folded = line.casefold()
        if any(marker in folded for marker in _POLL_ERROR_MARKERS):
            continue
        if any(marker in folded for marker in _CALLBACK_MARKERS):
            return True
    return False


def polling_failed(logs: Iterable[str]) -> bool:
    """Ops có log báo getUpdates lỗi nên không đọc được callback hay không."""
    for line in logs:
        folded = line.casefold()
        if any(marker in folded for marker in _POLL_ERROR_MARKERS):
            return True
    return False


# ------------------------------------------------------------------ kết luận và báo cáo


def verdict_issues(report: Report) -> list[str]:
    """Các dấu hiệu bất thường theo thứ tự ưu tiên; rỗng nghĩa là ổn."""
    issues: list[str] = []
    ops = report.ops
    if ops.error is None and ops.enabled is False:
        issues.append("duyệt Telegram đang tắt trong Ops")
    if ops.webhook.url_set:
        issues.append("webhook đang bật: getUpdates không nhận được nút")
    if report.approval_duplicates or len(ops.processes) > 1:
        issues.append("hai tiến trình cùng đọc bot")
    if ops.error:
        issues.append("không đọc được cấu hình và sổ duyệt trong Ops")
    elif ops.store.error:
        issues.append("không đọc được sổ duyệt")
    elif ops.enabled is not False and not ops.token_present:
        issues.append("thiếu token bot duyệt trong Ops")
    if ops.webhook.error:
        issues.append("không gọi được getWebhookInfo")
    if ops.store.approver_ids_invalid:
        issues.append("APPROVAL_APPROVER_IDS không hợp lệ: phần duyệt đang tắt")
    pending_updates = ops.webhook.pending_update_count
    if pending_updates:
        issues.append(f"Telegram còn {pending_updates} update chưa ai đọc")
    if report.polling_failed:
        issues.append("Ops không đọc được tin từ Telegram (getUpdates lỗi)")
    if (
        ops.store.pending
        and not report.callback_seen
        and not report.polling_failed
    ):
        issues.append("chưa thấy callback nào tới Ops")
    if report.collectors:
        issues.append("không thu thập được đủ dữ liệu")
    return list(dict.fromkeys(issues))


def verdict_text(report: Report) -> str:
    issues = verdict_issues(report)
    return "✅ ổn" if not issues else "⚠️ " + " · ".join(issues)


def _format_age(seconds: float | None) -> str:
    if seconds is None:
        return "không rõ"
    total = int(seconds)
    days, remainder = divmod(total, 86_400)
    hours, remainder = divmod(remainder, 3_600)
    minutes, secs = divmod(remainder, 60)
    if days:
        return f"{days} ngày {hours} giờ"
    if hours:
        return f"{hours} giờ {minutes} phút"
    if minutes:
        return f"{minutes} phút"
    return f"{secs} giây"


def _format_time(epoch: float | None) -> str:
    if epoch is None:
        return "không rõ"
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime(
        "%d/%m/%Y %H:%M UTC"
    )


def _yes_no(value: bool | None) -> str:
    if value is True:
        return "có"
    if value is False:
        return "không"
    return "không rõ"


def format_report(report: Report) -> str:
    """Báo cáo Markdown, không chứa token, chat id hay nội dung tin nhắn."""
    lines = [f"### Chẩn đoán duyệt Telegram: {verdict_text(report)}", ""]
    lines.append(
        f"Bản đang chạy: `{sanitize_text(report.release, limit=20)}`"
        f" · container ops chạy từ {sanitize_text(report.started, limit=40)}"
        f" · health: {sanitize_text(report.health, limit=40)}"
    )
    ops = report.ops

    lines.extend(["", "**Cấu hình không bí mật**"])
    lines.append(
        "- `APPROVAL_ENABLED`: "
        + (
            "đang bật"
            if ops.enabled is True
            else "đang tắt"
            if ops.enabled is False
            else "không rõ"
        )
    )
    lines.append(
        "- Token bot duyệt (`TELEGRAM_CHANNEL_BOT_TOKEN`): "
        + ("có" if ops.token_present else "KHÔNG CÓ")
    )
    if ops.store.approver_ids_invalid:
        lines.append(
            "- ❌ `APPROVAL_APPROVER_IDS` không hợp lệ: Ops tắt phần duyệt"
            " (fail closed); quyền duyệt của các quyết định là không rõ."
        )

    lines.extend(["", "**getWebhookInfo** (không gọi getUpdates)"])
    webhook = ops.webhook
    if webhook.error:
        lines.append(f"- ❌ Không gọi được: {webhook.error}")
    elif not webhook.checked:
        lines.append("- Chưa kiểm tra.")
    else:
        lines.append(
            "- Webhook: "
            + (
                "CÓ đặt — nút bấm đi tới webhook, getUpdates không nhận"
                if webhook.url_set
                else "không đặt — getUpdates nhận được nút"
            )
        )
        lines.append(
            "- Update Telegram đang chờ giao: "
            + (
                str(webhook.pending_update_count)
                if webhook.pending_update_count is not None
                else "không rõ"
            )
        )
        if webhook.last_error_date:
            lines.append(
                "- Lỗi gần nhất: "
                + _format_time(float(webhook.last_error_date))
                + " · "
                + (webhook.last_error_message or "không có thông điệp")
            )
        else:
            lines.append("- Lỗi gần nhất: không có")

    lines.extend(
        [
            "",
            "**Token bot trong các container đang chạy**"
            " (hash 10 ký tự đầu SHA-256, không in giá trị)",
        ]
    )
    if report.holders:
        for holder in report.holders:
            if is_send_only(holder):
                note = " · giữ token (chỉ gửi)"
            elif holder.hash_prefix in report.duplicate_groups:
                note = " ⚠️ trùng"
            else:
                note = ""
            lines.append(
                f"- `{holder.service}` · `{holder.variable}` ·"
                f" `{holder.hash_prefix}`{note}"
            )
    else:
        lines.append("- Không container nào có biến token bot.")
    processes = ", ".join(ops.processes) if ops.processes else "không thấy"
    if ops.error:
        processes = "không rõ (probe lỗi)"
    lines.append(f"- Tiến trình trong `ops` còn giữ token duyệt: {processes}")

    store = ops.store
    lines.extend(["", f"**Sổ duyệt** (`{store.path or DEFAULT_STATE_DB}`)"])
    if ops.error:
        lines.append("- ❌ Không đọc được: probe trong container ops lỗi.")
    elif store.error:
        lines.append(f"- ❌ Không đọc được: {store.error}")
    elif not store.present:
        lines.append("- Chưa có DB (Ops chưa gửi yêu cầu duyệt nào).")
    else:
        lines.append(f"- Yêu cầu chờ: {len(store.pending)}")
        for request in store.pending:
            lines.append(
                f"  - `{request.content_id}` · {request.kind} ·"
                f" `{request.short_id}` · {_format_age(request.age_seconds)}"
            )
        lines.append(f"- Quyết định gần nhất: {len(store.decisions)}")
        for decision in store.decisions:
            lines.append(
                f"  - {_format_time(decision.at)} · {decision.action} ·"
                f" `{decision.content_id}` · authorized:"
                f" {_yes_no(decision.authorized)}"
            )
        lines.append(
            "- Offset getUpdates đã lưu: "
            + (str(store.offset) if store.offset is not None else "chưa có")
        )

    lines.extend(
        [
            "",
            "<details><summary>Log Ops 72 giờ có callback/getUpdates/duyệt —"
            f" {len(report.logs)} dòng mới nhất, đã gộp trùng và làm sạch</summary>",
            "",
            "```",
            *(report.logs or ("không có dòng nào",)),
            "```",
            "",
            "</details>",
        ]
    )

    if report.collectors:
        lines.extend(["", "**Lỗi thu thập**"])
        for error in report.collectors:
            lines.append(f"- {sanitize_text(error, limit=200)}")

    lines.extend(
        [
            "",
            "_Chẩn đoán chỉ đọc: không gọi getUpdates, không in token, chat id hay"
            " nội dung tin nhắn._",
        ]
    )
    return "\n".join(lines)


# ------------------------------------------------------------------ thu thập trên server


def _run(
    args: Sequence[str],
    *,
    cwd: Path,
    stdin: str | None = None,
    timeout: float = 60.0,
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
        return subprocess.CompletedProcess(
            list(args), 124, "", type(exc).__name__
        )


def _running_services(
    docker: str, infra: Path
) -> tuple[tuple[str, ...], str | None]:
    proc = _run(
        [docker, "compose", "ps", "--services", "--status", "running"], cwd=infra
    )
    if proc.returncode != 0:
        return (), f"docker compose ps lỗi: {sanitize_text(proc.stderr, limit=160)}"
    services = tuple(
        line.strip() for line in proc.stdout.splitlines() if line.strip()
    )
    return services, None


def _collect_token_holders(
    docker: str, infra: Path, services: Sequence[str]
) -> tuple[tuple[TokenHolder, ...], tuple[str, ...]]:
    holders: list[TokenHolder] = []
    errors: list[str] = []
    for service in services:
        proc = _run(
            [docker, "compose", "exec", "-T", service, "sh", "-c", _TOKEN_HASH_SCRIPT],
            cwd=infra,
        )
        if proc.returncode != 0:
            errors.append(
                f"`{sanitize_text(service, limit=40)}`: không đọc được biến môi"
                f" trường (mã {proc.returncode})"
            )
            continue
        if "=unavailable" in proc.stdout:
            errors.append(
                f"`{sanitize_text(service, limit=40)}`: không băm được token"
                " (thiếu sha256sum và python3 trong container)"
            )
        holders.extend(parse_token_holders(service, proc.stdout))
    return tuple(holders), tuple(errors)


def _collect_ops_probe(
    docker: str, infra: Path
) -> tuple[dict[str, Any] | None, str | None]:
    proc = _run(
        [docker, "compose", "exec", "-T", "ops", "python3", "-"],
        cwd=infra,
        stdin=_OPS_PROBE,
    )
    data = parse_probe_output(proc.stdout)
    if data is not None:
        return data, None
    detail = sanitize_text(proc.stderr, limit=160) or "không có kết quả"
    return None, f"probe trong ops lỗi (mã {proc.returncode}): {detail}"


def _collect_logs(docker: str, infra: Path) -> tuple[str, str | None]:
    proc = _run(
        [
            docker,
            "compose",
            "logs",
            "--no-color",
            "--since",
            LOG_SINCE,
            "--tail",
            "20000",
            "ops",
        ],
        cwd=infra,
        timeout=90.0,
    )
    if proc.returncode != 0:
        detail = sanitize_text(proc.stderr, limit=160)
        return proc.stdout, f"docker compose logs lỗi: {detail}"
    return proc.stdout, None


def _ops_runtime(docker: str, infra: Path) -> tuple[str, str]:
    proc = _run(
        [docker, "compose", "ps", "-q", "--status", "running", "ops"], cwd=infra
    )
    container_id = proc.stdout.strip().splitlines()[0] if proc.stdout.strip() else ""
    if not container_id:
        return "", ""
    started = _run(
        [docker, "inspect", "-f", "{{.State.StartedAt}}", container_id], cwd=infra
    )
    health = _run(
        [
            docker,
            "inspect",
            "-f",
            "{{if .State.Health}}{{.State.Health.Status}}{{else}}không có healthcheck{{end}}",
            container_id,
        ],
        cwd=infra,
    )
    return started.stdout.strip()[:19], health.stdout.strip()


def _release(current: Path) -> str:
    try:
        return current.resolve().name[:7]
    except OSError:
        return current.name[:7]


def _print_report(body: str) -> None:
    print("=====REPORT-BEGIN=====")
    print(body)
    print("=====REPORT-END=====")


def _print_fail(message: str) -> None:
    print("=====REPORT-BEGIN=====")
    print(f"### Chẩn đoán duyệt Telegram: ❌ {sanitize_text(message, limit=200)}")
    print("=====REPORT-END=====")


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    docker: str = "docker",
    now: float | None = None,
) -> int:
    """In báo cáo giữa hai dấu ``=====REPORT-...=====``; 1 khi không chạy được check."""
    del argv  # tag/timeout/keep do server-check-ssh.sh truyền, check này không cần.
    environment = dict(os.environ) if env is None else dict(env)
    deploy_dir = Path(
        environment.get("DEPLOY_DIR") or "~/marketing-deploy"
    ).expanduser()
    current = deploy_dir / "current"
    infra = current / "infra"
    home = environment.get("HOME") or os.path.expanduser("~")

    if not infra.is_dir():
        _print_fail(f"không thấy bản deploy hiện tại ở {deploy_dir}")
        return 1

    services, services_error = _running_services(docker, infra)
    if services_error is not None:
        _print_fail(services_error)
        return 1
    if "ops" not in services:
        _print_fail("container ops không chạy")
        return 1

    holders, holder_errors = _collect_token_holders(docker, infra, services)
    probe_data, probe_error = _collect_ops_probe(docker, infra)
    log_raw, log_error = _collect_logs(docker, infra)
    started, health = _ops_runtime(docker, infra)

    collectors = list(holder_errors)
    if probe_error:
        collectors.append(probe_error)
    if log_error:
        collectors.append(log_error)

    ops = ops_probe_from(probe_data, time.time() if now is None else now)
    if probe_error and ops.error is None:
        ops = OpsProbe(
            enabled=ops.enabled,
            token_present=ops.token_present,
            processes=ops.processes,
            webhook=ops.webhook,
            store=ops.store,
            error=probe_error,
        )

    report = Report(
        release=_release(current),
        started=started,
        health=health,
        holders=holders,
        ops=ops,
        logs=summarize_logs(log_raw, home=home),
        collectors=tuple(collectors),
    )
    _print_report(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
