"""Đọc tiến độ việc dev từ ``tasks/*.md`` cho phần "Việc dev" của báo cáo sáng.

``tasks/`` là nguồn sự thật về TODO của repo (xem ``docs/issue-tracking.md``). Mô-đun
này chỉ đọc tệp Markdown trong một thư mục, không gọi mạng, không gọi LLM và không
import ``scripts/roadmap.py``: bộ phân tích frontmatter tối giản ở đây chỉ lấy các khóa
phẳng ``id``, ``title``, ``status`` và các dòng tiêu chí chưa tick.

Trạng thái hợp lệ giống ``scripts/roadmap.py``: ``inbox``, ``ready``, ``dang-lam``,
``cho-duyet``, ``xong``, ``bi-chan``. Tệp sai định dạng hoặc sai trạng thái bị bỏ qua;
thiếu thư mục hoặc không đọc được thì phần báo cáo ghi "chưa có số liệu" nhưng phần còn
lại của báo cáo vẫn gửi.

Tham chiếu: ``docs/design-phong-marketing-ai.md`` mục 4.4 (việc định kỳ bằng code) và
``services/ops/README.md`` (mục "Báo cáo sáng và báo cáo tuần").
"""
from __future__ import annotations

import logging
import pathlib
import re
import stat
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

TASKS_DIR_ENV = "REPORT_TASKS_DIR"
DEFAULT_TASKS_DIR = "/app/tasks"
STATUSES = ("inbox", "ready", "dang-lam", "cho-duyet", "xong", "bi-chan")
STATUS_ORDER = {
    "cho-duyet": 0,
    "dang-lam": 1,
    "ready": 2,
    "inbox": 3,
    "bi-chan": 4,
}
MAX_ITEMS = 5
MAX_WAITING = 5
MAX_TITLE_CHARS = 64
MAX_FILE_BYTES = 256 * 1024

_FRONT_LINE = re.compile(r"^([a-z_]+):[ \t]*(.*)$")
_TASK_ID = re.compile(r"^T\d{3,}$")
_OPEN_CRITERION = re.compile(r"^\s*[-*]\s+\[\s\]\s*(.*)$")
_DIRECTOR = re.compile(r"giám đốc|chủ dự án", re.IGNORECASE)
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class DevProgressError(Exception):
    """Không đọc được thư mục ``tasks/``."""


@dataclass(frozen=True)
class DevTask:
    """Một việc trong ``tasks/*.md``, chỉ gồm các trường báo cáo cần."""

    id: str
    title: str
    status: str
    waiting_on_director: bool = False


def parse_front(text: str) -> tuple[dict[str, str], str]:
    """Tách frontmatter phẳng ``khóa: giá trị`` khỏi thân Markdown.

    Chỉ nhận khóa chữ thường như ``scripts/roadmap.py``; giá trị danh sách được giữ
    nguyên dạng chuỗi vì phần báo cáo không cần. Ném ``ValueError`` khi thiếu hoặc
    không đóng frontmatter, hoặc có dòng sai định dạng.
    """
    if not isinstance(text, str):
        raise TypeError("text phải là chuỗi")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("thiếu frontmatter '---' ở đầu tệp")
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        raise ValueError("frontmatter không đóng bằng '---'")
    meta: dict[str, str] = {}
    for raw in lines[1:end]:
        if not raw.strip():
            continue
        match = _FRONT_LINE.match(raw)
        if match is None:
            raise ValueError(f"dòng frontmatter sai định dạng: {raw!r}")
        value = match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        meta[match.group(1)] = value
    return meta, "\n".join(lines[end + 1:])


def _task_id_key(task_id: str) -> tuple[int, str]:
    """Khóa sắp xếp theo số (T999 trước T1000), rồi theo chuỗi để ổn định."""
    return (int(task_id[1:]), task_id)


def load_tasks(directory: str | pathlib.Path) -> list[DevTask]:
    """Đọc mọi tệp ``*.md`` hợp lệ trong ``directory``, sắp xếp theo số của id.

    Bỏ qua tệp sai định dạng, sai id/trạng thái, thiếu tiêu đề, không phải tệp thường
    (symlink, FIFO, thiết bị) hoặc quá lớn. Thư mục không tồn tại/không đọc được thì
    ném ``DevProgressError``.
    """
    root = pathlib.Path(directory)
    if not root.is_dir():
        raise DevProgressError("không đọc được thư mục tasks")
    try:
        paths = sorted(root.glob("*.md"))
    except OSError as exc:
        raise DevProgressError("không đọc được thư mục tasks") from exc
    tasks: list[DevTask] = []
    seen: set[str] = set()
    for path in paths:
        task = _read_task(path)
        if task is None or task.id in seen:
            continue
        seen.add(task.id)
        tasks.append(task)
    return sorted(tasks, key=lambda task: _task_id_key(task.id))


