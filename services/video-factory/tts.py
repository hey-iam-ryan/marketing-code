#!/usr/bin/env python3
"""Giao diện TTS của Video Factory: ``tts(text, voice) -> wav path + duration``.

Engine thật là VieNeu-TTS v3 Turbo (quyết định D3 ngày 2026-11-13: SDK
``vieneu==3.8.4``, ONNX trên CPU, Apache-2.0):

- ``SilentTTS``: TTS giả dùng trong test, sinh WAV im lặng bằng ``wave`` (stdlib).
- ``VieNeuTTS``: adapter SDK, nạp lười, model lấy từ ``VIENEU_MODEL_DIR`` mount chỉ
  đọc (container không có mạng).

Mọi engine phải ghi file WAV vào thư mục làm việc của lần dựng và trả thời lượng
thật của file. Container Video Factory không có mạng.
"""
from __future__ import annotations

import hashlib
import inspect
import logging
import math
import os
import re
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

DEFAULT_VIENEU_THREADS = 2
VIENEU_MODEL_DIR_ENV = "VIENEU_MODEL_DIR"
VIENEU_THREADS_ENV = "VIENEU_THREADS"
DEFAULT_VOICE_NAMES = frozenset({"", "default", "vieneu-default"})

logger = logging.getLogger(__name__)
_LOG_PATH_RE = re.compile(
    r"(?:[A-Za-z]:)?(?:[\\/][^\s\\/\"']+)+|(?:[^\s\\/\"']+[\\/])+[^\s\\/\"']+"
)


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


def _accepts_kwarg(callable_obj: object, name: str) -> bool:
    """True nếu constructor nhận tham số ``name`` (kể cả qua ``**kwargs``)."""
    try:
        parameters = inspect.signature(callable_obj).parameters
    except (TypeError, ValueError):
        return False
    if any(param.kind is inspect.Parameter.VAR_KEYWORD for param in parameters.values()):
        return True
    return name in parameters


def _thread_limit(raw: object) -> int:
    """Số thread ONNX hợp lệ; giá trị thiếu/sai quay về mặc định 2."""
    if raw is None:
        raw = os.environ.get(VIENEU_THREADS_ENV)
    if isinstance(raw, bool):
        return DEFAULT_VIENEU_THREADS
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_VIENEU_THREADS
    return value if value > 0 else DEFAULT_VIENEU_THREADS


def _thread_error(exc: TypeError) -> bool:
    """True nếu TypeError đến từ tham số ``threads`` của SDK."""
    return "thread" in str(exc).casefold()


def _basename_paths(text: str) -> str:
    """Rút mọi đường dẫn trong thông báo lỗi về basename để không lộ path."""
    def replace(match: re.Match[str]) -> str:
        token = match.group(0).rstrip(".,;:)]}\"'")
        return re.split(r"[\\/]", token)[-1] or match.group(0)

    return _LOG_PATH_RE.sub(replace, text)


def _log_failure(action: str, exc: BaseException) -> None:
    """Một dòng lỗi đã làm sạch: loại exception + basename, không full path."""
    detail = " ".join(_basename_paths(str(exc)).split()) or "(không có thông điệp)"
    logger.error("%s: %s: %s", action, type(exc).__name__, detail)


