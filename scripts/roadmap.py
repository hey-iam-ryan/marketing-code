#!/usr/bin/env python3
"""Roadmap dạng file: streams/ (epic) và tasks/ (TODO) là nguồn sự thật về công việc dev của repo này.

Lệnh:
  check            kiểm tra hợp lệ + docs/roadmap.md còn mới (thoát mã 1 nếu lỗi)
  render           ghi lại docs/roadmap.md từ streams/ và tasks/
  sync [--apply]   chiếu trạng thái sang label tt:* của Issue (mặc định chỉ in kế hoạch)
  create-issues [--apply]
                   tạo Issue cho file chưa có `issue:` và ghi số Issue vào file
  pull --issue N [--apply]
                   cập nhật `status:` của file theo MỘT Issue vừa bị đóng/mở lại/đổi label

Mỗi file có frontmatter phẳng `khóa: giá trị` (danh sách viết `[T001, T002]`), không cần thư viện ngoài.
Trạng thái đi file -> Issue (`sync`). Chiều ngược (`pull`) chỉ nhận MỘT Issue theo sự kiện, không bao giờ
so cả Issue với file: Issue cũ chưa được chiếu sẽ không ghi đè được file mới hơn. Xem docs/issue-tracking.md.
Thân file là dữ liệu của người viết; Issue giữ phần thảo luận và checklist chi tiết.
"""
import json
import os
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
MARKER_RE = re.compile(r"<!--\s*roadmap-id:\s*([ST]\d+)\s*-->")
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
class Pull:
    item_id: str
    issue: int
    file: str
    old: str
    new: str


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


def run_gh(args: list, stdin: Optional[str] = None) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, check=False, input=stdin)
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


def set_front_field(text: str, key: str, value: str, before: Optional[str] = None) -> str:
    """Đặt `key: value` trong frontmatter, giữ nguyên mọi byte còn lại (kể cả thân file)."""
    if not text.startswith("---\n"):
        raise RoadmapError("thiếu frontmatter '---' ở đầu file")
    end = text.find("\n---", 3)
    if end == -1:
        raise RoadmapError("frontmatter không đóng bằng '---'")
    lines, tail = text[:end].split("\n"), text[end:]
    for i in range(1, len(lines)):
        if re.match(rf"^{re.escape(key)}:", lines[i]):
            lines[i] = f"{key}: {value}"
            return "\n".join(lines) + tail
    at = len(lines)
    if before:
        for i in range(1, len(lines)):
            if re.match(rf"^{re.escape(before)}:", lines[i]):
                at = i
                break
    lines.insert(at, f"{key}: {value}")
    return "\n".join(lines) + tail


def plan_pull(rm: Roadmap, number: int, state: str, state_reason: str, labels: list) -> tuple:
    """Từ trạng thái hiện tại của MỘT Issue, suy ra trạng thái mới của file. Trả về (Pull|None, cảnh báo)."""
    item = next((i for i in rm.items if i.issue == number), None)
    if item is None:
        return None, [f"Issue #{number} không có trong roadmap"]
    if state == "CLOSED":
        if state_reason != "COMPLETED":
            return None, [f"Issue #{number} ({item.id}) đóng với lý do {state_reason or 'không rõ'}: "
                          "không đổi trạng thái, cần quyết định thủ công"]
        new = "xong"
    else:
        tt = [n[3:] for n in labels if n.startswith("tt:")]
        if len(tt) != 1 or tt[0] not in STATUSES:
            return None, [f"Issue #{number} ({item.id}) có {len(tt)} label tt:* hợp lệ, cần đúng 1: không đổi trạng thái"]
        new = tt[0]
    if new == item.status:
        return None, []
    return Pull(item.id, number, item.file, item.status, new), []


def pull(root: pathlib.Path, doc: pathlib.Path, number: int, apply: bool, gh: Callable = run_gh) -> int:
    """Cập nhật status của file theo một Issue. Trả về mã thoát (0 đạt, 1 lỗi)."""
    errors = validate(load(root))
    if errors:
        for e in errors:
            print(f"::error::{e}")
        return 1
    try:
        data = json.loads(gh(["issue", "view", str(number), "--json", "state,stateReason,labels"]))
        labels = [x["name"] for x in data["labels"]]
        change, warnings = plan_pull(load(root), number, data["state"], data.get("stateReason", ""), labels)
    except (GhError, KeyError, json.JSONDecodeError) as exc:
        print(f"::error::Issue #{number}: {exc}")
        return 1
    for w in warnings:
        print(f"::warning::{w}")
    if change is None:
        print("Không có gì để cập nhật.")
        return 0
    text = f"{change.item_id}: {change.old} -> {change.new} (Issue #{number})"
    if not apply:
        print(f"[chạy thử] {text}")
        return 0
    path = root / change.file
    original = path.read_text(encoding="utf-8")
    path.write_text(set_front_field(original, "status", change.new), encoding="utf-8")
    errors = validate(load(root))
    if errors:
        path.write_text(original, encoding="utf-8")
        for e in errors:
            print(f"::error::Không áp dụng {text}: {e}")
        return 1
    doc.write_text(render(load(root)), encoding="utf-8")
    print(text)
    title_file = os.environ.get("ROADMAP_PR_TITLE_FILE")
    if title_file:  # tiêu đề nêu rõ thay đổi để roadmap-pr.sh không bỏ sót cập nhật mới hơn
        pathlib.Path(title_file).write_text(
            f"chore(roadmap): {change.item_id} to {change.new} from issue #{number}\n", encoding="utf-8")
    return 0


