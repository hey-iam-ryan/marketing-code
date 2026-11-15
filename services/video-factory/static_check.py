#!/usr/bin/env python3
"""Kiểm tra tĩnh composition HTML trước khi dựng bằng HyperFrames.

Composition do LLM vai trò ``motion`` viết. Container dựng không có mạng, nên mọi
tài nguyên bên ngoài (URL, font, script, stylesheet, ``fetch``...) phải bị chặn **trước
khi** gọi renderer. Mỗi phát hiện gắn với một cảnh (``data-scene-id``) để bước sửa chỉ
gửi lại đúng đoạn HTML của cảnh lỗi.

Đây là **allowlist**, không phải blacklist:

- Chỉ các thẻ và thuộc tính trong ``ALLOWED_TAGS`` được phép. Không ``<meta>``,
  ``<form>``/``formaction``, ``<base>``, SVG, ``iframe``/``object``/``embed``/``frame``.
- Không inline ``<script>`` và không thuộc tính ``on*``. Đúng một ``<script src>`` được
  phép, không có thuộc tính ``type``, chỉ trỏ tới runner Lottie được đóng gói:
  ``kit/lottie-runner.js`` (hoặc đường dẫn tuyệt đối legacy tới chính file đó). Mọi
  script khác, kể cả file khác trong kit, và thẻ script lặp đều bị chặn.
- Mọi thuộc tính giữ URL (``src``, ``href``, ``srcset``, ``imagesrcset``, ``poster``,
  ``background``, ``action``, ``data``, ``data-lottie-src``, ``style``) được
  HTML-unescape rồi kiểm tra.
- CSS trong ``<style>`` và ``style=`` được giải mã escape CSS (``\\HH..`` và ``\\char``)
  trước khi chặn ``@import``, ``url()``/``image-set()`` và mọi scheme lạ.
- Trong vùng của một cảnh: không chú thích HTML, declaration (``<!DOCTYPE>``), CDATA hay
  chỉ thị xử lý (``<?``) — trình duyệt đóng bogus comment ở ``>`` đầu tiên nên phần sau
  ``<![CDATA[ >`` là thẻ thật, còn ``html.parser`` của Python không thấy thẻ nào; cũng
  không có thẻ khung tài liệu (``html``, ``head``, ``body``, ``title``, ``main``) vì HTML5
  parser gộp thuộc tính của chúng vào khung thật của composition. Ngoài vùng cảnh (khung
  ``<html>``/``<head>``/``<body>``/``<main>`` và chú thích giữa các cảnh) vẫn hợp lệ.
- Đường dẫn được percent-decode lặp tới ổn định, từ chối ký tự điều khiển/khoảng trắng,
  chuẩn hóa bằng ``posixpath.normpath`` và phải nằm dưới ``assets/``, ``kit/``, ``fonts/``
  (tương đối) hoặc ``/opt/video-factory/kit/``, ``/opt/video-factory/fonts/`` (tuyệt đối,
  composition cũ; worker đổi về tương đối trong bản copy).
- Mỗi cảnh phải có ``data-start``/``data-duration`` hữu hạn, ``--start``/``--d`` khớp
  timeline (dung sai ``DEFAULT_TOLERANCE_SECONDS``), ``class`` chứa ``clip``, không trùng
  ``data-scene-id``.

Quy ước composition (HyperFrames 0.9.26):

- ``<main>`` gốc có ``data-composition-id``, ``data-width``/``data-height`` và
  ``data-duration`` bằng tổng độ dài video; thiếu ``data-duration`` thì HyperFrames coi
  composition không có thời lượng và không dựng được.
- ``<main>`` gốc mang ``data-start="0"`` và ``data-no-timeline`` (thuộc tính boolean,
  không có giá trị) để khai báo composition không có timeline GSAP. Thiếu chúng, lint
  của HyperFrames 0.9.26 báo lỗi rồi bước dựng chờ ``window.__timelines`` tới 45 giây;
  nếu có, ``data-start`` bắt buộc bằng 0 và ``data-no-timeline`` không được mang giá trị.
- Mỗi cảnh là ``<section class="scene clip" data-scene-id="<id>" data-start="<giây>"
  data-duration="<giây>">``; ``clip`` là thứ HyperFrames dùng để đặt cảnh vào timeline.
- Tổng ``data-duration`` của các cảnh phải khớp ``data-duration`` của ``<main>`` và tổng
  thời lượng TTS trong dung sai cho phép.
- ``data-start``/``--start`` là mốc bắt đầu cộng dồn của cảnh, ``data-duration``/``--d``
  là thời lượng cảnh. HyperFrames tự quy đổi animation CSS của cảnh về mốc ``data-start``,
  nên độ trễ trong CSS là **tương đối so với đầu cảnh**.

Không dùng meta charset: worker thêm BOM UTF-8 khi copy composition vào thư mục dựng
riêng để tiếng Việt vẫn đúng. Chỉ dùng thư viện chuẩn. Không đọc mạng, không đọc bí mật.
"""
from __future__ import annotations

import html
import html.parser
import math
import posixpath
import re
import urllib.parse
from dataclasses import dataclass
from typing import Iterable, Sequence

DEFAULT_TOLERANCE_SECONDS = 0.2
SCENE_ATTR = "data-scene-id"
DURATION_ATTR = "data-duration"
START_ATTR = "data-start"
COMPOSITION_ATTR = "data-composition-id"
WIDTH_ATTR = "data-width"
HEIGHT_ATTR = "data-height"
CLIP_CLASS = "clip"

TRUSTED_ABSOLUTE_KIT = "/opt/video-factory/kit/"
TRUSTED_ABSOLUTE_FONTS = "/opt/video-factory/fonts/"
TRUSTED_ABSOLUTE_PREFIXES = (TRUSTED_ABSOLUTE_KIT, TRUSTED_ABSOLUTE_FONTS)
TRUSTED_RELATIVE_ASSETS = "assets/"
TRUSTED_RELATIVE_KIT = "kit/"
TRUSTED_RELATIVE_FONTS = "fonts/"
TRUSTED_LOTTIE_ANIMATION = "kit/animations/mood-sparkle.json"

