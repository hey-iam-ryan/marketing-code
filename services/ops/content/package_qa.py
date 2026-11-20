"""QA gói nội dung bằng code, không gọi LLM (T034, plan `261110-2204` phase 05).

Mỗi luật là một hàm trả ``QaFinding``; ``run_qa`` gom lại và chỉ đạt khi không còn lỗi.
Ngưỡng và danh mục giấy phép lấy từ ``scripts/scene_script.py`` (không chép hằng số), nên
sửa ngưỡng ở một chỗ là đủ cho cả kịch bản và QA.

Video facts (thời lượng, kích thước, có luồng âm thanh) đến từ một **probe injectable**.
Mặc định ``ffprobe_video`` chạy ``ffprobe`` với timeout, đầu ra JSON và **không dùng
shell**; test truyền probe giả nên không cần ffprobe.

Báo cáo của Video Factory (``report.json``) đọc các trường sau (thiếu trường nào thì dùng
giá trị mặc định, riêng ``assets`` phải là danh sách nếu có):

```json
{
  "video": {"file": "video.mp4"},
  "subtitles": {"file": "captions.srt"},
  "scenes": [{"id": "s1", "duration_s": 4.2, "type": "news_clip"}],
  "assets": [
    {"file": "assets/anh.jpg", "source": "https://...", "license": "cc-by"}
  ],
  "audio": {
    "files": [
      {"file": "music/track.wav", "source": "https://...", "license": "CC0-1.0"}
    ]
  }
}
```

``scenes[].duration_s`` là thời lượng **đã dựng**; QA dùng nó thay cho ``duration_s`` của
kịch bản khi tính tỷ lệ bên thứ ba và độ dài ``news_clip``.
"""
from __future__ import annotations

import copy
import json
import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import package
from content import package_paths
from content.captions import (
    CAPTION_FILES,
    TELEGRAM_FILE,
    TELEGRAM_MAX,
    X_FILE,
    X_MAX,
    YOUTUBE_DESCRIPTION_MAX,
    YOUTUBE_FILE,
    YOUTUBE_TITLE_MAX,
    audio_credit_lines,
    audio_credit_missing_fields,
    audio_files_from_report,
    x_text_length,
)

RULE_DURATION = "duration"
RULE_ASPECT = "aspect"
RULE_AUDIO = "audio"
RULE_SUBTITLES = "subtitles"
RULE_THIRD_PARTY = "third_party"
RULE_CLIP_LENGTH = "clip_length"
RULE_ASSETS = "assets"
RULE_AUDIO_CREDITS = "audio_credits"
RULE_CAPTIONS = "captions"
RULE_AI_DISCLOSURE = "ai_disclosure"

QA_RULES = (
    RULE_DURATION,
    RULE_ASPECT,
    RULE_AUDIO,
    RULE_SUBTITLES,
    RULE_THIRD_PARTY,
    RULE_CLIP_LENGTH,
    RULE_ASSETS,
    RULE_AUDIO_CREDITS,
    RULE_CAPTIONS,
    RULE_AI_DISCLOSURE,
)

MAX_SHORT_SECONDS = 180.0
TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
SUBTITLE_COVERAGE_TOLERANCE_SECONDS = 3.0
FFPROBE_TIMEOUT_SECONDS = 30.0
DEFAULT_VIDEO_FILE = "video.mp4"
DEFAULT_SUBTITLE_FILE = "captions.srt"

_SRT_TIME = re.compile(
    r"(?P<hours>\d{1,3}):(?P<minutes>\d{2}):(?P<seconds>\d{2})[,.](?P<millis>\d{1,3})"
)


class ProbeError(Exception):
    """Không đọc được thông tin video (thiếu ffprobe, file hỏng, sai định dạng)."""


@dataclass(frozen=True)
class VideoFacts:
    """Thông tin kỹ thuật của video đã dựng, do probe trả về."""

    duration_s: float | None
    width: int | None
    height: int | None
    has_video: bool = False
    has_audio: bool = False


