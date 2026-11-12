#!/usr/bin/env python3
"""Cổng trước khi dựng: chạy ``scripts/scene_script.py`` trên kịch bản đã duyệt.

Clip tin tức > 5 giây hoặc nội dung bên thứ ba vượt ngưỡng là lỗi cứng: dừng trước
khi gọi TTS/renderer, ghi ``render.failed`` với cảnh lỗi. Module này nạp động script
chuẩn của repo để không chép lại quy tắc (ngưỡng nằm một chỗ trong scene_script.py).

Cần PyYAML vì ``scene_script.py`` dùng PyYAML; image Video Factory cài sẵn.
"""
from __future__ import annotations

import importlib.util
import os
import re
from pathlib import Path
from types import ModuleType
from typing import Any, Iterable, Mapping, Sequence

SCENE_PATH_ENV = "SCENE_SCRIPT_PATH"
_SCENE_INDEX_RE = re.compile(r"\$\.scenes\[(\d+)\]")


class GateError(Exception):
    """Không nạp được cổng hoặc kịch bản sai trước khi dựng."""


class PreRenderGateError(GateError):
    """Kịch bản vi phạm quy tắc cứng; không được gọi renderer."""

    def __init__(
        self,
        findings: Sequence[Mapping[str, object]],
        *,
        scene_ids: Sequence[str] = (),
    ) -> None:
        self.findings = tuple(dict(item) for item in findings)
        self.scene_ids = tuple(scene_ids)
        super().__init__(
            f"kịch bản không qua cổng trước khi dựng ({len(self.findings)} lỗi); "
            "dừng, không gọi renderer"
        )


def _candidates() -> list[Path]:
    configured = os.environ.get(SCENE_PATH_ENV)
    if configured:
        return [Path(configured)]
    here = Path(__file__).resolve().parent
    return [
        here / "scripts" / "scene_script.py",
        here.parents[1] / "scripts" / "scene_script.py",
    ]


def scene_script_path() -> Path:
    for path in _candidates():
        if path.is_file():
            return path
    raise GateError(
        "không tìm thấy scripts/scene_script.py; đặt SCENE_SCRIPT_PATH hoặc chạy từ "
        "repo checkout/image có copy script này"
    )


