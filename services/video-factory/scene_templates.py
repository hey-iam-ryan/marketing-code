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

``render_scene(entry, *, scene_id, start_s, duration_s, assets, sentence_offsets=None)``
    Dựng đúng một ``<section>`` từ một cảnh đã chuẩn hóa. Mốc thời gian chỉ đến từ
    tham số; không có chuỗi nào của model vào thuộc tính hay CSS. Section mang
    ``class="scene clip scene-safe"`` (vùng an toàn của Shorts), thân cảnh là
    ``.scene-body`` cộng class gốc của kit và đúng một modifier
    ``.tpl-<template>--<variant>``; biến thể chỉ đổi CSS, không đổi markup. Cảnh có
    ``beats`` nhận thêm class hiệu ứng ``fx-<effect>`` và ``style="--beat: <giây>s"``
    trên phần tử của slot; mốc lấy từ ``sentence_offsets`` (mốc bắt đầu từng câu trong
    cảnh, do Ops tính từ ``voice.json``), không bao giờ từ kế hoạch. Cảnh có ``beats``
    mà thiếu mốc câu, hoặc mốc ngắn hơn câu cao nhất mà beat nhắm tới, là
    ``SceneTemplateError`` — không đoán mốc và không âm thầm bỏ beat.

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
``asset_media``, ``mood_unsupported``, ``mood_unknown``, ``beat_invalid``,
``beat_no_timing``, ``custom_html_required``, ``custom_html_too_long``. Cảnh ``custom``
chỉ được **kiểm tra hình dạng** ở đây; HTML của nó do Ops đưa qua ``static_check`` và
vòng sửa như trước.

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

CATALOG_VERSION = 2
CUSTOM_TEMPLATE = "custom"
MAX_SCENE_ID_CHARS = 64
MAX_CUSTOM_HTML_CHARS = 8000
MAX_BEATS_PER_SCENE = 6
WORD_REVEAL_MAX_INDEX = 12
BIG_NUMBER_COMPACT_ABOVE = 6

# Hợp đồng bố cục với kit/styles.css (T084). Hộp an toàn 96..888 x 288..1440 của
# khung 1080x1920; cột nội dung 792px. `layout_check.py` và test đối chiếu các số
# này với biến CSS để không lệch.
LAYOUT_COLUMN_WIDTH = 792
LAYOUT_SAFE_TOP = 288
LAYOUT_SAFE_BOTTOM = 480
LAYOUT_SAFE_LEFT = 96
LAYOUT_SAFE_RIGHT = 192
LAYOUT_SAFE_HEIGHT = 1920 - LAYOUT_SAFE_TOP - LAYOUT_SAFE_BOTTOM

# Cỡ chữ tự co: (min, max, số dòng tối đa, đậm, letter-spacing em).
FIT_TITLE = (64, 96, 4, True, 0.0)
FIT_QUOTE = (64, 88, 9, True, 0.0)
FIT_CAPTION = (40, 54, 4, False, 0.0)
FIT_NARRATOR_CAPTION = (40, 48, 5, True, 0.0)
FIT_SUPPORT = (40, 48, 4, False, 0.0)
# Standfirst của news-image-zoom là một khối có nền/padding riêng, cao hơn một dòng
# support thường; 5 dòng ở cỡ 40 vẫn nằm trong hộp an toàn khi ảnh full đã hạ trần.
FIT_NEWS_STANDFIRST = (40, 48, 5, False, 0.0)
FIT_LABEL = (40, 44, 2, True, 0.0)
FIT_KICKER = (40, 44, 2, True, 0.1)
FIT_VALUE = (96, 176, 1, True, 0.0)
FIT_EVENT = (40, 44, 3, False, 0.0)
FIT_STICKER = (40, 48, 5, True, 0.0)
FIT_COMPARE = (48, 64, 6, True, 0.0)
# Cột phải của biến thể asym hẹp (244px); 64px làm chữ 36 ký tự vượt 6 dòng.
FIT_COMPARE_ASYM = (48, 48, 6, True, 0.0)
FIT_COMPARE_LABEL = (40, 44, 4, True, 0.0)

_SPACE_EM = 0.30
_NARROW_CHARS = frozenset("iIlj|.,:;!'’‘()[]{}")
_WIDE_CHARS = frozenset("mwMW@%&")
# Hệ số an toàn: ước lượng bảo thủ để chữ thật (Be Vietnam Pro/DejaVu) không vượt
# trần dòng khi font fallback rộng hơn bảng ký tự. Đo bằng Chrome trong test.
FIT_WIDTH_SAFETY = 0.9


