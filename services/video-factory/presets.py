#!/usr/bin/env python3
"""Preset dự phòng: dựng cảnh bằng template cố định khi HTML của LLM vẫn lỗi.

Sau tối đa 2 lần sửa, cảnh lỗi được thay bằng một preset đơn giản (thẻ chữ, ảnh
zoom, clip trong khung). Video vẫn hoàn tất và ``report.json`` ghi rõ cảnh nào dùng
preset. Preset chỉ dùng HTML/CSS trong kit, không mạng, không script.

Placeholder trong ``kit/presets/*.html`` dùng dạng ``{{TEN}}``; mọi giá trị chèn vào
đều được HTML-escape nên lời kể (dữ liệu từ Internet) không thể thành thẻ.
"""
from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Iterable, Mapping, Sequence

PLACEHOLDER_RE = re.compile(r"\{\{([A-Z_]+)\}\}")
# HyperFrames phục vụ đúng thư mục dựng (chứa index.html), nên CSS của kit phải là
# đường dẫn tương đối; đường dẫn tuyệt đối /opt/... chỉ còn để đọc composition cũ.
SHARED_STYLESHEET = "kit/styles.css"
ANIMATIONS_STYLESHEET = "kit/animations.css"
LOTTIE_RUNNER = "kit/lottie-runner.js"
COMPOSITION_ID = "main"
STAGE_WIDTH = 1080
STAGE_HEIGHT = 1920
DEFAULT_KIT_DIR = Path(__file__).resolve().parent / "kit"
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".avif")
CLIP_EXTENSIONS = (".mp4", ".webm", ".mov")

PRESET_KIND_BY_VISUAL = {
    "news_image": "image",
    "stock": "image",
    "ai_image": "image",
    "news_clip": "clip",
    "ai_video": "clip",
    "screen_capture": "clip",
    "text_card": "text",
    "chart_code": "text",
    "map_code": "text",
    "timeline_code": "text",
}
PRESET_FILES = {
    "text": "presets/text-card.html",
    "image": "presets/image-zoom.html",
    "clip": "presets/clip-in-frame.html",
}


class PresetError(Exception):
    """Không dựng được preset (thiếu template hoặc dữ liệu cảnh sai)."""


def load_preset_templates(kit_dir: str | Path = DEFAULT_KIT_DIR) -> dict[str, str]:
    root = Path(kit_dir)
    templates: dict[str, str] = {}
    for kind, relative in PRESET_FILES.items():
        path = root / relative
        try:
            templates[kind] = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise PresetError(f"thiếu preset {relative}: {exc}") from None
    return templates


def _scene_id(scene: Mapping[str, object], index: int) -> str:
    scene_id = str(scene.get("id") or "").strip()
    if not scene_id:
        raise PresetError(f"cảnh thứ {index + 1} thiếu id")
    return scene_id


def _visual(scene: Mapping[str, object]) -> Mapping[str, object]:
    visual = scene.get("visual")
    return visual if isinstance(visual, Mapping) else {}


def _asset_extension_allowed(name: str, kind: str) -> bool:
    lowered = name.casefold()
    return lowered.endswith(CLIP_EXTENSIONS if kind == "clip" else IMAGE_EXTENSIONS)


def select_asset(
    scene: Mapping[str, object],
    assets: Sequence[str],
    *,
    kind: str,
    index: int = 0,
) -> str | None:
    """Chọn file local trong ``assets/`` cho preset; ưu tiên file chứa id cảnh."""
    candidates = [name for name in assets if _asset_extension_allowed(name, kind)]
    if not candidates:
        return None
    scene_id = str(scene.get("id") or "")
    named = [name for name in candidates if scene_id and scene_id in Path(name).stem]
    pool = named or candidates
    return pool[index % len(pool)]


def preset_kind(scene: Mapping[str, object], assets: Sequence[str]) -> str:
    visual = _visual(scene)
    kind = PRESET_KIND_BY_VISUAL.get(str(visual.get("type") or ""), "text")
    if kind == "image" and select_asset(scene, assets, kind="image") is None:
        return "text"
    if kind == "clip" and select_asset(scene, assets, kind="clip") is None:
        if select_asset(scene, assets, kind="image") is not None:
            return "image"
        return "text"
    return kind


