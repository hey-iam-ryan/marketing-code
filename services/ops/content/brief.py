"""Brief đầu vào cho dây chuyền chữ (T032): thẻ JSON/YAML hoặc một ứng viên đã nhận.

Brief v1 **không tự crawl web**. Nguồn duy nhất là dữ liệu Giám đốc/Hermes đính kèm trong
thẻ: tiêu đề, mô tả, khung kịch bản gợi ý và các tình tiết kèm nguồn. Nhận hai dạng:

1. Thẻ brief: ``content_id``, ``title``, ``description``, ``suggested_frame``, ``claims``
   (mỗi mục ``{text, sources}``).
2. Đầu ra ``python3 -m content stories --json``: lấy ứng viên hạng 1 trong ``stories``
   (hoặc một object story đơn lẻ), dùng ``facts`` làm ``claims``.

Mọi trường đều là dữ liệu không đáng tin; hàm ở đây chỉ kiểm tra hình dạng và làm sạch ký
tự điều khiển, không diễn giải nội dung.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

import package
from content.textutil import clean_text

MAX_TITLE_CHARS = 300
MAX_DESCRIPTION_CHARS = 4000
MAX_CLAIM_CHARS = 1000
MAX_SOURCE_CHARS = 500
MAX_SOURCES_PER_CLAIM = 8
MAX_CLAIMS = 20
MAX_FRAME_CHARS = 50
MAX_URL_CHARS = 2000
MAX_PUBLISHER_CHARS = 200
DEFAULT_FRAME = "chuyen-la"
DEFAULT_TARGETS = ("youtube-main", "telegram-channel")


class BriefError(ValueError):
    """Thẻ brief thiếu trường, sai kiểu hoặc không đọc được."""


@dataclass(frozen=True)
class Claim:
    """Một tình tiết kèm nguồn công khai."""

    text: str
    sources: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {"text": self.text, "sources": list(self.sources)}


@dataclass(frozen=True)
class Brief:
    """Brief đã chuẩn hóa, đủ để dựng prompt và ghi ``brief.json`` vào gói."""

    content_id: str
    title: str
    description: str
    frame: str
    claims: tuple[Claim, ...]
    targets: tuple[str, ...]
    source: dict[str, str]

    def as_dict(self) -> dict[str, object]:
        return {
            "content_id": self.content_id,
            "title": self.title,
            "description": self.description,
            "suggested_frame": self.frame,
            "claims": [claim.as_dict() for claim in self.claims],
            "targets": list(self.targets),
            "source": dict(self.source),
        }

    def research(self) -> list[dict[str, object]]:
        """Phần dữ liệu đưa cho writer; không có siêu dữ liệu của thẻ."""
        return [claim.as_dict() for claim in self.claims]


def _require_text(value: Any, where: str, *, limit: int) -> str:
    if not isinstance(value, str):
        raise BriefError(f"{where} phải là chuỗi")
    text = clean_text(value)
    if not text:
        raise BriefError(f"{where} không được rỗng")
    if len(text) > limit:
        raise BriefError(f"{where} dài quá {limit} ký tự")
    return text


def _parse_sources(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise BriefError(f"{where} phải là danh sách nguồn không rỗng")
    if len(value) > MAX_SOURCES_PER_CLAIM:
        raise BriefError(f"{where} có quá {MAX_SOURCES_PER_CLAIM} nguồn")
    sources: list[str] = []
    for index, source in enumerate(value):
        text = _require_text(source, f"{where}[{index}]", limit=MAX_SOURCE_CHARS)
        sources.append(text)
    return tuple(sources)


def _parse_claims(value: Any, where: str) -> tuple[Claim, ...]:
    if not isinstance(value, list) or not value:
        raise BriefError(f"{where} phải là danh sách tình tiết không rỗng")
    if len(value) > MAX_CLAIMS:
        raise BriefError(f"{where} có quá {MAX_CLAIMS} tình tiết")
    claims: list[Claim] = []
    for index, item in enumerate(value):
        cwhere = f"{where}[{index}]"
        if not isinstance(item, Mapping):
            raise BriefError(f"{cwhere} phải là object {{text, sources}}")
        claims.append(
            Claim(
                text=_require_text(item.get("text"), f"{cwhere}.text", limit=MAX_CLAIM_CHARS),
                sources=_parse_sources(item.get("sources"), f"{cwhere}.sources"),
            )
        )
    return tuple(claims)


def _parse_targets(value: Any) -> tuple[str, ...]:
    if value is None:
        return DEFAULT_TARGETS
    if not isinstance(value, list) or not value:
        raise BriefError("'targets' phải là danh sách tên nền tảng không rỗng")
    targets: list[str] = []
    for index, target in enumerate(value):
        text = _require_text(target, f"targets[{index}]", limit=100)
        if text not in targets:
            targets.append(text)
    return tuple(targets)


def _story_payload(data: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Trả object story nếu thẻ là đầu ra pipeline (``stories`` hoặc một story đơn)."""
    stories = data.get("stories")
    if stories is not None:
        if not isinstance(stories, list) or not stories:
            raise BriefError("'stories' phải là danh sách có ít nhất một ứng viên")
        story = stories[0]
        if not isinstance(story, Mapping):
            raise BriefError("stories[0] phải là object")
        return story
    if "facts" in data and "claims" not in data:
        return data
    return None


