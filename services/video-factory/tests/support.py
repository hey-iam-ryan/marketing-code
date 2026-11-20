"""Helper dùng chung cho test Video Factory: không mạng, không model, không ffmpeg."""
from __future__ import annotations

import json
import math
import pathlib
import struct
import sys
import wave
from typing import Mapping

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
VIDEO_FACTORY = REPO_ROOT / "services" / "video-factory"
if str(VIDEO_FACTORY) not in sys.path:
    sys.path.insert(0, str(VIDEO_FACTORY))

import presets  # noqa: E402
import protocol  # noqa: E402
import static_check  # noqa: E402
import timing  # noqa: E402

CONTENT_ID = "vn-0001"
SAMPLE_RATE = 24_000


def scene_section(scene_id: str, duration: float, start: float, body: str = "") -> str:
    return (
        f'<section class="scene clip" data-scene-id="{scene_id}" data-start="{start}" '
        f'data-duration="{duration}" '
        f'style="--start: {start}s; --d: {duration}s;">{body}</section>'
    )


def composition(scenes, *, extra: str = "") -> str:
    cursor = 0.0
    sections = []
    for scene_id, duration in scenes:
        sections.append(scene_section(scene_id, duration, cursor))
        cursor += duration
    return presets.build_shell("\n".join(sections) + extra, cursor)


def script_doc() -> dict:
    return {
        "version": 1,
        "video": {
            "id": CONTENT_ID,
            "title": "Chuyện thử",
            "channel": "vn",
            "format": "short",
            "frame": "chuyen-la",
            "hook": "Một câu mở đầu",
            "unique_value": "Kể lại kèm bản đồ dựng bằng code",
            "ai_disclosure": {
                "synthetic_voice": True,
                "synthetic_images": False,
                "label": "Giọng đọc tạo bằng AI",
            },
            "facts": [
                {
                    "text": "Tình tiết thử",
                    "sources": ["https://a.example/mot", "https://b.example/mot"],
                }
            ],
        },
        "scenes": [
            {
                "id": "s1",
                "duration_s": 4,
                "narration": "Mở đầu câu chuyện.",
                "visual": {
                    "type": "text_card",
                    "description": "Thẻ chữ mở đầu",
                    "on_screen_text": "Mở đầu câu chuyện",
                    "text_render": "template",
                },
            },
            {
                "id": "s2",
                "duration_s": 5,
                "narration": "Ảnh tin tức cho thấy sự việc.",
                "visual": {
                    "type": "news_image",
                    "description": "Ảnh tin tức",
                    "asset": {
                        "source": "https://example.org/anh",
                        "license": "fair-use-claim",
                    },
                },
            },
            {
                "id": "s3",
                "duration_s": 4,
                "narration": "Bản đồ cho thấy vị trí.",
                "visual": {"type": "map_code", "description": "Bản đồ dựng bằng code"},
            },
        ],
    }


def planned_durations(script: Mapping) -> dict[str, float]:
    return {str(scene["id"]): float(scene["duration_s"]) for scene in script["scenes"]}


def sentence_durations(script: Mapping) -> dict[str, list[float]]:
    """Mỗi cảnh mẫu có một câu, thời lượng đúng bằng duration_s."""
    return {
        str(scene["id"]): [float(scene["duration_s"])] for scene in script["scenes"]
    }


def write_tiny_wav(path: str | pathlib.Path) -> pathlib.Path:
    """Write a valid, short silent WAV in the test temp directory."""
    target = pathlib.Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24_000)
        handle.writeframes(b"\x00\x00" * 240)
    return target


def write_tone_wav(
    path: str | pathlib.Path,
    *,
    frequency: float,
    amplitude: float,
    duration_s: float,
    active: tuple[float, float] | None = None,
    sample_rate: int = 48_000,
) -> pathlib.Path:
    """Write a short, non-silent 16-bit PCM tone; ``active`` windows it in time.

    Integration tests need a measurable signal: loudness, ducking depth and the
    delayed effect can only be asserted on audio that is not silence.
    """
    target = pathlib.Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    count = round(duration_s * sample_rate)
    samples = bytearray()
    for index in range(count):
        time_s = index / sample_rate
        enabled = active is None or active[0] <= time_s < active[1]
        sample = (
            round(32767 * amplitude * math.sin(2 * math.pi * frequency * time_s))
            if enabled
            else 0
        )
        samples.extend(struct.pack("<h", sample))
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(samples)
    return target