class VieNeuTTS:
    """Adapter VieNeu-TTS v3 Turbo qua SDK ``vieneu`` (ONNX/CPU), nạp lười.

    Model + tokenizer phải có sẵn trong thư mục ``VIENEU_MODEL_DIR`` (mount chỉ đọc):
    container không có mạng nên adapter đặt ``HF_HUB_OFFLINE=1`` và trỏ
    ``HF_HOME``/``HUGGINGFACE_HUB_CACHE`` vào đó trước khi import SDK. Thiếu thư mục
    hoặc package thì báo ``TTSUnavailableError`` nêu rõ setting/package. Thread ONNX
    giới hạn bởi ``VIENEU_THREADS`` (mặc định 2). ``voice`` rỗng/``default``/
    ``vieneu-default`` dùng giọng mặc định của SDK; tên khác được truyền nguyên.
    """

    name = "vieneu"

    def __init__(
        self,
        output_dir: str | os.PathLike[str],
        *,
        model_dir: str | os.PathLike[str] | None = None,
        threads: int | None = None,
        voice: str | None = None,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.model_dir = (
            Path(model_dir) if model_dir is not None and str(model_dir).strip() else None
        )
        self.threads = _thread_limit(threads)
        self.threads_passed = False
        self.voice = (voice or "").strip() or None
        self._backend: object | None = None
        self._counter = 0

    def tts(self, text: str, voice: str) -> TTSResult:
        if not isinstance(text, str) or not text.strip():
            raise TTSError("text phải là chuỗi không rỗng")
        backend = self._backend if self._backend is not None else self._load_backend()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._counter += 1
        path = self.output_dir / f"vieneu-{self._counter:04d}.wav"
        preset = (voice or "").strip()
        if preset in DEFAULT_VOICE_NAMES:
            preset = self.voice or ""
        kwargs: dict[str, object] = {"text": text}
        if preset:
            kwargs["voice"] = preset
        try:
            audio = backend.infer(**kwargs)  # type: ignore[attr-defined]
            backend.save(audio, str(path))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 - lỗi SDK không được lộ path ra ngoài
            path.unlink(missing_ok=True)
            _log_failure(f"VieNeu không tổng hợp được câu {self._counter}", exc)
            raise TTSError(
                f"VieNeu không tổng hợp được câu {self._counter} "
                f"({type(exc).__name__}); xem log worker (stderr)"
            ) from None
        if not path.is_file():
            logger.error("VieNeu không ghi được WAV cho câu %s", self._counter)
            raise TTSError(f"VieNeu không ghi được WAV cho câu {self._counter}")
        try:
            duration = wav_duration(path)
        except TTSError:
            path.unlink(missing_ok=True)
            raise
        return TTSResult(path=path, duration=duration)

    def _model_directory(self) -> Path:
        raw: object = self.model_dir
        if raw is None:
            raw = os.environ.get(VIENEU_MODEL_DIR_ENV)
        text = str(raw or "").strip()
        if not text:
            logger.error("không nạp được VieNeu: thiếu cấu hình %s", VIENEU_MODEL_DIR_ENV)
            raise TTSUnavailableError(
                f"thiếu cấu hình {VIENEU_MODEL_DIR_ENV}: trỏ tới thư mục cache model "
                "VieNeu đã tải sẵn, mount chỉ đọc vào container (xem README Video Factory)"
            )
        directory = Path(text).expanduser()
        if not directory.is_dir():
            logger.error(
                "không nạp được VieNeu: không thấy thư mục model (%s)",
                VIENEU_MODEL_DIR_ENV,
            )
            raise TTSUnavailableError(
                f"không thấy thư mục model VieNeu ({VIENEU_MODEL_DIR_ENV}): tải model "
                "trên server rồi mount chỉ đọc vào container (xem README Video Factory)"
            )
        return directory

    def _load_backend(self) -> object:
        directory = self._model_directory()
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["HF_HOME"] = str(directory)
        os.environ["HF_HUB_CACHE"] = str(directory / "hub")
        os.environ["HUGGINGFACE_HUB_CACHE"] = str(directory / "hub")
        os.environ.setdefault("OMP_NUM_THREADS", str(self.threads))
        try:
            from vieneu import Vieneu  # type: ignore[import-not-found]
        except ImportError:
            logger.error("không nạp được VieNeu: thiếu package 'vieneu'")
            raise TTSUnavailableError(
                "chưa cài package 'vieneu' trong môi trường Python này; image "
                "Video Factory có vieneu==3.8.4 trong /opt/video-factory/venv — chạy "
                "worker bằng python của venv và mount model "
                f"qua {VIENEU_MODEL_DIR_ENV} (xem README)"
            ) from None
        kwargs: dict[str, object] = {"backend": "onnx"}
        if _accepts_kwarg(Vieneu, "threads"):
            kwargs["threads"] = self.threads
        else:
            logger.warning(
                "VieNeu không nhận tham số threads; giới hạn %s=%s không được áp dụng",
                VIENEU_THREADS_ENV,
                self.threads,
            )
        try:
            backend = Vieneu(**kwargs)
        except TypeError as exc:
            if "threads" not in kwargs or not _thread_error(exc):
                _log_failure("không nạp được VieNeu", exc)
                raise TTSError(
                    f"không nạp được VieNeu ({type(exc).__name__}); "
                    "xem log worker (stderr)"
                ) from None
            logger.warning(
                "VieNeu không nhận tham số threads; giới hạn %s=%s không được áp dụng",
                VIENEU_THREADS_ENV,
                self.threads,
            )
            kwargs.pop("threads")
            try:
                backend = Vieneu(**kwargs)
            except TypeError as retry_exc:
                _log_failure("không nạp được VieNeu", retry_exc)
                raise TTSError(
                    f"không nạp được VieNeu ({type(retry_exc).__name__}); "
                    "xem log worker (stderr)"
                ) from None
            except Exception as retry_exc:  # noqa: BLE001 - lỗi model/quyền phải báo rõ
                _log_failure("không nạp được VieNeu", retry_exc)
                raise TTSUnavailableError(
                    f"không nạp được VieNeu ({type(retry_exc).__name__}); "
                    f"xem log worker (stderr) và kiểm tra {VIENEU_MODEL_DIR_ENV}"
                ) from None
        except Exception as exc:  # noqa: BLE001 - lỗi model/quyền phải báo rõ
            _log_failure("không nạp được VieNeu", exc)
            raise TTSUnavailableError(
                f"không nạp được VieNeu ({type(exc).__name__}); "
                f"xem log worker (stderr) và kiểm tra {VIENEU_MODEL_DIR_ENV}"
            ) from None
        else:
            self.threads_passed = "threads" in kwargs
        self._backend = backend
        return backend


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
        raise TTSError(f"không đọc được WAV {Path(path).name}: {exc}") from None
    if channels <= 0 or sample_width <= 0 or rate <= 0 or frames <= 0:
        raise TTSError("WAV không hợp lệ hoặc rỗng")
    duration = frames / float(rate)
    if not math.isfinite(duration):
        raise TTSError("thời lượng WAV không hợp lệ")
    return duration
