"""API chỉ đọc cho tab Pipeline của dashboard Hermes.

Plugin nằm trong thư mục plugin đóng gói của image (``/opt/hermes/plugins``) và đọc
hai bản JSON do Ops ghi trên volume ``ops-status``. Không có route ghi nào: mọi thao
tác duyệt/đăng vẫn nằm ở Telegram.

Quy ước an toàn:

* Chỉ chấp nhận schema ``version`` là số nguyên >= 1 (Ops ghi bản 2 từ T078 và chỉ
  thêm trường; mirror/plugin bỏ qua trường lạ, nên tăng version không phải cách báo
  thay đổi phá vỡ tương thích) và tệp tối đa 2 MiB (chặn tệp phình/độc).
* Mọi lỗi được trả bằng mã cố định (``missing``, ``too_large``, ...), không trả
  đường dẫn tuyệt đối, giá trị biến môi trường hay văn bản ngoại lệ.
* Đọc tệp trong ``asyncio.to_thread`` để không chặn event loop của gateway
  (``plugins.isolation: in_process``).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

try:
    from fastapi import APIRouter, HTTPException
except ImportError:  # pragma: no cover - chỉ máy chạy test không cài FastAPI
    APIRouter = None  # type: ignore[assignment]
    HTTPException = None  # type: ignore[assignment]

MAX_FILE_BYTES = 2 * 1024 * 1024
SCHEMA_VERSION = 1
SOURCE_STATUS = "status"
SOURCE_ACTIVITY = "activity"
STATUS_FILE_ENV = "PIPELINE_STATUS_FILE"
ACTIVITY_FILE_ENV = "PIPELINE_ACTIVITY_FILE"
DEFAULT_STATUS_FILE = "/ops-status/dispatcher-status.json"
DEFAULT_ACTIVITY_FILE = "/ops-status/dispatcher-activity.json"
CONTENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

PROBLEM_MISSING = "missing"
PROBLEM_TOO_LARGE = "too_large"
PROBLEM_BAD_VERSION = "bad_version"
PROBLEM_INVALID_JSON = "invalid_json"
PROBLEM_UNREADABLE = "unreadable"

Problem = Dict[str, str]
Snapshot = Dict[str, Any]


def status_file() -> str:
    """Đường dẫn bản trạng thái; đổi bằng ``PIPELINE_STATUS_FILE`` khi cần."""
    return os.environ.get(STATUS_FILE_ENV) or DEFAULT_STATUS_FILE


def activity_file() -> str:
    """Đường dẫn dòng thời gian; đổi bằng ``PIPELINE_ACTIVITY_FILE`` khi cần."""
    return os.environ.get(ACTIVITY_FILE_ENV) or DEFAULT_ACTIVITY_FILE


def is_valid_content_id(value: str) -> bool:
    """ID do Ops sinh: chữ/số đầu tiên, tối đa 64 ký tự, chỉ ``-`` và ``_``."""
    return bool(CONTENT_ID_RE.match(value or ""))


def _problem(source: str, reason: str) -> Problem:
    return {"source": source, "reason": reason}


def parse_snapshot(raw: bytes, source: str) -> Tuple[Optional[Snapshot], Optional[Problem]]:
    """Kiểm kích thước, schema và cấu trúc của một bản JSON đã đọc.

    Hàm thuần Python để test không cần FastAPI. Lỗi luôn là mã cố định, không kèm
    nội dung tệp hay văn bản ngoại lệ.
    """
    if len(raw) > MAX_FILE_BYTES:
        return None, _problem(source, PROBLEM_TOO_LARGE)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, _problem(source, PROBLEM_INVALID_JSON)
    if not isinstance(data, dict):
        return None, _problem(source, PROBLEM_INVALID_JSON)
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int):
        return None, _problem(source, PROBLEM_BAD_VERSION)
    # Ops writes version 2 (T078 adds gates/steps/hashes/actor/videoId/publishAt
    # additively) and a newer version may appear; unknown fields are ignored, so any
    # integer version >= 1 is readable. Older, bool, float or string versions are not.
    if version < SCHEMA_VERSION:
        return None, _problem(source, PROBLEM_BAD_VERSION)
    if not isinstance(data.get("jobs"), list):
        return None, _problem(source, PROBLEM_INVALID_JSON)
    return data, None


def read_snapshot(path: str, source: str) -> Tuple[Optional[Snapshot], Optional[Problem]]:
    """Đọc tối đa ``MAX_FILE_BYTES + 1`` byte rồi chuyển cho ``parse_snapshot``.

    Không ném ngoại lệ: mọi lỗi hệ tệp thành ``missing`` hoặc ``unreadable``.
    """
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        return None, _problem(source, PROBLEM_MISSING)
    except (OSError, TypeError, ValueError):
        return None, _problem(source, PROBLEM_UNREADABLE)
    return parse_snapshot(raw, source)


def _find_job(snapshot: Optional[Snapshot], content_id: str) -> Optional[Dict[str, Any]]:
    if not isinstance(snapshot, dict):
        return None
    for job in snapshot.get("jobs") or []:
        if isinstance(job, dict) and job.get("content_id") == content_id:
            return job
    return None


def build_jobs_payload(status_path: str, activity_path: str) -> Dict[str, Any]:
    """Trả cả hai nguồn và danh sách lỗi; ``ok`` khi ít nhất một nguồn đọc được."""
    status, status_problem = read_snapshot(status_path, SOURCE_STATUS)
    activity, activity_problem = read_snapshot(activity_path, SOURCE_ACTIVITY)
    problems: List[Problem] = [
        problem
        for problem in (status_problem, activity_problem)
        if problem is not None
    ]
    return {
        "version": SCHEMA_VERSION,
        "ok": status is not None or activity is not None,
        "status": status,
        "activity": activity,
        "problems": problems,
    }


def build_job_payload(
    content_id: str, status_path: str, activity_path: str
) -> Optional[Dict[str, Any]]:
    """Một job theo ``content_id`` từ dòng thời gian và/hoặc bản trạng thái.

    Job lỗi đã ra khỏi cửa sổ 7 ngày của dòng thời gian vẫn có trong bản trạng thái,
    khi đó ``job`` là ``None``. Trả ``None`` khi cả hai nguồn đều không có job.
    """
    activity, _ = read_snapshot(activity_path, SOURCE_ACTIVITY)
    status, _ = read_snapshot(status_path, SOURCE_STATUS)
    job = _find_job(activity, content_id)
    status_job = _find_job(status, content_id)
    if job is None and status_job is None:
        return None
    return {"version": SCHEMA_VERSION, "job": job, "status": status_job}


# Hermes yêu cầu một ``router`` cấp module. Máy chạy unit test có thể không cài
# FastAPI; khi đó ``router`` là None và test route tự bỏ qua, còn các hàm thuần
# vẫn được kiểm bình thường.
if APIRouter is not None:
    router = APIRouter()

    @router.get("/jobs")
    async def get_jobs() -> Dict[str, Any]:
        return await asyncio.to_thread(
            build_jobs_payload, status_file(), activity_file()
        )

    @router.get("/jobs/{content_id}")
    async def get_job(content_id: str) -> Dict[str, Any]:
        if not is_valid_content_id(content_id):
            raise HTTPException(status_code=400, detail="invalid content id")
        payload = await asyncio.to_thread(
            build_job_payload, content_id, status_file(), activity_file()
        )
        if payload is None:
            raise HTTPException(status_code=404, detail="not found")
        return payload

else:  # pragma: no cover - chỉ xảy ra khi thiếu FastAPI
    router = None