class Fit:
    """Cỡ chữ đã chọn, số dòng ước lượng và trần dòng của một khối chữ."""

    __slots__ = ("size", "lines", "max_lines")

    def __init__(self, size: int, lines: int, max_lines: int = 0) -> None:
        self.size = int(size)
        self.lines = int(lines)
        self.max_lines = int(max_lines)

    def __repr__(self) -> str:  # pragma: no cover - chẩn đoán
        return f"Fit(size={self.size}, lines={self.lines}, max={self.max_lines})"

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, Fit)
            and self.size == other.size
            and self.lines == other.lines
            and self.max_lines == other.max_lines
        )


def _char_em(char: str) -> float:
    """Ước lượng độ rộng của một ký tự theo em (bảo thủ, đủ dấu tiếng Việt)."""
    if char.isspace():
        return _SPACE_EM
    if char in _NARROW_CHARS:
        return 0.34
    if char in _WIDE_CHARS:
        return 0.92
    if char.isdigit():
        return 0.60
    if char.isupper():
        return 0.70
    return 0.58


def _text_width(text: str, size: int, *, bold: bool, letter_spacing: float) -> float:
    scale = 1.03 if bold else 1.0
    width = sum(_char_em(char) for char in text) * size * scale
    width += letter_spacing * size * max(0, len(text) - 1)
    return width


def _hard_line_count(
    text: str, size: int, width: float, *, bold: bool, letter_spacing: float
) -> int:
    words = text.split()
    if not words:
        return 0
    space = _text_width(" ", size, bold=bold, letter_spacing=letter_spacing)
    lines = 1
    current = 0.0
    for word in words:
        word_width = _text_width(
            word, size, bold=bold, letter_spacing=letter_spacing
        )
        if current <= 0:
            current = word_width
        elif current + space + word_width <= width + 0.5:
            current += space + word_width
        else:
            lines += 1
            current = word_width
        # `overflow-wrap: anywhere` tách từ dài thành nhiều dòng thay vì tràn hộp.
        while current > width + 0.5:
            lines += 1
            current -= width
    return lines


def fit_font_size(
    text: str | Sequence[str],
    *,
    width: float,
    max_lines: int,
    min_size: int,
    max_size: int,
    bold: bool = False,
    letter_spacing: float = 0.0,
    max_height: float | None = None,
    line_height: float = 1.2,
) -> Fit:
    """Chọn cỡ chữ lớn nhất trong ``min_size..max_size`` vừa ``width`` và ``max_lines``.

    Ước lượng độ rộng ký tự theo bảng bảo thủ (chữ hoa/dấu tiếng Việt rộng hơn chữ
    thường) và mô phỏng xuống dòng theo từ, tách từ dài như ``overflow-wrap:anywhere``.
    Trả ``Fit(size, lines)``; nếu ngay cỡ nhỏ nhất vẫn quá số dòng thì trả cỡ nhỏ nhất
    (``layout_check``/Chrome sẽ báo tràn thay vì code âm thầm cắt chữ).
    """
    if isinstance(text, str):
        hard_lines = [text]
    else:
        hard_lines = [str(item) for item in text]
    hard_lines = [line for line in hard_lines if line.strip()]
    if not hard_lines:
        return Fit(int(max_size), 0, max_lines)
    if width <= 0 or max_lines < 1:
        raise SceneTemplateError("fit_font_size cần width > 0 và max_lines >= 1")
    if min_size <= 0 or max_size < min_size:
        raise SceneTemplateError("fit_font_size cần 0 < min_size <= max_size")
    usable = float(width) * FIT_WIDTH_SAFETY
    for size in range(int(max_size), int(min_size) - 1, -1):
        lines = sum(
            _hard_line_count(
                line, size, usable, bold=bold, letter_spacing=letter_spacing
            )
            for line in hard_lines
        )
        if lines > max_lines:
            continue
        if max_height is not None and lines * size * line_height > max_height + 0.5:
            continue
        return Fit(size, lines, max_lines)
    lines = sum(
        _hard_line_count(
            line, int(min_size), usable, bold=bold, letter_spacing=letter_spacing
        )
        for line in hard_lines
    )
    return Fit(int(min_size), lines, max_lines)


# Bộ từ vựng hiệu ứng beat (T070 slice 1): tên model được chọn -> class CSS trong
# ``kit/animations.css``. Model chỉ chọn tên; mọi mốc thời gian do code sinh từ
# ``sentence_offsets``. Thêm hiệu ứng mới phải thêm cả class CSS trong kit.
MOTION_EFFECTS: dict[str, str] = {
    "fade-up": "fx-fade-up",
    "pop": "fx-pop",
    "slide-left": "fx-slide-left",
    "slide-right": "fx-slide-right",
    "zoom-in": "fx-zoom-in",
    "pan": "fx-pan",
    "line-reveal": "fx-line-reveal",
    "highlight": "fx-highlight",
}