URL_ATTRS = frozenset(
    {
        "src",
        "href",
        "srcset",
        "imagesrcset",
        "poster",
        "background",
        "action",
        "data",
        "data-lottie-src",
    }
)
GLOBAL_ATTRS = frozenset({"class", "id", "style"})
# Thuộc tính boolean của HTML: chỉ được để trống hoặc mang đúng tên thuộc tính.
# HyperFrames đọc ``data-no-timeline`` theo sự có mặt của thuộc tính.
BOOLEAN_ATTRS = frozenset(
    {"muted", "loop", "playsinline", "autoplay", "default", "data-no-timeline"}
)

# Thẻ được phép trong composition. Chỉ những gì kit mẫu/preset dùng; thêm thẻ phải
# sửa cả danh sách này, kit và test.
ALLOWED_TAGS: dict[str, frozenset[str]] = {
    "html": frozenset({"lang"}),
    "head": frozenset(),
    "title": frozenset(),
    "body": frozenset(),
    "main": frozenset(
        {
            "data-total-duration",
            "data-composition-id",
            "data-start",
            "data-no-timeline",
            "data-width",
            "data-height",
            "data-duration",
        }
    ),
    "section": frozenset({"data-scene-id", "data-duration", "data-start"}),
    "div": frozenset({"data-lottie-src"}),
    "p": frozenset(),
    "h1": frozenset(),
    "h2": frozenset(),
    "h3": frozenset(),
    "h4": frozenset(),
    "h5": frozenset(),
    "h6": frozenset(),
    "span": frozenset(),
    "strong": frozenset(),
    "em": frozenset(),
    "b": frozenset(),
    "i": frozenset(),
    "small": frozenset(),
    "br": frozenset(),
    "hr": frozenset(),
    "ul": frozenset(),
    "ol": frozenset(),
    "li": frozenset(),
    "blockquote": frozenset(),
    "figure": frozenset(),
    "figcaption": frozenset(),
    "img": frozenset({"src", "alt", "width", "height", "srcset", "sizes"}),
    "video": frozenset(
        {"src", "poster", "muted", "loop", "playsinline", "autoplay", "preload", "width", "height"}
    ),
    "audio": frozenset({"src", "preload", "loop"}),
    "source": frozenset({"src", "type", "media", "srcset", "sizes"}),
    "track": frozenset({"src", "kind", "srclang", "label", "default"}),
    "link": frozenset({"rel", "href", "type", "media"}),
    "style": frozenset({"media"}),
    "script": frozenset({"src"}),
    "a": frozenset({"href"}),
}

EXPLICITLY_FORBIDDEN_TAGS = frozenset(
    {
        "meta",
        "base",
        "form",
        "input",
        "button",
        "select",
        "option",
        "optgroup",
        "textarea",
        "label",
        "fieldset",
        "legend",
        "iframe",
        "frame",
        "frameset",
        "object",
        "embed",
        "applet",
        "portal",
        "svg",
        "use",
        "canvas",
        "template",
        "noscript",
    }
)

VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

# Thẻ khung tài liệu: chỉ hợp lệ ngoài vùng cảnh. Một <html>/<body> lạc trong cảnh bị HTML5
# parser gộp thuộc tính còn thiếu vào phần tử thật của composition (stray body/html start
# tag trong "in body" copy attributes onto the real element), nên cảnh có thể ẩn hoặc đổi
# kiểu cả video thay vì chỉ cửa sổ của nó.
DOCUMENT_TAGS = frozenset({"html", "head", "body", "title", "main"})

_MARKUP_DECLARATION_RE = re.compile(r"<[!?]")

