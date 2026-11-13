"""Định dạng và gửi bản nháp để Giám đốc đọc trong Telegram."""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import yaml

from telegram_channel import MAX_TEXT_LENGTH, utf16_length


class ScriptReviewFormatError(ValueError):
    """Bản nháp không chia được thành tin Telegram hợp lệ để gửi."""


_UNREPRESENTABLE = (
    "Bản nháp có dòng trống sát giới hạn 4096, không chia được thành tin hợp lệ"
)


def _checked(messages: list[str]) -> list[str]:
    """Chặn tin rỗng hoặc quá dài trước khi gửi; Telegram từ chối cả hai."""
    for message in messages:
        if not message.strip():
            raise ScriptReviewFormatError("Bản nháp tạo ra tin trống, không gửi")
        if utf16_length(message) > MAX_TEXT_LENGTH:
            raise ScriptReviewFormatError("Bản nháp tạo ra tin vượt giới hạn Telegram")
    return messages


def _cut(line: str, limit: int = MAX_TEXT_LENGTH) -> tuple[str, str]:
    """Cắt `line`: trả phần đầu vừa `limit` đơn vị UTF-16 và phần còn lại."""
    units = 0
    for index, char in enumerate(line):
        size = utf16_length(char)
        if units + size > limit:
            return line[:index], line[index:]
        units += size
    return line, ""


def _chunks(lines: list[str]) -> list[str]:
    messages: list[str] = []
    # None là "chưa có nội dung"; khác với "" là "một dòng trống đang chờ".
    current: str | None = None

    def push(line: str) -> None:
        nonlocal current
        if current is None:
            current = line
            return
        combined = f"{current}\n{line}"
        if utf16_length(combined) <= MAX_TEXT_LENGTH:
            current = combined
            return
        if not current.strip():
            # Dòng trống đang chờ không thể thành tin riêng, và không thể ghép với
            # dòng này nếu phải cắt một dòng ≤ 4096: đầu vào không biểu diễn được.
            raise ScriptReviewFormatError(_UNREPRESENTABLE)
        messages.append(current)
        current = line

    for line in lines:
        # Giữ dòng nguyên vẹn nếu có thể; chỉ cắt cứng dòng vượt giới hạn.
        while utf16_length(line) > MAX_TEXT_LENGTH:
            if current is not None and current.strip():
                messages.append(current)
                current = None
            # Dòng trống đang chờ chỉ đi kèm được nếu còn chỗ cho ít nhất một ký tự.
            prefix = "" if current is None else f"{current}\n"
            head, line = _cut(line, MAX_TEXT_LENGTH - utf16_length(prefix))
            if not head.strip():
                raise ScriptReviewFormatError(_UNREPRESENTABLE)
            messages.append(prefix + head)
            current = None
        push(line)
    if current is not None:
        if not current.strip():
            # Không cắt bớt cũng không tạo tin chỉ có dòng trống.
            raise ScriptReviewFormatError(_UNREPRESENTABLE)
        messages.append(current)
    return messages


def format_script_review(script: Mapping, report: Mapping) -> list[str]:
    lines = ["BẢN NHÁP CHƯA DUYỆT"]
    video = script.get("video") or {}
    if not isinstance(video, Mapping):
        video = {}
    def add(label, value):
        if value is not None and value != "":
            lines.append(f"{label}: {value}")
    for key, label in (("id", "ID"), ("frame", "Khung"), ("title", "Tiêu đề"),
                       ("hook", "Hook"), ("unique_value", "Giá trị riêng")):
        add(label, video.get(key))
    roles = report.get("roles") or {}
    if isinstance(roles, Mapping):
        for role in ("writer-vn", "reviewer"):
            info = roles.get(role)
            if isinstance(info, Mapping):
                add(f"Model {role}", info.get("model"))
    total = 0
    has_duration = False
    sources = []
    for scene in script.get("scenes", []):
        if not isinstance(scene, Mapping):
            continue
        add("Cảnh", scene.get("id"))
        duration = scene.get("duration_s")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            total += duration
            has_duration = True
            add("Thời lượng (giây)", duration)
        add("Lời đọc", scene.get("narration"))
        for claim in scene.get("claims", []):
            if isinstance(claim, Mapping) and isinstance(claim.get("source"), str):
                sources.append(claim["source"])
        visual = scene.get("visual")
        if isinstance(visual, Mapping):
            add("Chữ trên màn hình", visual.get("on_screen_text"))
    if has_duration:
        add("Tổng thời lượng (giây)", total)
    disclosure = video.get("ai_disclosure")
    if isinstance(disclosure, Mapping):
        add("Nhãn minh bạch AI", disclosure.get("label"))
    guard = report.get("brand_guard") or {}
    if isinstance(guard, Mapping):
        if guard.get("score") is not None:
            add("Brand Guard", f"{guard['score']}/5 (ngưỡng {guard.get('threshold', '?')})")
        for reason in guard.get("reasons", []):
            if isinstance(reason, Mapping):
                verdict = "đạt" if reason.get("ok") else "chưa đạt"
                add(str(reason.get("criterion", "Tiêu chí")), f"{verdict} — {reason.get('note', '')}")
    for fact in video.get("facts", []):
        if isinstance(fact, Mapping):
            sources.extend(fact.get("sources", []))
    for source in dict.fromkeys(s for s in sources if isinstance(s, str)):
        add("Nguồn", source)
    return _checked(_chunks([part for line in lines for part in line.split("\n")]))


def send_script_review(package_dir: Path, send) -> int:
    script = yaml.safe_load((package_dir / "script.yaml").read_text(encoding="utf-8"))
    report = json.loads((package_dir / "report.json").read_text(encoding="utf-8"))
    if not isinstance(script, Mapping) or not isinstance(report, Mapping):
        raise ValueError("kịch bản hoặc báo cáo không hợp lệ")
    # Chuẩn bị và kiểm tra toàn bộ tin trước khi gửi: lỗi định dạng không gửi dở.
    messages = format_script_review(script, report)
    sent = 0
    for message in messages:
        try:
            send(message)
        except Exception as exc:
            raise RuntimeError(f"Gửi Telegram thất bại sau {sent} tin") from exc
        sent += 1
    return sent