# Slot được dựng **bên trong** phần tử của slot khác (con, cha). Phần tử cha vẫn ẩn
# (keyframe 0% của mọi fx-* đặt ``opacity: 0``) cho tới mốc beat của nó, nên mốc hiệu
# lực của con là max(mốc con, mốc cha). Hiện chỉ ``news-image-zoom`` lồng slot con:
# ``tpl-caption`` nằm trong ``.preset-image`` của slot ``asset``; các ``_render_*`` còn
# lại đặt mọi slot có beat ở cấp ngang nhau.
BEAT_NESTS: dict[str, tuple[tuple[str, str], ...]] = {
    "news-image-zoom": (("caption", "asset"),),
}

# Độ dài hiệu ứng beat dài nhất trong ``kit/animations.css`` (fx-pop, fx-zoom-in,
# fx-pan, fx-line-reveal, fx-highlight = 0,6 giây; các hiệu ứng còn lại 0,55 giây).
# Beat bị kẹp để ``--beat`` + độ dài này không vượt thời lượng cảnh, nếu không beat
# trên câu cuối ngắn bị cắt giữa animation; test parse CSS để giữ hằng số này đúng.
BEAT_ANIMATION_S = 0.6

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
            "left_value": _slot("text", required=True, max_chars=36, emphasis_style="marker"),
            "right_label": _slot(
                "text", required=True, max_chars=24, emphasis_style="underline",
                hint="Nhãn vế phải, ví dụ NĂM 2026.",
            ),
            "right_value": _slot("text", required=True, max_chars=36, emphasis_style="marker"),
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
            "beats": {
                "optional": True,
                "max_per_scene": MAX_BEATS_PER_SCENE,
                "fields": {
                    "slot": "tên slot chữ/ảnh của template (không dùng slot emphasis)",
                    "sentence": "số câu 1-based trong cảnh, theo timeline câu của voice.json",
                    "effect": "một tên trong effects",
                },
                "effects": dict(MOTION_EFFECTS),
                "note": (
                    "chỉ cảnh template nhận beats; code tính mốc --beat từ thời lượng "
                    "câu đo được, model không ghi giây"
                ),
            },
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
    *,
    sentence_counts: Mapping[str, int] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Chuẩn hóa kế hoạch; trả ``(cảnh hợp lệ, lỗi theo cảnh)``.

    ``scene_ids`` là id cảnh của kịch bản theo đúng thứ tự; ``assets`` là danh sách
    đường dẫn tương đối Ops đọc từ ``assets/`` của gói. Cảnh lỗi không được trả về
    trong ``scenes`` nhưng không ảnh hưởng cảnh khác. ``sentence_counts`` là số câu đo
    được của từng cảnh (từ ``voice.json``); thiếu nó thì ``beats`` bị từ chối với
    ``beat_no_timing`` thay vì đoán mốc.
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
        normalized, entry_errors = _validate_entry(
            entry, scene_id, asset_list, sentence_counts
        )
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
    entry: Mapping,
    scene_id: str,
    assets: tuple[str, ...],
    sentence_counts: Mapping[str, int] | None = None,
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
    beats, beat_errors = _validate_beats(entry, spec, scene_id, sentence_counts)
    if beat_errors:
        return None, beat_errors
    normalized = {
        "id": scene_id,
        "template": template,
        "variant": variant,
        "slots": values,
    }
    if "moods" in spec:
        normalized["mood"] = mood or spec["default_mood"]
    if beats:
        normalized["beats"] = beats
    return normalized, []


def _sentence_count(
    sentence_counts: Mapping[str, int] | None, scene_id: str
) -> int | None:
    """Số câu đo được của cảnh; ``None`` khi thiếu hoặc không dùng được."""
    if not isinstance(sentence_counts, Mapping):
        return None
    raw = sentence_counts.get(scene_id)
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        count = int(raw)
    except (TypeError, ValueError):
        return None
    return count if count > 0 else None


