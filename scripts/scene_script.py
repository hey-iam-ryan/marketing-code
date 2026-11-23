#!/usr/bin/env python3
"""Kiểm tra kịch bản theo cảnh (YAML) và các điều kiện Brand Guard xác định được.

Chạy:
    python3 scripts/scene_script.py check <kich-ban.yaml> [--history lich-su.yaml] [--json]

Thoát mã 1 nếu có lỗi. Chỉ phần xác định được (cấu trúc, quy tắc cứng) nằm ở đây;
chấm giọng văn và độ nguyên bản là việc của Brand Guard (LLM khác hãng). Xem docs/scene-script.md.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import unicodedata
import urllib.parse
from decimal import Decimal, InvalidOperation
from typing import Any, NamedTuple

import yaml

# Khung số liệu cũ (giữ để không phá kịch bản đã có) và khung kể chuyện mới lấy từ
# templates/channel-bible.vn.md mục 6 (bản nháp T027).
FRAMES = {
    "so-sanh", "top-list", "giai-thich", "su-that-hay-lam-tuong", "con-so-cua-tuan",
    "chuyen-la", "cu-lua", "doi-doi", "cai-ket-bat-ngo", "su-that-dang-sau",
}
STORY_FRAMES = {"chuyen-la", "cu-lua", "doi-doi", "cai-ket-bat-ngo", "su-that-dang-sau"}
CHANNELS = {"vn", "en"}
FORMATS = {"short", "long"}
VISUAL_TYPES = {
    "chart_code", "text_card", "screen_capture", "ai_image", "stock", "ai_video",
    "news_image", "news_clip", "map_code", "timeline_code",
}
ASSET_TYPES = {"screen_capture", "ai_image", "stock", "ai_video", "news_image", "news_clip"}
THIRD_PARTY_TYPES = {"stock", "news_image", "news_clip"}
AI_VISUALS = {"ai_image", "ai_video"}
# design mục 6.1 (chính sách hình ảnh tin tức, quyết định Q2 2026-11-10) và
# templates/channel-bible.vn.md mục 8: nội dung bên thứ ba tối đa 50% thời lượng.
# Ngưỡng là đề xuất của phase 00; T035 chốt lại sau khi thử video unlisted.
MAX_THIRD_PARTY_RATIO = 0.50
MAX_CLIP_SECONDS = 5  # mỗi news_clip tối đa 5 giây (design mục 6.1)
# Tổng thời lượng tối đa theo định dạng (Channel Bible: "kể trong tối đa 3 phút, ưu tiên
# ngắn gọn"). Worker Video Factory dùng cùng giới hạn cho thời lượng giọng thật, vì
# duration_s trong kịch bản chỉ là kế hoạch.
MAX_TOTAL_SECONDS = {"short": 180.0}
MIN_FACT_SOURCES = 2  # mỗi tình tiết cần ít nhất 2 nguồn độc lập (design mục 6.3)
LICENSES = {"ai-generated", "public-domain", "cc-by", "cc-by-sa", "licensed", "press-kit", "fair-use-claim"}
# Giá trị giấy phép thực tế hay gặp trong kịch bản cũ, ánh xạ về danh mục (không phân biệt hoa thường).
LICENSE_ALIASES = {
    "cc by 4.0": "cc-by",
    "cc0": "public-domain",
    "cc0-1.0": "public-domain",
    "cc-by-4.0": "cc-by",
    "cc-by-sa-4.0": "cc-by-sa",
    "pexels license": "licensed",
    "pixabay license": "licensed",
}
HISTORY_WINDOW = 10  # design mục 6.3: so với ~10 video gần nhất
# Tập giá trị đóng cho nhãn âm thanh (T050). Prompt writer đọc thẳng hai tập này nên
# repo chỉ có một nguồn giá trị; mixer vẫn nhận slug tự do vì thư viện ngoài repo có thể
# dùng nhãn khác, nhưng kịch bản phải chọn trong tập để khớp manifest đã duyệt.
AUDIO_MOODS = frozenset({"calm", "curious", "dramatic", "funny", "mysterious", "tense", "warm"})
AUDIO_EFFECTS = frozenset({"hit", "none", "pop", "transition", "whoosh"})
# Kiểu mở/kết Giám đốc chốt 2026-11-20. Trường tùy chọn để kịch bản cũ vẫn chạy; khi có
# thì phải thuộc tập đóng, và writer mới ghi chúng vào script/manifest.
HOOK_PATTERNS = frozenset(
    {"hanh-dong", "con-so", "neu-la-ban", "ket-qua-truoc", "cau-trich", "doi-lap"}
)
ENDING_PATTERNS = frozenset({"cau-noi-vong", "cau-hoi-hai-phe", "bai-hoc-sac"})
# Thẻ chữ cảnh 1 là câu mở phụ đề: 3–6 từ, không lặp lời kể.
HOOK_CARD_MIN_WORDS = 3
HOOK_CARD_MAX_WORDS = 6


class Finding(NamedTuple):
    level: str  # "error" | "warning"
    code: str  # SCHEMA hoặc BG-*
    path: str
    message: str


def _s(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _word_tokens(text: str) -> list[str]:
    """Tách từ cho thẻ chữ ngắn; chuẩn NFC, giữ chữ có dấu và số, bỏ dấu câu."""
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text), re.UNICODE)


def _timing_number(value: Decimal) -> int | float:
    """Đổi mốc Decimal thành số JSON gọn mà không làm trôi phép cộng tích lũy."""
    return int(value) if value == value.to_integral_value() else float(value)


def scene_timing_table(doc: Any) -> list[dict[str, int | float | str]]:
    """Tính mốc bắt đầu/kết thúc theo đúng thứ tự cảnh và duration_s.

    Bảng dừng ở cảnh đầu tiên không hợp lệ (thiếu id hoặc duration_s không phải số hữu hạn > 0):
    từ đó mốc cộng dồn không còn xác định được. Các cảnh hợp lệ phía trước vẫn được trả về,
    để lần viết lại vì một duration_s sai vẫn thấy mốc của các cảnh còn đúng.
    """
    if not isinstance(doc, dict) or not isinstance(doc.get("scenes"), list):
        return []

    offset = Decimal(0)
    table: list[dict[str, int | float | str]] = []
    for scene in doc["scenes"]:
        if not isinstance(scene, dict) or not _s(scene.get("id")):
            break
        duration = scene.get("duration_s")
        if not _num(duration):
            break
        try:
            seconds = Decimal(str(duration))
        except InvalidOperation:
            break
        if not seconds.is_finite() or seconds <= 0:
            break

        end = offset + seconds
        table.append(
            {
                "scene_id": scene["id"].strip(),
                "start_s": _timing_number(offset),
                "end_s": _timing_number(end),
            }
        )
        offset = end
    return table


def _license_key(value: str) -> str:
    """Ánh xạ giá trị giấy phép thực tế hay gặp về danh mục; giá trị khác giữ nguyên."""
    text = value.strip()
    return LICENSE_ALIASES.get(text.casefold(), text)


def _req_str(obj: dict, key: str, path: str, out: list[Finding]) -> str | None:
    value = obj.get(key)
    if not _s(value):
        out.append(Finding("error", "SCHEMA", f"{path}.{key}", "bắt buộc, là chuỗi không rỗng"))
        return None
    return value.strip()


def _req_enum(obj: dict, key: str, allowed: set[str], path: str, out: list[Finding]) -> str | None:
    value = _req_str(obj, key, path, out)
    if value is not None and value not in allowed:
        out.append(Finding("error", "SCHEMA", f"{path}.{key}",
                           f"'{value}' không hợp lệ; chọn một trong: {', '.join(sorted(allowed))}"))
        return None
    return value


def _optional_enum(
    obj: dict, key: str, allowed: set[str], path: str, out: list[Finding], *, hint: str = ""
) -> str | None:
    """Như ``_req_enum`` nhưng trường được phép vắng; thông báo luôn kèm gợi ý sửa."""
    if key not in obj:
        return None
    suffix = f"; {hint}" if hint else ""
    value = obj.get(key)
    if not _s(value):
        out.append(Finding("error", "SCHEMA", f"{path}.{key}",
                           "nếu có thì phải là chuỗi không rỗng; chọn một trong: "
                           f"{', '.join(sorted(allowed))}{suffix}"))
        return None
    text = value.strip()
    if text not in allowed:
        out.append(Finding("error", "SCHEMA", f"{path}.{key}",
                           f"'{text}' không hợp lệ; chọn một trong: "
                           f"{', '.join(sorted(allowed))}{suffix}"))
        return None
    return text


def _check_audio(scene: dict, path: str, out: list[Finding]) -> None:
    """Validate the optional effect marker consumed by the Video Factory mixer."""
    if "audio" not in scene:
        return
    audio = scene.get("audio")
    if not isinstance(audio, dict):
        out.append(Finding("error", "SCHEMA", f"{path}.audio", "nếu có thì phải là mapping"))
        return
    _optional_enum(
        audio,
        "effect",
        AUDIO_EFFECTS,
        f"{path}.audio",
        out,
        hint="bỏ trống trường audio nếu cảnh không cần hiệu ứng",
    )


def _check_scene(
    i: int, scene: Any, seen_ids: set[str], out: list[Finding], *, hook_card: bool = False
) -> tuple[float, str | None]:
    """Trả về (thời lượng hợp lệ hoặc 0, loại hình ảnh)."""
    path = f"$.scenes[{i}]"
    if not isinstance(scene, dict):
        out.append(Finding("error", "SCHEMA", path, "mỗi cảnh phải là mapping"))
        return 0.0, None
    sid = _req_str(scene, "id", path, out)
    if sid is not None:
        if sid in seen_ids:
            out.append(Finding("error", "SCHEMA", f"{path}.id", f"id '{sid}' bị trùng"))
        seen_ids.add(sid)
    duration = scene.get("duration_s")
    if not _num(duration) or duration <= 0:
        out.append(Finding("error", "SCHEMA", f"{path}.duration_s", "bắt buộc, là số giây > 0"))
        duration = 0.0
    _req_str(scene, "narration", path, out)
    _check_audio(scene, path, out)

    visual = scene.get("visual")
    if not isinstance(visual, dict):
        out.append(Finding("error", "SCHEMA", f"{path}.visual", "bắt buộc, là mapping"))
        return float(duration), None
    vpath = f"{path}.visual"
    vtype = _req_enum(visual, "type", VISUAL_TYPES, vpath, out)
    _req_str(visual, "description", vpath, out)

    if "on_screen_text" in visual:
        if not _s(visual["on_screen_text"]):
            out.append(Finding("error", "SCHEMA", f"{vpath}.on_screen_text", "nếu có thì phải là chuỗi không rỗng"))
        elif visual.get("text_render") != "template":
            out.append(Finding("error", "BG-TEXT-TEMPLATE", f"{vpath}.text_render",
                               "chữ trên hình phải chèn bằng template: đặt text_render: template"))
        elif i == 0 and hook_card:
            words = _word_tokens(visual["on_screen_text"])
            if not HOOK_CARD_MIN_WORDS <= len(words) <= HOOK_CARD_MAX_WORDS:
                out.append(
                    Finding(
                        "error",
                        "BG-HOOK-CARD",
                        f"{vpath}.on_screen_text",
                        f"thẻ chữ cảnh 1 phải {HOOK_CARD_MIN_WORDS}–"
                        f"{HOOK_CARD_MAX_WORDS} từ, đang có {len(words)}; "
                        "viết câu mở phụ đề ngắn, không lặp nguyên lời kể",
                    )
                )

    asset = visual.get("asset")
    if (vtype not in AI_VISUALS and isinstance(asset, dict)
            and _s(asset.get("license")) and _license_key(asset["license"]) == "ai-generated"):
        out.append(Finding("error", "BG-LICENSE", f"{vpath}.asset.license",
                           "ai-generated chỉ dùng cho ai_image hoặc ai_video"))

    if vtype in ASSET_TYPES:
        if not isinstance(asset, dict):
            out.append(Finding("error", "BG-ASSET", f"{vpath}.asset", f"loại '{vtype}' cần asset có source và license"))
        else:
            source, license_name = asset.get("source"), asset.get("license")
            if not _s(source):
                out.append(Finding("error", "BG-ASSET", f"{vpath}.asset.source", "bắt buộc ghi nguồn"))
            if not _s(license_name):
                out.append(Finding("error", "BG-ASSET", f"{vpath}.asset.license", "bắt buộc ghi giấy phép"))
            elif _license_key(license_name) not in LICENSES:
                out.append(Finding("error", "BG-LICENSE", f"{vpath}.asset.license",
                                   f"'{license_name}' không có trong danh mục; chọn một trong: "
                                   f"{', '.join(sorted(LICENSES))}"))
            elif _license_key(license_name) == "fair-use-claim":
                out.append(Finding("warning", "BG-FAIR-USE", f"{vpath}.asset.license",
                                   "dùng lập luận sử dụng hợp lý: Giám đốc phải duyệt từng tài nguyên này"))

    if vtype == "news_clip" and duration > MAX_CLIP_SECONDS + 1e-9:
        out.append(Finding("error", "BG-CLIP-LEN", f"{path}.duration_s",
                           f"mỗi news_clip tối đa {MAX_CLIP_SECONDS} giây"))
    if vtype in THIRD_PARTY_TYPES and not _s(scene.get("narration")):
        out.append(Finding("error", "BG-NARRATED", f"{path}.narration",
                           "cảnh bên thứ ba (stock/news_image/news_clip) phải có lời kể đè lên"))

    claims = scene.get("claims")
    if claims is not None:
        if not isinstance(claims, list):
            out.append(Finding("error", "SCHEMA", f"{path}.claims", "phải là danh sách"))
        else:
            for j, claim in enumerate(claims):
                cpath = f"{path}.claims[{j}]"
                if not isinstance(claim, dict) or not _s(claim.get("text")):
                    out.append(Finding("error", "SCHEMA", cpath, "mỗi số liệu cần text"))
                elif not _s(claim.get("source")):
                    out.append(Finding("error", "BG-SOURCE", f"{cpath}.source", "mọi số liệu phải có nguồn"))
    return float(duration), vtype


def _source_key(source: str) -> str:
    """Tên miền chuẩn hóa của nguồn; nguồn không phải URL thì lấy chuỗi đã chuẩn hóa."""
    raw = source.strip()
    try:
        parsed = urllib.parse.urlparse(raw)
        if not parsed.netloc:
            # Nguồn không có scheme như "example.org/a": thêm "//" để lấy host thay vì cả đường dẫn.
            parsed = urllib.parse.urlparse("//" + raw.lstrip("/"))
        host = (parsed.hostname or "").rstrip(".")
    except ValueError:
        host = ""
    if host.startswith("www."):
        host = host[4:]
    return host or re.sub(r"\s+", " ", raw.casefold()).strip()


def _check_facts(video: dict, frame: str | None, out: list[Finding]) -> None:
    """Khung kể chuyện cần facts, mỗi tình tiết có text và >= 2 nguồn khác tên miền."""
    if frame not in STORY_FRAMES:
        return
    facts = video.get("facts")
    if not isinstance(facts, list) or not facts:
        out.append(Finding("error", "BG-FACT-2SRC", "$.video.facts",
                           "khung kể chuyện cần danh sách facts, mỗi tình tiết có text và ít nhất "
                           f"{MIN_FACT_SOURCES} nguồn khác tên miền"))
        return
    for i, fact in enumerate(facts):
        fpath = f"$.video.facts[{i}]"
        if not isinstance(fact, dict) or not _s(fact.get("text")):
            out.append(Finding("error", "BG-FACT-2SRC", fpath, "mỗi tình tiết cần text"))
            continue
        sources = fact.get("sources")
        if not isinstance(sources, list) or not all(_s(s) for s in sources):
            out.append(Finding("error", "BG-FACT-2SRC", f"{fpath}.sources",
                               "sources phải là danh sách nguồn không rỗng"))
            continue
        domains = {_source_key(s) for s in sources}
        if len(domains) < MIN_FACT_SOURCES:
            out.append(Finding("error", "BG-FACT-2SRC", f"{fpath}.sources",
                               f"mỗi tình tiết cần ít nhất {MIN_FACT_SOURCES} nguồn khác tên miền"))


def validate(doc: Any) -> list[Finding]:
    """Kiểm tra cấu trúc và các quy tắc cứng của Brand Guard trên một kịch bản."""
    out: list[Finding] = []
    if not isinstance(doc, dict):
        return [Finding("error", "SCHEMA", "$", "gốc của kịch bản phải là mapping YAML")]
    if doc.get("version") != 1:
        out.append(Finding("error", "SCHEMA", "$.version", "phải bằng 1"))

    video = doc.get("video")
    if not isinstance(video, dict):
        out.append(Finding("error", "SCHEMA", "$.video", "bắt buộc, là mapping"))
        video = {}
    for key in ("id", "title", "hook"):
        _req_str(video, key, "$.video", out)
    _optional_enum(
        video,
        "mood",
        AUDIO_MOODS,
        "$.video",
        out,
        hint="bỏ trống nếu không cần chọn nhạc theo cảm xúc",
    )
    if not _s(video.get("unique_value")):
        out.append(Finding("error", "BG-UNIQUE", "$.video.unique_value", "mỗi video cần một giá trị riêng"))
    _req_enum(video, "channel", CHANNELS, "$.video", out)
    _req_enum(video, "format", FORMATS, "$.video", out)
    frame = _req_enum(video, "frame", FRAMES, "$.video", out)
    _optional_enum(
        video,
        "hook_pattern",
        HOOK_PATTERNS,
        "$.video",
        out,
        hint="bỏ trống với kịch bản cũ; kịch bản mới ghi kiểu mở đầu đã chọn",
    )
    _optional_enum(
        video,
        "ending_pattern",
        ENDING_PATTERNS,
        "$.video",
        out,
        hint="bỏ trống với kịch bản cũ; kịch bản mới ghi kiểu kết đã chọn",
    )
    _check_facts(video, frame, out)

    disclosure = video.get("ai_disclosure")
    synthetic_voice = synthetic_images = False
    if not isinstance(disclosure, dict):
        out.append(Finding("error", "SCHEMA", "$.video.ai_disclosure", "bắt buộc, là mapping"))
        disclosure = {}
    else:
        for key in ("synthetic_voice", "synthetic_images"):
            if not isinstance(disclosure.get(key), bool):
                out.append(Finding("error", "SCHEMA", f"$.video.ai_disclosure.{key}", "bắt buộc, là true hoặc false"))
        synthetic_voice = disclosure.get("synthetic_voice") is True
        synthetic_images = disclosure.get("synthetic_images") is True

    scenes = doc.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        out.append(Finding("error", "SCHEMA", "$.scenes", "bắt buộc, là danh sách có ít nhất một cảnh"))
        scenes = []

    seen_ids: set[str] = set()
    total = third_party = 0.0
    has_ai_visual = False
    for i, scene in enumerate(scenes):
        duration, vtype = _check_scene(
            i, scene, seen_ids, out, hook_card=video.get("format") == "short"
        )
        total += duration
        if vtype in THIRD_PARTY_TYPES:
            third_party += duration
        if vtype in AI_VISUALS:
            has_ai_visual = True

    limit = max_total_seconds(video.get("format"))
    if limit is not None and total > limit + 1e-9:
        out.append(Finding("error", "BG-LENGTH", "$.scenes",
                           f"tổng thời lượng {total:g} giây, định dạng {video.get('format')} tối đa {limit:g} giây"))
    if total > 0 and third_party > MAX_THIRD_PARTY_RATIO * total + 1e-9:
        out.append(Finding("error", "BG-THIRD-PARTY", "$.scenes",
                           f"nội dung bên thứ ba (stock + news_image + news_clip) chiếm "
                           f"{third_party / total:.0%} thời lượng, tối đa {MAX_THIRD_PARTY_RATIO:.0%}"))
    if has_ai_visual and not synthetic_images:
        out.append(Finding("error", "BG-AI-FLAG", "$.video.ai_disclosure.synthetic_images",
                           "có cảnh ai_image/ai_video nên phải đặt synthetic_images: true"))
    if (synthetic_voice or synthetic_images) and not _s(disclosure.get("label")):
        out.append(Finding("error", "BG-AI-LABEL", "$.video.ai_disclosure.label",
                           "có giọng hoặc hình AI thì phải có nhãn AI"))
    return out


def max_total_seconds(video_format: Any) -> float | None:
    """Giới hạn tổng thời lượng của định dạng; ``None`` nếu định dạng không giới hạn."""
    return MAX_TOTAL_SECONDS.get(video_format) if isinstance(video_format, str) else None


def _normalize(text: str) -> str:
    return re.sub(r"\W+", " ", unicodedata.normalize("NFC", text).casefold()).strip()


def check_history(doc: Any, history: Any) -> list[Finding]:
    """So kịch bản với lịch sử video đã đăng. history: danh sách {frame, hook}, cũ nhất ở đầu."""
    out: list[Finding] = []
    if not isinstance(history, list):
        return [Finding("error", "SCHEMA", "$history", "lịch sử phải là danh sách")]
    video = doc.get("video") if isinstance(doc, dict) else None
    video = video if isinstance(video, dict) else {}
    entries = [h for h in history if isinstance(h, dict)]

    frames = [h.get("frame") for h in entries]
    if len(frames) >= 2 and _s(video.get("frame")) and frames[-1] == frames[-2] == video["frame"]:
        out.append(Finding("error", "BG-FRAME", "$.video.frame",
                           f"khung '{video['frame']}' đã dùng 2 video liền trước; không lặp 3 lần liên tiếp"))
    for key, code, label in (
        ("hook_pattern", "BG-HOOK-PATTERN", "kiểu mở đầu"),
        ("ending_pattern", "BG-ENDING-PATTERN", "kiểu kết"),
    ):
        if not _s(video.get(key)):
            continue
        recent = [h.get(key) for h in entries[-HISTORY_WINDOW:]]
        if len(recent) >= 2 and recent[-1] == recent[-2] == video[key]:
            out.append(
                Finding(
                    "error",
                    code,
                    f"$.video.{key}",
                    f"{label} '{video[key]}' đã dùng 2 video liền trước; "
                    "không lặp 3 lần liên tiếp",
                )
            )
    if _s(video.get("hook")):
        hook = _normalize(video["hook"])
        for h in entries[-HISTORY_WINDOW:]:
            if _s(h.get("hook")) and _normalize(h["hook"]) == hook:
                out.append(Finding("error", "BG-HOOK-DUP", "$.video.hook",
                                   f"hook trùng với một trong {HISTORY_WINDOW} video gần nhất"))
                break
    return out


def build_report(findings: list[Finding]) -> dict:
    errors = [f._asdict() for f in findings if f.level == "error"]
    warnings = [f._asdict() for f in findings if f.level == "warning"]
    return {
        "passed": not errors,
        "errors": errors,
        "warnings": warnings,
        "score": None,
        "note": ("Điểm 1–5 về giọng văn, Channel Bible và độ nguyên bản do Brand Guard (LLM khác hãng) chấm; "
                 "script này chỉ kiểm tra phần xác định được."),
    }


def _load_yaml(path: pathlib.Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="kiểm tra một kịch bản")
    check.add_argument("script", type=pathlib.Path)
    check.add_argument("--history", type=pathlib.Path, help="YAML danh sách {frame, hook}, cũ nhất ở đầu")
    check.add_argument("--json", action="store_true", help="in báo cáo JSON")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        doc = _load_yaml(args.script)
        history = _load_yaml(args.history) if args.history else None
    except (OSError, yaml.YAMLError) as exc:
        print(f"❌ Không đọc được file: {exc}")
        return 1

    findings = validate(doc)
    if args.history:
        findings += check_history(doc, history)
    else:
        findings.append(Finding("warning", "BG-HISTORY", "$history",
                                "chưa có --history nên chưa kiểm tra lặp khung và hook trùng"))

    report = build_report(findings)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for f in findings:
            print(f"{'LỖI' if f.level == 'error' else 'CẢNH BÁO'} [{f.code}] {f.path}: {f.message}")
        print("✅ Đạt phần kiểm tra xác định được" if report["passed"] else f"❌ {len(report['errors'])} lỗi")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
