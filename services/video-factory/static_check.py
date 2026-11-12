#!/usr/bin/env python3
"""Kiểm tra tĩnh composition HTML trước khi dựng bằng HyperFrames.

Composition do LLM vai trò ``motion`` viết. Container dựng không có mạng, nên mọi
tài nguyên bên ngoài (URL, font, script, stylesheet, ``fetch``...) phải bị chặn **trước
khi** gọi renderer. Mỗi phát hiện gắn với một cảnh (``data-scene-id``) để bước sửa chỉ
gửi lại đúng đoạn HTML của cảnh lỗi.

Quy ước composition:

- Mỗi cảnh là một phần tử có ``data-scene-id="<id>"`` và ``data-duration="<giây>"``.
- Tổng ``data-duration`` phải khớp tổng thời lượng TTS trong dung sai cho phép.
- Đường dẫn được phép: ``assets/...`` (file trong gói), ``kit/...`` tương đối và
  ``/opt/video-factory/kit/...``, ``/opt/video-factory/fonts/...`` (có sẵn trong image),
  ``data:`` URI và neo ``#...``. Mọi đường dẫn khác bị từ chối.

Chỉ dùng thư viện chuẩn. Không đọc mạng, không đọc bí mật.
"""
from __future__ import annotations

import html
import html.parser
import re
from dataclasses import dataclass
from typing import Iterable, Sequence

DEFAULT_TOLERANCE_SECONDS = 0.2
SCENE_ATTR = "data-scene-id"
DURATION_ATTR = "data-duration"

TRUSTED_ABSOLUTE_PREFIXES = (
    "/opt/video-factory/kit/",
    "/opt/video-factory/fonts/",
)
TRUSTED_RELATIVE_PREFIXES = ("assets/", "kit/", "fonts/")
REF_ATTRS = frozenset({"src", "href", "poster", "data-src"})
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
FORBIDDEN_TAGS = frozenset({"iframe", "object", "embed", "base", "applet"})
STYLESHEET_ATTRS = frozenset({"stylesheet"})