def _validate_beats(
    entry: Mapping,
    spec: Mapping,
    scene_id: str,
    sentence_counts: Mapping[str, int] | None,
) -> tuple[list[dict] | None, list[dict]]:
    """Chuẩn hóa ``beats`` (slot → câu → hiệu ứng) hoặc trả lỗi theo cảnh.

    Mốc thời gian không nằm trong kế hoạch: chỉ số câu 1-based được giữ lại, còn
    giây do ``render_scene`` tính từ ``sentence_offsets`` đo được.
    """
    raw = entry.get("beats", _MISSING)
    if raw is _MISSING or raw is None:
        return None, []
    if not isinstance(raw, (list, tuple)) or isinstance(raw, (str, bytes)):
        return None, [
            _error(scene_id, "beat_invalid", "'beats' phải là danh sách beat")
        ]
    items = list(raw)
    if not items:
        return None, []
    if len(items) > MAX_BEATS_PER_SCENE:
        return None, [
            _error(
                scene_id,
                "beat_invalid",
                f"'beats' có {len(items)} beat, tối đa {MAX_BEATS_PER_SCENE} mỗi cảnh",
            )
        ]
    count = _sentence_count(sentence_counts, scene_id)
    if count is None:
        return None, [
            _error(
                scene_id,
                "beat_no_timing",
                "cảnh có 'beats' nhưng chưa có timeline câu đo từ TTS; bỏ 'beats' "
                "hoặc chạy lượt giọng trước",
            )
        ]

    slots = spec["slots"]
    errors: list[dict] = []
    beats: list[dict] = []
    seen_slots: set[str] = set()
    for index, item in enumerate(items, start=1):
        if not isinstance(item, Mapping):
            errors.append(
                _error(scene_id, "beat_invalid", f"beat thứ {index} phải là object JSON")
            )
            continue
        raw_slot = _as_text(item.get("slot", _MISSING))
        slot = _normalize_space(raw_slot) if raw_slot is not None else ""
        if not slot or slot not in slots:
            errors.append(
                _error(
                    scene_id,
                    "beat_invalid",
                    f"beat thứ {index} có slot {slot!r} không nằm trong template; "
                    "slot hợp lệ: " + ", ".join(slots),
                )
            )
            continue
        if slots[slot]["type"] == "emphasis":
            errors.append(
                _error(
                    scene_id,
                    "beat_invalid",
                    f"slot '{slot}' chỉ là cụm nhấn, không gắn beat; dùng slot chữ/ảnh",
                )
            )
            continue
        if slot in seen_slots:
            errors.append(
                _error(
                    scene_id,
                    "beat_invalid",
                    f"slot '{slot}' có nhiều hơn một beat; mỗi slot một beat",
                )
            )
            continue
        raw_sentence = item.get("sentence", _MISSING)
        if raw_sentence is _MISSING or raw_sentence is None:
            errors.append(
                _error(
                    scene_id,
                    "beat_invalid",
                    f"beat thứ {index} thiếu 'sentence' là số câu 1-based",
                )
            )
            continue
        if (
            isinstance(raw_sentence, bool)
            or not isinstance(raw_sentence, int)
            or not 1 <= raw_sentence <= count
        ):
            errors.append(
                _error(
                    scene_id,
                    "beat_invalid",
                    f"beat thứ {index} có 'sentence' phải là số nguyên 1..{count} "
                    f"của cảnh, nhận {raw_sentence!r}",
                )
            )
            continue
        raw_effect = _as_text(item.get("effect", _MISSING))
        effect = _normalize_space(raw_effect) if raw_effect is not None else ""
        if effect not in MOTION_EFFECTS:
            errors.append(
                _error(
                    scene_id,
                    "beat_invalid",
                    f"beat thứ {index} có effect {effect!r} không có trong danh mục; "
                    "dùng một trong: " + ", ".join(MOTION_EFFECTS),
                )
            )
            continue
        seen_slots.add(slot)
        beats.append({"slot": slot, "sentence": raw_sentence, "effect": effect})
    if errors:
        return None, errors
    return beats, []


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
    raw_beats = entry.get("beats", _MISSING)
    if raw_beats is not _MISSING and raw_beats is not None and raw_beats != []:
        return None, [
            _error(
                scene_id,
                "beat_invalid",
                "cảnh custom không nhận 'beats'; chỉ cảnh template mới gắn beat "
                "theo câu",
            )
        ]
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


BeatStyle = tuple[str, str]  # (class hiệu ứng, mốc giây đã định dạng)


def _fit_slot(
    scene: Mapping,
    name: str,
    *,
    width: float,
    preset: tuple[int, int, int, bool, float],
    hard_lines: bool = False,
    max_height: float | None = None,
) -> Fit:
    """Chọn cỡ chữ cho một slot chữ; slot rỗng trả ``Fit(max, 0)``."""
    value = scene["slots"].get(name)
    if not value:
        return Fit(preset[1], 0)
    min_size, max_size, max_lines, bold, letter_spacing = preset
    text: str | Sequence[str]
    if hard_lines and isinstance(value, (list, tuple)):
        text = [str(item) for item in value]
    else:
        text = str(value)
    return fit_font_size(
        text,
        width=width,
        max_lines=max_lines,
        min_size=min_size,
        max_size=max_size,
        bold=bold,
        letter_spacing=letter_spacing,
        max_height=max_height,
    )


def _with_beat(
    class_name: str, beat: BeatStyle | None, fit: Fit | None = None
) -> tuple[str, str]:
    """Class + thuộc tính ``style`` của một phần tử (beat và/hoặc cỡ chữ tự co)."""
    declarations: list[str] = []
    if fit is not None and fit.lines:
        declarations.append(f"--fit: {fit.size}px")
        if fit.max_lines:
            declarations.append(f"--fit-lines: {fit.max_lines}")
    if beat:
        class_name = f"{class_name} {beat[0]}"
        declarations.append(f"--beat: {beat[1]}s")
    if not declarations:
        return class_name, ""
    return class_name, f' style="{"; ".join(declarations)}"'