def _creation_order(rm: Roadmap) -> list:
    """Stream trước, rồi task theo thứ tự phụ thuộc (việc được chờ đứng trước)."""
    by_id = {t.id: t for t in rm.tasks}
    done: set = set()
    order: list = []

    def visit(t: Item) -> None:
        if t.id in done:
            return
        done.add(t.id)
        for w in t.wait:
            if w in by_id:
                visit(by_id[w])
        order.append(t)

    for t in sorted(rm.tasks, key=lambda x: x.id):
        visit(t)
    return [*sorted(rm.streams, key=lambda x: x.id), *order]


def _issue_body(it: Item, numbers: dict) -> str:
    head = [f"<!-- roadmap-id: {it.id} -->"]
    if it.kind == "task":
        ref = lambda i: f"#{numbers[i]}" if numbers.get(i) else i  # noqa: E731
        head += [f"- **Epic:** {ref(it.stream)}", f"- **Chờ:** {', '.join(ref(w) for w in it.wait) or '—'}", ""]
    return "\n".join(head) + "\n" + it.body.strip() + "\n"


def _issue_labels(it: Item, rm: Roadmap) -> list:
    if it.kind == "stream":
        return ["epic", f"phase-{it.phase}", f"tt:{it.status}"]
    stream = next(s for s in rm.streams if s.id == it.stream)
    return [f"phase-{stream.phase}", f"tt:{it.status}"]


def create_issues(root: pathlib.Path, doc: pathlib.Path, apply: bool, gh: Callable = run_gh) -> int:
    """Tạo Issue cho mọi file chưa có `issue:` rồi ghi số vào file. Chạy lại không tạo trùng:
    Issue đã có dấu `roadmap-id` được nhận lại thay vì tạo mới. Trả về số lỗi."""
    rm = load(root)
    errors = validate(rm)
    if errors:
        for e in errors:
            print(f"::error::{e}")
        return 1
    try:
        listing = json.loads(gh(["issue", "list", "--state", "all", "--limit", "1000", "--json", "number,body"]))
    except (GhError, json.JSONDecodeError) as exc:
        print(f"::error::Không liệt kê được Issue: {exc}")
        return 1
    known: dict = {}
    for entry in listing:
        m = MARKER_RE.search(entry.get("body") or "")
        if m:
            known.setdefault(m.group(1), entry["number"])
    numbers = {it.id: it.issue for it in rm.items if it.issue}
    failures = 0
    changed = False
    for it in _creation_order(rm):
        if it.issue:
            continue
        number = known.get(it.id)
        verb = "nhận lại"
        if number is None:
            verb = "tạo"
            if not apply:
                print(f"[chạy thử] tạo Issue cho {it.id}: {it.title}")
                continue
            args = ["issue", "create", "--title", it.title, "--body-file", "-"]
            for label in _issue_labels(it, rm):
                args += ["--label", label]
            try:
                number = int(gh(args, _issue_body(it, numbers)).strip().rsplit("/", 1)[1])
            except (GhError, ValueError, IndexError) as exc:
                failures += 1
                print(f"::error::Không tạo được Issue cho {it.id}: {exc}")
                continue
        elif not apply:
            print(f"[chạy thử] nhận lại Issue #{number} cho {it.id}")
            continue
        path = root / it.file
        path.write_text(set_front_field(path.read_text(encoding="utf-8"), "issue", str(number), before="status"),
                        encoding="utf-8")
        numbers[it.id] = number
        changed = True
        print(f"{it.id}: {verb} Issue #{number}")
    if changed:
        doc.write_text(render(load(root)), encoding="utf-8")
    return 1 if failures else 0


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
    if cmd == "create-issues":
        return create_issues(ROOT, DOC, "--apply" in argv)
    if cmd == "pull":
        if "--issue" not in argv or not argv[argv.index("--issue") + 1:] or not argv[argv.index("--issue") + 1].isdigit():
            print("Thiếu hoặc sai --issue <số>")
            return 2
        return pull(ROOT, DOC, int(argv[argv.index("--issue") + 1]), "--apply" in argv)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
