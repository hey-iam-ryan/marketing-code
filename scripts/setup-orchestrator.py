#!/usr/bin/env python3
"""Preview/apply AO configuration for this checkout, using the installed Go CLI."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
PROJECT = "marketing-code"


def run(*args: str) -> str:
    result = subprocess.run(args, text=True, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or str(args))
    return result.stdout


def project_object(value: object) -> dict:
    if isinstance(value, dict) and isinstance(value.get("project"), dict):
        value = value["project"]
    if not isinstance(value, dict) or value.get("id") != PROJECT:
        raise RuntimeError("AO trả về project không đúng định dạng/id; chưa thay cấu hình.")
    return value


def normalized(value: object) -> object:
    """AO serializes unset typed objects as {}; ignore only those empty objects."""
    if isinstance(value, dict):
        cleaned = {key: normalized(item) for key, item in value.items()}
        return {key: item for key, item in cleaned.items() if item != {}}
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Đăng ký repo và lưu config vào daemon AO")
    args = parser.parse_args()
    config = json.loads((ROOT / ".orchestrator/project.json").read_text(encoding="utf-8"))
    config["agentRules"] = (ROOT / ".orchestrator/worker.md").read_text(encoding="utf-8")
    config["orchestratorRules"] = (ROOT / ".orchestrator/orchestrator.md").read_text(encoding="utf-8")
    if not args.apply:
        print(json.dumps(config, ensure_ascii=False, indent=2))
        return 0

    for binary in ("ao", "git", "claude", "codex"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"Thiếu {binary} trong PATH.")
    checkout = Path(run("git", "-C", str(ROOT), "rev-parse", "--show-toplevel").strip()).resolve()
    if checkout != ROOT:
        raise RuntimeError("Script phải nằm trong git root marketing-code.")

    # A failed list is an error, never evidence that the project is absent.
    inventory = json.loads(run("ao", "project", "ls", "--json"))
    projects = inventory.get("projects") if isinstance(inventory, dict) else inventory
    if not isinstance(projects, list):
        raise RuntimeError("Không đọc được danh sách project AO; chưa thay cấu hình.")
    existing = next((p for p in projects if p.get("id") == PROJECT), None)
    created = False
    if existing is None:
        # Do not register the same checkout twice under different IDs.
        for project in projects:
            detail = json.loads(run("ao", "project", "get", project["id"], "--json"))
            if isinstance(detail, dict) and isinstance(detail.get("project"), dict):
                detail = detail["project"]
            path = detail.get("path") if isinstance(detail, dict) else None
            if path and Path(path).resolve() == ROOT:
                raise RuntimeError(f"Repo đã đăng ký bằng id {project.get('id')}; dùng Project Settings.")
        print(run("ao", "project", "add", "--id", PROJECT, "--name", "Marketing Code",
                  "--path", str(ROOT), "--worker-agent", "codex",
                  "--orchestrator-agent", "claude-code"), end="")
        created = True

    project = project_object(json.loads(run("ao", "project", "get", PROJECT, "--json")))
    if not project.get("path") or Path(project["path"]).resolve() != ROOT:
        raise RuntimeError("Project id trỏ tới checkout khác; chưa thay cấu hình.")
    current = normalized(project.get("config") or {})
    if current == normalized(config):
        print("Cấu hình đã đúng; không cần ghi lại.")
        return 0
    # set-config replaces the WHOLE config and its CLI mirror omits effort.
    # Only initialize a project created by this run; even an apparently empty
    # existing config might contain effort omitted by the CLI mirror.
    initial = {"worker": {"agent": "codex"}, "orchestrator": {"agent": "claude-code"}}
    if not created or current not in ({}, initial):
        raise RuntimeError(
            "Project đã có cấu hình khác. set-config thay toàn bộ config và bỏ effort. "
            "Hãy cập nhật trong Project Settings theo bản preview; script không ghi đè."
        )
    run("ao", "project", "set-config", PROJECT, "--config-json", json.dumps(config), "--json")
    saved = project_object(json.loads(run("ao", "project", "get", PROJECT, "--json")))
    if normalized(saved.get("config")) != normalized(config):
        raise RuntimeError("AO lưu config khác bản yêu cầu; kiểm tra ao project get marketing-code --json.")
    print("Đã cấu hình marketing-code: Claude Opus 5.5 → Codex GPT-6.1 Terra.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        sys.exit(1)