def _p(
    class_name: str,
    inner: str,
    beat: BeatStyle | None = None,
    fit: Fit | None = None,
) -> str:
    if not inner:
        return ""
    name, style = _with_beat(class_name, beat, fit)
    return f'<p class="{name}"{style}>{inner}</p>'


def _progress() -> str:
    return '<div class="scene-progress"><span></span></div>'


# ---------------------------------------------------------------------------
# Renderer từng template: trả về các dòng HTML bên trong khối thân cảnh.
#
# Bố cục do CSS quyết định: thân cảnh luôn là ``.scene-body``, cộng class gốc của
# kit nếu template có, cộng đúng một modifier ``.tpl-<template>--<variant>``. Nhờ
# vậy markup giống nhau giữa các biến thể và không có class ``layout-*`` nào.
#
# ``beats`` ánh xạ tên slot -> (class ``fx-*``, mốc ``--beat``); rỗng thì markup
# giống hệt trước T070.
# ---------------------------------------------------------------------------


_BASE_LAYOUT_CLASSES: dict[str, str] = {
    "big-number": "big-number-layout",
    "kinetic-quote": "kinetic-quote",
    "split-compare": "compare-layout",
    "timeline": "timeline",
}


def _render_big_number(
    scene: Mapping, beats: Mapping[str, BeatStyle]
) -> list[str]:
    value_class = "big-number-value fit-value"
    if scene["variant"] == "compact" or len(scene["slots"]["value"]) > BIG_NUMBER_COMPACT_ABOVE:
        value_class += " compact"
    value, _ = _slot_rich(scene, "value", reveal=True)
    support, _ = _slot_rich(scene, "support")
    label, _ = _slot_rich(scene, "label")
    value_fit = _fit_slot(
        scene, "value", width=LAYOUT_COLUMN_WIDTH, preset=FIT_VALUE
    )
    label_fit = _fit_slot(
        scene, "label", width=LAYOUT_COLUMN_WIDTH, preset=FIT_LABEL
    )
    support_fit = _fit_slot(
        scene, "support", width=LAYOUT_COLUMN_WIDTH, preset=FIT_SUPPORT
    )
    value_class, value_style = _with_beat(
        value_class, beats.get("value"), value_fit
    )
    lines = [
        _progress(),
        _p("big-number-label fit-label", label, beats.get("label"), label_fit),
        f'<p class="{value_class}"{value_style}>{value}</p>',
        _p("tpl-support fit-support", support, beats.get("support"), support_fit),
    ]
    return [line for line in lines if line]


def _render_clip_in_frame(
    scene: Mapping, beats: Mapping[str, BeatStyle]
) -> list[str]:
    asset = html.escape(str(scene["slots"]["asset"]), quote=True)
    caption, _ = _slot_rich(scene, "caption")
    video = f'<video class="anim-drift" src="{asset}" muted loop playsinline></video>'
    wrapper = "frame" if scene["variant"] == "framed" else "preset-clip"
    width = 310 if scene["variant"] == "side" else LAYOUT_COLUMN_WIDTH
    preset = (FIT_CAPTION[0], FIT_CAPTION[1], 7 if scene["variant"] == "side" else 4,
              FIT_CAPTION[3], FIT_CAPTION[4])
    caption_fit = _fit_slot(scene, "caption", width=width, preset=preset)
    name, style = _with_beat(f"{wrapper} anim-fade-up", beats.get("asset"))
    return [
        f'<div class="{name}"{style}>{video}</div>',
        _p("tpl-caption fit-caption", caption, beats.get("caption"), caption_fit),
    ]


def _render_illustrated_narrator(
    scene: Mapping, beats: Mapping[str, BeatStyle]
) -> list[str]:
    mood = scene.get("mood") or _TEMPLATES["illustrated-narrator"]["default_mood"]
    caption, _ = _slot_rich(scene, "caption")
    card_width = {"card": 720, "tight": 620, "full": 768}.get(
        str(scene["variant"]), 720
    )
    caption_fit = _fit_slot(
        scene,
        "caption",
        width=card_width - 96 - 12,
        preset=FIT_NARRATOR_CAPTION,
        max_height=LAYOUT_SAFE_HEIGHT - 48 - 48 - 440 - 20 - 56,
    )
    return [
        f'<div class="character-narrator character-mood-{mood}">',
        '  <div class="character-stage">',
        f'    <div class="character-sparkle" data-lottie-src="{CHARACTER_ANIMATION}"></div>',
        f'    <img class="character-art" src="{CHARACTER_ART}" alt="Người kể chuyện minh họa">',
        "  </div>",
        f"  {_p('character-caption fit-caption', caption, beats.get('caption'), caption_fit)}",
        "</div>",
    ]