@dataclass(frozen=True)
class QaFinding:
    """Một lỗi QA; ``code`` ổn định để báo cho người vận hành và test."""

    rule: str
    code: str
    message: str
    level: str = "error"

    def as_dict(self) -> dict[str, str]:
        return {
            "rule": self.rule,
            "code": self.code,
            "level": self.level,
            "message": self.message,
        }


@dataclass(frozen=True)
class QaReport:
    """Kết quả một lượt QA; không chứa nội dung caption hay key."""

    content_id: str
    ok: bool
    findings: tuple[QaFinding, ...]
    facts: VideoFacts | None
    rules: tuple[str, ...] = QA_RULES

    @property
    def errors(self) -> tuple[QaFinding, ...]:
        return tuple(item for item in self.findings if item.level == "error")

    def as_dict(self) -> dict[str, object]:
        facts = None
        if self.facts is not None:
            facts = {
                "duration_s": self.facts.duration_s,
                "width": self.facts.width,
                "height": self.facts.height,
                "has_video": self.facts.has_video,
                "has_audio": self.facts.has_audio,
            }
        return {
            "content_id": self.content_id,
            "ok": self.ok,
            "rules": list(self.rules),
            "video": facts,
            "findings": [item.as_dict() for item in self.findings],
        }


def _as_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            return None
    if not isinstance(value, int):
        return None
    return value


def parse_ffprobe_payload(payload: Mapping[str, Any]) -> VideoFacts:
    """Chuyển JSON của ``ffprobe -show_format -show_streams`` thành ``VideoFacts``."""
    if not isinstance(payload, Mapping):
        raise ProbeError("ffprobe trả JSON không phải object")
    raw_streams = payload.get("streams")
    streams = (
        [item for item in raw_streams if isinstance(item, Mapping)]
        if isinstance(raw_streams, list)
        else []
    )
    video_streams = [item for item in streams if item.get("codec_type") == "video"]
    audio_streams = [item for item in streams if item.get("codec_type") == "audio"]
    video_stream = video_streams[0] if video_streams else None

    width = _as_int(video_stream.get("width")) if video_stream else None
    height = _as_int(video_stream.get("height")) if video_stream else None
    if video_stream and width is not None and height is not None:
        rotation = _as_int(video_stream.get("rotation"))
        if rotation in (90, 270, -90, -270):
            width, height = height, width

    durations: list[float] = []
    raw_format = payload.get("format")
    if isinstance(raw_format, Mapping):
        duration = _as_float(raw_format.get("duration"))
        if duration is not None:
            durations.append(duration)
    for stream in streams:
        duration = _as_float(stream.get("duration"))
        if duration is not None:
            durations.append(duration)
    duration_s = max(durations) if durations else None

    return VideoFacts(
        duration_s=duration_s,
        width=width,
        height=height,
        has_video=bool(video_streams),
        has_audio=bool(audio_streams),
    )


def ffprobe_video(
    path: str | Path,
    *,
    timeout: float = FFPROBE_TIMEOUT_SECONDS,
    runner: Callable[..., Any] | None = None,
) -> VideoFacts:
    """Chạy ffprobe (không shell, có timeout) và trả ``VideoFacts``; lỗi thành ``ProbeError``."""
    target = Path(path)
    if not target.is_file():
        raise ProbeError(f"thiếu file video: {target.name}")
    execute = runner or subprocess.run
    args = [
        "ffprobe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-print_format",
        "json",
        str(target),
    ]
    try:
        result = execute(args, capture_output=True, timeout=timeout, check=False)
    except FileNotFoundError:
        raise ProbeError("không tìm thấy ffprobe trên máy chạy QA") from None
    except subprocess.TimeoutExpired:
        raise ProbeError(f"ffprobe quá {timeout:g} giây") from None
    except OSError as exc:
        raise ProbeError(f"không chạy được ffprobe ({type(exc).__name__})") from None
    if getattr(result, "returncode", 1) != 0:
        raise ProbeError(f"ffprobe trả mã lỗi {getattr(result, 'returncode', '?')}")
    raw = getattr(result, "stdout", b"")
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ProbeError("ffprobe trả đầu ra không phải UTF-8") from None
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        raise ProbeError("ffprobe trả đầu ra không phải JSON hợp lệ") from None
    return parse_ffprobe_payload(payload)