_URL_RE = re.compile(r"https?://", re.IGNORECASE)
_PROTOCOL_RELATIVE_RE = re.compile(r"(?<!:)//[A-Za-z0-9]")
_CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)([^'\")]*?)\1\s*\)", re.IGNORECASE)
_CSS_IMAGE_SET_RE = re.compile(r"(?:-webkit-)?image-set\s*\(", re.IGNORECASE)
_CSS_QUOTED_RE = re.compile(r"(['\"])(.*?)\1", re.DOTALL)
_CSS_IMPORT_RE = re.compile(r"@import\b", re.IGNORECASE)
_CSS_ESCAPE_RE = re.compile(r"\\([0-9a-fA-F]{1,6})(?:\s)?|\\(.)", re.DOTALL)
_EXTERNAL_FONT_RE = re.compile(
    r"fonts\.(?:googleapis|gstatic)\.com|use\.typekit\.net|fonts\.cdnfonts\.com",
    re.IGNORECASE,
)
_CODE_BLOCK_RE = re.compile(
    r"<(script|style)\b[^>]*>(.*?)</\1\s*>", re.IGNORECASE | re.DOTALL
)
_SCENE_STYLE_RE = re.compile(r"(--start|--d)\s*:\s*([^;]+)", re.IGNORECASE)
_NETWORK_PATTERNS = (
    ("NETWORK_FETCH", re.compile(r"\bfetch\s*\(", re.IGNORECASE)),
    ("NETWORK_XHR", re.compile(r"\bXMLHttpRequest\b", re.IGNORECASE)),
    ("NETWORK_WEBSOCKET", re.compile(r"\bWebSocket\b", re.IGNORECASE)),
    ("NETWORK_EVENTSOURCE", re.compile(r"\bEventSource\b", re.IGNORECASE)),
    ("NETWORK_SENDBEACON", re.compile(r"\bnavigator\s*\.\s*sendBeacon\b|\bsendBeacon\s*\(", re.IGNORECASE)),
    ("DYNAMIC_IMPORT", re.compile(r"\bimport\s*\(", re.IGNORECASE)),
)
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Finding:
    """Một lỗi kiểm tra tĩnh; ``scene_id`` rỗng nghĩa là lỗi toàn composition."""

    code: str
    scene_id: str
    message: str
    offset: int = -1

    def as_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "scene_id": self.scene_id,
            "message": self.message,
        }


@dataclass
class _Tag:
    name: str
    raw_attrs: list[tuple[str, str]]
    attrs: dict[str, str]
    start: int
    end: int = -1


@dataclass(frozen=True)
class SceneRange:
    """Vùng HTML của một cảnh: dùng để gửi lại đúng cảnh cho bước sửa."""

    scene_id: str
    duration: float | None
    start: int
    end: int
    fragment: str
    style: str = ""
    start_attr: str = ""
    css_class: str = ""


@dataclass(frozen=True)
class _Declaration:
    """Markup khai báo/chú thích mà ``html.parser`` báo: comment, declaration, CDATA, PI."""

    kind: str
    start: int


class _Parser(html.parser.HTMLParser):
    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=False)
        self.text = text
        self._line_starts = [0]
        for line in text.splitlines(keepends=True):
            self._line_starts.append(self._line_starts[-1] + len(line))
        self.tags: list[_Tag] = []
        self.stack: list[_Tag] = []
        self.declarations: list[_Declaration] = []

    def _offset(self) -> int:
        line, column = self.getpos()
        if line - 1 < len(self._line_starts):
            return self._line_starts[line - 1] + column
        return len(self.text)

    def _make_tag(self, tag: str, attrs: list[tuple[str, str | None]]) -> _Tag:
        raw = [(key.casefold(), value or "") for key, value in attrs]
        values: dict[str, str] = {}
        for key, value in raw:
            values[key] = value
        return _Tag(tag.casefold(), raw, values, self._offset())

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        item = self._make_tag(tag, attrs)
        self.tags.append(item)
        if item.name not in VOID_TAGS:
            self.stack.append(item)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        item = self._make_tag(tag, attrs)
        self.tags.append(item)
        end = self.text.find(">", item.start)
        item.end = len(self.text) if end == -1 else end + 1

    def handle_endtag(self, tag: str) -> None:
        name = tag.casefold()
        for index in range(len(self.stack) - 1, -1, -1):
            item = self.stack[index]
            if item.name == name:
                close_start = self._offset()
                close_end = self.text.find(">", close_start)
                item.end = len(self.text) if close_end == -1 else close_end + 1
                del self.stack[index:]
                return

    def handle_comment(self, data: str) -> None:
        self.declarations.append(_Declaration("comment", self._offset()))

    def handle_decl(self, decl: str) -> None:
        self.declarations.append(_Declaration("declaration", self._offset()))

    def unknown_decl(self, data: str) -> None:
        kind = "cdata" if data[:5].casefold() == "cdata" else "declaration"
        self.declarations.append(_Declaration(kind, self._offset()))

    def handle_pi(self, data: str) -> None:
        self.declarations.append(_Declaration("pi", self._offset()))

    def unclosed_names(self) -> set[str]:
        return {item.name for item in self.stack}


def _parse(text: str) -> _Parser:
    parser = _Parser(text)
    parser.feed(text)
    parser.close()
    return parser


def _parse_duration(raw: str) -> float | None:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return value