def _render_kinetic_quote(
    scene: Mapping, beats: Mapping[str, BeatStyle]
) -> list[str]:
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
    headline_fit = _fit_slot(
        scene,
        "lines",
        width=LAYOUT_COLUMN_WIDTH,
        preset=FIT_QUOTE,
        hard_lines=True,
    )
    kicker_fit = _fit_slot(
        scene, "kicker", width=LAYOUT_COLUMN_WIDTH, preset=FIT_KICKER
    )
    support_fit = _fit_slot(
        scene, "support", width=LAYOUT_COLUMN_WIDTH, preset=FIT_SUPPORT
    )
    headline_class, headline_style = _with_beat(
        "headline fit-quote", beats.get("lines"), headline_fit
    )
    lines = [
        _progress(),
        _p("tpl-kicker fit-label", kicker, beats.get("kicker"), kicker_fit),
        f'<h1 class="{headline_class}"{headline_style}>{headline}</h1>',
        _p("tpl-support fit-support", support, beats.get("support"), support_fit),
    ]
    return [line for line in lines if line]


def _render_map(scene: Mapping, beats: Mapping[str, BeatStyle]) -> list[str]:
    label, _ = _slot_rich(scene, "label")
    caption, _ = _slot_rich(scene, "caption")
    label_fit = _fit_slot(
        scene,
        "label",
        width=LAYOUT_COLUMN_WIDTH - 56,
        preset=FIT_LABEL,
    )
    caption_fit = _fit_slot(
        scene, "caption", width=LAYOUT_COLUMN_WIDTH, preset=FIT_CAPTION
    )
    lines = [
        _p("map-label fit-label", label, beats.get("label"), label_fit)
    ]
    lines.extend(
        [
            '<div class="map-grid anim-zoom">',
            '  <div class="map-road map-road-a"></div>',
            '  <div class="map-road map-road-b"></div>',
            '  <div class="map-pin anim-pulse"></div>',
            "</div>",
            _p(
                "tpl-support fit-support anim-fade-up delay-1",
                caption,
                beats.get("caption"),
                caption_fit,
            ),
        ]
    )
    return [line for line in lines if line]


def _render_news_image_zoom(
    scene: Mapping, beats: Mapping[str, BeatStyle]
) -> list[str]:
    asset = html.escape(str(scene["slots"]["asset"]), quote=True)
    caption, _ = _slot_rich(scene, "caption")
    standfirst, _ = _slot_rich(scene, "standfirst")
    alt = html.escape(str(scene["slots"]["caption"])[:ALT_MAX_CHARS], quote=True)
    image_class, image_style = _with_beat("preset-image anim-zoom", beats.get("asset"))
    caption_fit = _fit_slot(
        scene, "caption", width=LAYOUT_COLUMN_WIDTH, preset=FIT_CAPTION
    )
    standfirst_fit = _fit_slot(
        scene,
        "standfirst",
        width=LAYOUT_COLUMN_WIDTH - 72,
        preset=FIT_NEWS_STANDFIRST,
    )
    lines = [
        f'<div class="{image_class}"{image_style}>',
        f'  <img class="anim-slow-zoom" src="{asset}" alt="{alt}">',
        f"  {_p('tpl-caption fit-caption', caption, beats.get('caption'), caption_fit)}",
        "</div>",
    ]
    if standfirst:
        name, style = _with_beat(
            "news-standfirst fit-support anim-fade-up delay-1",
            beats.get("standfirst"),
            standfirst_fit,
        )
        lines.append(f'<div class="{name}"{style}>{standfirst}</div>')
    return lines


def _render_split_compare(
    scene: Mapping, beats: Mapping[str, BeatStyle]
) -> list[str]:
    left_label, _ = _slot_rich(scene, "left_label")
    left_value, _ = _slot_rich(scene, "left_value")
    right_label, _ = _slot_rich(scene, "right_label")
    right_value, _ = _slot_rich(scene, "right_value")
    widths = {
        "split": (308, 308),
        "stacked": (716, 716),
        "asym": (372, 244),
    }.get(str(scene["variant"]), (308, 308))
    value_preset = FIT_COMPARE_ASYM if scene["variant"] == "asym" else FIT_COMPARE
    left_value_fit = _fit_slot(
        scene, "left_value", width=widths[0], preset=value_preset
    )
    right_value_fit = _fit_slot(
        scene, "right_value", width=widths[1], preset=value_preset
    )
    left_label_fit = _fit_slot(
        scene, "left_label", width=widths[0], preset=FIT_COMPARE_LABEL
    )
    right_label_fit = _fit_slot(
        scene, "right_label", width=widths[1], preset=FIT_COMPARE_LABEL
    )
    return [
        _progress(),
        '<div class="compare-panel anim-fade-up">',
        f"  {_p('compare-label fit-label', left_label, beats.get('left_label'), left_label_fit)}",
        f"  {_p('compare-value fit-compare', left_value, beats.get('left_value'), left_value_fit)}",
        "</div>",
        '<div class="compare-panel anim-fade-up delay-1">',
        f"  {_p('compare-label fit-label', right_label, beats.get('right_label'), right_label_fit)}",
        f"  {_p('compare-value fit-compare', right_value, beats.get('right_value'), right_value_fit)}",
        "</div>",
    ]