def load_scene_script(path: str | Path | None = None) -> ModuleType:
    target = Path(path) if path is not None else scene_script_path()
    spec = importlib.util.spec_from_file_location("video_factory_scene_script", target)
    if spec is None or spec.loader is None:
        raise GateError(f"không nạp được {target}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except ModuleNotFoundError as exc:
        raise GateError(
            f"không nạp được {target}: thiếu module {exc.name} (image cần PyYAML)"
        ) from None
    except Exception as exc:  # noqa: BLE001 - báo lỗi cấu hình, không nuốt
        raise GateError(f"không nạp được {target}: {type(exc).__name__}: {exc}") from None
    if not hasattr(module, "validate"):
        raise GateError(f"{target} không có hàm validate")
    return module


def _finding_dict(finding: object) -> dict[str, object]:
    if isinstance(finding, Mapping):
        return dict(finding)
    as_dict = getattr(finding, "_asdict", None)
    if callable(as_dict):
        return dict(as_dict())
    return {
        "level": getattr(finding, "level", "error"),
        "code": getattr(finding, "code", "SCHEMA"),
        "path": getattr(finding, "path", "$"),
        "message": getattr(finding, "message", str(finding)),
    }


def script_findings(doc: object, module: ModuleType | None = None) -> list[dict[str, object]]:
    scene_script = module or load_scene_script()
    try:
        findings = scene_script.validate(doc)
    except Exception as exc:  # noqa: BLE001 - dữ liệu YAML lạ
        raise GateError(f"không kiểm tra được kịch bản: {type(exc).__name__}: {exc}") from None
    return [_finding_dict(item) for item in findings]


def error_findings(findings: Iterable[Mapping[str, object]]) -> list[dict[str, object]]:
    return [dict(item) for item in findings if str(item.get("level") or "") == "error"]


def scene_ids_for_findings(
    findings: Iterable[Mapping[str, object]], scenes: Sequence[Mapping[str, object]]
) -> list[str]:
    """Đổi path ``$.scenes[i]...`` thành id cảnh để báo về Ops."""
    found: list[str] = []

    def add(scene_id: str) -> None:
        if scene_id and scene_id not in found:
            found.append(scene_id)

    for finding in findings:
        code = str(finding.get("code") or "")
        path = str(finding.get("path") or "")
        if code == "BG-THIRD-PARTY":
            for scene in scenes:
                visual = scene.get("visual") if isinstance(scene, Mapping) else None
                vtype = visual.get("type") if isinstance(visual, Mapping) else None
                if vtype in {"stock", "news_image", "news_clip"}:
                    add(str(scene.get("id") or "").strip())
            continue
        match = _SCENE_INDEX_RE.match(path)
        if not match:
            continue
        index = int(match.group(1))
        if 0 <= index < len(scenes):
            add(str(scenes[index].get("id") or "").strip())
    return found


def disclosure_findings(doc: object) -> list[dict[str, object]]:
    """Cổng nhãn AI: dùng TTS thì ``synthetic_voice`` phải true và label không rỗng.

    ``scene_script.validate`` đã bắt buộc khối ``ai_disclosure`` và label khi có cờ AI,
    nhưng nó cho phép ``synthetic_voice: false``; Video Factory luôn dùng TTS nên phải
    chặn trước khi TTS/renderer chạy, không để package QA phát hiện muộn.
    """
    findings: list[dict[str, object]] = []
    video = doc.get("video") if isinstance(doc, Mapping) else None
    disclosure = video.get("ai_disclosure") if isinstance(video, Mapping) else None
    if not isinstance(disclosure, Mapping):
        findings.append(
            {
                "level": "error",
                "code": "BG-AI-DISCLOSURE",
                "path": "$.video.ai_disclosure",
                "message": "TTS được dùng nên video.ai_disclosure phải là mapping",
            }
        )
        return findings
    if disclosure.get("synthetic_voice") is not True:
        findings.append(
            {
                "level": "error",
                "code": "BG-AI-DISCLOSURE",
                "path": "$.video.ai_disclosure.synthetic_voice",
                "message": "TTS được dùng nên synthetic_voice phải là true",
            }
        )
    label = disclosure.get("label")
    if not isinstance(label, str) or not label.strip():
        findings.append(
            {
                "level": "error",
                "code": "BG-AI-DISCLOSURE",
                "path": "$.video.ai_disclosure.label",
                "message": "TTS được dùng nên cần label nhãn AI không rỗng",
            }
        )
    return findings


def _with_disclosure(findings: list[dict[str, object]], doc: object) -> list[dict[str, object]]:
    merged: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    for finding in [*findings, *disclosure_findings(doc)]:
        key = (str(finding.get("code") or ""), str(finding.get("path") or ""))
        if key in seen:
            continue
        seen.add(key)
        merged.append(finding)
    return merged


def gate_script(
    doc: object, module: ModuleType | None = None, *, scenes: Sequence[Mapping[str, object]] | None = None
) -> list[dict[str, object]]:
    """Trả findings (kể cả cảnh báo); ném ``PreRenderGateError`` nếu có lỗi cứng."""
    findings = _with_disclosure(script_findings(doc, module), doc)
    errors = error_findings(findings)
    if errors:
        raise PreRenderGateError(errors)
    return findings


def gate_script_for_worker(
    doc: object, module: ModuleType, scenes: Sequence[Mapping[str, object]]
) -> list[dict[str, object]]:
    """Như ``gate_script`` nhưng gắn sẵn ``scene_ids`` vào ngoại lệ."""
    findings = _with_disclosure(script_findings(doc, module), doc)
    errors = error_findings(findings)
    if errors:
        raise PreRenderGateError(
            errors, scene_ids=scene_ids_for_findings(errors, scenes)
        )
    return findings
