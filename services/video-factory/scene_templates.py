#!/usr/bin/env python3
"""Bộ dựng cảnh xác định từ **kế hoạch JSON** của vai trò ``motion`` (T052 phase 1).

Model không còn viết tay cả ``composition.html``: nó trả một kế hoạch, mỗi cảnh chọn
một template kit, một biến thể bố cục và vài slot chữ. Module này dựng HTML từ kế hoạch
đó bằng code, nên kết quả luôn đạt ``static_check`` và mọi quy tắc thiết kế (vùng an
toàn, cỡ chữ, số nhóm chuyển động) do CSS/renderer bảo đảm thay vì do model nhớ.

Bốn phần công khai, đúng hợp đồng trong
``plans/261115-1800-motion-json-plan-deepseek/plan.md``:

``catalog()``
    Danh mục 10 template của kit: biến thể bố cục, slot (kiểu, giới hạn, bắt buộc),
    một dòng "dùng khi nào". Đây là thứ Ops đưa vào prompt (nhỏ, không dump cả kit).
    30 biến thể (2–3 mỗi template) là 30 modifier ``tpl-<template>--<variant>``
    trong ``kit/styles.css``.

``validate_scene_plan(plan, scene_ids, assets)``
    Trả ``(scenes, errors)``. ``scenes`` chỉ chứa cảnh hợp lệ đã chuẩn hóa (variant
    mặc định được điền, chữ đã cắt khoảng trắng, số đã thành chuỗi); ``errors`` là
    danh sách dict ``{"scene_id", "code", "message"}`` theo từng cảnh. Một cảnh hỏng
    **không** làm hỏng cảnh khác, nên Ops chỉ sửa/preset đúng cảnh lỗi.

``render_scene(entry, *, scene_id, start_s, duration_s, assets)``
    Dựng đúng một ``<section>`` từ một cảnh đã chuẩn hóa. Mốc thời gian chỉ đến từ
    tham số; không có chuỗi nào của model vào thuộc tính hay CSS. Section mang
    ``class="scene clip scene-safe"`` (vùng an toàn của Shorts), thân cảnh là
    ``.scene-body`` cộng class gốc của kit và đúng một modifier
    ``.tpl-<template>--<variant>``; biến thể chỉ đổi CSS, không đổi markup.

``build_document(sections, total_s)``
    Ghép các section thành tài liệu chuẩn bằng ``presets.build_shell`` (thêm
    ``kit/lottie-runner.js`` khi có cảnh người kể chuyện dùng Lottie).

Bảo mật: mọi chuỗi do model cung cấp là **dữ liệu**. Chữ được HTML-escape
(``quote=True``) và cắt theo ``max_chars`` trong danh mục; ``id`` cảnh phải khớp
``^[A-Za-z0-9_-]{1,64}$``; đường dẫn asset phải nằm đúng trong danh sách asset của gói
và đúng loại ảnh/clip; không có placeholder ``{{TEN}}`` nào được thay thế, nên
``{{SCENE_ID}}`` trong lời kể chỉ là chữ.

Mã lỗi của ``validate_scene_plan`` (ổn định, Ops dựa vào để quyết định sửa hay preset):
``plan_invalid``, ``plan_empty``, ``scene_invalid``, ``scene_id_invalid``,
``scene_unknown``, ``scene_duplicate``, ``scene_order``, ``scene_missing``,
``template_required``, ``template_unknown``, ``variant_invalid``, ``variant_unknown``,
``slots_invalid``, ``slot_unknown``, ``slot_required``, ``slot_type``, ``slot_empty``,
``slot_too_long``, ``slot_too_many``, ``slot_too_few``, ``asset_not_allowed``,
``asset_media``, ``mood_unsupported``, ``mood_unknown``, ``custom_html_required``,
``custom_html_too_long``. Cảnh ``custom`` chỉ được **kiểm tra hình dạng** ở đây; HTML
của nó do Ops đưa qua ``static_check`` và vòng sửa như trước.

Chỉ dùng thư viện chuẩn (Ops nạp module này bằng ``importlib`` từ mount chỉ đọc):
module không đọc file, không ghi file và không gọi mạng.
"""
from __future__ import annotations

import html
import importlib.util
import math
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from types import ModuleType

CATALOG_VERSION = 1
CUSTOM_TEMPLATE = "custom"
MAX_SCENE_ID_CHARS = 64
MAX_CUSTOM_HTML_CHARS = 8000
WORD_REVEAL_MAX_INDEX = 12
BIG_NUMBER_COMPACT_ABOVE = 6

SCENE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,%d}$" % MAX_SCENE_ID_CHARS)
WORD_RE = re.compile(r"\S+")
SPACE_RE = re.compile(r"\s+")

# Cùng tập phần mở rộng với presets.py; đọc từ presets để không lệch khi kit đổi.
CHARACTER_ART = "kit/characters/peep-37.svg"
CHARACTER_ANIMATION = "kit/animations/mood-sparkle.json"
ALT_MAX_CHARS = 120


class SceneTemplateError(Exception):
    """Kế hoạch cảnh không dựng được (template/slot/thời gian sai)."""


def _slot(kind: str, *, required: bool, max_chars: int, emphasis_style: str = "", **extra: object) -> dict:
    spec: dict = {"type": kind, "required": required, "max_chars": max_chars}
    if emphasis_style:
        spec["emphasis_style"] = emphasis_style
    spec.update(extra)
    return spec


