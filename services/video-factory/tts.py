#!/usr/bin/env python3
"""Giao diện TTS của Video Factory: ``tts(text, voice) -> wav path + duration``.

Engine thật (VieNeu-TTS v3 Turbo bản Apache 2.0) do T008 chọn và tích hợp; ở PR này
chỉ có:

- ``SilentTTS``: TTS giả dùng trong test, sinh WAV im lặng bằng ``wave`` (stdlib).
- ``VieNeuTTS``: adapter stub báo lỗi rõ ràng, không giả vờ đã có model.

Mọi engine phải ghi file WAV vào thư mục làm việc của lần dựng và trả thời lượng
thật của file. Container Video Factory không có mạng.
"""
from __future__ import annotations

import hashlib
import math
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence


class TTSError(Exception):
    """Không tổng hợp được giọng đọc."""


class TTSUnavailableError(TTSError):
    """Engine chưa được tích hợp trong môi trường này."""


@dataclass(frozen=True)
class TTSResult:
    path: Path
    duration: float


class TTSEngine(Protocol):
    name: str

    def tts(self, text: str, voice: str) -> TTSResult:
        ...


class SilentTTS:
    """TTS giả: WAV im lặng, độ dài xác định theo số ký tự (dùng cho test/CI).

    ``seconds_per_char`` cố định để test tự tính trước thời lượng từng cảnh; không
    phụ thuộc model, mạng hay file mẫu.
    """

    name = "silent"

    def __init__(
        self,
        output_dir: str | Path,
        *,
        seconds_per_char: float = 0.05,
        min_seconds: float = 0.2,
        sample_rate: int = 24_000,
    ) -> None:
        if seconds_per_char <= 0:
            raise ValueError("seconds_per_char phải > 0")
        if min_seconds <= 0:
            raise ValueError("min_seconds phải > 0")
        self._dir = Path(output_dir)
        self._rate = int(sample_rate)
        self._per_char = float(seconds_per_char)
        self._min = float(min_seconds)
        self._counter = 0

    def duration_for(self, text: str) -> float:
        return max(self._min, len(text) * self._per_char)

    def tts(self, text: str, voice: str) -> TTSResult:
        if not isinstance(text, str) or not text.strip():
            raise TTSError("text phải là chuỗi không rỗng")
        self._dir.mkdir(parents=True, exist_ok=True)
        duration = self.duration_for(text)
        frames = max(1, int(round(duration * self._rate)))
        digest = hashlib.sha256(f"{voice}\0{text}\0{self._counter}".encode("utf-8")).hexdigest()[:12]
        self._counter += 1
        path = self._dir / f"tts-{self._counter:04d}-{digest}.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(self._rate)
            handle.writeframes(b"\x00\x00" * frames)
        return TTSResult(path=path, duration=frames / self._rate)


class VieNeuTTS:
    """Adapter stub cho VieNeu-TTS; T008 quyết định engine và giấy phép thật.

    Cố ý báo lỗi thay vì trả video không có tiếng: pipeline phải dừng với lý do rõ
    ràng cho tới khi model và cách chạy trên server được chốt.
    """

    name = "vieneu"

    def __init__(self, model_dir: str | Path | None = None) -> None:
        self.model_dir = Path(model_dir) if model_dir is not None else None

    def tts(self, text: str, voice: str) -> TTSResult:
        raise TTSUnavailableError(
            "VieNeu-TTS chưa được tích hợp trong PR này (T008 chọn engine/giấy phép, "
            "T028 đo trên server). Đặt engine thật qua tham số tts= của RenderWorker; "
            "không dùng TTS giả cho video thật."
        )


def _wave_params(path: Path) -> tuple[int, int, int]:
    try:
        with wave.open(str(path), "rb") as handle:
            return handle.getnchannels(), handle.getsampwidth(), handle.getframerate()
    except (OSError, wave.Error) as exc:
        raise TTSError(f"không đọc được WAV {path.name}: {exc}") from None


def concat_wavs(paths: Sequence[str | Path], out_path: str | Path) -> float:
    """Ghép các WAV cùng định dạng thành một file; trả tổng thời lượng (giây)."""
    if not paths:
        raise TTSError("không có file WAV để ghép")
    resolved = [Path(path) for path in paths]
    params = _wave_params(resolved[0])
    for path in resolved[1:]:
        if _wave_params(path) != params:
            raise TTSError("các file WAV phải cùng số kênh, độ sâu mẫu và sample rate")
    channels, sample_width, rate = params
    output = Path(out_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    frames = 0
    try:
        with wave.open(str(output), "wb") as target:
            target.setnchannels(channels)
            target.setsampwidth(sample_width)
            target.setframerate(rate)
            for path in resolved:
                with wave.open(str(path), "rb") as source:
                    data = source.readframes(source.getnframes())
                    target.writeframes(data)
                    frames += source.getnframes()
    except (OSError, wave.Error) as exc:
        raise TTSError(f"không ghép được WAV: {exc}") from None
    if frames <= 0:
        raise TTSError("WAV đầu ra rỗng")
    return frames / float(rate)


def wav_duration(path: str | Path) -> float:
    """Đọc thời lượng thật của file WAV; dùng để kiểm tra engine trả đúng."""
    channels, sample_width, rate = _wave_params(Path(path))
    try:
        with wave.open(str(path), "rb") as handle:
            frames = handle.getnframes()
    except (OSError, wave.Error) as exc:
        raise TTSError(f"không đọc được WAV {path}: {exc}") from None
    if channels <= 0 or sample_width <= 0 or rate <= 0 or frames <= 0:
        raise TTSError("WAV không hợp lệ hoặc rỗng")
    duration = frames / float(rate)
    if not math.isfinite(duration):
        raise TTSError("thời lượng WAV không hợp lệ")
    return duration