def _parse_size(raw: str) -> float | None:
    """Kích thước pixel của khung dựng: số hữu hạn > 0."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return value


def extract_scenes(html_text: str) -> list[SceneRange]:
    """Trả **mọi** cảnh theo thứ tự xuất hiện (kể cả trùng id), kèm vùng để sửa."""
    parser = _parse(html_text)
    found: list[SceneRange] = []
    for tag in parser.tags:
        scene_id = tag.attrs.get(SCENE_ATTR, "").strip()
        if not scene_id:
            continue
        end = tag.end if tag.end >= 0 else len(html_text)
        found.append(
            SceneRange(
                scene_id=scene_id,
                duration=_parse_duration(tag.attrs.get(DURATION_ATTR, "")),
                start=tag.start,
                end=end,
                fragment=html_text[tag.start:end],
                style=tag.attrs.get("style", ""),
                start_attr=tag.attrs.get(START_ATTR, "").strip(),
                css_class=tag.attrs.get("class", ""),
            )
        )
    return found


def _decode_css_escapes(text: str) -> str:
    """Giải mã escape CSS (``\\HH..`` và ``\\char``) tới khi ổn định."""

    def replace(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            code = int(match.group(1), 16)
            if code == 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
                return "\uFFFD"
            return chr(code)
        char = match.group(2) or ""
        if char == "\n":
            return ""
        return char

    value = html.unescape(str(text))
    for _ in range(6):
        decoded = _CSS_ESCAPE_RE.sub(replace, value)
        if decoded == value:
            break
        value = decoded
    return value


def _decode_url(value: str) -> tuple[str, bool]:
    """HTML-unescape + percent-decode lặp tới ổn định; trả ``(chuỗi, ổn định)``."""
    text = html.unescape(str(value))
    for _ in range(8):
        decoded = urllib.parse.unquote(text)
        if decoded == text:
            return text, True
        text = decoded
    return text, False


def _has_unsafe_chars(value: str) -> bool:
    return bool(_CONTROL_RE.search(value)) or any(char.isspace() for char in value) or "\\" in value


def normalize_reference(raw: str, *, allow_relative_kit: bool = True) -> tuple[str | None, str]:
    """Chuẩn hóa một đường dẫn/URL; trả ``(giá trị chuẩn hóa, mã lỗi)``.

    ``giá trị`` là ``None`` khi không được phép; ``mã lỗi`` là ``""`` khi hợp lệ.
    """
    value = html.unescape(str(raw)).strip()
    if not value:
        return None, "EMPTY_REF"
    if _has_unsafe_chars(value):
        return None, "INVALID_REF"
    decoded, stable = _decode_url(value)
    if not stable or _has_unsafe_chars(decoded):
        return None, "INVALID_REF"
    if decoded.startswith("#"):
        return decoded, ""
    lowered = decoded.casefold()
    if lowered.startswith("data:"):
        return decoded, ""
    if decoded.startswith("//"):
        return None, "PROTOCOL_RELATIVE"
    if _SCHEME_RE.match(decoded):
        return None, "EXTERNAL_URL"
    if decoded.startswith("/"):
        normalized = posixpath.normpath(decoded)
        if normalized.startswith(TRUSTED_ABSOLUTE_PREFIXES):
            return normalized, ""
        return None, "EXTERNAL_REF"
    normalized = posixpath.normpath(decoded)
    if normalized in {".", "..", ""} or normalized.startswith("../"):
        return None, "EXTERNAL_REF"
    if normalized.startswith(TRUSTED_RELATIVE_ASSETS):
        return normalized, ""
    if allow_relative_kit and normalized.startswith(TRUSTED_RELATIVE_KIT):
        return normalized, ""
    if normalized.startswith(TRUSTED_RELATIVE_FONTS):
        return normalized, ""
    return None, "EXTERNAL_REF"


def _is_kit_ref(raw: str) -> bool:
    normalized, code = normalize_reference(raw, allow_relative_kit=True)
    if normalized is None or code:
        return False
    return normalized.startswith(TRUSTED_RELATIVE_KIT) or normalized.startswith(TRUSTED_ABSOLUTE_KIT)


def _is_lottie_runner_ref(raw: str) -> bool:
    return str(raw) in {
        "kit/lottie-runner.js",
        f"{TRUSTED_ABSOLUTE_KIT}lottie-runner.js",
    }


def _is_lottie_animation_ref(raw: str) -> bool:
    return str(raw) == TRUSTED_LOTTIE_ANIMATION


def _relative_kit_path(normalized: str) -> str | None:
    """Đổi giá trị đã chuẩn hóa thành đường dẫn kit tương đối, nếu là tài nguyên kit."""
    if normalized.startswith(TRUSTED_ABSOLUTE_KIT):
        return TRUSTED_RELATIVE_KIT + normalized[len(TRUSTED_ABSOLUTE_KIT):]
    if normalized.startswith(TRUSTED_RELATIVE_KIT):
        return normalized
    return None


def referenced_kit_paths(html_text: str) -> list[str]:
    """Đường dẫn kit đã chuẩn hóa mà composition dùng, để ghi nguồn tài nguyên.

    Dùng đúng phép trích xuất và chuẩn hóa của checker (HTML-unescape, percent-decode,
    normpath; ``srcset``, ``poster`` và ``url()``/``image-set()`` trong ``style`` và
    ``<style>``) nên ``report.json`` không thể ghi một tài nguyên khác với tài nguyên
    đã kiểm tra.
    """
    found: set[str] = set()
    parser = _parse(html_text)
    scene_at = lambda offset: ""  # noqa: E731
    _check_tags(parser, scene_at=scene_at, findings=[], seen=set(), kit_paths=found)
    _check_code_blocks(html_text, scene_at=scene_at, findings=[], seen=set(), kit_paths=found)
    return sorted(found)


def _scene_for_offset(scenes: Sequence[SceneRange], offset: int) -> str:
    match = ""
    match_len = None
    for scene in scenes:
        if scene.start <= offset < scene.end:
            length = scene.end - scene.start
            if match_len is None or length < match_len:
                match = scene.scene_id
                match_len = length
    return match


def _add(findings: list[Finding], seen: set[tuple[str, str]], finding: Finding) -> None:
    key = (finding.code, finding.scene_id)
    if key in seen:
        return
    seen.add(key)
    findings.append(finding)


def _add_ref_finding(
    findings: list[Finding],
    seen: set[tuple[str, str]],
    *,
    raw: str,
    attr: str,
    scene_id: str,
    offset: int,
    kit_paths: set[str] | None = None,
) -> None:
    normalized, code = normalize_reference(raw, allow_relative_kit=True)
    if kit_paths is not None and normalized is not None and not code:
        path = _relative_kit_path(normalized)
        if path is not None:
            kit_paths.add(path)
    if not code:
        return
    message = f"{attr}={raw!r} trỏ ra ngoài kit và tài nguyên của gói"
    if code == "INVALID_REF":
        message = f"{attr}={raw!r} chứa ký tự điều khiển/khoảng trắng hoặc đường dẫn không an toàn"
    elif code == "EMPTY_REF":
        message = f"{attr} rỗng"
    elif code == "PROTOCOL_RELATIVE":
        message = f"{attr}={raw!r} dùng URL //host (protocol-relative)"
    elif code == "EXTERNAL_URL":
        message = f"{attr}={raw!r} dùng scheme ngoài cho phép"
    _add(findings, seen, Finding(code, scene_id, message, offset))


def _css_call_arguments(text: str, start: int) -> str | None:
    """Nội dung trong ngoặc cân bằng bắt đầu sau dấu ``(`` tại ``start``."""
    depth = 1
    index = start
    quote = ""
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = ""
        elif char in ("'", '"'):
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[start:index]
        index += 1
    return None


def _check_css(
    css: str,
    *,
    scene_id: str,
    offset: int,
    findings: list[Finding],
    seen: set[tuple[str, str]],
    kit_paths: set[str] | None = None,
) -> None:
    decoded = _decode_css_escapes(css)
    for match in _CSS_IMPORT_RE.finditer(decoded):
        _add(
            findings,
            seen,
            Finding("CSS_IMPORT", scene_id, "không được dùng @import", offset + match.start()),
        )
        statement = decoded[match.end() :].split(";", 1)[0]
        for string in _CSS_QUOTED_RE.finditer(statement):
            _add_ref_finding(
                findings,
                seen,
                raw=string.group(2),
                attr="@import",
                scene_id=scene_id,
                offset=offset + match.start(),
            )
    for match in _EXTERNAL_FONT_RE.finditer(decoded):
        _add(
            findings,
            seen,
            Finding(
                "EXTERNAL_FONT",
                scene_id,
                "không được dùng font từ dịch vụ ngoài",
                offset + match.start(),
            ),
        )
    for match in _URL_RE.finditer(decoded):
        _add(
            findings,
            seen,
            Finding(
                "EXTERNAL_URL",
                scene_id,
                "không được dùng URL http(s) trong CSS",
                offset + match.start(),
            ),
        )
    for match in _CSS_URL_RE.finditer(decoded):
        _add_ref_finding(
            findings,
            seen,
            raw=match.group(2),
            attr="url()",
            scene_id=scene_id,
            offset=offset + match.start(),
            kit_paths=kit_paths,
        )
    for match in _CSS_IMAGE_SET_RE.finditer(decoded):
        inner = _css_call_arguments(decoded, match.end())
        if inner is None:
            _add(
                findings,
                seen,
                Finding(
                    "INVALID_CSS",
                    scene_id,
                    "image-set() không đóng ngoặc",
                    offset + match.start(),
                ),
            )
            continue
        for string in _CSS_QUOTED_RE.finditer(inner):
            prefix = inner[: string.start()].rstrip().casefold()
            if prefix.endswith("type("):
                continue  # type("image/png") là MIME, không phải URL
            _add_ref_finding(
                findings,
                seen,
                raw=string.group(2),
                attr="image-set()",
                scene_id=scene_id,
                offset=offset + match.start(),
                kit_paths=kit_paths,
            )


def _check_srcset(
    raw: str,
    *,
    scene_id: str,
    offset: int,
    findings: list[Finding],
    seen: set[tuple[str, str]],
    kit_paths: set[str] | None = None,
) -> None:
    for candidate in str(raw).split(","):
        candidate = candidate.strip()
        if not candidate:
            continue
        url = candidate.split()[0]
        _add_ref_finding(
            findings,
            seen,
            raw=url,
            attr="srcset",
            scene_id=scene_id,
            offset=offset,
            kit_paths=kit_paths,
        )


def _parse_scene_style(value: str) -> dict[str, float]:
    decoded = _decode_css_escapes(value)
    result: dict[str, float] = {}
    for match in _SCENE_STYLE_RE.finditer(decoded):
        raw = match.group(2).strip()
        if raw.casefold().endswith("s"):
            raw = raw[:-1].strip()
        try:
            number = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            result[match.group(1).casefold()] = number
    return result


def _check_tags(
    parser: _Parser,
    *,
    scene_at: object,
    findings: list[Finding],
    seen: set[tuple[str, str]],
    kit_paths: set[str] | None = None,
) -> None:
    scripts = [tag for tag in parser.tags if tag.name == "script"]
    for tag in scripts[1:]:
        _add(
            findings,
            seen,
            Finding(
                "SCRIPT_DUPLICATE",
                scene_at(tag.start),  # type: ignore[operator]
                f"chỉ được dùng một <script> duy nhất (đang có {len(scripts)})",
                tag.start,
            ),
        )
    for tag in parser.tags:
        scene_id = scene_at(tag.start)  # type: ignore[operator]
        orphan_timing = (
            tag.name == "section"
            and not tag.attrs.get(SCENE_ATTR, "").strip()
            and (START_ATTR in tag.attrs or DURATION_ATTR in tag.attrs)
        )
        if orphan_timing:
            # Chỉ section có data-scene-id mới được đặt vào timeline và kiểm thời lượng;
            # một section mang data-start/data-duration mà thiếu id là cảnh lậu (T052).
            _add(
                findings,
                seen,
                Finding(
                    "ORPHAN_TIMING",
                    scene_id,
                    f"section mang {START_ATTR}/{DURATION_ATTR} nhưng thiếu {SCENE_ATTR}: "
                    f"HyperFrames chỉ đặt cảnh vào timeline qua {SCENE_ATTR}",
                    tag.start,
                ),
            )
        if tag.name in DOCUMENT_TAGS and scene_id:
            # Stray <html>/<head>/<body>/<title>/<main> trong cảnh: HTML5 parser gộp thuộc
            # tính còn thiếu vào phần tử thật của composition (HIGH-2 T052).
            _add(
                findings,
                seen,
                Finding(
                    "DOCUMENT_TAG_IN_SCENE",
                    scene_id,
                    f"cảnh không được dùng thẻ <{tag.name}> của khung tài liệu: HTML5 "
                    "parser gộp thuộc tính của nó vào khung thật của composition",
                    tag.start,
                ),
            )
        if tag.name in EXPLICITLY_FORBIDDEN_TAGS:
            _add(
                findings,
                seen,
                Finding(
                    "FORBIDDEN_TAG",
                    scene_id,
                    f"không được dùng thẻ <{tag.name}>",
                    tag.start,
                ),
            )
            continue
        allowed = ALLOWED_TAGS.get(tag.name)
        if allowed is None:
            _add(
                findings,
                seen,
                Finding(
                    "TAG_NOT_ALLOWED",
                    scene_id,
                    f"thẻ <{tag.name}> không nằm trong allowlist của kit",
                    tag.start,
                ),
            )
            continue

        seen_attrs: set[str] = set()
        for name, value in tag.raw_attrs:
            if name in seen_attrs:
                _add(
                    findings,
                    seen,
                    Finding(
                        "DUPLICATE_ATTR",
                        scene_id,
                        f"thuộc tính {name!r} bị lặp trên thẻ <{tag.name}>",
                        tag.start,
                    ),
                )
            seen_attrs.add(name)
            if name in BOOLEAN_ATTRS and value.strip() and value.strip().casefold() != name:
                _add(
                    findings,
                    seen,
                    Finding(
                        "BOOLEAN_ATTR",
                        scene_id,
                        f"thuộc tính boolean {name!r} chỉ được để trống giá trị",
                        tag.start,
                    ),
                )
            if name.startswith("on"):
                _add(
                    findings,
                    seen,
                    Finding(
                        "EVENT_ATTR",
                        scene_id,
                        f"không được dùng thuộc tính sự kiện {name!r}",
                        tag.start,
                    ),
                )
                continue
            if name in ("srcset", "imagesrcset"):
                _check_srcset(
                    value,
                    scene_id=scene_id,
                    offset=tag.start,
                    findings=findings,
                    seen=seen,
                    kit_paths=kit_paths,
                )
            elif name in URL_ATTRS:
                target_kit_paths = kit_paths
                if name == "data-lottie-src" and not _is_lottie_animation_ref(value):
                    target_kit_paths = None
                _add_ref_finding(
                    findings,
                    seen,
                    raw=value,
                    attr=name,
                    scene_id=scene_id,
                    offset=tag.start,
                    kit_paths=target_kit_paths,
                )
                if name == "data-lottie-src" and not _is_lottie_animation_ref(value):
                    normalized, code = normalize_reference(value, allow_relative_kit=True)
                    if not code and normalized is not None:
                        _add(
                            findings,
                            seen,
                            Finding(
                                "INVALID_REF",
                                scene_id,
                                f"data-lottie-src chỉ được trỏ tới {TRUSTED_LOTTIE_ANIMATION}",
                                tag.start,
                            ),
                        )
            if name == "style":
                _check_css(
                    value,
                    scene_id=scene_id,
                    offset=tag.start,
                    findings=findings,
                    seen=seen,
                    kit_paths=kit_paths,
                )
            if name not in GLOBAL_ATTRS and name not in allowed:
                _add(
                    findings,
                    seen,
                    Finding(
                        "ATTR_NOT_ALLOWED",
                        scene_id,
                        f"thuộc tính {name!r} không được phép trên thẻ <{tag.name}>",
                        tag.start,
                    ),
                )
                continue

        if tag.name == "link":
            rel = tag.attrs.get("rel", "").casefold().split()
            if set(rel) != {"stylesheet"}:
                _add(
                    findings,
                    seen,
                    Finding(
                        "LINK_REL",
                        scene_id,
                        "chỉ cho phép <link rel=\"stylesheet\"> trỏ vào kit",
                        tag.start,
                    ),
                )
                continue
            href = tag.attrs.get("href", "")
            if not _is_kit_ref(href):
                _add(
                    findings,
                    seen,
                    Finding(
                        "EXTERNAL_STYLESHEET",
                        scene_id,
                        f"stylesheet phải nằm trong kit: {href!r}",
                        tag.start,
                    ),
                )
        elif tag.name == "script":
            src = tag.attrs.get("src")
            if not src:
                _add(
                    findings,
                    seen,
                    Finding(
                        "SCRIPT_INLINE",
                        scene_id,
                        "không được dùng <script> inline; chỉ <script src> trỏ vào kit",
                        tag.start,
                    ),
                )
            elif not _is_lottie_runner_ref(src):
                _add(
                    findings,
                    seen,
                    Finding(
                        "EXTERNAL_SCRIPT",
                        scene_id,
                        f"chỉ cho phép kit/lottie-runner.js: {src!r}",
                        tag.start,
                    ),
                )


_DECLARATION_LABELS = {
    "comment": "chú thích HTML",
    "declaration": "khai báo HTML (<!DOCTYPE> hoặc CDATA)",
    "cdata": "khối CDATA (<![CDATA[...]]>)",
    "pi": "chỉ thị xử lý (<? ...>)",
}


def _check_markup_declarations(
    html_text: str,
    parser: _Parser,
    *,
    scene_at: object,
    findings: list[Finding],
    seen: set[tuple[str, str]],
) -> None:
    """Báo markup khai báo nằm trong vùng cảnh (HIGH-1 T052).

    Hai nguồn: sự kiện của parser (đặt đúng tên loại: comment/declaration/CDATA/PI) và
    phép quét chuỗi thô cho mọi ``<!``/``<?``. Chuỗi thô bắt cả trường hợp tokenizer của
    Python nuốt mất đoạn HTML mà HTML5 parser của trình duyệt vẫn đọc thành thẻ thật.
    """
    for item in parser.declarations:
        scene_id = scene_at(item.start)  # type: ignore[operator]
        if not scene_id:
            continue
        label = _DECLARATION_LABELS.get(item.kind, "markup khai báo")
        _add(
            findings,
            seen,
            Finding(
                "MARKUP_DECLARATION",
                scene_id,
                f"cảnh không được chứa {label}: HTML5 parser coi đó là bogus comment "
                "rồi đọc phần sau thành thẻ thật",
                item.start,
            ),
        )
    for match in _MARKUP_DECLARATION_RE.finditer(html_text):
        scene_id = scene_at(match.start())  # type: ignore[operator]
        if not scene_id:
            continue
        marker = html_text[match.start() : match.start() + 2]
        label = "markup khai báo <!" if marker == "<!" else "chỉ thị xử lý <?"
        _add(
            findings,
            seen,
            Finding(
                "MARKUP_DECLARATION",
                scene_id,
                f"cảnh không được chứa {label}: HTML5 parser coi đó là bogus comment "
                "rồi đọc phần sau thành thẻ thật",
                match.start(),
            ),
        )


def _check_code_blocks(
    html_text: str,
    *,
    scene_at: object,
    findings: list[Finding],
    seen: set[tuple[str, str]],
    kit_paths: set[str] | None = None,
) -> None:
    for match in _CODE_BLOCK_RE.finditer(html_text):
        kind = match.group(1).casefold()
        content = match.group(2)
        content_start = match.start(2)
        scene_id = scene_at(content_start)  # type: ignore[operator]
        if kind == "style":
            _check_css(
                content,
                scene_id=scene_id,
                offset=content_start,
                findings=findings,
                seen=seen,
                kit_paths=kit_paths,
            )
            continue
        if content.strip():
            _add(
                findings,
                seen,
                Finding(
                    "SCRIPT_INLINE",
                    scene_id,
                    "không được dùng <script> inline; chỉ <script src> trỏ vào kit",
                    content_start,
                ),
            )
        for code, pattern in _NETWORK_PATTERNS:
            for found in pattern.finditer(content):
                _add(
                    findings,
                    seen,
                    Finding(
                        code,
                        scene_id,
                        f"composition không được dùng {pattern.pattern!r}",
                        content_start + found.start(),
                    ),
                )
        for found in _URL_RE.finditer(content):
            _add(
                findings,
                seen,
                Finding(
                    "EXTERNAL_URL",
                    scene_id,
                    "không được dùng URL http(s) trong mã composition",
                    content_start + found.start(),
                ),
            )
        for found in _PROTOCOL_RELATIVE_RE.finditer(content):
            _add(
                findings,
                seen,
                Finding(
                    "PROTOCOL_RELATIVE",
                    scene_id,
                    "không được dùng URL dạng //host (protocol-relative)",
                    content_start + found.start(),
                ),
            )


def _check_scene_shell(
    scene: SceneRange,
    *,
    expected_start: float,
    tolerance: float,
    findings: list[Finding],
    seen: set[tuple[str, str]],
) -> None:
    """Kiểm tra ``class="... clip"``, ``data-start`` và ``--start``/``--d`` của một cảnh."""
    if CLIP_CLASS not in scene.css_class.split():
        _add(
            findings,
            seen,
            Finding(
                "SCENE_CLIP",
                scene.scene_id,
                'cảnh phải có class="scene clip" để HyperFrames đặt vào timeline',
                scene.start,
            ),
        )

    data_start: float | None = None
    if not scene.start_attr:
        _add(
            findings,
            seen,
            Finding(
                "SCENE_TIMING",
                scene.scene_id,
                f"thiếu {START_ATTR} trên cảnh",
                scene.start,
            ),
        )
    else:
        try:
            data_start = float(scene.start_attr)
        except ValueError:
            data_start = None
        if data_start is None or not math.isfinite(data_start) or data_start < 0:
            _add(
                findings,
                seen,
                Finding(
                    "SCENE_TIMING",
                    scene.scene_id,
                    f"{START_ATTR}={scene.start_attr!r} phải là số giây hữu hạn >= 0",
                    scene.start,
                ),
            )
            data_start = None

    values = _parse_scene_style(scene.style)
    if data_start is not None:
        if abs(data_start - expected_start) > tolerance + 1e-9:
            _add(
                findings,
                seen,
                Finding(
                    "SCENE_TIMING",
                    scene.scene_id,
                    f"{START_ATTR} {data_start:.2f}s lệch mốc {expected_start:.2f}s "
                    f"quá {tolerance:.2f}s",
                    scene.start,
                ),
            )
        elif "--start" in values and abs(data_start - values["--start"]) > tolerance + 1e-9:
            _add(
                findings,
                seen,
                Finding(
                    "SCENE_TIMING",
                    scene.scene_id,
                    f"{START_ATTR} {data_start:.2f}s lệch --start {values['--start']:.2f}s "
                    f"quá {tolerance:.2f}s",
                    scene.start,
                ),
            )

    if "--start" not in values:
        _add(
            findings,
            seen,
            Finding(
                "SCENE_TIMING",
                scene.scene_id,
                "thiếu biến CSS --start trong style của cảnh",
                scene.start,
            ),
        )
    elif abs(values["--start"] - expected_start) > tolerance + 1e-9:
        _add(
            findings,
            seen,
            Finding(
                "SCENE_TIMING",
                scene.scene_id,
                f"--start {values['--start']:.2f}s lệch mốc {expected_start:.2f}s "
                f"quá {tolerance:.2f}s",
                scene.start,
            ),
        )
    if "--d" not in values:
        _add(
            findings,
            seen,
            Finding(
                "SCENE_TIMING",
                scene.scene_id,
                "thiếu biến CSS --d trong style của cảnh",
                scene.start,
            ),
        )
    elif scene.duration is not None and abs(values["--d"] - scene.duration) > tolerance + 1e-9:
        _add(
            findings,
            seen,
            Finding(
                "SCENE_TIMING",
                scene.scene_id,
                f"--d {values['--d']:.2f}s lệch data-duration {scene.duration:.2f}s "
                f"quá {tolerance:.2f}s",
                scene.start,
            ),
        )


def _check_composition_root(
    parser: _Parser,
    *,
    scene_total: float | None,
    has_scenes: bool,
    tolerance: float,
    findings: list[Finding],
    seen: set[tuple[str, str]],
) -> None:
    """Kiểm tra ``<main>`` gốc: id composition, khung hình và tổng độ dài video.

    HyperFrames lấy độ dài video từ ``data-duration`` của phần tử gốc mang
    ``data-composition-id``; thiếu hoặc lệch tổng cảnh thì video bị cắt, trôi hoặc
    báo "zero duration" thay vì dựng đúng. ``data-start`` trên gốc (nếu có) khai báo
    timeline bắt đầu từ 0; ``data-no-timeline`` là thuộc tính boolean báo composition
    không có timeline GSAP nên renderer không phải chờ.
    """
    root = next((tag for tag in parser.tags if tag.name == "main"), None)
    if root is None:
        _add(
            findings,
            seen,
            Finding("COMPOSITION_ROOT", "", "thiếu thẻ <main> gốc của composition", 0),
        )
        return
    if not root.attrs.get(COMPOSITION_ATTR, "").strip():
        _add(
            findings,
            seen,
            Finding(
                "COMPOSITION_ROOT",
                "",
                f"<main> gốc thiếu {COMPOSITION_ATTR}; HyperFrames cần id này cho timeline gốc",
                root.start,
            ),
        )

    raw_start = root.attrs.get(START_ATTR)
    if raw_start is not None:
        try:
            root_start: float | None = float(raw_start.strip())
        except ValueError:
            root_start = None
        if root_start is None or not math.isfinite(root_start) or root_start != 0.0:
            _add(
                findings,
                seen,
                Finding(
                    "COMPOSITION_START",
                    "",
                    f"{START_ATTR}={raw_start!r} trên <main> gốc phải bằng 0; cả video "
                    "dựng trên timeline bắt đầu từ 0",
                    root.start,
                ),
            )
    for attr in (WIDTH_ATTR, HEIGHT_ATTR):
        raw_size = root.attrs.get(attr, "").strip()
        if not raw_size:
            _add(
                findings,
                seen,
                Finding(
                    "COMPOSITION_SIZE",
                    "",
                    f"<main> gốc thiếu {attr} (khung dựng 1080x1920)",
                    root.start,
                ),
            )
        elif _parse_size(raw_size) is None:
            _add(
                findings,
                seen,
                Finding(
                    "COMPOSITION_SIZE",
                    "",
                    f"{attr}={raw_size!r} trên <main> gốc phải là số pixel hữu hạn > 0",
                    root.start,
                ),
            )

    raw_total = root.attrs.get(DURATION_ATTR, "").strip()
    total = _parse_duration(raw_total)
    if total is None and not has_scenes:
        # Template rỗng của kit (base.html): chưa có cảnh nên độ dài bằng 0 hợp lệ.
        try:
            empty_template = raw_total != "" and float(raw_total) == 0.0
        except ValueError:
            empty_template = False
        if empty_template:
            return
    if total is None:
        message = (
            f"<main> gốc thiếu {DURATION_ATTR}; HyperFrames lấy độ dài video từ đây"
            if not raw_total
            else f"{DURATION_ATTR}={raw_total!r} trên <main> gốc phải là số giây hữu hạn > 0"
        )
        _add(findings, seen, Finding("DURATION_ROOT", "", message, root.start))
        return
    if scene_total is None:
        return
    if abs(total - scene_total) > tolerance + 1e-9:
        _add(
            findings,
            seen,
            Finding(
                "DURATION_ROOT",
                "",
                f"{DURATION_ATTR} {total:.2f}s trên <main> gốc lệch tổng "
                f"{scene_total:.2f}s của các cảnh quá {tolerance:.2f}s",
                root.start,
            ),
        )


def check_html(
    html_text: str,
    expected_scenes: Iterable[tuple[str, float]] = (),
    *,
    tolerance: float = DEFAULT_TOLERANCE_SECONDS,
) -> list[Finding]:
    """Kiểm tra composition; trả danh sách lỗi (rỗng là đạt).

    ``expected_scenes`` là danh sách ``(scene_id, duration_s)`` lấy từ kịch bản và
    thời lượng TTS thật. Mỗi cảnh phải có ``data-scene-id``/``data-duration`` khớp
    trong dung sai ``tolerance``; ``--start``/``--d`` phải khớp timeline; tổng thời
    lượng cũng phải khớp.
    """
    findings: list[Finding] = []
    seen: set[tuple[str, str]] = set()
    if not isinstance(html_text, str) or not html_text.strip():
        return [Finding("EMPTY", "", "composition rỗng")]
    if tolerance < 0:
        raise ValueError("tolerance phải >= 0")

    scenes = extract_scenes(html_text)
    scene_at = lambda offset: _scene_for_offset(scenes, offset)  # noqa: E731

    parser = _parse(html_text)
    for name in sorted(parser.unclosed_names()):
        if name in {"script", "style"}:
            _add(
                findings,
                seen,
                Finding(
                    "UNCLOSED_TAG",
                    scene_at(html_text.rfind("<" + name)),
                    f"thẻ <{name}> không được đóng",
                ),
            )

    _check_tags(parser, scene_at=scene_at, findings=findings, seen=seen)
    _check_markup_declarations(
        html_text, parser, scene_at=scene_at, findings=findings, seen=seen
    )
    _check_code_blocks(html_text, scene_at=scene_at, findings=findings, seen=seen)

    actual: dict[str, float] = {}
    cursor = 0.0
    scene_total = 0.0
    invalid_duration = False
    for scene in scenes:
        if scene.duration is None:
            invalid_duration = True
            _add(
                findings,
                seen,
                Finding(
                    "SCENE_DURATION",
                    scene.scene_id,
                    "data-duration phải là số giây hữu hạn > 0",
                    scene.start,
                ),
            )
            continue
        scene_total += scene.duration
        if scene.scene_id in actual:
            _add(
                findings,
                seen,
                Finding(
                    "SCENE_DUPLICATE",
                    scene.scene_id,
                    "data-scene-id bị trùng",
                    scene.start,
                ),
            )
        else:
            actual[scene.scene_id] = scene.duration
        _check_scene_shell(
            scene,
            expected_start=cursor,
            tolerance=tolerance,
            findings=findings,
            seen=seen,
        )
        cursor += scene.duration

    _check_composition_root(
        parser,
        scene_total=None if invalid_duration else scene_total,
        has_scenes=bool(scenes),
        tolerance=tolerance,
        findings=findings,
        seen=seen,
    )

    expected = [(str(scene_id), float(duration)) for scene_id, duration in expected_scenes]
    for scene_id, duration in expected:
        if not math.isfinite(duration):
            continue
        if scene_id not in actual:
            _add(
                findings,
                seen,
                Finding("SCENE_MISSING", scene_id, "thiếu cảnh trong composition"),
            )
            continue
        if abs(actual[scene_id] - duration) > tolerance + 1e-9:
            _add(
                findings,
                seen,
                Finding(
                    "SCENE_DURATION",
                    scene_id,
                    f"data-duration {actual[scene_id]:.2f}s lệch thời lượng TTS "
                    f"{duration:.2f}s quá {tolerance:.2f}s",
                ),
            )
    expected_ids = {scene_id for scene_id, _ in expected}
    for scene_id in actual:
        if expected and scene_id not in expected_ids:
            _add(
                findings,
                seen,
                Finding("SCENE_UNKNOWN", scene_id, "cảnh không có trong kịch bản"),
            )

    if expected:
        expected_total = sum(duration for _, duration in expected if math.isfinite(duration))
        actual_total = sum(actual.values())
        if abs(actual_total - expected_total) > tolerance + 1e-9:
            _add(
                findings,
                seen,
                Finding(
                    "DURATION_MISMATCH",
                    "",
                    f"tổng data-duration {actual_total:.2f}s lệch tổng thời lượng TTS "
                    f"{expected_total:.2f}s quá {tolerance:.2f}s",
                ),
            )

    findings.sort(key=lambda item: (item.offset if item.offset >= 0 else 1 << 60, item.code, item.scene_id))
    return findings


def failing_scene_ids(findings: Iterable[Finding]) -> list[str]:
    """Các cảnh cần gửi lại cho LLM sửa; rỗng nghĩa là chỉ có lỗi toàn composition."""
    return sorted({finding.scene_id for finding in findings if finding.scene_id})


def findings_for_scene(findings: Iterable[Finding], scene_id: str) -> list[Finding]:
    return [finding for finding in findings if finding.scene_id == scene_id]


def has_errors(findings: Iterable[Finding]) -> bool:
    return any(True for _ in findings)