def check_duration(
    facts: VideoFacts | None, *, probe_error: str | None = None
) -> list[QaFinding]:
    """Luật: video Shorts dài từ 0 đến 180 giây (tối đa 3 phút)."""
    if facts is None:
        return [
            QaFinding(
                RULE_DURATION,
                "QA-DURATION",
                probe_error or "không đọc được thời lượng video",
            )
        ]
    duration = facts.duration_s
    if duration is None:
        return [QaFinding(RULE_DURATION, "QA-DURATION", "video không có thời lượng đọc được")]
    if duration <= 0:
        return [QaFinding(RULE_DURATION, "QA-DURATION", f"thời lượng video là {duration:g} giây")]
    if duration > MAX_SHORT_SECONDS + 1e-9:
        return [
            QaFinding(
                RULE_DURATION,
                "QA-DURATION",
                f"video dài {duration:g} giây, Shorts tối đa {MAX_SHORT_SECONDS:g} giây",
            )
        ]
    return []


def check_aspect(facts: VideoFacts | None) -> list[QaFinding]:
    """Luật: khung hình đúng 1080x1920 (9:16)."""
    if facts is None or facts.width is None or facts.height is None:
        return [QaFinding(RULE_ASPECT, "QA-ASPECT", "không đọc được kích thước khung hình")]
    if facts.width != TARGET_WIDTH or facts.height != TARGET_HEIGHT:
        return [
            QaFinding(
                RULE_ASPECT,
                "QA-ASPECT",
                f"khung hình {facts.width}x{facts.height}, cần "
                f"{TARGET_WIDTH}x{TARGET_HEIGHT} (9:16)",
            )
        ]
    return []


def check_audio(facts: VideoFacts | None) -> list[QaFinding]:
    """Luật: video có ít nhất một luồng âm thanh."""
    if facts is None:
        return [QaFinding(RULE_AUDIO, "QA-AUDIO", "không đọc được luồng âm thanh")]
    if not facts.has_audio:
        return [QaFinding(RULE_AUDIO, "QA-AUDIO", "video không có luồng âm thanh")]
    return []


def srt_end_seconds(text: str) -> float | None:
    """Thời điểm kết thúc muộn nhất trong file SRT, hoặc ``None`` nếu không có cue."""
    if not isinstance(text, str):
        return None
    ends: list[float] = []
    for line in text.splitlines():
        if "-->" not in line:
            continue
        _, _, right = line.partition("-->")
        match = _SRT_TIME.search(right)
        if not match:
            continue
        hours = int(match.group("hours"))
        minutes = int(match.group("minutes"))
        seconds = int(match.group("seconds"))
        millis = int(match.group("millis").ljust(3, "0"))
        ends.append(hours * 3600 + minutes * 60 + seconds + millis / 1000)
    return max(ends) if ends else None


def _read_package_text(directory: Path, relpath: str) -> str:
    path = package_paths.checked_target(directory, relpath)
    if not path.is_file():
        raise package.MissingFileError(f"thiếu file trong gói: {relpath}")
    return path.read_text(encoding="utf-8")


