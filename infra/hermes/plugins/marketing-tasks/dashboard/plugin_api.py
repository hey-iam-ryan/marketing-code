"""API chỉ đọc cho tab Tasks của dashboard Hermes (T083).

Plugin nằm trong thư mục plugin đóng gói của image (``/opt/hermes/plugins``) và đọc
``tasks/`` và ``streams/`` của bản repo đã deploy, mount chỉ đọc vào container. Không có
route ghi, không gọi GitHub, không gọi LLM.

Quy ước an toàn:

* Frontmatter đọc bằng cùng quy tắc của ``scripts/roadmap.py`` (khóa cho phép, ``issue``
  là số, ``status`` thuộc ``STATUSES``). Không import ``roadmap.py`` lúc chạy vì script
  không được mount; test so ``STATUSES``/khóa với bản gốc.
* Chỉ đọc tệp ``T*.md`` / ``S*.md`` là tệp thường (không symlink), tối đa 256 KiB mỗi tệp
  và 1000 tệp mỗi thư mục. Tệp lỗi bị bỏ qua và ghi vào ``problems`` bằng tên tệp + mã
  cố định; không làm hỏng cả phản hồi.
* Chỉ trả tiêu đề (đã bỏ tiền tố ``[Tên]``) và số tiêu chí tick/tổng; không trả nội dung
  thân tệp, đường dẫn tuyệt đối, giá trị biến môi trường hay văn bản ngoại lệ.
* Đọc tệp trong ``asyncio.to_thread`` để không chặn event loop của gateway.
"""
from __future__ import annotations

import asyncio
import datetime
import fnmatch
import os
import re
import stat
from typing import Any, Dict, List, Optional, Tuple

try:
    from fastapi import APIRouter
except ImportError:  # pragma: no cover - chỉ máy chạy test không cài FastAPI
    APIRouter = None  # type: ignore[assignment]

SCHEMA_VERSION = 1
MAX_FILE_BYTES = 256 * 1024
MAX_FILES = 1000
TASKS_DIR_ENV = "TASKS_DIR"
STREAMS_DIR_ENV = "STREAMS_DIR"
DEFAULT_TASKS_DIR = "/opt/repo/tasks"
DEFAULT_STREAMS_DIR = "/opt/repo/streams"

# Giữ khớp scripts/roadmap.py (có test so sánh).
STATUSES = ["inbox", "ready", "dang-lam", "cho-duyet", "xong", "bi-chan"]
STREAM_KEYS = {"id", "title", "phase", "issue", "status"}
TASK_KEYS = {"id", "title", "stream", "issue", "status", "wait"}
ID_RE = {"stream": re.compile(r"^S\d+$"), "task": re.compile(r"^T\d{3,}$")}

_LINE = re.compile(r"^([a-z_]+):[ \t]*(.*)$")
_OWNER_RE = re.compile(r"^\[([^\[\]]+)\]\s*(.*)$")
_CRITERIA_HEADING = "## Tiêu chí nghiệm thu"
_CHECKBOX_RE = re.compile(r"^\s*-\s\[( |x|X)\]")

PROBLEM_MISSING = "missing"
PROBLEM_NOT_REGULAR = "not_regular_file"
PROBLEM_TOO_LARGE = "too_large"
PROBLEM_TOO_MANY = "too_many_files"
PROBLEM_UNREADABLE = "unreadable"
PROBLEM_BAD_ENCODING = "bad_encoding"
PROBLEM_BAD_FRONTMATTER = "bad_frontmatter"
PROBLEM_BAD_KEYS = "bad_keys"
PROBLEM_BAD_ID = "bad_id"
PROBLEM_BAD_TITLE = "missing_title"
PROBLEM_BAD_STATUS = "bad_status"
PROBLEM_BAD_ISSUE = "bad_issue"
PROBLEM_DUPLICATE = "duplicate_id"

Problem = Dict[str, str]


class FrontError(Exception):
    """Frontmatter sai định dạng; ``code`` là mã cố định."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def tasks_dir() -> str:
    return os.environ.get(TASKS_DIR_ENV) or DEFAULT_TASKS_DIR


def streams_dir() -> str:
    return os.environ.get(STREAMS_DIR_ENV) or DEFAULT_STREAMS_DIR


def parse_front(text: str) -> Tuple[Dict[str, Any], str]:
    """Cùng quy tắc với ``roadmap.parse_front``, lỗi thành mã cố định."""
    if not text.startswith("---\n"):
        raise FrontError(PROBLEM_BAD_FRONTMATTER)
    end = text.find("\n---", 3)
    if end == -1:
        raise FrontError(PROBLEM_BAD_FRONTMATTER)
    meta: Dict[str, Any] = {}
    for raw in text[4:end].splitlines():
        if not raw.strip():
            continue
        match = _LINE.match(raw)
        if not match:
            raise FrontError(PROBLEM_BAD_FRONTMATTER)
        key, val = match.group(1), match.group(2).strip()
        if val.startswith("[") and val.endswith("]"):
            meta[key] = [v.strip() for v in val[1:-1].split(",") if v.strip()]
        else:
            quoted = len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'"
            meta[key] = val[1:-1] if quoted else val
    body = text[end + 4:]
    return meta, body[1:] if body.startswith("\n") else body


def split_owner(title: str) -> Tuple[str, str]:
    """``[Ryan] Làm X`` -> (``Ryan``, ``Làm X``); không tiền tố -> (``""``, title)."""
    match = _OWNER_RE.match(title)
    if not match:
        return "", title
    owner, rest = match.group(1).strip(), match.group(2).strip()
    if not owner or not rest:
        return "", title
    return owner, rest


def count_criteria(body: str) -> Dict[str, int]:
    """Đếm ``- [x]``/``- [ ]`` dưới mục "Tiêu chí nghiệm thu" tới tiêu đề ``## `` kế tiếp."""
    done = total = 0
    inside = False
    for line in body.splitlines():
        if line.startswith("## "):
            inside = line.strip() == _CRITERIA_HEADING
            continue
        if not inside:
            continue
        match = _CHECKBOX_RE.match(line)
        if match:
            total += 1
            if match.group(1) in ("x", "X"):
                done += 1
    return {"done": done, "total": total}


