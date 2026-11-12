#!/usr/bin/env python3
"""Tính thời gian cảnh/câu và sinh phụ đề SRT từ kịch bản + thời lượng TTS.

Video Factory biết chính xác văn bản lời kể, nên không cần nhận dạng giọng nói:
mỗi câu được TTS riêng, độ dài file WAV là thời gian câu. Từ đó suy ra start/end
của từng câu và từng cảnh, rồi xuất ``captions.srt`` (SRT, mức câu).

Lệch giữa thời lượng cảnh thật (tổng các câu TTS) và ``duration_s`` trong kịch bản
phải ≤ ``DEFAULT_DRIFT_TOLERANCE_SECONDS`` (0,2 giây); quá ngưỡng là lỗi để dừng
trước khi dựng.

Chỉ dùng thư viện chuẩn.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

DEFAULT_DRIFT_TOLERANCE_SECONDS = 0.2
_SENTENCE_RE = re.compile(r"[^.!?…\n]+(?:[.!?…]+(?=\s|$)|$)", re.UNICODE)


class TimelineError(ValueError):
    """Kịch bản/thời lượng TTS không đủ để dựng timeline."""


@dataclass(frozen=True)
class SentenceSpan:
    text: str
    start_s: float
    end_s: float

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s


@dataclass(frozen=True)
class SceneTiming:
    scene_id: str
    index: int
    planned_s: float
    start_s: float
    end_s: float
    sentences: tuple[SentenceSpan, ...]

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s

    @property
    def drift_s(self) -> float:
        return self.duration_s - self.planned_s


@dataclass(frozen=True)
class Drift:
    scene_id: str
    planned_s: float
    actual_s: float
    delta_s: float

    def as_dict(self) -> dict[str, object]:
        return {
            "scene_id": self.scene_id,
            "planned_s": round(self.planned_s, 3),
            "actual_s": round(self.actual_s, 3),
            "delta_s": round(self.delta_s, 3),
        }


@dataclass(frozen=True)
class Timeline:
    scenes: tuple[SceneTiming, ...]
    total_s: float
    tolerance: float = DEFAULT_DRIFT_TOLERANCE_SECONDS

    def drifts(self) -> list[Drift]:
        """Cảnh lệch quá dung sai (âm hoặc dương) so với kịch bản."""
        return [
            Drift(scene.scene_id, scene.planned_s, scene.duration_s, scene.drift_s)
            for scene in self.scenes
            if abs(scene.drift_s) > self.tolerance + 1e-9
        ]

    def scene_durations(self) -> dict[str, float]:
        return {scene.scene_id: scene.duration_s for scene in self.scenes}


def split_sentences(text: str) -> list[str]:
    """Tách lời kể thành câu theo dấu kết câu; giữ dấu câu trong phụ đề."""
    if not isinstance(text, str):
        raise TimelineError("narration phải là chuỗi")
    normalized = re.sub(r"\s+", " ", text).strip()
    if not normalized:
        return []
    return [match.group(0).strip() for match in _SENTENCE_RE.finditer(normalized) if match.group(0).strip()]


def _scene_field(scene: Mapping[str, object], key: str, index: int) -> object:
    if not isinstance(scene, Mapping):
        raise TimelineError(f"cảnh thứ {index + 1} phải là mapping")
    if key not in scene:
        raise TimelineError(f"cảnh thứ {index + 1} thiếu {key!r}")
    return scene[key]


def build_timeline(
    scenes: Sequence[Mapping[str, object]],
    sentence_durations: Mapping[str, Sequence[float]],
    *,
    tolerance: float = DEFAULT_DRIFT_TOLERANCE_SECONDS,
) -> Timeline:
    """Tính timeline từ scenes và ``{scene_id: [thời lượng từng câu]}``.

    Số thời lượng phải khớp số câu sau khi tách ``narration``. Thời lượng câu phải
    là số dương; cảnh không có câu nào là lỗi (kịch bản yêu cầu narration).
    """
    if not isinstance(scenes, Sequence) or not scenes:
        raise TimelineError("kịch bản phải có ít nhất một cảnh")
    if tolerance < 0:
        raise TimelineError("tolerance phải >= 0")

    timeline: list[SceneTiming] = []
    cursor = 0.0
    seen: set[str] = set()
    for index, scene in enumerate(scenes):
        scene_id = str(_scene_field(scene, "id", index)).strip()
        if not scene_id:
            raise TimelineError(f"cảnh thứ {index + 1} thiếu id")
        if scene_id in seen:
            raise TimelineError(f"cảnh '{scene_id}' bị trùng id")
        seen.add(scene_id)
        try:
            planned = float(_scene_field(scene, "duration_s", index))
        except (TypeError, ValueError):
            raise TimelineError(f"cảnh '{scene_id}': duration_s phải là số") from None
        if not math.isfinite(planned) or planned <= 0:
            raise TimelineError(f"cảnh '{scene_id}': duration_s phải hữu hạn và > 0")
        narration = _scene_field(scene, "narration", index)
        sentences = split_sentences(str(narration or ""))
        if not sentences:
            raise TimelineError(f"cảnh '{scene_id}' không có câu nào trong narration")
        if scene_id not in sentence_durations:
            raise TimelineError(f"thiếu thời lượng TTS cho cảnh '{scene_id}'")
        durations = list(sentence_durations[scene_id])
        if len(durations) != len(sentences):
            raise TimelineError(
                f"cảnh '{scene_id}' có {len(sentences)} câu nhưng nhận "
                f"{len(durations)} thời lượng TTS"
            )

        spans: list[SentenceSpan] = []
        scene_start = cursor
        for sentence, duration in zip(sentences, durations):
            try:
                length = float(duration)
            except (TypeError, ValueError):
                raise TimelineError(f"cảnh '{scene_id}': thời lượng TTS phải là số") from None
            if not math.isfinite(length) or length <= 0:
                raise TimelineError(f"cảnh '{scene_id}': thời lượng TTS phải hữu hạn và > 0")
            spans.append(SentenceSpan(sentence, cursor, cursor + length))
            cursor += length
        timeline.append(
            SceneTiming(
                scene_id=scene_id,
                index=index,
                planned_s=planned,
                start_s=scene_start,
                end_s=cursor,
                sentences=tuple(spans),
            )
        )

    return Timeline(tuple(timeline), cursor, tolerance)


def _srt_timestamp(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    total_ms = int(round(seconds * 1000))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def captions_srt(timeline: Timeline) -> str:
    """SRT mức câu, theo đúng thứ tự cảnh/câu; lời kể tiếng Việt giữ nguyên."""
    lines: list[str] = []
    number = 1
    for scene in timeline.scenes:
        for sentence in scene.sentences:
            lines.append(str(number))
            lines.append(f"{_srt_timestamp(sentence.start_s)} --> {_srt_timestamp(sentence.end_s)}")
            lines.append(sentence.text)
            lines.append("")
            number += 1
    return "\n".join(lines)


def timeline_report(timeline: Timeline) -> dict[str, object]:
    """Phần report.json mô tả timeline và các lệch quá dung sai."""
    return {
        "total_s": round(timeline.total_s, 3),
        "tolerance_s": timeline.tolerance,
        "scenes": [
            {
                "id": scene.scene_id,
                "start_s": round(scene.start_s, 3),
                "end_s": round(scene.end_s, 3),
                "actual_s": round(scene.duration_s, 3),
                "planned_s": round(scene.planned_s, 3),
                "drift_s": round(scene.drift_s, 3),
                "sentences": len(scene.sentences),
            }
            for scene in timeline.scenes
        ],
        "drifts": [drift.as_dict() for drift in timeline.drifts()],
    }