_URL_RE = re.compile(r"https?://", re.IGNORECASE)
_PROTOCOL_RELATIVE_RE = re.compile(r"(?<!:)//[A-Za-z0-9]")
_CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)([^'\")]*?)\1\s*\)", re.IGNORECASE)
_CSS_IMPORT_RE = re.compile(r"@import\b", re.IGNORECASE)
_EXTERNAL_FONT_RE = re.compile(
    r"fonts\.(?:googleapis|gstatic)\.com|use\.typekit\.net|fonts\.cdnfonts\.com",
    re.IGNORECASE,
)
_CODE_BLOCK_RE = re.compile(
    r"<(script|style)\b[^>]*>(.*?)</\1\s*>", re.IGNORECASE | re.DOTALL
)
_NETWORK_PATTERNS = (
    ("NETWORK_FETCH", re.compile(r"\bfetch\s*\(", re.IGNORECASE)),
    ("NETWORK_XHR", re.compile(r"\bXMLHttpRequest\b", re.IGNORECASE)),
    ("NETWORK_WEBSOCKET", re.compile(r"\bWebSocket\b", re.IGNORECASE)),
    ("NETWORK_EVENTSOURCE", re.compile(r"\bEventSource\b", re.IGNORECASE)),
    ("NETWORK_SENDBEACON", re.compile(r"\bnavigator\s*\.\s*sendBeacon\b|\bsendBeacon\s*\(", re.IGNORECASE)),
    ("DYNAMIC_IMPORT", re.compile(r"\bimport\s*\(", re.IGNORECASE)),
)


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


class _Parser(html.parser.HTMLParser):
    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=False)
        self.text = text
        self._line_starts = [0]
        for line in text.splitlines(keepends=True):
            self._line_starts.append(self._line_starts[-1] + len(line))
        self.tags: list[_Tag] = []
        self._stack: list[_Tag] = []

    def _offset(self) -> int:
        line, column = self.getpos()
        if line - 1 < len(self._line_starts):
            return self._line_starts[line - 1] + column
        return len(self.text)

    def _start(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        item = _Tag(tag.casefold(), {key.casefold(): value or "" for key, value in attrs}, self._offset())
        self.tags.append(item)
        if tag.casefold() not in VOID_TAGS:
            self._stack.append(item)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        item = _Tag(tag.casefold(), {key.casefold(): value or "" for key, value in attrs}, self._offset())
        self.tags.append(item)
        item.end = self.text.find(">", item.start)
        if item.end == -1:
            item.end = len(self.text)
        else:
            item.end += 1

    def handle_endtag(self, tag: str) -> None:
        name = tag.casefold()
        for index in range(len(self._stack) - 1, -1, -1):
            item = self._stack[index]
            if item.name == name:
                close_start = self._offset()
                close_end = self.text.find(">", close_start)
                item.end = len(self.text) if close_end == -1 else close_end + 1
                del self._stack[index:]
                return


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
    if value <= 0:
        return None
    return value


def extract_scenes(html_text: str) -> list[SceneRange]:
    """Trả các cảnh theo thứ tự xuất hiện, kèm vùng byte để sửa từng cảnh."""
    parser = _parse(html_text)
    found: list[SceneRange] = []
    seen: set[str] = set()
    for tag in parser.tags:
        scene_id = tag.attrs.get(SCENE_ATTR, "").strip()
        if not scene_id or scene_id in seen:
            continue
        seen.add(scene_id)
        end = tag.end if tag.end >= 0 else len(html_text)
        found.append(
            SceneRange(
                scene_id=scene_id,
                duration=_parse_duration(tag.attrs.get(DURATION_ATTR, "")),
                start=tag.start,
                end=end,
                fragment=html_text[tag.start:end],
            )
        )
    return found


def _allowed_ref(raw: str) -> bool:
    """Đường dẫn chỉ được trỏ vào kit/image hoặc tài nguyên trong gói."""
    value = html.unescape(raw.strip())
    if not value:
        return True
    if value.startswith("#") or value.startswith("data:"):
        return True
    if value.startswith("//"):
        return False
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", value):
        return False
    if value.startswith("/"):
        return value.startswith(TRUSTED_ABSOLUTE_PREFIXES)
    while value.startswith("./"):
        value = value[2:]
    parts = value.split("/")
    if any(part == ".." for part in parts):
        return False
    return value.startswith(TRUSTED_RELATIVE_PREFIXES)


def _is_kit_ref(raw: str) -> bool:
    value = html.unescape(raw.strip())
    if value.startswith("./"):
        value = value[2:]
    return value.startswith("kit/") or value.startswith("/opt/video-factory/kit/")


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


def check_html(
    html_text: str,
    expected_scenes: Iterable[tuple[str, float]] = (),
    *,
    tolerance: float = DEFAULT_TOLERANCE_SECONDS,
) -> list[Finding]:
    """Kiểm tra composition; trả danh sách lỗi (rỗng là đạt).

    ``expected_scenes`` là danh sách ``(scene_id, duration_s)`` lấy từ kịch bản và
    thời lượng TTS thật. Mỗi cảnh phải có ``data-scene-id``/``data-duration`` khớp
    trong dung sai ``tolerance``; tổng thời lượng cũng phải khớp.
    """
    findings: list[Finding] = []
    seen: set[tuple[str, str]] = set()
    if not isinstance(html_text, str) or not html_text.strip():
        return [Finding("EMPTY", "", "composition rỗng")]

    scenes = extract_scenes(html_text)
    scene_at = lambda offset: _scene_for_offset(scenes, offset)  # noqa: E731

    # Mã chạy được chỉ nằm trong <script>/<style> và thuộc tính sự kiện; chữ hiển thị
    # (lời kể) là dữ liệu nên không bị coi là lệnh gọi mạng.
    parser_for_code = _parse(html_text)
    code_ranges = [
        (match.start(2), match.end(2))
        for match in _CODE_BLOCK_RE.finditer(html_text)
    ]
    for tag in parser_for_code.tags:
        for attr, value in tag.attrs.items():
            if attr.startswith("on") and value:
                start = tag.start + html_text[tag.start :].find(value)
                if start >= tag.start:
                    code_ranges.append((start, start + len(value)))
    for code, pattern in _NETWORK_PATTERNS:
        for range_start, range_end in code_ranges:
            for match in pattern.finditer(html_text[range_start:range_end]):
                offset = range_start + match.start()
                _add(
                    findings,
                    seen,
                    Finding(code, scene_at(offset), f"composition không được dùng {pattern.pattern!r}"),
                )
    for range_start, range_end in code_ranges:
        for match in _URL_RE.finditer(html_text[range_start:range_end]):
            _add(
                findings,
                seen,
                Finding(
                    "EXTERNAL_URL",
                    scene_at(range_start + match.start()),
                    "không được dùng URL http(s) trong mã composition",
                ),
            )
        for match in _PROTOCOL_RELATIVE_RE.finditer(html_text[range_start:range_end]):
            _add(
                findings,
                seen,
                Finding(
                    "PROTOCOL_RELATIVE",
                    scene_at(range_start + match.start()),
                    "không được dùng URL dạng //host (protocol-relative)",
                ),
            )

    for match in _CSS_IMPORT_RE.finditer(html_text):
        _add(
            findings,
            seen,
            Finding("CSS_IMPORT", scene_at(match.start()), "không được dùng @import"),
        )

    for match in _EXTERNAL_FONT_RE.finditer(html_text):
        _add(
            findings,
            seen,
            Finding("EXTERNAL_FONT", scene_at(match.start()), "không được dùng font từ dịch vụ ngoài"),
        )

    parser = _parse(html_text)
    for tag in parser.tags:
        scene_id = scene_at(tag.start)
        if tag.name in FORBIDDEN_TAGS:
            _add(
                findings,
                seen,
                Finding("FORBIDDEN_TAG", scene_id, f"không được dùng thẻ <{tag.name}>"),
            )
            continue
        rel = tag.attrs.get("rel", "").casefold().split()
        if tag.name == "link" and STYLESHEET_ATTRS.intersection(rel):
            href = tag.attrs.get("href", "")
            if not _is_kit_ref(href):
                _add(
                    findings,
                    seen,
                    Finding(
                        "EXTERNAL_STYLESHEET",
                        scene_id,
                        f"stylesheet phải nằm trong kit: {href!r}",
                    ),
                )
        if tag.name == "script" and "src" in tag.attrs:
            src = tag.attrs.get("src", "")
            if not _is_kit_ref(src):
                _add(
                    findings,
                    seen,
                    Finding("EXTERNAL_SCRIPT", scene_id, f"script phải nằm trong kit: {src!r}"),
                )
        attrs_to_check = [attr for attr in REF_ATTRS if attr in tag.attrs]
        if "srcset" in tag.attrs:
            attrs_to_check += [
                candidate.strip().split()[0]
                for candidate in tag.attrs["srcset"].split(",")
                if candidate.strip()
            ]
        for attr in attrs_to_check:
            value = tag.attrs[attr] if attr in tag.attrs else attr
            if tag.name == "script" and attr == "src":
                continue
            if not _allowed_ref(value):
                lowered = html.unescape(value.strip()).casefold()
                code = "EXTERNAL_URL" if lowered.startswith(("http://", "https://")) else (
                    "PROTOCOL_RELATIVE" if lowered.startswith("//") else "EXTERNAL_REF"
                )
                _add(
                    findings,
                    seen,
                    Finding(
                        code,
                        scene_id,
                        f"{attr}={value!r} trỏ ra ngoài kit và tài nguyên của gói",
                    ),
                )

    for match in _CSS_URL_RE.finditer(html_text):
        value = match.group(2).strip()
        if not _allowed_ref(value):
            lowered = html.unescape(value).casefold()
            code = "EXTERNAL_URL" if lowered.startswith(("http://", "https://")) else (
                "PROTOCOL_RELATIVE" if lowered.startswith("//") else "EXTERNAL_REF"
            )
            _add(
                findings,
                seen,
                Finding(
                    code,
                    scene_at(match.start()),
                    f"url({value!r}) trỏ ra ngoài kit và tài nguyên của gói",
                ),
            )

    actual: dict[str, float] = {}
    for scene in scenes:
        if scene.duration is None:
            _add(
                findings,
                seen,
                Finding("SCENE_DURATION", scene.scene_id, "data-duration phải là số giây > 0"),
            )
            continue
        if scene.scene_id in actual:
            _add(
                findings,
                seen,
                Finding("SCENE_DUPLICATE", scene.scene_id, "data-scene-id bị trùng"),
            )
            continue
        actual[scene.scene_id] = scene.duration

    expected = [(str(scene_id), float(duration)) for scene_id, duration in expected_scenes]
    expected_map = dict(expected)
    for scene_id, duration in expected:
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
    for scene_id in actual:
        if expected and scene_id not in expected_map:
            _add(
                findings,
                seen,
                Finding("SCENE_UNKNOWN", scene_id, "cảnh không có trong kịch bản"),
            )

    if expected:
        expected_total = sum(duration for _, duration in expected)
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