def _render_sticker_pop(
    scene: Mapping, beats: Mapping[str, BeatStyle]
) -> list[str]:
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
    sticker_fit = _fit_slot(
        scene, "lines", width=340, preset=FIT_STICKER, hard_lines=True
    )
    support_fit = _fit_slot(
        scene, "support", width=LAYOUT_COLUMN_WIDTH, preset=FIT_SUPPORT
    )
    sticker_class, sticker_style = _with_beat(
        "sticker fit-sticker anim-pop", beats.get("lines"), sticker_fit
    )
    lines = [
        f'<div class="{sticker_class}"{sticker_style}>{"<br>".join(rendered)}</div>'
    ]
    if support:
        lines.append(
            _p("tpl-support fit-support", support, beats.get("support"), support_fit)
        )
    return lines


def _render_timeline(scene: Mapping, beats: Mapping[str, BeatStyle]) -> list[str]:
    lines: list[str] = []
    width = 792 - 96 - 28
    for index, event in enumerate(scene["slots"]["events"]):
        delay = f" delay-{index}" if 0 < index <= 3 else ""
        inner, _ = _rich(
            str(event),
            terms=scene["slots"].get("emphasis") or (),
            style="underline",
        )
        event_fit = fit_font_size(
            str(event),
            width=width,
            max_lines=FIT_EVENT[2],
            min_size=FIT_EVENT[0],
            max_size=FIT_EVENT[1],
            bold=FIT_EVENT[3],
            letter_spacing=FIT_EVENT[4],
        )
        lines.append(
            _p(
                "timeline-event fit-event anim-fade-up" + delay,
                inner,
                beats.get("events"),
                event_fit,
            )
        )
    return lines


def _render_transition(
    scene: Mapping, beats: Mapping[str, BeatStyle]
) -> list[str]:
    kicker, _ = _slot_rich(scene, "kicker")
    headline, _ = _slot_rich(scene, "headline")
    support, _ = _slot_rich(scene, "support")
    if scene["variant"] == "wipe":
        inner_width = LAYOUT_COLUMN_WIDTH
    elif scene["variant"] == "card":
        inner_width = LAYOUT_COLUMN_WIDTH - 96 - 6
    else:
        inner_width = LAYOUT_COLUMN_WIDTH - 88 - 12
    headline_fit = _fit_slot(
        scene, "headline", width=inner_width, preset=FIT_TITLE
    )
    kicker_fit = _fit_slot(
        scene, "kicker", width=inner_width, preset=FIT_KICKER
    )
    support_fit = _fit_slot(
        scene, "support", width=inner_width, preset=FIT_SUPPORT
    )
    if scene["variant"] == "wipe":
        headline_class, headline_style = _with_beat(
            "headline fit-title anim-wipe", beats.get("headline"), headline_fit
        )
        lines = [
            _p("tpl-kicker fit-label", kicker, beats.get("kicker"), kicker_fit),
            f'<h1 class="{headline_class}"{headline_style}>{headline}</h1>',
            _p("tpl-support fit-support", support, beats.get("support"), support_fit),
        ]
        return [line for line in lines if line]
    headline_class, headline_style = _with_beat(
        "headline fit-title", beats.get("headline"), headline_fit
    )
    container = "card" if scene["variant"] == "card" else "cta-lockup"
    animation = "anim-zoom" if scene["variant"] == "card" else "anim-fade-up"
    lines = [f'<div class="{container} {animation}">']
    if kicker:
        lines.append(
            f"  {_p('tpl-kicker fit-label', kicker, beats.get('kicker'), kicker_fit)}"
        )
    lines.append(f'  <h2 class="{headline_class}"{headline_style}>{headline}</h2>')
    if support:
        lines.append(
            f"  {_p('tpl-support fit-support', support, beats.get('support'), support_fit)}"
        )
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


def _scene_body(
    scene: Mapping, beats: Mapping[str, BeatStyle] | None = None
) -> str:
    """Khối thân cảnh: ``.scene-body`` + class gốc kit + modifier biến thể."""
    classes = ["scene-body"]
    base = _BASE_LAYOUT_CLASSES.get(str(scene["template"]))
    if base:
        classes.append(base)
    classes.append(f"tpl-{scene['template']}--{scene['variant']}")
    inner = "\n".join(
        f"  {line}" for line in _RENDERERS[scene["template"]](scene, beats or {})
    )
    return f'<div class="{" ".join(classes)}">\n{inner}\n</div>'


def _sentence_offsets(value: object) -> tuple[float, ...] | None:
    """Mốc bắt đầu từng câu trong cảnh (giây); ``None`` khi không truyền."""
    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise SceneTemplateError(
            "sentence_offsets phải là dãy mốc bắt đầu từng câu (giây)"
        )
    offsets = tuple(_seconds(item, "sentence_offsets") for item in value)
    return offsets or None