# Danh mục template. Đây là hợp đồng với Ops (phase 2): tên khoá, biến thể và slot
# không đổi nếu không sửa cả hai phía. `emphasis_style` là lớp trang trí mà chữ trong
# slot đó được nhấn bằng (`.emphasis-marker` hoặc `.emphasis-underline`).
_TEMPLATES: dict[str, dict] = {
    "big-number": {
        "use_when": "Một con số, năm hoặc số liệu nổi bật cần đập vào mắt trước tiên.",
        "variants": ["center", "left", "compact"],
        "default_variant": "center",
        "slots": {
            "label": _slot(
                "text", required=True, max_chars=40, emphasis_style="underline",
                hint="Nhãn ngắn phía trên con số, in hoa được.",
            ),
            "value": _slot(
                "text", required=True, max_chars=12, emphasis_style="underline",
                hint="Giữ khoảng 6 ký tự; số dài (1,2 triệu) dùng variant compact.",
            ),
            "support": _slot(
                "text", required=False, max_chars=110, emphasis_style="underline",
                hint="Một câu giải thích bên dưới con số.",
            ),
        },
    },
    "clip-in-frame": {
        "use_when": "Có clip gốc (news_clip, ai_video, screen_capture) cần chiếu trong khung.",
        "variants": ["full", "framed", "side"],
        "default_variant": "full",
        "slots": {
            "asset": _slot("asset", required=True, max_chars=200, media="clip"),
            "caption": _slot(
                "text", required=True, max_chars=90, emphasis_style="underline",
                hint="Một câu nói clip đang cho thấy gì.",
            ),
        },
    },
    "illustrated-narrator": {
        "use_when": "Cần người kể chuyện minh họa làm phản ứng cho một câu chốt.",
        "variants": ["card", "tight", "full"],
        "default_variant": "card",
        "moods": ["curious", "surprised", "humorous", "reassuring"],
        "default_mood": "curious",
        "slots": {
            "caption": _slot(
                "text", required=True, max_chars=80, emphasis_style="marker",
                hint="Câu ngắn nhân vật đang nói hoặc nghĩ.",
            ),
        },
    },
    "kinetic-quote": {
        "use_when": "Hook, câu trích hoặc ý chính cần hiện từng từ.",
        "variants": ["left", "center", "right"],
        "default_variant": "left",
        "slots": {
            "kicker": _slot(
                "text", required=False, max_chars=32, emphasis_style="underline",
                hint="Nhãn nhỏ phía trên câu, ví dụ HỒ SƠ ĐẦU TIÊN.",
            ),
            "lines": _slot(
                "text_list", required=True, min_items=1, max_items=3, max_chars=56,
                emphasis_style="marker",
                hint="Mỗi dòng tối đa khoảng 8 từ; mỗi dòng thành một dòng tiêu đề.",
            ),
            "support": _slot(
                "text", required=False, max_chars=110, emphasis_style="underline",
                hint="Một câu đỡ bên dưới tiêu đề.",
            ),
        },
    },
    "map": {
        "use_when": "Cần chỉ vị trí hoặc phạm vi địa lý mà không có ảnh bản đồ.",
        "variants": ["focus-center", "focus-left", "focus-right"],
        "default_variant": "focus-center",
        "slots": {
            "label": _slot("text", required=False, max_chars=28, emphasis_style="underline"),
            "caption": _slot(
                "text", required=True, max_chars=90, emphasis_style="underline",
                hint="Câu nói điểm ghim là ở đâu.",
            ),
        },
    },
    "news-image-zoom": {
        "use_when": "Có ảnh tin tức/ảnh AI (news_image, stock, ai_image) cần zoom chậm.",
        "variants": ["full", "split", "inset"],
        "default_variant": "full",
        "slots": {
            "asset": _slot("asset", required=True, max_chars=200, media="image"),
            "caption": _slot(
                "text", required=True, max_chars=90, emphasis_style="underline",
                hint="Chú thích ngắn ngay dưới ảnh.",
            ),
            "standfirst": _slot(
                "text", required=False, max_chars=140, emphasis_style="marker",
                hint="Một câu bối cảnh ở khối chữ bên dưới.",
            ),
        },
    },
    "split-compare": {
        "use_when": "So sánh hai đại lượng, hai mốc thời gian hoặc hai lựa chọn.",
        "variants": ["split", "stacked", "asym"],
        "default_variant": "split",
        "slots": {
            "left_label": _slot(
                "text", required=True, max_chars=24, emphasis_style="underline",
                hint="Nhãn vế trái, ví dụ NĂM 1998.",
            ),
            "left_value": _slot("text", required=True, max_chars=40, emphasis_style="marker"),
            "right_label": _slot(
                "text", required=True, max_chars=24, emphasis_style="underline",
                hint="Nhãn vế phải, ví dụ NĂM 2026.",
            ),
            "right_value": _slot("text", required=True, max_chars=40, emphasis_style="marker"),
            "emphasis": _slot("emphasis", required=False, max_chars=24, max_items=2),
        },
    },
    "sticker-pop": {
        "use_when": "Câu hỏi hoặc punchline ngắn cần bật ra như sticker.",
        "variants": ["tilt-left", "tilt-right", "flat"],
        "default_variant": "tilt-left",
        "slots": {
            "lines": _slot(
                "text_list", required=True, min_items=1, max_items=2, max_chars=20,
                emphasis_style="marker",
                hint="Một hai dòng rất ngắn, mỗi dòng tối đa khoảng 4 từ.",
            ),
            "support": _slot("text", required=False, max_chars=80, emphasis_style="underline"),
        },
    },
    "timeline": {
        "use_when": "Chuỗi mốc thời gian nối tiếp nhau (timeline_code).",
        "variants": ["vertical", "compact", "boxed"],
        "default_variant": "vertical",
        "slots": {
            "events": _slot(
                "text_list", required=True, min_items=2, max_items=4, max_chars=48,
                emphasis_style="underline",
                hint="Mỗi dòng 'MỐC — việc đã xảy ra', 2 đến 4 dòng.",
            ),
        },
    },
    "transition": {
        "use_when": "Chuyển cảnh hoặc chốt video: wipe cho nhịp, card cho câu chuyển, cta cho cảnh cuối kêu gọi hành động.",
        "variants": ["wipe", "card", "cta"],
        "default_variant": "wipe",
        "slots": {
            "kicker": _slot("text", required=False, max_chars=32, emphasis_style="underline"),
            "headline": _slot(
                "text", required=True, max_chars=60, emphasis_style="marker",
                hint="Với variant cta: một câu hành động cụ thể, ngắn.",
            ),
            "support": _slot("text", required=False, max_chars=90, emphasis_style="underline"),
        },
    },
}