def check_subtitles(
    package_dir: Path,
    facts: VideoFacts | None,
    *,
    relpath: str = DEFAULT_SUBTITLE_FILE,
    tolerance: float = SUBTITLE_COVERAGE_TOLERANCE_SECONDS,
) -> list[QaFinding]:
    """Luật: có phụ đề và phụ đề phủ tới cuối video (sai số ``tolerance`` giây)."""
    if facts is None or facts.duration_s is None or facts.duration_s <= 0:
        return [
            QaFinding(
                RULE_SUBTITLES,
                "QA-SUBTITLES",
                "không có thời lượng video để kiểm phụ đề",
            )
        ]
    try:
        text = _read_package_text(package_dir, relpath)
    except package.PackageError as exc:
        return [QaFinding(RULE_SUBTITLES, "QA-SUBTITLES", str(exc))]
    except (OSError, UnicodeDecodeError) as exc:
        return [
            QaFinding(
                RULE_SUBTITLES,
                "QA-SUBTITLES",
                f"không đọc được phụ đề {relpath} ({type(exc).__name__})",
            )
        ]
    end = srt_end_seconds(text)
    if end is None:
        return [
            QaFinding(RULE_SUBTITLES, "QA-SUBTITLES", f"{relpath} không có cue hợp lệ")
        ]
    if end < facts.duration_s - tolerance - 1e-9:
        return [
            QaFinding(
                RULE_SUBTITLES,
                "QA-SUBTITLES",
                f"phụ đề kết thúc ở {end:g} giây, video dài {facts.duration_s:g} giây "
                f"(sai số cho phép {tolerance:g} giây)",
            )
        ]
    return []


