#!/usr/bin/env python3
"""Đồng bộ label trạng thái tt:* của Issue theo vòng đời Pull Request.

Quy tắc (xác định, không dùng LLM):
  - PR mở/mở lại/sẵn sàng review  -> Issue được liên kết chuyển sang tt:dang-lam
    (trừ Issue đã tt:xong).
  - PR được merge                  -> chỉ Issue có "Closes/Fixes/Resolves: #N" sang tt:xong;
    Issue chỉ "Refs: #N" giữ nguyên vì việc chưa chắc đã xong.
  - PR đóng không merge            -> không đổi gì.
  - Issue có label `epic` không bao giờ bị đổi tự động (epic là stream, trạng thái do người quyết).
Mỗi Issue giữ đúng một label tt:* (xem docs/design-phong-marketing-ai.md mục 4.3).

Thân PR là dữ liệu không tin cậy: chỉ trích số nguyên, mọi lệnh gh dùng danh sách tham số
(không qua shell). Môi trường (đặt bởi workflow .github/workflows/issue-sync.yml):
PR_ACTION, PR_MERGED ("true"/"false"), PR_BODY, GH_TOKEN, GH_REPO.
"""
import json
import os
import re
import subprocess
import sys
from typing import Callable, Optional

STATUS_PREFIX = "tt:"
IN_PROGRESS = "tt:dang-lam"
DONE = "tt:xong"
OPEN_ACTIONS = {"opened", "reopened", "ready_for_review"}

_LINE = re.compile(
    r"^[ \t]*(?P<kw>closes|close|fixes|fix|resolves|resolve|refs|ref)[ \t]*:?[ \t]+"
    r"(?P<nums>#\d+(?:[ \t]*,[ \t]*#\d+)*)",
    re.IGNORECASE | re.MULTILINE,
)
_CLOSING = {"closes", "close", "fixes", "fix", "resolves", "resolve"}


class GhError(RuntimeError):
    """Lệnh gh thất bại."""


def parse_links(body: Optional[str]) -> tuple[set[int], set[int]]:
    """Trả về (closes, refs). Một Issue có cả hai thì tính là closes."""
    closes: set[int] = set()
    refs: set[int] = set()
    for m in _LINE.finditer(body or ""):
        target = closes if m.group("kw").lower() in _CLOSING else refs
        target.update(int(n) for n in re.findall(r"\d+", m.group("nums")))
    return closes, refs - closes


def plan_labels(
    action: str, merged: bool, is_closing: bool, labels: list[str]
) -> Optional[tuple[str, list[str]]]:
    """Trả về (label cần thêm, các label tt:* cần gỡ) hoặc None nếu không đổi gì."""
    if "epic" in labels:
        return None
    if action in OPEN_ACTIONS:
        target = IN_PROGRESS
        if DONE in labels:
            return None
    elif action == "closed" and merged and is_closing:
        target = DONE
    else:
        return None
    current = [n for n in labels if n.startswith(STATUS_PREFIX)]
    if current == [target]:
        return None
    return target, [n for n in current if n != target]


def run_gh(args: list[str]) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh {' '.join(args[:2])} thất bại")
    return proc.stdout


def sync(action: str, merged: bool, body: str, gh: Callable[[list[str]], str] = run_gh) -> int:
    """Áp kế hoạch lên các Issue được liên kết. Trả về số Issue lỗi."""
    closes, refs = parse_links(body)
    if not closes and not refs:
        print("::notice::PR không liên kết Issue nào (thêm 'Refs: #N' hoặc 'Closes: #N' vào thân PR).")
        return 0
    failures = 0
    for number in sorted(closes | refs):
        try:
            data = json.loads(gh(["issue", "view", str(number), "--json", "labels"]))
            labels = [item["name"] for item in data["labels"]]
            plan = plan_labels(action, merged, number in closes, labels)
            if plan is None:
                print(f"#{number}: giữ nguyên")
                continue
            add, remove = plan
            args = ["issue", "edit", str(number), "--add-label", add]
            if remove:
                args += ["--remove-label", ",".join(remove)]
            gh(args)
            print(f"#{number}: +{add}" + "".join(f" -{n}" for n in remove))
        except (GhError, KeyError, json.JSONDecodeError) as exc:
            failures += 1
            print(f"::error::Issue #{number}: {exc}")
    return failures


def main() -> int:
    action = os.environ.get("PR_ACTION", "")
    merged = os.environ.get("PR_MERGED", "").lower() == "true"
    failures = sync(action, merged, os.environ.get("PR_BODY", ""))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