_CUSTOM = {
    "use_when": (
        "Chỉ khi 10 template không diễn tả được ý: viết tay đúng một <section "
        'class="scene clip">, HTML được static_check kiểm tra và sửa tối đa 2 lần.'
    ),
    "fields": ["reason", "html"],
}

_MISSING = object()


def catalog() -> dict:
    """Danh mục template/biến thể/slot để Ops đưa vào prompt (bản sao độc lập)."""
    import copy

    return copy.deepcopy(
        {
            "version": CATALOG_VERSION,
            "custom": dict(_CUSTOM),
            "templates": _TEMPLATES,
        }
    )


def template_names() -> list[str]:
    """Tên 10 template của kit, theo thứ tự khai báo."""
    return list(_TEMPLATES)


# ---------------------------------------------------------------------------
# Chuẩn hóa giá trị model
# ---------------------------------------------------------------------------


def _presets() -> ModuleType:
    """Nạp ``presets`` của cùng thư mục, kể cả khi Ops nạp module này bằng importlib."""
    for name in ("_video_factory_presets", "presets"):
        module = sys.modules.get(name)
        if module is not None and hasattr(module, "build_shell"):
            return module
    try:
        import presets as module  # type: ignore[no-redef]
    except ImportError:
        module = None
    if module is not None and hasattr(module, "build_shell"):
        return module
    path = Path(__file__).resolve().parent / "presets.py"
    spec = importlib.util.spec_from_file_location("_video_factory_presets", path)
    if spec is None or spec.loader is None or not path.is_file():
        raise SceneTemplateError(f"không nạp được {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001
        raise SceneTemplateError(
            f"không nạp được {path}: {type(exc).__name__}: {exc}"
        ) from None
    return module


def _asset_extensions(media: str) -> tuple[str, ...]:
    presets = _presets()
    return presets.CLIP_EXTENSIONS if media == "clip" else presets.IMAGE_EXTENSIONS


def _as_text(value: object) -> str | None:
    """Chuỗi từ giá trị JSON; số được chấp nhận, bool/NaN/kiểu khác thì không."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return str(int(value)) if value.is_integer() else repr(value)
    return None


def _normalize_space(text: str) -> str:
    return SPACE_RE.sub(" ", text).strip()


def _error(scene_id: str, code: str, message: str) -> dict:
    return {"scene_id": scene_id, "code": code, "message": message}


def _plan_entries(plan: object) -> tuple[list | None, dict | None]:
    """Danh sách cảnh thô của kế hoạch, hoặc lỗi toàn kế hoạch."""
    if isinstance(plan, Mapping):
        scenes = plan.get("scenes", _MISSING)
        if scenes is _MISSING:
            return None, _error("", "plan_invalid", "kế hoạch thiếu khoá 'scenes'")
    elif isinstance(plan, (list, tuple)):
        scenes = list(plan)
    else:
        return None, _error("", "plan_invalid", "kế hoạch phải là object JSON có 'scenes'")
    if not isinstance(scenes, (list, tuple)):
        return None, _error("", "plan_invalid", "'scenes' phải là danh sách cảnh")
    if not scenes:
        return None, _error("", "plan_empty", "kế hoạch không có cảnh nào")
    return list(scenes), None


# ---------------------------------------------------------------------------
# validate_scene_plan
# ---------------------------------------------------------------------------


def validate_scene_plan(
    plan: object,
    scene_ids: Iterable[str],
    assets: Iterable[str] = (),
) -> tuple[list[dict], list[dict]]:
    """Chuẩn hóa kế hoạch; trả ``(cảnh hợp lệ, lỗi theo cảnh)``.

    ``scene_ids`` là id cảnh của kịch bản theo đúng thứ tự; ``assets`` là danh sách
    đường dẫn tương đối Ops đọc từ ``assets/`` của gói. Cảnh lỗi không được trả về
    trong ``scenes`` nhưng không ảnh hưởng cảnh khác.
    """
    expected = [str(item) for item in scene_ids]
    asset_list = tuple(str(item) for item in assets)
    entries, plan_error = _plan_entries(plan)
    if plan_error is not None:
        return [], [plan_error]

    errors: list[dict] = []
    valid: list[dict] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        expected_id = expected[index] if index < len(expected) else ""
        if not isinstance(entry, Mapping):
            errors.append(
                _error(expected_id, "scene_invalid", f"cảnh thứ {index + 1} phải là object JSON")
            )
            continue
        raw_id = entry.get("id", _MISSING)
        scene_id = _as_text(raw_id)
        scene_id = _normalize_space(scene_id) if scene_id is not None else ""
        if not scene_id:
            errors.append(
                _error(expected_id, "scene_id_invalid", f"cảnh thứ {index + 1} thiếu 'id'")
            )
            continue
        if not SCENE_ID_RE.match(scene_id):
            errors.append(
                _error(
                    scene_id,
                    "scene_id_invalid",
                    f"id cảnh {scene_id!r} chỉ được dùng chữ, số, '_' hoặc '-' "
                    f"và tối đa {MAX_SCENE_ID_CHARS} ký tự",
                )
            )
            continue
        if scene_id in seen:
            errors.append(_error(scene_id, "scene_duplicate", f"id cảnh '{scene_id}' bị lặp"))
            continue
        if scene_id not in expected:
            errors.append(
                _error(scene_id, "scene_unknown", f"cảnh '{scene_id}' không có trong kịch bản")
            )
            continue
        seen.add(scene_id)
        if index >= len(expected) or expected[index] != scene_id:
            errors.append(
                _error(
                    scene_id,
                    "scene_order",
                    f"cảnh '{scene_id}' phải ở vị trí {expected.index(scene_id) + 1} "
                    "theo đúng thứ tự kịch bản",
                )
            )
            continue
        normalized, entry_errors = _validate_entry(entry, scene_id, asset_list)
        if entry_errors:
            errors.extend(entry_errors)
            continue
        valid.append(normalized)

    for scene_id in expected:
        if scene_id not in seen:
            errors.append(
                _error(scene_id, "scene_missing", f"kế hoạch thiếu cảnh '{scene_id}'")
            )
    return valid, errors


def _validate_entry(
    entry: Mapping, scene_id: str, assets: tuple[str, ...]
) -> tuple[dict | None, list[dict]]:
    template = _as_text(entry.get("template", _MISSING))
    template = _normalize_space(template) if template is not None else ""
    if not template:
        return None, [
            _error(scene_id, "template_required", "cảnh thiếu 'template'")
        ]
    if template == CUSTOM_TEMPLATE:
        return _validate_custom(entry, scene_id)

    spec = _TEMPLATES.get(template)
    if spec is None:
        return None, [
            _error(
                scene_id,
                "template_unknown",
                f"template '{template}' không có trong danh mục; dùng một trong: "
                + ", ".join(_TEMPLATES),
            )
        ]

    variant, variant_error = _validate_variant(entry.get("variant", _MISSING), spec, scene_id)
    if variant_error is not None:
        return None, [variant_error]

    errors: list[dict] = []
    mood = None
    raw_mood = entry.get("mood", _MISSING)
    if raw_mood is not _MISSING and raw_mood is not None:
        text = _as_text(raw_mood)
        text = _normalize_space(text) if text is not None else ""
        if "moods" not in spec:
            errors.append(
                _error(
                    scene_id,
                    "mood_unsupported",
                    f"template '{template}' không nhận 'mood'; chỉ "
                    "illustrated-narrator nhận mood",
                )
            )
        elif text not in spec["moods"]:
            errors.append(
                _error(
                    scene_id,
                    "mood_unknown",
                    f"mood {text!r} không hợp lệ; dùng một trong: "
                    + ", ".join(spec["moods"]),
                )
            )
        else:
            mood = text

    raw_slots = entry.get("slots", _MISSING)
    if raw_slots is _MISSING or raw_slots is None:
        raw_slots = {}
    if not isinstance(raw_slots, Mapping):
        errors.append(
            _error(scene_id, "slots_invalid", "'slots' phải là object JSON")
        )
        return None, errors

    unknown = sorted(str(name) for name in raw_slots if name not in spec["slots"])
    if unknown:
        errors.append(
            _error(
                scene_id,
                "slot_unknown",
                f"template '{template}' không có slot: " + ", ".join(unknown)
                + "; slot hợp lệ: " + ", ".join(spec["slots"]),
            )
        )

    values: dict[str, object] = {}
    for name, slot_spec in spec["slots"].items():
        value, slot_errors = _validate_slot(
            name, slot_spec, raw_slots.get(name, _MISSING), assets, scene_id
        )
        errors.extend(slot_errors)
        if value is not None:
            values[name] = value

    if errors:
        return None, errors
    normalized = {
        "id": scene_id,
        "template": template,
        "variant": variant,
        "slots": values,
    }
    if "moods" in spec:
        normalized["mood"] = mood or spec["default_mood"]
    return normalized, []


def _validate_variant(raw: object, spec: Mapping, scene_id: str) -> tuple[str | None, dict | None]:
    if raw is _MISSING or raw is None:
        return spec["default_variant"], None
    if not isinstance(raw, str):
        return None, _error(scene_id, "variant_invalid", "'variant' phải là chuỗi")
    variant = _normalize_space(raw)
    if not variant:
        return spec["default_variant"], None
    if variant not in spec["variants"]:
        return None, _error(
            scene_id,
            "variant_unknown",
            f"variant '{variant}' không hợp lệ cho template này; dùng một trong: "
            + ", ".join(spec["variants"]),
        )
    return variant, None


def _validate_slot(
    name: str,
    spec: Mapping,
    raw: object,
    assets: tuple[str, ...],
    scene_id: str,
) -> tuple[object | None, list[dict]]:
    kind = spec["type"]
    if raw is _MISSING or raw is None:
        if spec["required"]:
            return None, [
                _error(scene_id, "slot_required", f"thiếu slot bắt buộc '{name}'")
            ]
        return None, []
    if isinstance(raw, str) and not raw.strip():
        if spec["required"]:
            return None, [_error(scene_id, "slot_empty", f"slot '{name}' để trống")]
        return None, []
    if isinstance(raw, (list, tuple)) and not raw:
        if spec["required"]:
            return None, [_error(scene_id, "slot_empty", f"slot '{name}' không có phần tử")]
        return None, []

    if kind == "asset":
        text = _as_text(raw)
        if text is None:
            return None, [_error(scene_id, "slot_type", f"slot '{name}' phải là đường dẫn chuỗi")]
        text = text.strip()
        if text not in assets:
            return None, [
                _error(
                    scene_id,
                    "asset_not_allowed",
                    f"asset {text!r} không nằm trong danh sách asset của gói",
                )
            ]
        media = str(spec.get("media") or "image")
        if not text.casefold().endswith(_asset_extensions(media)):
            return None, [
                _error(
                    scene_id,
                    "asset_media",
                    f"asset {text!r} không phải {media} hợp lệ "
                    "(ảnh: " + ", ".join(_asset_extensions("image")) + "; "
                    "clip: " + ", ".join(_asset_extensions("clip")) + ")",
                )
            ]
        return text, []

    if kind == "text":
        text = _as_text(raw)
        if text is None:
            return None, [_error(scene_id, "slot_type", f"slot '{name}' phải là chuỗi")]
        text = _normalize_space(text)
        if not text:
            return None, [_error(scene_id, "slot_empty", f"slot '{name}' để trống")]
        if len(text) > int(spec["max_chars"]):
            return None, [
                _error(
                    scene_id,
                    "slot_too_long",
                    f"slot '{name}' dài {len(text)} ký tự, tối đa {spec['max_chars']}",
                )
            ]
        return text, []

    if kind == "text_list":
        if not isinstance(raw, (list, tuple)):
            return None, [_error(scene_id, "slot_type", f"slot '{name}' phải là danh sách chuỗi")]
        if len(raw) > int(spec["max_items"]):
            return None, [
                _error(
                    scene_id,
                    "slot_too_many",
                    f"slot '{name}' có {len(raw)} phần tử, tối đa {spec['max_items']}",
                )
            ]
        if len(raw) < int(spec.get("min_items", 1)):
            return None, [
                _error(
                    scene_id,
                    "slot_too_few",
                    f"slot '{name}' cần ít nhất {spec.get('min_items', 1)} phần tử",
                )
            ]
        items: list[str] = []
        for item in raw:
            text = _as_text(item)
            if text is None:
                return None, [
                    _error(scene_id, "slot_type", f"slot '{name}' phải là danh sách chuỗi")
                ]
            text = _normalize_space(text)
            if not text:
                return None, [
                    _error(scene_id, "slot_empty", f"slot '{name}' có phần tử rỗng")
                ]
            if len(text) > int(spec["max_chars"]):
                return None, [
                    _error(
                        scene_id,
                        "slot_too_long",
                        f"mỗi phần tử của '{name}' tối đa {spec['max_chars']} ký tự, "
                        f"phần tử dài {len(text)}",
                    )
                ]
            items.append(text)
        return items, []

    if kind == "emphasis":
        if not isinstance(raw, (list, tuple)):
            return None, [_error(scene_id, "slot_type", "slot 'emphasis' phải là danh sách chuỗi")]
        if len(raw) > int(spec["max_items"]):
            return None, [
                _error(
                    scene_id,
                    "slot_too_many",
                    f"slot 'emphasis' có {len(raw)} phần tử, tối đa {spec['max_items']}",
                )
            ]
        terms: list[str] = []
        for item in raw:
            text = _as_text(item)
            if text is None:
                return None, [
                    _error(scene_id, "slot_type", "slot 'emphasis' phải là danh sách chuỗi")
                ]
            text = _normalize_space(text)
            if not text:
                continue
            if len(text) > int(spec["max_chars"]):
                return None, [
                    _error(
                        scene_id,
                        "slot_too_long",
                        f"mỗi cụm nhấn tối đa {spec['max_chars']} ký tự, cụm dài {len(text)}",
                    )
                ]
            terms.append(text)
        return terms or None, []

    raise SceneTemplateError(f"kiểu slot '{kind}' không có trong renderer")


def _validate_custom(entry: Mapping, scene_id: str) -> tuple[dict | None, list[dict]]:
    raw = entry.get("html", _MISSING)
    text = _as_text(raw)
    if text is None or not text.strip():
        return None, [
            _error(
                scene_id,
                "custom_html_required",
                "cảnh custom phải có 'html' là đúng một <section> của cảnh",
            )
        ]
    text = text.strip()
    if len(text) > MAX_CUSTOM_HTML_CHARS:
        return None, [
            _error(
                scene_id,
                "custom_html_too_long",
                f"'html' dài {len(text)} ký tự, tối đa {MAX_CUSTOM_HTML_CHARS}",
            )
        ]
    reason = _as_text(entry.get("reason", "")) or ""
    return {
        "id": scene_id,
        "template": CUSTOM_TEMPLATE,
        "html": text,
        "reason": _normalize_space(reason)[:200],
    }, []


# ---------------------------------------------------------------------------
# Chữ có nhấn và word-reveal
# ---------------------------------------------------------------------------


def _emphasis_ranges(text: str, terms: Sequence[str]) -> list[tuple[int, int]]:
    """Vị trí các cụm cần nhấn, không chồng nhau, theo thứ tự trong câu."""
    ranges: list[tuple[int, int]] = []
    for term in terms or ():
        term = str(term or "")
        if not term:
            continue
        start = text.find(term)
        while start >= 0:
            end = start + len(term)
            if not any(start < other_end and other_start < end for other_start, other_end in ranges):
                ranges.append((start, end))
                break
            start = text.find(term, start + 1)
    ranges.sort()
    return ranges


def _runs(word: str, mask: Sequence[bool]) -> list[list]:
    runs: list[list] = []
    for char, inside in zip(word, mask):
        if runs and runs[-1][1] == inside:
            runs[-1][0] += char
        else:
            runs.append([char, inside])
    return runs


def _rich(
    text: str,
    *,
    terms: Sequence[str] = (),
    style: str = "marker",
    reveal: bool = False,
    start_index: int = 0,
) -> tuple[str, int]:
    """HTML đã escape cho một đoạn chữ, có nhấn và (tuỳ chọn) word-reveal.

    Khoảng trắng được gộp thành một dấu cách để bố cục xác định; mỗi ``.word-reveal``
    mang ``--i`` tăng dần và dừng ở ``WORD_REVEAL_MAX_INDEX`` để cảnh ngắn không phải
    chờ chữ cuối quá lâu. Trả ``(html, chỉ số từ kế tiếp)``.
    """
    ranges = _emphasis_ranges(text, terms)
    units: list[tuple[str, str]] = []
    for match in WORD_RE.finditer(text):
        word = match.group(0)
        base = match.start()
        mask = [
            any(start <= base + offset < end for start, end in ranges)
            for offset in range(len(word))
        ]
        if all(mask):
            units.append((html.escape(word, quote=True), "emphasis"))
        elif not any(mask):
            units.append((html.escape(word, quote=True), "plain"))
        else:
            inner = "".join(
                f'<span class="emphasis-{style}">{html.escape(chunk, quote=True)}</span>'
                if inside
                else html.escape(chunk, quote=True)
                for chunk, inside in _runs(word, mask)
            )
            units.append((inner, "mixed"))

    index = start_index
    pieces: list[str] = []
    run_kind = ""
    run_words: list[str] = []

    def flush() -> None:
        nonlocal run_words
        if not run_words:
            return
        joined = " ".join(run_words)
        pieces.append(
            f'<span class="emphasis-{style}">{joined}</span>'
            if run_kind == "emphasis"
            else joined
        )
        run_words = []

    for inner, kind in units:
        wrapped = (
            f'<span class="word-reveal" style="--i: {min(index, WORD_REVEAL_MAX_INDEX)};">'
            f"{inner}</span>"
            if reveal
            else inner
        )
        index += 1
        if kind == "mixed":
            flush()
            pieces.append(wrapped)
            continue
        if kind != run_kind:
            flush()
            run_kind = kind
        run_words.append(wrapped)
    flush()
    return " ".join(pieces), index


def _slot_rich(
    scene: Mapping,
    name: str,
    *,
    reveal: bool = False,
    start_index: int = 0,
) -> tuple[str, int]:
    text = scene["slots"].get(name)
    if not text:
        return "", start_index
    spec = _TEMPLATES[scene["template"]]["slots"][name]
    return _rich(
        str(text),
        terms=scene["slots"].get("emphasis") or (),
        style=str(spec.get("emphasis_style") or "marker"),
        reveal=reveal,
        start_index=start_index,
    )


def _p(class_name: str, inner: str) -> str:
    return f'<p class="{class_name}">{inner}</p>' if inner else ""


def _progress() -> str:
    return '<div class="scene-progress"><span></span></div>'


# ---------------------------------------------------------------------------
# Renderer từng template: trả về các dòng HTML bên trong khối thân cảnh.
#
# Bố cục do CSS quyết định: thân cảnh luôn là ``.scene-body``, cộng class gốc của
# kit nếu template có, cộng đúng một modifier ``.tpl-<template>--<variant>``. Nhờ
# vậy markup giống nhau giữa các biến thể và không có class ``layout-*`` nào.
# ---------------------------------------------------------------------------


_BASE_LAYOUT_CLASSES: dict[str, str] = {
    "big-number": "big-number-layout",
    "kinetic-quote": "kinetic-quote",
    "split-compare": "compare-layout",
    "timeline": "timeline",
}


def _render_big_number(scene: Mapping) -> list[str]:
    value_class = "big-number-value"
    if scene["variant"] == "compact" or len(scene["slots"]["value"]) > BIG_NUMBER_COMPACT_ABOVE:
        value_class += " compact"
    value, _ = _slot_rich(scene, "value", reveal=True)
    support, _ = _slot_rich(scene, "support")
    label, _ = _slot_rich(scene, "label")
    lines = [
        _progress(),
        _p("big-number-label", label),
        f'<p class="{value_class}">{value}</p>',
        _p("tpl-support", support),
    ]
    return [line for line in lines if line]


def _render_clip_in_frame(scene: Mapping) -> list[str]:
    asset = html.escape(str(scene["slots"]["asset"]), quote=True)
    caption, _ = _slot_rich(scene, "caption")
    video = f'<video class="anim-drift" src="{asset}" muted loop playsinline></video>'
    wrapper = "frame" if scene["variant"] == "framed" else "preset-clip"
    return [
        f'<div class="{wrapper} anim-fade-up">{video}</div>',
        _p("tpl-caption", caption),
    ]


def _render_illustrated_narrator(scene: Mapping) -> list[str]:
    mood = scene.get("mood") or _TEMPLATES["illustrated-narrator"]["default_mood"]
    caption, _ = _slot_rich(scene, "caption")
    return [
        f'<div class="character-narrator character-mood-{mood}">',
        f'  <div class="character-sparkle" data-lottie-src="{CHARACTER_ANIMATION}"></div>',
        f'  <img class="character-art" src="{CHARACTER_ART}" alt="Người kể chuyện minh họa">',
        f"  {_p('character-caption', caption)}",
        "</div>",
    ]


def _render_kinetic_quote(scene: Mapping) -> list[str]:
    index = 0
    rendered: list[str] = []
    for line in scene["slots"]["lines"]:
        html_line, index = _rich(
            str(line),
            terms=scene["slots"].get("emphasis") or (),
            style="marker",
            reveal=True,
            start_index=index,
        )
        rendered.append(html_line)
    headline = "<br> ".join(rendered)
    kicker, _ = _slot_rich(scene, "kicker")
    support, _ = _slot_rich(scene, "support")
    lines = [
        _progress(),
        _p("tpl-kicker", kicker),
        f'<h1 class="headline">{headline}</h1>',
        _p("tpl-support", support),
    ]
    return [line for line in lines if line]


def _render_map(scene: Mapping) -> list[str]:
    label, _ = _slot_rich(scene, "label")
    caption, _ = _slot_rich(scene, "caption")
    lines = [_p("map-label", label)]
    lines.extend(
        [
            '<div class="map-grid anim-zoom">',
            '  <div class="map-road map-road-a"></div>',
            '  <div class="map-road map-road-b"></div>',
            '  <div class="map-pin anim-pulse"></div>',
            "</div>",
            _p("tpl-support anim-fade-up delay-1", caption),
        ]
    )
    return [line for line in lines if line]


def _render_news_image_zoom(scene: Mapping) -> list[str]:
    asset = html.escape(str(scene["slots"]["asset"]), quote=True)
    caption, _ = _slot_rich(scene, "caption")
    standfirst, _ = _slot_rich(scene, "standfirst")
    alt = html.escape(str(scene["slots"]["caption"])[:ALT_MAX_CHARS], quote=True)
    lines = [
        '<div class="preset-image anim-zoom">',
        f'  <img class="anim-slow-zoom" src="{asset}" alt="{alt}">',
        f"  {_p('tpl-caption', caption)}",
        "</div>",
    ]
    if standfirst:
        lines.append(f'<div class="news-standfirst anim-fade-up delay-1">{standfirst}</div>')
    return lines


def _render_split_compare(scene: Mapping) -> list[str]:
    left_label, _ = _slot_rich(scene, "left_label")
    left_value, _ = _slot_rich(scene, "left_value")
    right_label, _ = _slot_rich(scene, "right_label")
    right_value, _ = _slot_rich(scene, "right_value")
    return [
        _progress(),
        '<div class="compare-panel anim-fade-up">',
        f"  {_p('compare-label', left_label)}",
        f"  {_p('compare-value', left_value)}",
        "</div>",
        '<div class="compare-panel anim-fade-up delay-1">',
        f"  {_p('compare-label', right_label)}",
        f"  {_p('compare-value', right_value)}",
        "</div>",
    ]


def _render_sticker_pop(scene: Mapping) -> list[str]:
    index = 0
    rendered: list[str] = []
    for line in scene["slots"]["lines"]:
        html_line, index = _rich(
            str(line),
            terms=scene["slots"].get("emphasis") or (),
            style="marker",
            start_index=index,
        )
        rendered.append(html_line)
    support, _ = _slot_rich(scene, "support")
    lines = [f'<div class="sticker anim-pop">{"<br>".join(rendered)}</div>']
    if support:
        lines.append(_p("tpl-support", support))
    return lines


def _render_timeline(scene: Mapping) -> list[str]:
    lines: list[str] = []
    for index, event in enumerate(scene["slots"]["events"]):
        delay = f" delay-{index}" if 0 < index <= 3 else ""
        inner, _ = _rich(
            str(event),
            terms=scene["slots"].get("emphasis") or (),
            style="underline",
        )
        lines.append(_p("timeline-event anim-fade-up" + delay, inner))
    return lines


def _render_transition(scene: Mapping) -> list[str]:
    kicker, _ = _slot_rich(scene, "kicker")
    headline, _ = _slot_rich(scene, "headline")
    support, _ = _slot_rich(scene, "support")
    if scene["variant"] == "wipe":
        lines = [
            _p("tpl-kicker", kicker),
            f'<h1 class="headline anim-wipe">{headline}</h1>',
            _p("tpl-support", support),
        ]
        return [line for line in lines if line]
    container = "card" if scene["variant"] == "card" else "cta-lockup"
    animation = "anim-zoom" if scene["variant"] == "card" else "anim-fade-up"
    lines = [f'<div class="{container} {animation}">']
    if kicker:
        lines.append(f"  {_p('tpl-kicker', kicker)}")
    lines.append(f'  <h2 class="headline">{headline}</h2>')
    if support:
        lines.append(f"  {_p('tpl-support', support)}")
    lines.append("</div>")
    return lines


_RENDERERS = {
    "big-number": _render_big_number,
    "clip-in-frame": _render_clip_in_frame,
    "illustrated-narrator": _render_illustrated_narrator,
    "kinetic-quote": _render_kinetic_quote,
    "map": _render_map,
    "news-image-zoom": _render_news_image_zoom,
    "split-compare": _render_split_compare,
    "sticker-pop": _render_sticker_pop,
    "timeline": _render_timeline,
    "transition": _render_transition,
}


# ---------------------------------------------------------------------------
# render_scene / build_document
# ---------------------------------------------------------------------------


def _seconds(value: object, name: str, *, positive: bool = False) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise SceneTemplateError(f"{name} phải là số giây") from None
    if not math.isfinite(number):
        raise SceneTemplateError(f"{name} phải là số hữu hạn")
    if positive and number <= 0:
        raise SceneTemplateError(f"{name} phải > 0")
    if not positive and number < 0:
        raise SceneTemplateError(f"{name} phải >= 0")
    return number


def _section(scene_id: str, start: float, duration: float, body: str) -> str:
    inner = "\n".join(f"    {line}" for line in body.splitlines())
    return (
        '<section class="scene clip scene-safe"'
        f' data-scene-id="{html.escape(scene_id, quote=True)}"'
        f' data-start="{start:.3f}" data-duration="{duration:.3f}"'
        f' style="--start: {start:.3f}s; --d: {duration:.3f}s;">\n'
        f"{inner}\n"
        "</section>"
    )


def _scene_body(scene: Mapping) -> str:
    """Khối thân cảnh: ``.scene-body`` + class gốc kit + modifier biến thể."""
    classes = ["scene-body"]
    base = _BASE_LAYOUT_CLASSES.get(str(scene["template"]))
    if base:
        classes.append(base)
    classes.append(f"tpl-{scene['template']}--{scene['variant']}")
    inner = "\n".join(f"  {line}" for line in _RENDERERS[scene["template"]](scene))
    return f'<div class="{" ".join(classes)}">\n{inner}\n</div>'


def render_scene(
    entry: Mapping,
    *,
    scene_id: str,
    start_s: float,
    duration_s: float,
    assets: Iterable[str],
) -> str:
    """Dựng một ``<section class="scene clip scene-safe">`` từ cảnh đã chuẩn hóa.

    Mốc ``start_s``/``duration_s`` đến từ timeline đo bằng TTS, không bao giờ từ kế
    hoạch. Cảnh ``custom`` bị từ chối ở đây: HTML tự do do Ops kiểm tra bằng
    ``static_check`` và vòng sửa cảnh như trước.
    """
    start = _seconds(start_s, "start_s")
    duration = _seconds(duration_s, "duration_s", positive=True)
    if not isinstance(entry, Mapping):
        raise SceneTemplateError("cảnh phải là một object JSON")
    payload = dict(entry)
    payload["id"] = scene_id
    scenes, errors = validate_scene_plan({"scenes": [payload]}, [scene_id], assets)
    if errors:
        codes = ", ".join(sorted({error["code"] for error in errors}))
        detail = "; ".join(error["message"] for error in errors[:3])
        raise SceneTemplateError(f"cảnh '{scene_id}' không hợp lệ ({codes}): {detail}")
    scene = scenes[0]
    if scene["template"] == CUSTOM_TEMPLATE:
        raise SceneTemplateError(
            f"cảnh '{scene_id}' là custom: dựng bằng static_check + vòng sửa, "
            "không dùng render_scene"
        )
    return _section(str(scene["id"]), start, duration, _scene_body(scene))


def build_document(sections: Iterable[str], total_s: float) -> str:
    """Ghép các section thành tài liệu chuẩn của kit bằng ``presets.build_shell``.

    ``total_s`` là tổng thời lượng đo từ TTS; ``static_check`` chặn nếu lệch tổng
    ``data-duration`` của các cảnh. Tài liệu có cảnh người kể chuyện được nạp thêm
    đúng một ``kit/lottie-runner.js`` trong ``<head>`` vì cảnh đó dùng Lottie.
    """
    total = _seconds(total_s, "total_s", positive=True)
    parts = [str(section).strip() for section in sections]
    parts = [part for part in parts if part]
    if not parts:
        raise SceneTemplateError("không có cảnh nào để ghép thành tài liệu")
    lottie = any("data-lottie-src=" in part for part in parts)
    return _presets().build_shell("\n".join(parts), total, lottie=lottie)