def _beat_styles(
    scene: Mapping, duration_s: float, offsets: Sequence[float]
) -> dict[str, BeatStyle]:
    """Slot -> (class ``fx-*``, mốc ``--beat``) từ số câu và mốc đo được.

    Mốc lấy đúng phần tử ``sentence - 1`` của ``sentence_offsets`` và bị kẹp còn
    ``max(0, duration_s - BEAT_ANIMATION_S)`` để beat không rơi ra ngoài cửa sổ cảnh và
    hiệu ứng của nó chạy hết trong cảnh; kế hoạch không bao giờ đóng góp giây. Slot lồng
    nhau (``BEAT_NESTS``) nhận mốc hiệu lực ``max(con, cha)``: cha còn ẩn thì con cũng
    chưa được hiện.
    """
    styles: dict[str, BeatStyle] = {}
    limit = max(0.0, duration_s - BEAT_ANIMATION_S)
    for beat in scene.get("beats") or ():
        index = int(beat["sentence"]) - 1
        if 0 <= index < len(offsets):
            offset = float(offsets[index])
        else:
            offset = 0.0
        if not math.isfinite(offset) or offset < 0:
            offset = 0.0
        if offset > limit:
            offset = limit
        styles[str(beat["slot"])] = (
            MOTION_EFFECTS[str(beat["effect"])],
            f"{offset:.3f}",
        )
    for child, parent in BEAT_NESTS.get(str(scene["template"]), ()):
        if child in styles and parent in styles:
            offset = max(float(styles[child][1]), float(styles[parent][1]))
            styles[child] = (styles[child][0], f"{offset:.3f}")
    return styles


def _highest_sentence(beats: Sequence[object]) -> int | None:
    """Số câu lớn nhất mà ``beats`` (thô) nhắm tới; ``None`` nếu không có số hợp lệ."""
    highest: int | None = None
    for item in beats:
        if not isinstance(item, Mapping):
            continue
        sentence = item.get("sentence")
        if isinstance(sentence, bool) or not isinstance(sentence, int):
            continue
        highest = sentence if highest is None else max(highest, sentence)
    return highest


def render_scene(
    entry: Mapping,
    *,
    scene_id: str,
    start_s: float,
    duration_s: float,
    assets: Iterable[str],
    sentence_offsets: Sequence[float] | None = None,
) -> str:
    """Dựng một ``<section class="scene clip scene-safe">`` từ cảnh đã chuẩn hóa.

    Mốc ``start_s``/``duration_s`` đến từ timeline đo bằng TTS, không bao giờ từ kế
    hoạch. Cảnh ``custom`` bị từ chối ở đây: HTML tự do do Ops kiểm tra bằng
    ``static_check`` và vòng sửa cảnh như trước. ``sentence_offsets`` là mốc bắt đầu
    từng câu trong cảnh do Ops tính từ ``voice.json``; thiếu nó (hoặc thiếu mốc cho câu
    mà beat nhắm tới) là ``SceneTemplateError`` thay vì dựng beat sai mốc — Ops coi đó
    là ``template_render`` và đi vòng sửa/preset. Cảnh không có beats dựng như trước T070.
    """
    start = _seconds(start_s, "start_s")
    duration = _seconds(duration_s, "duration_s", positive=True)
    if not isinstance(entry, Mapping):
        raise SceneTemplateError("cảnh phải là một object JSON")
    payload = dict(entry)
    payload["id"] = scene_id
    offsets = _sentence_offsets(sentence_offsets)
    raw_beats = payload.get("beats", _MISSING)
    beat_items = (
        list(raw_beats)
        if isinstance(raw_beats, (list, tuple))
        and not isinstance(raw_beats, (str, bytes))
        else []
    )
    has_beats = bool(beat_items)
    highest = _highest_sentence(beat_items) if has_beats else None
    if highest is not None:
        if offsets is None:
            raise SceneTemplateError(
                f"cảnh '{scene_id}' có 'beats' nhưng thiếu 'sentence_offsets' "
                "(mốc câu đo từ voice.json); không dựng beat khi chưa có mốc"
            )
        if highest > len(offsets):
            raise SceneTemplateError(
                f"cảnh '{scene_id}' có beat ở câu {highest} nhưng chỉ có "
                f"{len(offsets)} mốc câu trong 'sentence_offsets'"
            )
    counts = {scene_id: len(offsets)} if has_beats and offsets else None
    scenes, errors = validate_scene_plan(
        {"scenes": [payload]}, [scene_id], assets, sentence_counts=counts
    )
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
    apply_beats = has_beats and offsets is not None
    beats = _beat_styles(scene, duration, offsets or ()) if apply_beats else {}
    return _section(str(scene["id"]), start, duration, _scene_body(scene, beats))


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