def _report_scenes(report: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    raw = report.get("scenes")
    if not isinstance(raw, list):
        return {}
    by_id: dict[str, Mapping[str, Any]] = {}
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        scene_id = item.get("id")
        if isinstance(scene_id, str) and scene_id:
            by_id[scene_id] = item
    return by_id


def _effective_script(
    script_doc: Mapping[str, Any], report: Mapping[str, Any]
) -> Mapping[str, Any]:
    """Thay ``duration_s`` bằng thời lượng đã dựng trong report (nếu có) để tính tỷ lệ."""
    doc = copy.deepcopy(dict(script_doc))
    by_id = _report_scenes(report)
    scenes = doc.get("scenes")
    if not by_id or not isinstance(scenes, list):
        return doc
    for scene in scenes:
        if not isinstance(scene, dict):
            continue
        entry = by_id.get(scene.get("id"))
        duration = _as_float(entry.get("duration_s")) if entry else None
        if duration is not None and duration > 0:
            scene["duration_s"] = duration
    return doc


def _scene_rule_findings(
    scene_script: Any,
    script_doc: Mapping[str, Any],
    report: Mapping[str, Any],
    *,
    rule: str,
    codes: Sequence[str],
    qa_code: str,
) -> list[QaFinding]:
    if not isinstance(script_doc, Mapping):
        return [QaFinding(rule, qa_code, "thiếu hoặc sai kịch bản script.yaml")]
    if not isinstance(report, Mapping):
        return [QaFinding(rule, qa_code, "thiếu hoặc sai report.json")]
    try:
        findings = scene_script.validate(_effective_script(script_doc, report))
    except (TypeError, ValueError, AttributeError) as exc:
        return [
            QaFinding(
                rule,
                qa_code,
                f"không kiểm được kịch bản bằng scene_script ({type(exc).__name__})",
            )
        ]
    results: list[QaFinding] = []
    for finding in findings:
        if finding.level != "error" or finding.code not in codes:
            continue
        results.append(
            QaFinding(rule, qa_code, f"[{finding.code}] {finding.path}: {finding.message}")
        )
    return results


def check_third_party(
    scene_script: Any, script_doc: Mapping[str, Any], report: Mapping[str, Any]
) -> list[QaFinding]:
    """Luật: nội dung bên thứ ba không vượt ``MAX_THIRD_PARTY_RATIO`` của scene_script."""
    return _scene_rule_findings(
        scene_script,
        script_doc,
        report,
        rule=RULE_THIRD_PARTY,
        codes=("BG-THIRD-PARTY",),
        qa_code="QA-THIRD-PARTY",
    )


def check_clip_length(
    scene_script: Any, script_doc: Mapping[str, Any], report: Mapping[str, Any]
) -> list[QaFinding]:
    """Luật: mỗi ``news_clip`` không dài quá ``MAX_CLIP_SECONDS`` của scene_script."""
    return _scene_rule_findings(
        scene_script,
        script_doc,
        report,
        rule=RULE_CLIP_LENGTH,
        codes=("BG-CLIP-LEN",),
        qa_code="QA-CLIP-LEN",
    )


def normalized_license(scene_script: Any, value: object) -> str | None:
    """Ánh xạ giá trị giấy phép về danh mục bằng ``scene_script._license_key``."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    mapper = getattr(scene_script, "_license_key", None)
    if callable(mapper):
        return mapper(text)
    aliases = getattr(scene_script, "LICENSE_ALIASES", {})
    return aliases.get(text.casefold(), text)


def _check_asset_entries(
    scene_script: Any, assets: Sequence[Any], *, path_prefix: str
) -> list[QaFinding]:
    licenses = getattr(scene_script, "LICENSES", set())
    results: list[QaFinding] = []
    for index, asset in enumerate(assets):
        path = f"{path_prefix}[{index}]"
        if not isinstance(asset, Mapping):
            results.append(QaFinding(RULE_ASSETS, "QA-ASSETS", f"{path} phải là object"))
            continue
        source = asset.get("source")
        if not isinstance(source, str) or not source.strip():
            results.append(
                QaFinding(RULE_ASSETS, "QA-ASSETS", f"{path}.source: bắt buộc ghi nguồn")
            )
        license_value = asset.get("license")
        if not isinstance(license_value, str) or not license_value.strip():
            results.append(
                QaFinding(
                    RULE_ASSETS,
                    "QA-ASSETS",
                    f"{path}.license: bắt buộc ghi giấy phép",
                )
            )
            continue
        key = normalized_license(scene_script, license_value)
        if key not in licenses:
            results.append(
                QaFinding(
                    RULE_ASSETS,
                    "QA-ASSETS",
                    f"{path}.license: '{license_value}' không có trong danh mục; "
                    f"chọn một trong: {', '.join(sorted(licenses))}",
                )
            )
    return results


def check_assets(
    scene_script: Any, report: Mapping[str, Any]
) -> list[QaFinding]:
    """Luật: mọi hình và audio asset trong ``report.json`` có nguồn/giấy phép hợp lệ."""
    if not isinstance(report, Mapping):
        return [QaFinding(RULE_ASSETS, "QA-ASSETS", "thiếu hoặc sai report.json")]
    results: list[QaFinding] = []
    assets = report.get("assets")
    if assets is not None:
        if not isinstance(assets, list):
            results.append(QaFinding(RULE_ASSETS, "QA-ASSETS", "$.assets phải là danh sách"))
        else:
            results.extend(_check_asset_entries(scene_script, assets, path_prefix="$.assets"))

    audio = report.get("audio")
    if audio is not None:
        if not isinstance(audio, Mapping):
            results.append(QaFinding(RULE_ASSETS, "QA-ASSETS", "$.audio phải là object"))
        else:
            audio_files = audio.get("files")
            if not isinstance(audio_files, list):
                results.append(
                    QaFinding(RULE_ASSETS, "QA-ASSETS", "$.audio.files phải là danh sách")
                )
            else:
                results.extend(
                    _check_asset_entries(
                        scene_script, audio_files, path_prefix="$.audio.files"
                    )
                )
    return results


def check_audio_credits(
    report: Mapping[str, Any],
    *,
    captions: Mapping[str, str] | None = None,
    package_dir: Path | None = None,
) -> list[QaFinding]:
    """Luật: file CC BY/CC BY-SA trong ``report.json`` phải có dòng ghi công."""
    texts: dict[str, str] = {}
    for relpath in (YOUTUBE_FILE, TELEGRAM_FILE):
        text: str | None = None
        if captions is not None:
            value = captions.get(relpath)
            text = value if isinstance(value, str) else None
        elif package_dir is not None:
            try:
                text = _read_package_text(package_dir, relpath)
            except (package.PackageError, OSError, UnicodeDecodeError):
                text = None
        if text is not None:
            texts[relpath] = text
    if not texts:
        return []

    results: list[QaFinding] = []
    for index, entry in enumerate(audio_files_from_report(report)):
        file = entry.get("file")
        name = file if isinstance(file, str) and file.strip() else f"#{index}"
        fields = audio_credit_missing_fields(entry)
        if fields:
            results.append(
                QaFinding(
                    RULE_AUDIO_CREDITS,
                    "QA-AUDIO-CREDIT",
                    f"$.audio.files[{index}] ({name}): thiếu "
                    f"{', '.join(fields)} để ghi công audio",
                )
            )
            continue
        expected = audio_credit_lines([entry])
        if not expected:
            continue
        missing = [relpath for relpath, text in texts.items() if expected[0] not in text]
        if not missing:
            continue
        line = expected[0]
        if len(line) > 300:
            line = line[:299] + "…"
        results.append(
            QaFinding(
                RULE_AUDIO_CREDITS,
                "QA-AUDIO-CREDIT",
                f"$.audio.files[{index}] ({name}): thiếu dòng ghi công trong "
                f"{', '.join(missing)}: {line}",
            )
        )
    return results


def check_captions(
    captions: Mapping[str, str] | None, *, package_dir: Path | None = None
) -> list[QaFinding]:
    """Luật: đủ ba file caption và mọi caption trong giới hạn nền tảng."""
    texts: dict[str, str] = {}
    results: list[QaFinding] = []
    for relpath in CAPTION_FILES:
        text: str | None = None
        if captions is not None:
            value = captions.get(relpath)
            text = value if isinstance(value, str) else None
        elif package_dir is not None:
            try:
                text = _read_package_text(package_dir, relpath)
            except (package.PackageError, OSError, UnicodeDecodeError):
                text = None
        if text is None:
            results.append(
                QaFinding(RULE_CAPTIONS, "QA-CAPTION-MISSING", f"thiếu caption {relpath}")
            )
        else:
            texts[relpath] = text

    youtube = texts.get(YOUTUBE_FILE)
    if youtube is not None:
        title, _, rest = youtube.partition("\n")
        title = title.strip()
        body = rest.strip()
        if not title:
            results.append(
                QaFinding(RULE_CAPTIONS, "QA-CAPTION-TITLE", "tiêu đề YouTube rỗng")
            )
        elif len(title) > YOUTUBE_TITLE_MAX:
            results.append(
                QaFinding(
                    RULE_CAPTIONS,
                    "QA-CAPTION-TITLE",
                    f"tiêu đề YouTube dài {len(title)} ký tự, tối đa {YOUTUBE_TITLE_MAX}",
                )
            )
        if not body:
            results.append(
                QaFinding(RULE_CAPTIONS, "QA-CAPTION-DESC", "mô tả YouTube rỗng")
            )
        elif len(body) > YOUTUBE_DESCRIPTION_MAX:
            results.append(
                QaFinding(
                    RULE_CAPTIONS,
                    "QA-CAPTION-DESC",
                    f"mô tả YouTube dài {len(body)} ký tự, "
                    f"tối đa {YOUTUBE_DESCRIPTION_MAX}",
                )
            )

    x_text = texts.get(X_FILE)
    if x_text is not None:
        if not x_text.strip():
            results.append(QaFinding(RULE_CAPTIONS, "QA-CAPTION-X", "caption X rỗng"))
        elif x_text_length(x_text) > X_MAX:
            results.append(
                QaFinding(
                    RULE_CAPTIONS,
                    "QA-CAPTION-X",
                    f"caption X dài {x_text_length(x_text)} ký tự, tối đa {X_MAX}",
                )
            )

    telegram = texts.get(TELEGRAM_FILE)
    if telegram is not None:
        if not telegram.strip():
            results.append(
                QaFinding(RULE_CAPTIONS, "QA-CAPTION-TELEGRAM", "caption Telegram rỗng")
            )
        elif len(telegram.strip()) > TELEGRAM_MAX:
            results.append(
                QaFinding(
                    RULE_CAPTIONS,
                    "QA-CAPTION-TELEGRAM",
                    f"caption Telegram dài {len(telegram.strip())} ký tự, "
                    f"tối đa {TELEGRAM_MAX}",
                )
            )
    return results


def check_ai_disclosure(
    script_doc: Mapping[str, Any],
    manifest: Mapping[str, Any],
    report: Mapping[str, Any] | None = None,
) -> list[QaFinding]:
    """Luật: ``ai_disclosure`` khớp giữa script, manifest và ``report.json``.

    Video Factory biết thật sự có dùng TTS/hình AI hay không. Nếu ``report.json`` có
    ``ai_disclosure`` thì mọi cờ ``true`` ở đó cũng phải ``true`` trong script và manifest;
    thiếu hẳn khối này chỉ sinh **cảnh báo** để người duyệt thấy, không chặn gói.
    """
    video = script_doc.get("video") if isinstance(script_doc, Mapping) else None
    video = video if isinstance(video, Mapping) else {}
    script_disclosure = video.get("ai_disclosure")
    manifest_disclosure = (
        manifest.get("ai_disclosure") if isinstance(manifest, Mapping) else None
    )
    if not isinstance(script_disclosure, Mapping):
        return [
            QaFinding(
                RULE_AI_DISCLOSURE,
                "QA-AI-DISCLOSURE",
                "script.yaml thiếu video.ai_disclosure",
            )
        ]
    if not isinstance(manifest_disclosure, Mapping):
        return [
            QaFinding(
                RULE_AI_DISCLOSURE,
                "QA-AI-DISCLOSURE",
                "manifest.json thiếu ai_disclosure",
            )
        ]
    results: list[QaFinding] = []
    for key in ("synthetic_voice", "synthetic_images"):
        if script_disclosure.get(key) is not manifest_disclosure.get(key):
            results.append(
                QaFinding(
                    RULE_AI_DISCLOSURE,
                    "QA-AI-DISCLOSURE",
                    f"ai_disclosure.{key} lệch giữa script và manifest",
                )
            )
    script_label = script_disclosure.get("label")
    manifest_label = manifest_disclosure.get("label")
    script_text = script_label.strip() if isinstance(script_label, str) else None
    manifest_text = manifest_label.strip() if isinstance(manifest_label, str) else None
    if script_text != manifest_text:
        results.append(
            QaFinding(
                RULE_AI_DISCLOSURE,
                "QA-AI-DISCLOSURE",
                "ai_disclosure.label lệch giữa script và manifest",
            )
        )

    report_disclosure: Mapping[str, Any] | None = None
    if isinstance(report, Mapping):
        raw = report.get("ai_disclosure")
        if raw is None:
            results.append(
                QaFinding(
                    RULE_AI_DISCLOSURE,
                    "QA-AI-DISCLOSURE",
                    "report.json thiếu ai_disclosure; chưa đối chiếu được với "
                    "Video Factory",
                    level="warning",
                )
            )
        elif not isinstance(raw, Mapping):
            results.append(
                QaFinding(
                    RULE_AI_DISCLOSURE,
                    "QA-AI-DISCLOSURE",
                    "report.json ai_disclosure phải là object",
                )
            )
        else:
            report_disclosure = raw

    report_flags: dict[str, bool] = {}
    if report_disclosure is not None:
        for key in ("synthetic_voice", "synthetic_images"):
            if key not in report_disclosure:
                continue
            value = report_disclosure[key]
            if not isinstance(value, bool):
                results.append(
                    QaFinding(
                        RULE_AI_DISCLOSURE,
                        "QA-AI-DISCLOSURE",
                        f"report.json ai_disclosure.{key} phải là true/false",
                    )
                )
                continue
            report_flags[key] = value
            if value and script_disclosure.get(key) is not True:
                results.append(
                    QaFinding(
                        RULE_AI_DISCLOSURE,
                        "QA-AI-DISCLOSURE",
                        f"report.json báo ai_disclosure.{key}=true nhưng script.yaml "
                        "không đặt true",
                    )
                )

    used_synthetic = any(
        disclosure.get(key) is True
        for disclosure in (script_disclosure, manifest_disclosure)
        for key in ("synthetic_voice", "synthetic_images")
    ) or any(report_flags.values())
    if used_synthetic and not script_text:
        results.append(
            QaFinding(
                RULE_AI_DISCLOSURE,
                "QA-AI-DISCLOSURE",
                "có giọng hoặc hình tổng hợp nhưng ai_disclosure.label rỗng",
            )
        )
    return results


def video_relpath(report: Mapping[str, Any]) -> str:
    """Đường dẫn video tương đối trong gói (``video.file``/``video.path`` hoặc mặc định)."""
    raw = report.get("video") if isinstance(report, Mapping) else None
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    if isinstance(raw, Mapping):
        for key in ("file", "path"):
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return DEFAULT_VIDEO_FILE


def subtitle_relpath(report: Mapping[str, Any]) -> str:
    """Đường dẫn phụ đề tương đối trong gói (``subtitles.file`` hoặc mặc định)."""
    raw = report.get("subtitles") if isinstance(report, Mapping) else None
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    if isinstance(raw, Mapping):
        for key in ("file", "path"):
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return DEFAULT_SUBTITLE_FILE


def run_qa(
    *,
    content_id: str,
    package_dir: Path,
    script_doc: Mapping[str, Any],
    report: Mapping[str, Any],
    manifest: Mapping[str, Any],
    scene_script: Any,
    probe: Callable[[Path], VideoFacts] | None = None,
    captions: Mapping[str, str] | None = None,
) -> QaReport:
    """Chạy toàn bộ luật QA trên một gói; probe mặc định là ``ffprobe_video``."""
    facts: VideoFacts | None = None
    probe_error: str | None = None
    try:
        video_path = package_paths.checked_target(
            package_dir, video_relpath(report)
        )
        if not video_path.is_file():
            raise ProbeError(f"thiếu file video: {video_path.name}")
        facts = (probe or ffprobe_video)(video_path)
        if not isinstance(facts, VideoFacts):
            raise ProbeError("probe trả dữ liệu không phải VideoFacts")
    except (package.PackageError, ProbeError, OSError) as exc:
        facts = None
        probe_error = str(exc)

    findings: list[QaFinding] = []
    findings += check_duration(facts, probe_error=probe_error)
    findings += check_aspect(facts)
    findings += check_audio(facts)
    findings += check_subtitles(
        package_dir, facts, relpath=subtitle_relpath(report)
    )
    findings += check_third_party(scene_script, script_doc, report)
    findings += check_clip_length(scene_script, script_doc, report)
    findings += check_assets(scene_script, report)
    findings += check_audio_credits(report, captions=captions, package_dir=package_dir)
    findings += check_captions(captions, package_dir=package_dir)
    findings += check_ai_disclosure(script_doc, manifest, report)
    return QaReport(
        content_id=content_id,
        ok=not any(item.level == "error" for item in findings),
        findings=tuple(findings),
        facts=facts,
    )