def _problem(file: str, reason: str) -> Problem:
    return {"file": file, "reason": reason}


def _validate_meta(meta: Dict[str, Any], kind: str) -> Optional[str]:
    keys = STREAM_KEYS if kind == "stream" else TASK_KEYS
    if set(meta) - keys:
        return PROBLEM_BAD_KEYS
    issue = meta.get("issue")
    if issue not in (None, "") and not str(issue).isdigit():
        return PROBLEM_BAD_ISSUE
    if not ID_RE[kind].match(str(meta.get("id", ""))):
        return PROBLEM_BAD_ID
    if not str(meta.get("title", "")):
        return PROBLEM_BAD_TITLE
    if str(meta.get("status", "")) not in STATUSES:
        return PROBLEM_BAD_STATUS
    return None


def parse_item(raw: bytes, kind: str) -> Dict[str, Any]:
    """Phân tích một tệp thành bản ghi gọn; ném ``FrontError`` với mã cố định."""
    if len(raw) > MAX_FILE_BYTES:
        raise FrontError(PROBLEM_TOO_LARGE)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise FrontError(PROBLEM_BAD_ENCODING) from None
    meta, body = parse_front(text)
    code = _validate_meta(meta, kind)
    if code:
        raise FrontError(code)
    title = str(meta["title"])
    if kind == "stream":
        return {"id": str(meta["id"]), "title": title, "status": str(meta["status"])}
    owner, clean_title = split_owner(title)
    issue = meta.get("issue")
    return {
        "id": str(meta["id"]),
        "title": clean_title,
        "owner": owner,
        "stream": str(meta.get("stream", "")),
        "status": str(meta["status"]),
        "issue": int(issue) if issue else None,
        "criteria": count_criteria(body),
    }


def _read_regular(path: str) -> bytes:
    """Đọc tối đa ``MAX_FILE_BYTES + 1`` byte của tệp thường, không theo symlink."""
    try:
        info = os.lstat(path)
    except OSError:
        raise FrontError(PROBLEM_UNREADABLE) from None
    if not stat.S_ISREG(info.st_mode):
        raise FrontError(PROBLEM_NOT_REGULAR)
    if info.st_size > MAX_FILE_BYTES:
        raise FrontError(PROBLEM_TOO_LARGE)
    # O_NONBLOCK: nếu tệp bị thay bằng FIFO giữa lstat và open, open không treo luồng.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        raise FrontError(PROBLEM_UNREADABLE) from None
    with os.fdopen(fd, "rb") as handle:
        return handle.read(MAX_FILE_BYTES + 1)


def load_dir(
    directory: str, kind: str, label: str
) -> Tuple[List[Dict[str, Any]], List[Problem]]:
    """Đọc mọi ``T*.md``/``S*.md`` trong thư mục; tệp lỗi chỉ thành một ``problem``."""
    pattern = "S*.md" if kind == "stream" else "T*.md"
    try:
        names = sorted(
            entry for entry in os.listdir(directory) if fnmatch.fnmatchcase(entry, pattern)
        )
    except FileNotFoundError:
        return [], [_problem(label, PROBLEM_MISSING)]
    except (OSError, TypeError, ValueError):
        return [], [_problem(label, PROBLEM_UNREADABLE)]
    problems: List[Problem] = []
    if len(names) > MAX_FILES:
        problems.append(_problem(label, PROBLEM_TOO_MANY))
        names = names[:MAX_FILES]
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for name in names:
        try:
            item = parse_item(_read_regular(os.path.join(directory, name)), kind)
        except FrontError as exc:
            problems.append(_problem(name, exc.code))
            continue
        if item["id"] in seen:
            problems.append(_problem(name, PROBLEM_DUPLICATE))
            continue
        seen.add(item["id"])
        items.append(item)
    return items, problems


def build_tasks_payload(tasks_path: str, streams_path: str) -> Dict[str, Any]:
    tasks, task_problems = load_dir(tasks_path, "task", "tasks")
    streams, stream_problems = load_dir(streams_path, "stream", "streams")
    generated = datetime.datetime.now(datetime.timezone.utc)
    return {
        "version": SCHEMA_VERSION,
        "generatedAt": generated.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tasks": tasks,
        "streams": streams,
        "problems": task_problems + stream_problems,
    }


# Hermes yêu cầu một ``router`` cấp module. Máy chạy unit test có thể không cài
# FastAPI; khi đó ``router`` là None và các hàm thuần vẫn được kiểm bình thường.
if APIRouter is not None:
    router = APIRouter()

    @router.get("/tasks")
    async def get_tasks() -> Dict[str, Any]:
        return await asyncio.to_thread(
            build_tasks_payload, tasks_dir(), streams_dir()
        )

else:  # pragma: no cover - chỉ xảy ra khi thiếu FastAPI
    router = None