def _short(value: object, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(text) <= limit:
        return text
    clipped = text[: limit - 1].rsplit(" ", 1)[0] or text[: limit - 1]
    return clipped + "…"


def _render_template(template: str, values: Mapping[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise PresetError(f"placeholder {key!r} không có giá trị")
        return values[key]

    return PLACEHOLDER_RE.sub(replace, template)


def build_scene_section(
    scene: Mapping[str, object],
    *,
    duration_s: float,
    start_s: float,
    assets: Sequence[str] = (),
    templates: Mapping[str, str] | None = None,
    index: int = 0,
) -> str:
    """Một ``<section>`` preset hợp lệ cho checker (đúng id/duration/start)."""
    if duration_s <= 0:
        raise PresetError("duration_s phải > 0")
    loaded = dict(templates) if templates is not None else load_preset_templates()
    kind = preset_kind(scene, assets)
    visual = _visual(scene)
    asset = select_asset(scene, assets, kind="clip" if kind == "clip" else "image", index=index)
    title = visual.get("on_screen_text") or _short(scene.get("narration"), 60)
    values = {
        "SCENE_ID": html.escape(_scene_id(scene, index), quote=True),
        "DURATION": f"{duration_s:.3f}",
        "START": f"{start_s:.3f}",
        "TITLE": html.escape(_short(title, 80), quote=False),
        "TEXT": html.escape(_short(scene.get("narration"), 160), quote=False),
        "ASSET": html.escape(asset or "", quote=True),
        "ALT": html.escape(_short(visual.get("description") or title, 120), quote=True),
    }
    return _render_template(loaded[kind], values).strip()


def _scene_duration(scene: Mapping[str, object], index: int) -> float:
    try:
        value = float(scene.get("duration_s"))
    except (TypeError, ValueError):
        raise PresetError(f"cảnh thứ {index + 1} thiếu duration_s hợp lệ") from None
    if value <= 0:
        raise PresetError(f"cảnh thứ {index + 1} có duration_s <= 0")
    return value


def build_shell(sections: str, total_s: float, *, lottie: bool = False) -> str:
    """Khung HTML chuẩn của HyperFrames: ``<main>`` gốc giữ id, khung hình và độ dài video.

    ``data-duration`` trên ``<main>`` là tổng độ dài video; ``data-total-duration``
    được giữ lại để composition/kit cũ vẫn đọc được.

    ``data-start="0"`` và ``data-no-timeline`` (thuộc tính boolean, không có giá trị)
    khai báo composition không có timeline GSAP. Thiếu chúng, lint của HyperFrames
    0.9.26 báo lỗi và bước dựng chờ ``window.__timelines`` tới 45 giây trước khi tiếp
    tục, nên preset phải mang đủ hai thuộc tính này.

    ``lottie=True`` nạp đúng một ``kit/lottie-runner.js`` trong ``<head>`` cho
    composition có cảnh người kể chuyện dùng ``data-lottie-src``; không có cảnh nào
    dùng Lottie thì tài liệu không mang script (kit chỉ cho phép đúng runner này).
    """
    script = (
        f'  <script src="{LOTTIE_RUNNER}"></script>\n' if lottie else ""
    )
    return (
        "<!DOCTYPE html>\n"
        '<html lang="vi">\n'
        "<head>\n"
        '  <link rel="stylesheet" href="' + SHARED_STYLESHEET + '">\n'
        '  <link rel="stylesheet" href="' + ANIMATIONS_STYLESHEET + '">\n'
        "  <title>Video Factory preset</title>\n"
        f"{script}"
        "</head>\n"
        "<body>\n"
        f'  <main id="composition" data-composition-id="{COMPOSITION_ID}"'
        ' data-start="0" data-no-timeline'
        f' data-width="{STAGE_WIDTH}" data-height="{STAGE_HEIGHT}"'
        f' data-duration="{total_s:.3f}" data-total-duration="{total_s:.3f}">\n'
        f"{sections}\n"
        "  </main>\n"
        "</body>\n"
        "</html>\n"
    )


def build_preset_composition(
    script: Mapping[str, object],
    scene_durations: Mapping[str, float] | None = None,
    assets: Iterable[str] = (),
    *,
    kit_dir: str | Path = DEFAULT_KIT_DIR,
    selected_scenes: Iterable[str] | None = None,
    templates: Mapping[str, str] | None = None,
) -> str:
    """Composition toàn preset (hoặc chỉ các cảnh được chọn) từ kịch bản."""
    scenes = script.get("scenes") if isinstance(script, Mapping) else None
    if not isinstance(scenes, list) or not scenes:
        raise PresetError("kịch bản phải có scenes")
    loaded = dict(templates) if templates is not None else load_preset_templates(kit_dir)
    asset_list = list(assets)
    selected = set(selected_scenes) if selected_scenes is not None else None
    sections: list[str] = []
    cursor = 0.0
    for index, scene in enumerate(scenes):
        if not isinstance(scene, Mapping):
            raise PresetError(f"cảnh thứ {index + 1} phải là mapping")
        scene_id = _scene_id(scene, index)
        if scene_durations and scene_id in scene_durations:
            duration = float(scene_durations[scene_id])
        else:
            duration = _scene_duration(scene, index)
        if selected is None or scene_id in selected:
            sections.append(
                build_scene_section(
                    scene,
                    duration_s=duration,
                    start_s=cursor,
                    assets=asset_list,
                    templates=loaded,
                    index=index,
                )
            )
        cursor += duration
    return build_shell("\n".join(sections), cursor)