def build_dev_progress_section(tasks: Iterable[DevTask]) -> dict[str, object]:
    """Dựng dict gọn cho phần "Việc dev": số xong/tổng, tối đa 5 việc mở, chờ Giám đốc.

    Việc ``bi-chan`` chỉ hiện khi không còn việc mở nào khác. Thứ tự ưu tiên:
    ``cho-duyet``, ``dang-lam``, ``ready``, ``inbox``, ``bi-chan``; cùng trạng thái thì
    theo id. Không có việc nào đọc được thì phần này coi như chưa có số liệu.
    """
    items = list(tasks)
    if not items:
        return {"available": False}
    total = len(items)
    done = sum(task.status == "xong" for task in items)
    open_tasks = [task for task in items if task.status != "xong"]
    preferred = [task for task in open_tasks if task.status != "bi-chan"]
    pool = preferred or open_tasks
    pool.sort(
        key=lambda task: (
            STATUS_ORDER.get(task.status, len(STATUSES)),
            _task_id_key(task.id),
        )
    )
    waiting = [
        task
        for task in open_tasks
        if task.status == "cho-duyet" or task.waiting_on_director
    ]
    waiting.sort(
        key=lambda task: (
            STATUS_ORDER.get(task.status, len(STATUSES)),
            _task_id_key(task.id),
        )
    )
    return {
        "available": True,
        "total": total,
        "done": done,
        "items": [
            {"id": task.id, "title": _short_title(task.title), "status": task.status}
            for task in pool[:MAX_ITEMS]
        ],
        "remaining": max(0, len(pool) - MAX_ITEMS),
        "waiting": [
            {"id": task.id, "title": _short_title(task.title)}
            for task in waiting[:MAX_WAITING]
        ],
        "waiting_remaining": max(0, len(waiting) - MAX_WAITING),
    }


def section_from_directory(directory: str | pathlib.Path) -> dict[str, object]:
    """Như ``build_dev_progress_section`` nhưng đọc thư mục; lỗi thì báo chưa có số liệu."""
    try:
        tasks = load_tasks(directory)
    except DevProgressError:
        logging.getLogger(__name__).debug(
            "Không đọc được tasks/ cho phần Việc dev của báo cáo Ops"
        )
        return {"available": False}
    if not tasks:
        logging.getLogger(__name__).debug(
            "Không có việc dev hợp lệ trong tasks/ cho báo cáo Ops"
        )
        return {"available": False}
    return build_dev_progress_section(tasks)


def dev_progress_section_from_env(env: Mapping[str, str]) -> dict[str, object]:
    """Đọc ``REPORT_TASKS_DIR`` (mặc định ``/app/tasks``) và dựng phần "Việc dev".

    Không bao giờ ném lỗi vì dữ liệu thiếu: mọi trường hợp không đọc được đều trả
    ``{"available": False}`` để phần còn lại của báo cáo vẫn gửi.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    raw = env.get(TASKS_DIR_ENV, "")
    directory = raw.strip() if isinstance(raw, str) else ""
    return section_from_directory(directory or DEFAULT_TASKS_DIR)


def _read_task(path: pathlib.Path) -> DevTask | None:
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
        meta, body = parse_front(text)
    except (OSError, ValueError):
        return None
    task_id = meta.get("id", "").strip()
    title = _short_title(meta.get("title", ""))
    status = meta.get("status", "").strip()
    if not _TASK_ID.match(task_id) or status not in STATUSES or not title:
        return None
    return DevTask(
        id=task_id,
        title=title,
        status=status,
        waiting_on_director=status == "cho-duyet" or _mentions_director(body),
    )


def _mentions_director(body: str) -> bool:
    for line in body.splitlines():
        match = _OPEN_CRITERION.match(line)
        if match is not None and _DIRECTOR.search(match.group(1)):
            return True
    return False


def _short_title(value: object) -> str:
    text = _CONTROL_CHARS.sub("", " ".join(str(value).split()))
    if len(text) <= MAX_TITLE_CHARS:
        return text
    return text[: MAX_TITLE_CHARS - 1].rstrip() + "…"
