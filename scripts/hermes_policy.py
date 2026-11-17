#!/usr/bin/env python3
"""Kiểm tra allowlist toolset của Hermes bằng cấu trúc YAML, không grep chuỗi.

Chỉ đọc ``platform_toolsets`` và ``agent.disabled_toolsets`` trong
infra/hermes/config.example.yaml bằng một bộ đọc YAML tối giản (thư viện chuẩn).
Cách này bắt được cả preset/alias nguy hiểm thay vì chỉ tìm terminal/file/execute_code.

Dùng:
    python3 scripts/hermes_policy.py --config infra/hermes/config.example.yaml

Đầu ra TAB: ``OK\tnhãn`` / ``FAIL\tnhãn\tlý do``; mã thoát 1 khi có lỗi.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# Toolset được phép trên Telegram và CLI. Preset như hermes-telegram/hermes-cli
# bị từ chối vì chứa terminal, file và code_execution. ``kanban`` được phép từ
# 17/11/2026 (board Hermes là bảng điều khiển thẻ nội dung): bộ điều phối Kanban
# tắt bằng HERMES_KANBAN_DISPATCH_IN_GATEWAY=false nên thẻ không tự sinh agent.
ALLOWED_TOOLSETS = frozenset({"skills", "todo", "mcp-github", "mcp-ops", "kanban"})
PLATFORMS = ("telegram", "cli")
PLATFORM_LABELS = {"telegram": "Telegram", "cli": "CLI"}
# execute_code là công cụ nằm trong toolset code_execution.
REQUIRED_DISABLED = ("terminal", "file", "code_execution")


def _strip_comment(text: str) -> str:
    return re.sub(r"\s+#.*$", "", text).rstrip()


def _inline_list(raw: str) -> list[str]:
    value = raw.strip()
    if not (value.startswith("[") and value.endswith("]")):
        raise ValueError("danh sách phải nằm trong [..] hoặc xuống dòng với '- '")
    body = value[1:-1].strip()
    if not body:
        return []
    items = []
    for item in body.split(","):
        name = item.strip().strip("'\"")
        if not name:
            raise ValueError("danh sách có phần tử rỗng")
        items.append(name)
    return items


def parse_config(path: Path) -> tuple[dict[str, list[str]], list[str] | None]:
    """Trả (platform_toolsets, disabled_toolsets). Ném ValueError nếu sai cấu trúc."""
    platforms: dict[str, list[str]] = {}
    disabled: list[str] | None = None
    section = ""
    active_list: list[str] | None = None
    active_kind = ""
    seen_sections: set[str] = set()

    for raw in path.read_text(encoding="utf-8").splitlines():
        line = _strip_comment(raw)
        if not line:
            continue
        indent = len(line) - len(line.lstrip(" "))
        content = line.strip()
        if indent == 0:
            if content.endswith(":"):
                name = content[:-1].strip()
                # PyYAML/Hermes lấy bản cuối khi khoá top-level bị lặp; parser tối giản
                # sẽ cộng dồn trạng thái nên phải từ chối thay vì báo OK sai.
                if name in seen_sections:
                    raise ValueError(f"khoá top-level bị lặp: {name}")
                seen_sections.add(name)
                section = name
            else:
                section = ""
            active_list = None
            active_kind = ""
            continue

        if section == "platform_toolsets":
            if indent == 2:
                key, sep, rest = content.partition(":")
                if not sep:
                    raise ValueError("platform_toolsets phải là các khóa dạng tên: [..]")
                key = key.strip()
                rest = rest.strip()
                active_kind = "platform"
                if rest.startswith("["):
                    platforms[key] = _inline_list(rest)
                    active_list = None
                elif not rest:
                    platforms[key] = []
                    active_list = platforms[key]
                else:
                    raise ValueError(f"platform_toolsets.{key} phải là danh sách")
                continue
            if indent >= 4 and content.startswith("- ") and active_kind == "platform" and active_list is not None:
                active_list.append(content[2:].strip().strip("'\""))
                continue
            raise ValueError("platform_toolsets có dòng không hợp lệ")
        if section == "agent":
            if indent == 2:
                key, sep, rest = content.partition(":")
                if not sep:
                    raise ValueError("agent phải là các khóa dạng tên: giá_trị")
                key = key.strip()
                rest = rest.strip()
                if key == "disabled_toolsets":
                    active_kind = "disabled"
                    if rest.startswith("["):
                        disabled = _inline_list(rest)
                        active_list = None
                    elif not rest:
                        disabled = []
                        active_list = disabled
                    else:
                        raise ValueError("agent.disabled_toolsets phải là danh sách")
                else:
                    active_kind = ""
                    active_list = None
                continue
            if indent >= 4 and content.startswith("- ") and active_kind == "disabled" and active_list is not None:
                active_list.append(content[2:].strip().strip("'\""))
                continue
            # Các khóa khác trong agent: bỏ qua (ví dụ max_turns).
            continue
    return platforms, disabled


def check_config(path: Path) -> list[tuple[str, str, str]]:
    results: list[tuple[str, str, str]] = []
    try:
        platforms, disabled = parse_config(path)
    except (OSError, ValueError) as exc:
        reason = "không đọc được config" if isinstance(exc, OSError) else str(exc)
        return [("FAIL", f"Toolset {PLATFORM_LABELS[platform]} chỉ gồm allowlist an toàn", reason) for platform in PLATFORMS] + [
            ("FAIL", "Agent tắt terminal/file/execute_code toàn cục", reason)
        ]

    for platform in PLATFORMS:
        label = f"Toolset {PLATFORM_LABELS[platform]} chỉ gồm allowlist an toàn"
        if platform not in platforms:
            results.append(("FAIL", label, f"không thấy platform_toolsets.{platform}"))
            continue
        items = platforms[platform]
        if not items:
            results.append(("FAIL", label, f"platform_toolsets.{platform} rỗng"))
            continue
        bad = sorted({item for item in items if item not in ALLOWED_TOOLSETS})
        if bad:
            results.append(("FAIL", label, "toolset ngoài allowlist: " + ", ".join(bad)))
        else:
            results.append(("OK", label, ""))

    label = "Agent tắt terminal/file/execute_code toàn cục"
    if disabled is None:
        results.append(("FAIL", label, "không thấy agent.disabled_toolsets"))
    else:
        missing = [name for name in REQUIRED_DISABLED if name not in disabled]
        if missing:
            results.append(("FAIL", label, "thiếu: " + ", ".join(missing)))
        else:
            results.append(("OK", label, ""))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kiểm tra allowlist toolset Hermes")
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)

    failed = False
    for status, label, reason in check_config(args.config):
        if status == "OK":
            print(f"OK\t{label}")
        else:
            failed = True
            print(f"FAIL\t{label}\t{reason}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
