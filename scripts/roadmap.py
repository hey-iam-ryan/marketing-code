#!/usr/bin/env python3
"""Roadmap dạng file: streams/ (epic) và tasks/ (TODO) là nguồn sự thật về công việc dev của repo này.

Lệnh:
  check            kiểm tra hợp lệ + docs/roadmap.md còn mới (thoát mã 1 nếu lỗi)
  render           ghi lại docs/roadmap.md từ streams/ và tasks/
  sync [--apply]   chiếu trạng thái sang label tt:* của Issue (mặc định chỉ in kế hoạch)

Mỗi file có frontmatter phẳng `khóa: giá trị` (danh sách viết `[T001, T002]`), không cần thư viện ngoài.
Một chiều duy nhất: file -> Issue. Không bao giờ đọc trạng thái từ Issue để ghi ngược vào file.
Thân file là dữ liệu của người viết; Issue giữ phần thảo luận và checklist chi tiết.
"""
import json
import pathlib
import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Callable, Optional

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "roadmap.md"
STATUSES = ["inbox", "ready", "dang-lam", "cho-duyet", "xong", "bi-chan"]
STREAM_KEYS = {"id", "title", "phase", "issue", "status"}
TASK_KEYS = {"id", "title", "stream", "issue", "status", "wait"}
ID_RE = {"stream": re.compile(r"^S\d+$"), "task": re.compile(r"^T\d{3,}$")}
_LINE = re.compile(r"^([a-z_]+):[ \t]*(.*)$")


class RoadmapError(Exception):
    """File roadmap sai định dạng."""


class GhError(RuntimeError):
    """Lệnh gh thất bại."""


@dataclass
class Item:
    kind: str  # "stream" | "task"
    id: str
    title: str
    status: str
    issue: Optional[int]
    file: str
    stream: str = ""
    phase: str = ""
    wait: list = field(default_factory=list)
    body: str = ""


@dataclass
class Roadmap:
    streams: list
    tasks: list

    @property
    def items(self) -> list:
        return [*self.streams, *self.tasks]


@dataclass
class Change:
    issue: int
    add: str
    remove: list


def parse_front(text: str) -> tuple:
    if not text.startswith("---\n"):
        raise RoadmapError("thiếu frontmatter '---' ở đầu file")
    end = text.find("\n---", 3)
    if end == -1:
        raise RoadmapError("frontmatter không đóng bằng '---'")
    meta: dict = {}
    for raw in text[4:end].splitlines():
        if not raw.strip():
            continue
        m = _LINE.match(raw)
        if not m:
            raise RoadmapError(f"dòng frontmatter sai định dạng: {raw!r}")
        key, val = m.group(1), m.group(2).strip()
        if val.startswith("[") and val.endswith("]"):
            meta[key] = [v.strip() for v in val[1:-1].split(",") if v.strip()]
        else:
            meta[key] = val[1:-1] if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'" else val
    body = text[end + 4:]
    return meta, body[1:] if body.startswith("\n") else body


def _load_dir(root: pathlib.Path, kind: str) -> list:
    keys = STREAM_KEYS if kind == "stream" else TASK_KEYS
    items = []
    for path in sorted((root / (kind + "s")).glob("*.md")):
        try:
            meta, body = parse_front(path.read_text(encoding="utf-8"))
            unknown = set(meta) - keys
            if unknown:
                raise RoadmapError(f"khóa không hợp lệ: {', '.join(sorted(unknown))}")
            issue = meta.get("issue")
            if issue not in (None, "") and not str(issue).isdigit():
                raise RoadmapError(f"issue phải là số nguyên, nhận {issue!r}")
            items.append(Item(
                kind=kind, id=str(meta.get("id", "")), title=str(meta.get("title", "")),
                status=str(meta.get("status", "")), issue=int(issue) if issue else None,
                file=f"{kind}s/{path.name}", stream=str(meta.get("stream", "")),
                phase=str(meta.get("phase", "")), wait=list(meta.get("wait", [])), body=body,
            ))
        except RoadmapError as exc:
            raise RoadmapError(f"{kind}s/{path.name}: {exc}") from exc
    return items


def load(root: pathlib.Path) -> Roadmap:
    return Roadmap(streams=_load_dir(root, "stream"), tasks=_load_dir(root, "task"))


def validate(rm: Roadmap) -> list:
    errors: list = []
    seen_ids: dict = {}
    seen_issues: dict = {}
    for it in rm.items:
        if not ID_RE[it.kind].match(it.id):
            errors.append(f"{it.file}: id {it.id!r} sai định dạng")
        elif not pathlib.PurePath(it.file).name.startswith(it.id + "-") and pathlib.PurePath(it.file).stem != it.id:
            errors.append(f"{it.file}: tên file phải bắt đầu bằng '{it.id}-'")
        if it.id in seen_ids:
            errors.append(f"{it.file}: trùng id {it.id} với {seen_ids[it.id]}")
        seen_ids.setdefault(it.id, it.file)
        if not it.title:
            errors.append(f"{it.file}: thiếu title")
        if it.status not in STATUSES:
            errors.append(f"{it.file}: trạng thái {it.status!r} không hợp lệ (cho phép: {', '.join(STATUSES)})")
        if it.issue is not None:
            if it.issue in seen_issues:
                errors.append(f"{it.file}: Issue #{it.issue} đã được {seen_issues[it.issue]} dùng")
            seen_issues.setdefault(it.issue, it.file)
    stream_ids = {s.id for s in rm.streams}
    task_by_id = {t.id: t for t in rm.tasks}
    for t in rm.tasks:
        if t.stream not in stream_ids:
            errors.append(f"{t.file}: stream {t.stream!r} không tồn tại")
        for w in t.wait:
            if w == t.id:
                errors.append(f"{t.file}: task chờ chính nó")
            elif w not in task_by_id:
                errors.append(f"{t.file}: chờ {w} không tồn tại")
            elif t.status in ("ready", "dang-lam") and task_by_id[w].status != "xong":
                errors.append(f"{t.file}: {t.id} đang {t.status} nhưng {w} chưa xong")
    errors.extend(_cycles(task_by_id))
    return errors