def _brief_from_story(
    data: Mapping[str, Any],
    story: Mapping[str, Any],
    *,
    content_id: str,
    frame: str | None,
) -> Brief:
    title = _require_text(story.get("title"), "title", limit=MAX_TITLE_CHARS)
    description = _require_text(
        story.get("summary", story.get("description")),
        "summary/description",
        limit=MAX_DESCRIPTION_CHARS,
    )
    claims = _parse_claims(story.get("facts", story.get("claims")), "facts")
    source = {"kind": "story"}
    for key, limit in (("url", MAX_URL_CHARS), ("publisher", MAX_PUBLISHER_CHARS)):
        value = story.get(key)
        if isinstance(value, str) and value.strip():
            source[key] = _require_text(value, key, limit=limit)
    suggested = frame or data.get("suggested_frame") or DEFAULT_FRAME
    return Brief(
        content_id=content_id,
        title=title,
        description=description,
        frame=_require_text(suggested, "suggested_frame", limit=MAX_FRAME_CHARS),
        claims=claims,
        targets=_parse_targets(data.get("targets")),
        source=source,
    )


def _brief_from_card(
    data: Mapping[str, Any],
    *,
    content_id: str,
    frame: str | None,
) -> Brief:
    title = _require_text(data.get("title"), "title", limit=MAX_TITLE_CHARS)
    description = _require_text(
        data.get("description", data.get("summary")),
        "description",
        limit=MAX_DESCRIPTION_CHARS,
    )
    suggested = frame or data.get("suggested_frame")
    if not isinstance(suggested, str) or not suggested.strip():
        raise BriefError("thiếu 'suggested_frame' (hoặc truyền --frame)")
    return Brief(
        content_id=content_id,
        title=title,
        description=description,
        frame=_require_text(suggested, "suggested_frame", limit=MAX_FRAME_CHARS),
        claims=_parse_claims(data.get("claims"), "claims"),
        targets=_parse_targets(data.get("targets")),
        source={"kind": "card"},
    )


def parse_brief_text(
    text: str,
    *,
    source: str = "thẻ brief",
    content_id: str | None = None,
    frame: str | None = None,
) -> Brief:
    """Chuẩn hóa nội dung JSON/YAML thành ``Brief``; lỗi nêu rõ trường sai.

    Dùng chung cho ``load_brief`` và Dispatcher (T033) đọc khối brief trong thân Issue.
    """
    if not isinstance(text, str) or not text.strip():
        raise BriefError(f"{source} rỗng")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        problem = getattr(exc, "problem", None) or "YAML không hợp lệ"
        mark = getattr(exc, "problem_mark", None)
        where = f" (dòng {mark.line + 1})" if mark is not None else ""
        raise BriefError(f"{source} không phải YAML/JSON hợp lệ: {problem}{where}") from None
    if not isinstance(data, Mapping):
        raise BriefError(f"{source} phải là một object JSON/YAML")

    identifier = content_id or data.get("content_id")
    if not isinstance(identifier, str) or not identifier.strip():
        raise BriefError(f"thiếu 'content_id' trong {source} hoặc --content-id")
    identifier = identifier.strip()
    package.validate_content_id(identifier)

    story = _story_payload(data)
    if story is not None:
        return _brief_from_story(data, story, content_id=identifier, frame=frame)
    return _brief_from_card(data, content_id=identifier, frame=frame)


def load_brief(
    path: str | Path,
    *,
    content_id: str | None = None,
    frame: str | None = None,
) -> Brief:
    """Đọc JSON/YAML và chuẩn hóa thành ``Brief``; lỗi nêu rõ trường sai."""
    card_path = Path(path)
    try:
        text = card_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BriefError(f"không đọc được thẻ brief {card_path}: {exc}") from None
    return parse_brief_text(
        text, source="thẻ brief", content_id=content_id, frame=frame
    )


def brief_json(brief: Brief) -> str:
    """Nội dung ``brief.json`` ổn định (khóa theo thứ tự, UTF-8, xuống dòng cuối)."""
    return json.dumps(brief.as_dict(), ensure_ascii=False, indent=2) + "\n"


def load_package_brief(
    package_dir: str | Path, *, content_id: str | None = None
) -> Brief:
    """Đọc ``brief.json`` đã ghi trong gói và kiểm tra đúng gói khi có ``content_id``."""
    brief = load_brief(Path(package_dir) / "brief.json")
    if content_id is not None and brief.content_id != content_id:
        raise BriefError("content_id trong brief.json không khớp gói")
    return brief
