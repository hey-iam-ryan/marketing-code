#!/usr/bin/env python3
"""Kiểm tra bố cục cảnh bằng Chrome headless và hình học thuần (T084).

``static_check`` chỉ đọc HTML/CSS; nó không biết một hộp chữ thật sự nằm ở đâu sau
khi trình duyệt xếp dòng. Module này bổ sung tầng đo hộp:

1. **Hình học thuần** (``Rect``/``Box``/``check_boxes``) chạy ở mọi nơi, không cần
   trình duyệt: hộp ra ngoài vùng an toàn, hai phần tử chồng nhau, chữ bị cắt, quá số
   dòng. Test dùng lớp này cho các trường hợp biên và cho kết quả đo của Chrome.
2. **Đo bằng Chrome headless** (``measure_document``/``check_document``): dựng tài
   liệu composition (đã có CSS kit), tắt animation, đo ``getBoundingClientRect`` của
   từng dòng chữ và từng khối, rồi trả các hộp thật. Chrome là trình duyệt dùng để
   dựng video, nên đây là phép đo đúng hệ bố cục của sản phẩm.

Vùng an toàn của Shorts (1080x1920), chốt ngày 2026-11-20:

- Google Ads "universal safe zone" cho video dọc (dùng cho Shorts): trên 288 px
  (15%), dưới 672 px (35%), trái 48 px (4,4%), phải 192 px (17,8%). Bản 672 px dưới
  là cho quảng cáo có CTA; video organic không cần chừa sâu vậy.
- TikTok In-Feed (file mẫu 720x1280): trên 240 px, dưới 660 px, trái/phải 120 px,
  cột nút phải rộng 300 px từ y=840 trở xuống; nhân 1,5 khi quy về 1080x1920 được
  360/990/180 px. Đây là tham chiếu, không phải khung dựng của kit.
- Hợp của UI organic mà Giám đốc thấy (2026-11-20): trên ~10-14%, dưới ~20-25%,
  phải ~12-15%.

Hợp đồng của kit chọn **trên 288 px, dưới 480 px, trái 96 px, phải 192 px** cho
YouTube Shorts: chừa đủ thanh trên và cột nút phải theo Google, chừa đáy 25% theo
UI organic và giữ vùng dựng còn dùng được. Khung này không phủ hết UI TikTok
in-feed (TikTok cần đáy sâu hơn); muốn bản TikTok-first phải tăng đáy theo số quy
đổi ở trên. Cột nội dung là 792 px, căn giữa trong hộp an toàn
(tâm x=492, lệch trái 48 px so với tâm khung để né cột nút phải).

Không dùng thư viện ngoài; chỉ thư viện chuẩn và Chrome có sẵn (không tải mạng).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

STAGE_WIDTH = 1080
STAGE_HEIGHT = 1920
# Hộp an toàn: [trái, trên, phải, dưới) theo pixel của khung dựng.
SAFE_LEFT = 96
SAFE_TOP = 288
SAFE_RIGHT = 192
SAFE_BOTTOM = 480
SAFE_BOX = (
    float(SAFE_LEFT),
    float(SAFE_TOP),
    float(STAGE_WIDTH - SAFE_RIGHT),
    float(STAGE_HEIGHT - SAFE_BOTTOM),
)
COLUMN_WIDTH = STAGE_WIDTH - SAFE_LEFT - SAFE_RIGHT
COLUMN_LEFT = SAFE_LEFT
COLUMN_RIGHT = STAGE_WIDTH - SAFE_RIGHT
COLUMN_CENTER = (COLUMN_LEFT + COLUMN_RIGHT) / 2
SAFE_WIDTH = COLUMN_WIDTH
SAFE_HEIGHT = STAGE_HEIGHT - SAFE_TOP - SAFE_BOTTOM

TOLERANCE_PX = 1.0
REPORT_ID = "layout-report"
DEFAULT_TIMEOUT_SECONDS = 60.0
PROBE_FILE = "layout-probe.html"
_PROBE_SCRIPT = r"""
<script>
(function () {
  "use strict";
  var TEXT_SELECTOR = [
    ".tpl-kicker", ".headline", ".tpl-support", ".tpl-caption",
    ".big-number-label", ".big-number-value", ".compare-label",
    ".compare-value", ".timeline-event", ".character-caption",
    ".map-label", ".sticker", ".news-standfirst",
    ".preset-card h1", ".preset-card p", ".preset-image .caption",
    ".card h1", ".card h2", ".card p", ".cta-lockup h1", ".cta-lockup h2",
    ".cta-lockup p"
  ].join(",");
  var BLOCK_SELECTOR = [
    ".scene-progress", ".character-narrator", ".character-stage",
    ".map-grid", ".preset-image", ".preset-image img", ".preset-clip",
    ".preset-clip video", ".preset-clip img", ".frame", ".frame img",
    ".frame video", ".compare-panel", ".cta-lockup", ".card",
    ".preset-card", ".scene-body"
  ].join(",");
  var EPS = 0.4;

  function rectOf(el) {
    var r = el.getBoundingClientRect();
    return {x: r.left, y: r.top, w: r.width, h: r.height};
  }

  function union(rects) {
    var left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
    for (var i = 0; i < rects.length; i += 1) {
      var r = rects[i];
      if (r.w <= EPS || r.h <= EPS) continue;
      left = Math.min(left, r.x);
      top = Math.min(top, r.y);
      right = Math.max(right, r.x + r.w);
      bottom = Math.max(bottom, r.y + r.h);
    }
    if (!isFinite(left)) return {x: 0, y: 0, w: 0, h: 0};
    return {x: left, y: top, w: right - left, h: bottom - top};
  }

  function textRects(el) {
    var rects = [];
    var walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, null);
    var range = document.createRange();
    var node;
    while ((node = walker.nextNode())) {
      if (!node.nodeValue || !node.nodeValue.replace(/\s+/g, " ").trim()) continue;
      range.selectNodeContents(node);
      var list = range.getClientRects();
      for (var i = 0; i < list.length; i += 1) {
        var r = list[i];
        if (r.width > EPS && r.height > EPS) {
          rects.push({x: r.left, y: r.top, w: r.width, h: r.height});
        }
      }
    }
    return rects;
  }

  function mergeLines(rects) {
    var lines = [];
    for (var i = 0; i < rects.length; i += 1) {
      var r = rects[i];
      var placed = false;
      for (var j = 0; j < lines.length; j += 1) {
        var l = lines[j];
        var overlap = Math.min(l.y + l.h, r.y + r.h) - Math.max(l.y, r.y);
        if (overlap > Math.min(l.h, r.h) * 0.45) {
          lines[j] = union([l, r]);
          placed = true;
          break;
        }
      }
      if (!placed) lines.push(r);
    }
    lines.sort(function (a, b) { return a.y - b.y || a.x - b.x; });
    return lines;
  }

  function isClipped(el, rects) {
    var cs = window.getComputedStyle(el);
    var hides = cs.overflow !== "visible" ||
      cs.overflowX !== "visible" || cs.overflowY !== "visible";
    if ((hides && (el.scrollWidth > el.clientWidth + 1 ||
                   el.scrollHeight > el.clientHeight + 1))) {
      return true;
    }
    for (var i = 0; i < rects.length; i += 1) {
      var r = rects[i];
      var parent = el.parentElement;
      while (parent && parent.tagName !== "SECTION") {
        var style = window.getComputedStyle(parent);
        if (style.overflow !== "visible" ||
            style.overflowX !== "visible" || style.overflowY !== "visible") {
          var pr = parent.getBoundingClientRect();
          var left = pr.left + parent.clientLeft;
          var top = pr.top + parent.clientTop;
          var right = left + parent.clientWidth;
          var bottom = top + parent.clientHeight;
          if (r.x < left - 1 || r.y < top - 1 ||
              r.x + r.w > right + 1 || r.y + r.h > bottom + 1) {
            return true;
          }
        }
        parent = parent.parentElement;
      }
    }
    return false;
  }

  function fitLineLimit(el) {
    var raw = window.getComputedStyle(el).getPropertyValue("--fit-lines");
    var value = parseInt(String(raw), 10);
    return isFinite(value) && value > 0 ? value : null;
  }

  function className(el) {
    if (typeof el.className === "string") return el.className.trim();
    return "";
  }

  function collectScene(scene) {
    var elements = [];
    var byEl = new Map();
    var nodes = scene.querySelectorAll(TEXT_SELECTOR + "," + BLOCK_SELECTOR);
    for (var i = 0; i < nodes.length; i += 1) {
      var el = nodes[i];
      var entry = {el: el, index: i, role: el.matches(TEXT_SELECTOR) ? "text" : "block"};
      elements.push(entry);
      byEl.set(el, entry);
    }
    var ancestors = new Map();
    for (var j = 0; j < elements.length; j += 1) {
      var chain = [];
      var parent = elements[j].el.parentElement;
      while (parent) {
        if (byEl.has(parent)) chain.push(byEl.get(parent).index);
        parent = parent.parentElement;
      }
      ancestors.set(elements[j].index, chain);
    }

    var boxes = [];
    for (var k = 0; k < elements.length; k += 1) {
      var item = elements[k];
      var el = item.el;
      var label = el.tagName.toLowerCase();
      if (className(el)) label += "." + className(el).split(/\s+/).join(".");
      var rawTextRects = item.role === "text" ? textRects(el) : [];
      var lineRects = mergeLines(rawTextRects);
      if (item.role === "text" && lineRects.length) {
        boxes.push({
          scene: scene.getAttribute("data-scene-id") || "",
          label: label,
          role: "text",
          element: item.index,
          rect: rectOf(el),
          ancestors: ancestors.get(item.index),
          clipped: isClipped(el, lineRects),
          lines: lineRects.length,
          max_lines: fitLineLimit(el)
        });
        for (var m = 0; m < lineRects.length; m += 1) {
          boxes.push({
            scene: scene.getAttribute("data-scene-id") || "",
            label: label + " line " + (m + 1),
            role: "text-line",
            element: item.index,
            rect: lineRects[m],
            ancestors: ancestors.get(item.index),
            clipped: false,
            lines: 1
          });
        }
        continue;
      }
      var box = rectOf(el);
      if (box.w <= EPS || box.h <= EPS) {
        if (el.tagName !== "IMG" && el.tagName !== "VIDEO") continue;
      }
      boxes.push({
        scene: scene.getAttribute("data-scene-id") || "",
        label: label,
        role: "block",
        element: item.index,
        rect: box,
        ancestors: ancestors.get(item.index),
        clipped: false,
        lines: 0
      });
    }
    return boxes;
  }

  function report() {
    var boxes = [];
    var scenes = document.querySelectorAll("section[data-scene-id]");
    for (var i = 0; i < scenes.length; i += 1) {
      boxes = boxes.concat(collectScene(scenes[i]));
    }
    var pre = document.createElement("pre");
    pre.id = "layout-report";
    pre.textContent = JSON.stringify({boxes: boxes, viewport: {width: window.innerWidth, height: window.innerHeight}});
    document.body.appendChild(pre);
  }

  var reported = false;
  function reportOnce() {
    if (reported) return;
    reported = true;
    try {
      report();
    } catch (error) {
      var pre = document.createElement("pre");
      pre.id = "layout-report";
      pre.textContent = JSON.stringify({error: String(error && error.stack || error), boxes: []});
      document.body.appendChild(pre);
    }
  }
  function reportAfterFonts() {
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(reportOnce, reportOnce);
    } else {
      reportOnce();
    }
  }
  setTimeout(reportAfterFonts, 120);
})();
</script>
"""


class LayoutCheckError(Exception):
    """Không chạy được phép đo bố cục."""


@dataclass(frozen=True)
class Rect:
    left: float
    top: float
    right: float
    bottom: float

    @classmethod
    def from_values(cls, x: float, y: float, w: float, h: float) -> "Rect":
        return cls(float(x), float(y), float(x) + float(w), float(y) + float(h))

    @classmethod
    def from_sequence(cls, values: Sequence[float]) -> "Rect":
        left, top, right, bottom = (float(item) for item in values)
        return cls(left, top, right, bottom)

    @property
    def width(self) -> float:
        return max(0.0, self.right - self.left)

    @property
    def height(self) -> float:
        return max(0.0, self.bottom - self.top)

    def inside(self, other: "Rect", tolerance: float = 0.0) -> bool:
        return (
            self.left >= other.left - tolerance
            and self.top >= other.top - tolerance
            and self.right <= other.right + tolerance
            and self.bottom <= other.bottom + tolerance
        )

    def intersection_area(self, other: "Rect") -> float:
        width = min(self.right, other.right) - max(self.left, other.left)
        height = min(self.bottom, other.bottom) - max(self.top, other.top)
        return max(0.0, width) * max(0.0, height)

    def as_list(self) -> list[float]:
        return [round(self.left, 2), round(self.top, 2), round(self.right, 2), round(self.bottom, 2)]


@dataclass(frozen=True)
class Box:
    label: str
    rect: Rect
    scene_id: str = ""
    role: str = "block"
    element: int = -1
    ancestors: tuple[int, ...] = ()
    clipped: bool = False
    lines: int = 0
    max_lines: int | None = None

    @property
    def code_label(self) -> str:
        return self.label or self.role


@dataclass(frozen=True)
class Finding:
    code: str
    scene_id: str
    label: str
    message: str
    rect: Rect | None = None

    def as_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "code": self.code,
            "scene_id": self.scene_id,
            "label": self.label,
            "message": self.message,
        }
        if self.rect is not None:
            data["rect"] = self.rect.as_list()
        return data

    def __str__(self) -> str:
        place = f" [{self.scene_id}]" if self.scene_id else ""
        return f"{self.code}{place} {self.label}: {self.message}"


def _is_ancestor_related(first: Box, second: Box) -> bool:
    if first.element >= 0 and first.element in second.ancestors:
        return True
    if second.element >= 0 and second.element in first.ancestors:
        return True
    return False


def check_boxes(
    boxes: Iterable[Box],
    *,
    safe: Rect = Rect.from_sequence(SAFE_BOX),
    tolerance: float = TOLERANCE_PX,
    overlap_min_area: float = 4.0,
) -> list[Finding]:
    """Trả lỗi bố cục của các hộp đã đo; rỗng nghĩa là đạt."""
    items = list(boxes)
    findings: list[Finding] = []
    seen: set[tuple[str, str, str]] = set()

    def add(code: str, box: Box, message: str) -> None:
        key = (code, box.scene_id, box.label)
        if key in seen:
            return
        seen.add(key)
        findings.append(Finding(code, box.scene_id, box.label, message, box.rect))

    for box in items:
        rect = box.rect
        if rect.width <= 0.4 and rect.height <= 0.4:
            continue
        if not rect.inside(safe, tolerance):
            sides = []
            if rect.left < safe.left - tolerance:
                sides.append(f"trái {rect.left:.1f} < {safe.left:.1f}")
            if rect.top < safe.top - tolerance:
                sides.append(f"trên {rect.top:.1f} < {safe.top:.1f}")
            if rect.right > safe.right + tolerance:
                sides.append(f"phải {rect.right:.1f} > {safe.right:.1f}")
            if rect.bottom > safe.bottom + tolerance:
                sides.append(f"dưới {rect.bottom:.1f} > {safe.bottom:.1f}")
            add(
                "OUTSIDE_SAFE_AREA",
                box,
                "hộp ra ngoài vùng an toàn của Shorts (" + ", ".join(sides) + ")",
            )
        if box.clipped:
            add(
                "CLIPPED_TEXT" if box.role in {"text", "text-line"} else "CLIPPED_BOX",
                box,
                "nội dung bị cắt bởi hộp hoặc tổ tiên có overflow không phải visible",
            )
        if box.max_lines is not None and box.lines > box.max_lines:
            add(
                "TOO_MANY_LINES",
                box,
                f"{box.lines} dòng, tối đa {box.max_lines}",
            )

    for index, first in enumerate(items):
        if first.role == "text-line" or first.element < 0:
            continue
        for second in items[index + 1 :]:
            if second.role == "text-line" or second.element < 0:
                continue
            if first.scene_id != second.scene_id:
                continue
            if _is_ancestor_related(first, second):
                continue
            area = first.rect.intersection_area(second.rect)
            if area <= overlap_min_area:
                continue
            key = ("OVERLAP", first.scene_id, "|".join(sorted((first.label, second.label))))
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                Finding(
                    "OVERLAP",
                    first.scene_id,
                    f"{first.label} + {second.label}",
                    f"hai phần tử chồng nhau {area:.0f}px²",
                    first.rect,
                )
            )

    findings.sort(key=lambda item: (item.scene_id, item.code, item.label))
    return findings


def _data_uri_svg(width: int, height: int, color: str = "#334155") -> str:
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}"><rect width="100%" height="100%" fill="{color}"/></svg>'
    )
    return "data:image/svg+xml;charset=utf-8," + svg.replace("#", "%23").replace('"', "%22")


_IMAGE_PLACEHOLDER = _data_uri_svg(900, 1400)
_CLIP_PLACEHOLDER = _data_uri_svg(1080, 1920)
_ART_PLACEHOLDER = _data_uri_svg(440, 620)
_LINK_RE = re.compile(
    r'<link\b[^>]*rel="stylesheet"[^>]*href="([^"]+)"[^>]*>', re.IGNORECASE
)
_SCRIPT_RE = re.compile(r"<script\b[^>]*>.*?</script>", re.IGNORECASE | re.DOTALL)
_VIDEO_RE = re.compile(r"<video\b([^>]*)></video>", re.IGNORECASE | re.DOTALL)
_IMAGE_SRC_RE = re.compile(
    r'(<img\b[^>]*\bsrc=")(assets/[^"]+)(")', re.IGNORECASE
)
_ART_SRC_RE = re.compile(
    r'(<img\b[^>]*\bsrc=")(kit/characters/[^"]+)(")', re.IGNORECASE
)
_VIDEO_SRC_RE = re.compile(
    r'(<img\b[^>]*\bsrc=")(assets/[^"]+\.(?:mp4|webm|mov))(")', re.IGNORECASE
)


def prepare_probe(html_text: str, kit_dir: str | Path) -> str:
    """Tài liệu tự chứa để Chrome đo: CSS kit inline, tắt animation, asset thay thế."""
    root = Path(kit_dir).resolve()
    styles: list[str] = []

    def replace_link(match: re.Match[str]) -> str:
        href = match.group(1).split("?", 1)[0]
        relative = href[len("kit/") :] if href.startswith("kit/") else href
        path = root / relative
        try:
            styles.append(path.read_text(encoding="utf-8"))
        except OSError:
            return ""
        return ""

    document = _LINK_RE.sub(replace_link, html_text)
    document = _SCRIPT_RE.sub("", document)
    document = _VIDEO_RE.sub(
        lambda match: f'<img class="probe-clip" src="{_CLIP_PLACEHOLDER}" alt="">',
        document,
    )
    document = _ART_SRC_RE.sub(lambda match: match.group(1) + _ART_PLACEHOLDER + match.group(3), document)
    document = _IMAGE_SRC_RE.sub(lambda match: match.group(1) + _IMAGE_PLACEHOLDER + match.group(3), document)
    base = f'<base href="{root.as_uri().rstrip("/")}/">'
    head = re.search(r"<head\b[^>]*>", document, re.IGNORECASE)
    if head is None:
        document = base + document
    else:
        document = document[: head.end()] + base + document[head.end() :]
    inline = "\n".join(styles)
    reset = (
        "<style id=\"layout-probe-reset\">"
        "html,body{margin:0!important;padding:0!important;"
        "width:1080px!important;height:1920px!important;overflow:hidden!important;}"
        "*,*::before,*::after{animation:none!important;transition:none!important;}"
        ".scene{opacity:1!important}.word-reveal{opacity:1!important}"
        "</style>"
    )
    inject = f"<style id=\"layout-probe-kit\">\n{inline}\n</style>{reset}"
    if "</head>" in document:
        document = document.replace("</head>", inject + "</head>", 1)
    else:
        document = inject + document
    if "</body>" in document:
        document = document.replace("</body>", _PROBE_SCRIPT + "</body>", 1)
    else:
        document += _PROBE_SCRIPT
    return document


def find_chrome() -> str | None:
    """Đường dẫn Chrome/Chromium/headless shell có sẵn, hoặc ``None``."""
    candidates: list[str] = []
    for env_name in (
        "VIDEO_FACTORY_CHROME",
        "CHROME_PATH",
        "CHROME_BIN",
        "GOOGLE_CHROME_BIN",
    ):
        value = os.environ.get(env_name)
        if value:
            candidates.append(value)
    candidates.extend(
        [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            "/opt/google/chrome/chrome",
        ]
    )
    cache_root = os.environ.get("HYPERFRAMES_CACHE_DIR") or "/opt/video-factory/browser-cache"
    for pattern in (
        "chrome-headless-shell/linux-*/chrome-headless-shell",
        "chrome/linux-*/chrome-linux64/chrome",
        "**/chrome-headless-shell",
    ):
        candidates.extend(sorted(str(path) for path in Path(cache_root).glob(pattern)))
    for candidate in candidates:
        path = Path(candidate)
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def _chrome_command(chrome: str, html_path: Path, profile_dir: Path) -> list[str]:
    name = Path(chrome).name.casefold()
    command = [chrome, "--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage",
               "--allow-file-access-from-files", "--hide-scrollbars",
               "--window-size=1080,2000", "--virtual-time-budget=4000",
               f"--user-data-dir={profile_dir}", "--dump-dom"]
    if "headless" not in name:
        command.insert(1, "--headless=new")
    command.append(html_path.resolve().as_uri())
    return command


def measure_document(
    html_text: str,
    kit_dir: str | Path,
    *,
    chrome: str | None = None,
    workdir: str | Path | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> list[Box]:
    """Đo mọi hộp của composition bằng Chrome headless; trả danh sách ``Box``."""
    chrome_path = chrome or find_chrome()
    if not chrome_path:
        raise LayoutCheckError(
            "không tìm thấy Chrome/Chromium để đo bố cục; đặt VIDEO_FACTORY_CHROME"
        )
    probe = prepare_probe(html_text, kit_dir)
    if workdir is not None:
        directory = Path(workdir)
        directory.mkdir(parents=True, exist_ok=True)
        temporary = None
    else:
        temporary = tempfile.TemporaryDirectory(prefix="layout-probe-")
        directory = Path(temporary.name)
    try:
        path = directory / PROBE_FILE
        path.write_text(probe, encoding="utf-8")
        profile_dir = directory / "profile"
        try:
            completed = subprocess.run(
                _chrome_command(chrome_path, path, profile_dir),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except OSError as exc:
            raise LayoutCheckError(f"không chạy được Chrome: {exc}") from None
        except subprocess.TimeoutExpired:
            raise LayoutCheckError(f"Chrome quá {timeout:.0f} giây khi đo bố cục") from None
        report = _extract_report(completed.stdout)
        if report is None:
            detail = (completed.stderr or completed.stdout).strip().splitlines()
            raise LayoutCheckError(
                "Chrome không trả báo cáo bố cục"
                + (": " + detail[-1][:300] if detail else "")
            )
        return _boxes_from_report(report)
    finally:
        if temporary is not None:
            temporary.cleanup()


def _extract_report(output: str) -> dict | None:
    match = re.search(
        rf'<pre id="{REPORT_ID}">(.*?)</pre>', output, re.DOTALL
    )
    if match is None:
        return None
    text = match.group(1)
    text = (
        text.replace("&quot;", '"')
        .replace("&#x27;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&amp;", "&")
    )
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _boxes_from_report(report: dict) -> list[Box]:
    boxes: list[Box] = []
    for item in report.get("boxes") or ():
        if not isinstance(item, dict):
            continue
        rect = item.get("rect") or {}
        try:
            box_rect = Rect.from_values(
                float(rect.get("x", 0)),
                float(rect.get("y", 0)),
                float(rect.get("w", 0)),
                float(rect.get("h", 0)),
            )
        except (TypeError, ValueError):
            continue
        boxes.append(
            Box(
                label=str(item.get("label") or ""),
                rect=box_rect,
                scene_id=str(item.get("scene") or ""),
                role=str(item.get("role") or "block"),
                element=int(item.get("element", -1) or -1),
                ancestors=tuple(
                    int(value)
                    for value in item.get("ancestors") or ()
                    if isinstance(value, int)
                ),
                clipped=bool(item.get("clipped")),
                lines=int(item.get("lines", 0) or 0),
                max_lines=(
                    int(item["max_lines"])
                    if isinstance(item.get("max_lines"), int)
                    else None
                ),
            )
        )
    return boxes


def check_document(
    html_text: str,
    kit_dir: str | Path,
    *,
    chrome: str | None = None,
    workdir: str | Path | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> list[Finding]:
    """Đo tài liệu rồi trả lỗi bố cục (rỗng là đạt)."""
    return check_boxes(
        measure_document(
            html_text,
            kit_dir,
            chrome=chrome,
            workdir=workdir,
            timeout=timeout,
        )
    )


# ---------------------------------------------------------------------------
# CLI: dựng 30 biến thể với chữ tiếng Việt dài rồi đo.
# ---------------------------------------------------------------------------


def _long_samples() -> dict[str, object]:
    text = {
        "kicker": "HỒ SƠ ĐẦU TIÊN CỦA THÀNH PHỐ",
        "label": "HỒ SƠ ĐẦU TIÊN CỦA THÀNH PHỐ",
        "value": "1.200.000",
        "support": "Một câu hỗ trợ đủ dài để kiểm tra xuống dòng trong vùng an toàn của khung dọc.",
        "caption": "Thành phố bán cầu thang công cộng cho một người mua bí ẩn nhiều năm trước.",
        "standfirst": "Hồ sơ cho thấy giao dịch diễn ra nhiều năm trước và không ai trong thành phố để ý tới.",
        "left_label": "NĂM 1998",
        "left_value": "Bán một lần cho cả thành phố",
        "right_label": "NĂM 2026",
        "right_value": "Trả tiền thuê chỗ mỗi năm",
        "headline": "Trước khi có kết cục thì thành phố đã bán nó",
    }
    lists = {
        "lines": [
            "Thành phố đã bán cầu thang công cộng",
            "cho một người mua không ai biết",
            "trong nhiều năm liền không ai để ý",
        ],
        "events": [
            "1998 — hồ sơ đầu tiên được mở tại văn phòng",
            "2005 — thành phố bán cầu thang cho người lạ",
            "2012 — người mua đòi tiền thuê chỗ đặt",
            "2026 — vụ việc mới có kết cục rõ ràng",
        ],
    }
    return {"text": text, "lists": lists}


_MAX_FILLER = (
    "Thành phố bán cầu thang công cộng cho một người mua bí ẩn trong nhiều "
    "năm liền không ai để ý tới. "
)


def build_variant_document(
    scene_templates, *, maximum: bool = False
) -> tuple[str, list[tuple[str, float]]]:
    """Dựng một tài liệu gồm 30 biến thể với chữ dài để đo.

    ``maximum=True`` dùng chữ dài tới đúng ``max_chars``/``max_items`` của danh mục,
    tức trường hợp xấu nhất mà kế hoạch JSON hợp lệ có thể gửi.
    """
    samples = _long_samples()
    sections: list[str] = []
    expected: list[tuple[str, float]] = []
    cursor = 0.0
    templates = scene_templates.catalog()["templates"]
    for name, item in templates.items():
        for variant in item["variants"]:
            scene_id = f"s{len(expected) + 1}"
            slots: dict[str, object] = {}
            for slot_name, spec in item["slots"].items():
                kind = spec["type"]
                if kind == "text":
                    if maximum:
                        slots[slot_name] = (_MAX_FILLER * 3)[: int(spec["max_chars"])].strip()
                    else:
                        slots[slot_name] = str(samples["text"][slot_name])[: int(spec["max_chars"])]
                elif kind == "text_list":
                    if maximum:
                        lines = [
                            (_MAX_FILLER * 2)[: int(spec["max_chars"])].strip()
                            for _ in range(int(spec["max_items"]))
                        ]
                    else:
                        lines = [
                            str(line)[: int(spec["max_chars"])]
                            for line in samples["lists"][slot_name][: int(spec["max_items"])]
                        ]
                    slots[slot_name] = lines
                elif kind == "emphasis":
                    slots[slot_name] = ["cầu thang"]
                elif kind == "asset":
                    slots[slot_name] = (
                        "assets/probe-clip.mp4"
                        if spec.get("media") == "clip"
                        else "assets/probe-image.jpg"
                    )
            sections.append(
                scene_templates.render_scene(
                    {
                        "id": scene_id,
                        "template": name,
                        "variant": variant,
                        "slots": slots,
                    },
                    scene_id=scene_id,
                    start_s=cursor,
                    duration_s=4.0,
                    assets=["assets/probe-clip.mp4", "assets/probe-image.jpg"],
                )
            )
            expected.append((scene_id, 4.0))
            cursor += 4.0
    return scene_templates.build_document(sections, cursor), expected


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Đo bố cục 30 biến thể cảnh của kit")
    parser.add_argument(
        "--video-factory",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="thư mục services/video-factory",
    )
    parser.add_argument("--chrome", default=None, help="đường dẫn Chrome/Chromium")
    parser.add_argument(
        "--workdir", type=Path, default=None, help="thư mục tạm (mặc định thư mục hệ thống)"
    )
    parser.add_argument("--json", action="store_true", help="in kết quả dạng JSON")
    args = parser.parse_args(argv)

    root = args.video_factory.resolve()
    sys.path.insert(0, str(root))
    try:
        import scene_templates  # type: ignore
    except ImportError as exc:
        print(f"không nạp được scene_templates: {exc}", file=sys.stderr)
        return 2
    document, _expected = build_variant_document(scene_templates)
    try:
        findings = check_document(
            document,
            root / "kit",
            chrome=args.chrome,
            workdir=args.workdir,
        )
    except LayoutCheckError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([item.as_dict() for item in findings], ensure_ascii=False, indent=2))
    elif findings:
        for finding in findings:
            print(str(finding))
    else:
        print("layout ok: 30 biến thể nằm trong vùng an toàn, không chồng/cắt")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