def _cycles(task_by_id: dict) -> list:
    errors: list = []
    state: dict = {}

    def visit(tid: str, path: list) -> None:
        state[tid] = 1
        for w in task_by_id[tid].wait:
            if w not in task_by_id or w == tid:
                continue
            if state.get(w) == 1:
                errors.append("vòng phụ thuộc: " + " -> ".join([*path[path.index(w):], tid, w]) if w in path else f"vòng phụ thuộc: {tid} -> {w}")
            elif w not in state:
                visit(w, [*path, tid])
        state[tid] = 2

    for tid in sorted(task_by_id):
        if tid not in state:
            visit(tid, [])
    return errors


def render(rm: Roadmap) -> str:
    out = ["<!-- Sinh tự động bởi `python3 scripts/roadmap.py render`. Không sửa tay: sửa streams/ và tasks/. -->",
           "# Roadmap", ""]
    done = sum(t.status == "xong" for t in rm.tasks)
    out += [f"Tiến độ chung: {done}/{len(rm.tasks)} task xong.", ""]
    for s in sorted(rm.streams, key=lambda x: x.id):
        kids = sorted((t for t in rm.tasks if t.stream == s.id), key=lambda x: x.id)
        ref = f" (#{s.issue})" if s.issue else ""
        out += [f"## {s.id} — {s.title}{ref} — {s.status}", "",
                f"Tiến độ: {sum(t.status == 'xong' for t in kids)}/{len(kids)}", "",
                "| ID | Việc | Trạng thái | Chờ | Issue |", "|---|---|---|---|---|"]
        for t in kids:
            wait = ", ".join(t.wait) or "—"
            issue = f"#{t.issue}" if t.issue else "—"
            out.append(f"| {t.id} | {t.title} | {t.status} | {wait} | {issue} |")
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def check(root: pathlib.Path, doc: pathlib.Path) -> list:
    try:
        rm = load(root)
    except RoadmapError as exc:
        return [str(exc)]
    errors = validate(rm)
    if errors:
        return errors
    if not doc.exists():
        return [f"{doc.name} chưa có: chạy `python3 scripts/roadmap.py render`"]
    if doc.read_text(encoding="utf-8") != render(rm):
        return [f"{doc.name} đã cũ so với streams/ và tasks/: chạy `python3 scripts/roadmap.py render`"]
    return []


def plan_sync(rm: Roadmap, labels_by_issue: dict) -> list:
    changes: list = []
    for it in rm.items:
        if it.issue is None:
            continue
        want = "tt:" + it.status
        current = [n for n in labels_by_issue.get(it.issue, []) if n.startswith("tt:")]
        if current != [want]:
            changes.append(Change(it.issue, want, [n for n in current if n != want]))
    return changes


def run_gh(args: list) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh {' '.join(args[:2])} thất bại")
    return proc.stdout


def sync(rm: Roadmap, apply: bool, gh: Callable = run_gh) -> int:
    """Trả về số Issue lỗi. Mặc định chỉ in kế hoạch."""
    failures = 0
    labels: dict = {}
    for it in rm.items:
        if it.issue is None or it.issue in labels:
            continue
        try:
            data = json.loads(gh(["issue", "view", str(it.issue), "--json", "labels"]))
            labels[it.issue] = [x["name"] for x in data["labels"]]
        except (GhError, KeyError, json.JSONDecodeError) as exc:
            failures += 1
            print(f"::error::Issue #{it.issue} ({it.id}): {exc}")
    pending = [c for c in plan_sync(rm, labels) if c.issue in labels]
    for c in pending:
        text = f"#{c.issue}: +{c.add}" + "".join(f" -{n}" for n in c.remove)
        if not apply:
            print(f"[chạy thử] {text}")
            continue
        args = ["issue", "edit", str(c.issue), "--add-label", c.add]
        if c.remove:
            args += ["--remove-label", ",".join(c.remove)]
        try:
            gh(args)
            print(text)
        except GhError as exc:
            failures += 1
            print(f"::error::Issue #{c.issue}: {exc}")
    if not pending:
        print("Label Issue đã khớp với streams/ và tasks/.")
    return failures


def main(argv: list) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "check":
        errors = check(ROOT, DOC)
        for e in errors:
            print(f"::error::{e}")
        if not errors:
            print("✅ OK: streams/, tasks/ và docs/roadmap.md hợp lệ")
        return 1 if errors else 0
    if cmd == "render":
        rm = load(ROOT)
        errors = validate(rm)
        if errors:
            for e in errors:
                print(f"::error::{e}")
            return 1
        DOC.write_text(render(rm), encoding="utf-8")
        print(f"Đã ghi {DOC.relative_to(ROOT)}")
        return 0
    if cmd == "sync":
        rm = load(ROOT)
        errors = validate(rm)
        if errors:
            for e in errors:
                print(f"::error::{e}")
            return 1
        return 1 if sync(rm, apply="--apply" in argv) else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
