#!/usr/bin/env python3
"""Kiểm tra allowlist toolset, chính sách Kanban và giới hạn context phiên Hermes.

Chỉ đọc ``platform_toolsets``, ``agent.disabled_toolsets``, ``kanban`` và ``compression``
trong infra/hermes/config.example.yaml bằng một bộ đọc YAML tối giản (thư viện chuẩn).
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
# Kanban chỉ là bề mặt điều khiển (D4): Hermes không nhận/reclaim/khởi chạy agent.
# Compose tắt dispatcher bằng HERMES_KANBAN_DISPATCH_IN_GATEWAY=false; config phải
# khai báo thêm để không phụ thuộc một biến môi trường.
KANBAN_DISPATCH_KEYS = ("dispatch_in_gateway", "review_dispatch")
KANBAN_ORCHESTRATION_KEYS = ("auto_decompose",)
KANBAN_DISPATCH_LABEL = "Kanban tắt dispatcher (gateway và review)"
KANBAN_ORCHESTRATION_LABEL = "Kanban không tự decompose và không nhận thẻ"
# Giới hạn context phiên (v0.22.5): không có cơ chế tự reset phiên gateway theo thời gian
# trong core, nên các khóa ``compression`` là hàng rào chi phí thực sự. Trần token phải
# thấp hơn nhiều so với cửa sổ 1M của model để mỗi lượt không gửi lại toàn bộ lịch sử.
COMPRESSION_KEYS = ("threshold_tokens", "idle_compact_after_seconds", "proactive_prune_tokens")
MAX_THRESHOLD_TOKENS = 200_000
MAX_IDLE_COMPACT_SECONDS = 86_400
MAX_PROACTIVE_PRUNE_TOKENS = 100_000
COMPRESSION_THRESHOLD_LABEL = "Compression có trần token tuyệt đối"
COMPRESSION_IDLE_LABEL = "Compression nén phiên im lâu khi quay lại"
COMPRESSION_PRUNE_LABEL = "Compression dọn tool result cũ sớm"
CHECK_LABELS = (
    "Toolset Telegram chỉ gồm allowlist an toàn",
    "Toolset CLI chỉ gồm allowlist an toàn",
    "Agent tắt terminal/file/execute_code toàn cục",
    KANBAN_DISPATCH_LABEL,
    KANBAN_ORCHESTRATION_LABEL,
    COMPRESSION_THRESHOLD_LABEL,
    COMPRESSION_IDLE_LABEL,
    COMPRESSION_PRUNE_LABEL,
)


def _yaml_positive_int(raw: str, key: str, max_value: int) -> tuple[int | None, str]:
    # Hermes đọc số từ config; policy chỉ nhận số nguyên dương viết trần để tránh
    # giá trị bị hiểu khác đi (chuỗi trong nháy, float, hậu tố đơn vị).
    value = raw.strip()
    if not re.fullmatch(r"[0-9]+", value):
        return None, f"compression.{key} phải là số nguyên dương (không đặt trong nháy)"
    number = int(value)
    if number <= 0:
        return None, f"compression.{key} phải lớn hơn 0"
    if number > max_value:
        return None, f"compression.{key} phải <= {max_value} (đang {number})"
    return number, ""


def _yaml_bool(raw: str, key: str) -> bool:
    # Chỉ nhận bool YAML thật, không nháy: Hermes coi chuỗi "false" là truthy.
    value = raw.strip()
    if value.lower() == "true":
        return True
    if value.lower() == "false":
        return False
    raise ValueError(f"kanban.{key} phải là true hoặc false (không đặt trong nháy)")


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


def parse_config(
    path: Path,
) -> tuple[dict[str, list[str]], list[str] | None, dict[str, object], dict[str, str]]:
    """Trả (platform_toolsets, disabled_toolsets, kanban, compression). Ném ValueError nếu sai cấu trúc."""
    platforms: dict[str, list[str]] = {}
    disabled: list[str] | None = None
    kanban: dict[str, object] = {}
    compression: dict[str, str] = {}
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
        if section == "kanban":
            if indent == 2:
                key, sep, rest = content.partition(":")
                if not sep:
                    raise ValueError("kanban phải là các khóa dạng tên: giá_trị")
                key = key.strip()
                rest = rest.strip()
                active_kind = ""
                active_list = None
                if key in KANBAN_DISPATCH_KEYS or key in KANBAN_ORCHESTRATION_KEYS:
                    if not rest:
                        raise ValueError(f"kanban.{key} thiếu giá trị")
                    kanban[key] = _yaml_bool(rest, key)
                elif key == "dispatch_profiles":
                    active_kind = "dispatch_profiles"
                    if rest.startswith("["):
                        kanban[key] = _inline_list(rest)
                    elif not rest:
                        kanban[key] = []
                        active_list = kanban[key]
                    else:
                        raise ValueError("kanban.dispatch_profiles phải là danh sách")
                # Các khóa kanban khác: bỏ qua, không kiểm tra.
                continue
            if indent >= 4 and content.startswith("- ") and active_kind == "dispatch_profiles" and active_list is not None:
                active_list.append(content[2:].strip().strip("'\""))
                continue
            # Giá trị lồng nhau của khóa không kiểm tra: bỏ qua.
            continue
        if section == "compression":
            if indent == 2:
                key, sep, rest = content.partition(":")
                if not sep:
                    raise ValueError("compression phải là các khóa dạng tên: giá_trị")
                key = key.strip()
                # Các khóa compression khác (threshold, tail_mode, ...) không kiểm tra.
                if key in COMPRESSION_KEYS:
                    compression[key] = rest.strip()
                continue
            # Giá trị lồng nhau (ví dụ model_thresholds): bỏ qua.
            continue
    return platforms, disabled, kanban, compression


def _check_kanban(kanban: dict[str, object]) -> list[tuple[str, str, str]]:
    results: list[tuple[str, str, str]] = []
    problems: list[str] = []
    for key in KANBAN_DISPATCH_KEYS:
        if key not in kanban:
            problems.append(f"không thấy kanban.{key}")
        elif kanban[key] is not False:
            problems.append(f"kanban.{key} phải là false")
    results.append(("FAIL" if problems else "OK", KANBAN_DISPATCH_LABEL, "; ".join(problems)))

    problems = []
    for key in KANBAN_ORCHESTRATION_KEYS:
        if key not in kanban:
            problems.append(f"không thấy kanban.{key}")
        elif kanban[key] is not False:
            problems.append(f"kanban.{key} phải là false")
    if "dispatch_profiles" not in kanban:
        problems.append("không thấy kanban.dispatch_profiles (phải là [])")
    elif not isinstance(kanban["dispatch_profiles"], list) or kanban["dispatch_profiles"]:
        problems.append("kanban.dispatch_profiles phải là [] (fail-closed)")
    results.append(("FAIL" if problems else "OK", KANBAN_ORCHESTRATION_LABEL, "; ".join(problems)))
    return results


def _check_compression(compression: dict[str, str]) -> list[tuple[str, str, str]]:
    results: list[tuple[str, str, str]] = []

    problems: list[str] = []
    threshold: int | None = None
    if "threshold_tokens" not in compression:
        problems.append("không thấy compression.threshold_tokens")
    else:
        threshold, reason = _yaml_positive_int(
            compression["threshold_tokens"], "threshold_tokens", MAX_THRESHOLD_TOKENS
        )
        if reason:
            problems.append(reason)
    results.append(("FAIL" if problems else "OK", COMPRESSION_THRESHOLD_LABEL, "; ".join(problems)))

    problems = []
    if "idle_compact_after_seconds" not in compression:
        problems.append("không thấy compression.idle_compact_after_seconds")
    else:
        _, reason = _yaml_positive_int(
            compression["idle_compact_after_seconds"],
            "idle_compact_after_seconds",
            MAX_IDLE_COMPACT_SECONDS,
        )
        if reason:
            problems.append(reason)
    results.append(("FAIL" if problems else "OK", COMPRESSION_IDLE_LABEL, "; ".join(problems)))

    problems = []
    prune: int | None = None
    if "proactive_prune_tokens" not in compression:
        problems.append("không thấy compression.proactive_prune_tokens")
    else:
        prune, reason = _yaml_positive_int(
            compression["proactive_prune_tokens"],
            "proactive_prune_tokens",
            MAX_PROACTIVE_PRUNE_TOKENS,
        )
        if reason:
            problems.append(reason)
    if prune is not None and threshold is not None and prune >= threshold:
        problems.append(
            "compression.proactive_prune_tokens phải nhỏ hơn compression.threshold_tokens"
        )
    results.append(("FAIL" if problems else "OK", COMPRESSION_PRUNE_LABEL, "; ".join(problems)))
    return results


def check_config(path: Path) -> list[tuple[str, str, str]]:
    results: list[tuple[str, str, str]] = []
    try:
        platforms, disabled, kanban, compression = parse_config(path)
    except (OSError, ValueError) as exc:
        reason = "không đọc được config" if isinstance(exc, OSError) else str(exc)
        return [("FAIL", label, reason) for label in CHECK_LABELS]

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
    results.extend(_check_kanban(kanban))
    results.extend(_check_compression(compression))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Kiểm tra allowlist toolset, chính sách Kanban và giới hạn context Hermes"
    )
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