class RecordingTTS:
    """TTS giả ghi WAV im lặng; chia đều duration_s của cảnh cho các câu."""

    name = "recording-fake"

    def __init__(self, script: Mapping, output_dir: str | pathlib.Path) -> None:
        self._dir = pathlib.Path(output_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self.calls: list[tuple[str, str]] = []
        self._queues: dict[str, list[tuple[str, float]]] = {}
        for scene in script["scenes"]:
            scene_id = str(scene["id"])
            sentences = timing.split_sentences(str(scene.get("narration") or ""))
            duration = float(scene["duration_s"])
            each = duration / max(1, len(sentences))
            self._queues[scene_id] = [(sentence, each) for sentence in sentences]

    def tts(self, text: str, voice: str):
        from tts import TTSResult

        self.calls.append((text, voice))
        duration = 1.0
        for queue in self._queues.values():
            for index, (sentence, length) in enumerate(queue):
                if sentence == text:
                    duration = length
                    queue.pop(index)
                    break
        frames = max(1, int(round(duration * SAMPLE_RATE)))
        path = self._dir / f"tts-{len(self.calls):04d}.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(SAMPLE_RATE)
            handle.writeframes(b"\x00\x00" * frames)
        return TTSResult(path=path, duration=frames / SAMPLE_RATE)


class FakeRenderer:
    name = "fake"

    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[dict[str, object]] = []
        self.fail = fail

    def render(
        self, composition, out, *, audio=None, audio_plan=None, duration_s=None
    ):  # noqa: ANN001
        out = pathlib.Path(out)
        self.calls.append(
            {
                "composition": str(composition),
                "out": str(out),
                "audio": str(audio or ""),
                "audio_plan": audio_plan,
                "duration_s": duration_s,
            }
        )
        if self.fail:
            out.write_bytes(b"PARTIAL")
            from renderer import RenderFailed

            raise RenderFailed("fake renderer lỗi có chủ đích")
        out.write_bytes(b"FAKE-MP4" + pathlib.Path(composition).read_bytes()[:16])
        from renderer import AudioRenderResult

        # This renderer writes a placeholder MP4 and never runs the audio mix.
        return AudioRenderResult()


def make_package(
    root: str | pathlib.Path,
    *,
    script: Mapping | None = None,
    html: str | None = None,
    request: Mapping | None = None,
    assets: Mapping[str, bytes] | None = None,
    content_id: str = CONTENT_ID,
) -> pathlib.Path:
    payload = dict(script or script_doc())
    directory = pathlib.Path(root) / content_id
    (directory / "assets").mkdir(parents=True, exist_ok=True)
    for name, data in (assets or {"s2-news.jpg": b"JPEG"}).items():
        (directory / "assets" / name).write_bytes(data)
    (directory / "script.yaml").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    durations = planned_durations(payload)
    (directory / protocol.COMPOSITION_NAME).write_text(
        html if html is not None else composition(list(durations.items())),
        encoding="utf-8",
    )
    request_payload = {
        "version": protocol.REQUEST_VERSION,
        "content_id": content_id,
        "composition": protocol.COMPOSITION_NAME,
        "script": protocol.SCRIPT_NAME,
        "voice": "test-voice",
        "assets": ["assets/s2-news.jpg"],
        "scene_durations": durations,
        "motion": {"role": "motion", "model": "fake/model:free", "requests": 1, "tokens": 120, "tokens_estimated": True},
        "repairs": 0,
        "preset_scenes": [],
        "created_at": "2026-11-11T00:00:00+00:00",
    }
    if request:
        request_payload.update(dict(request))
    protocol.atomic_write_json(directory / protocol.REQUEST_NAME, request_payload)
    return directory
