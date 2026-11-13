#!/usr/bin/env python3
"""POC giọng đọc tiếng Việt cho Shorts (T008): VieNeu vs Kokoro vs tự thu âm.

Bộ này **đo trên server**, không chạy trong CI và không tự tải model ở đây:

- Cùng một đoạn văn mẫu chia câu như pipeline (``timing.split_sentences``).
- Mỗi engine tổng hợp từng câu, runner đo **thời lượng WAV thật** bằng ``wave``,
  thời gian tổng hợp, RTF, peak RSS và thông số máy.
- Ghi WAV từng câu + ``full.wav`` + ``report.md`` + ``report.json`` ra thư mục
  ``--out``; từ chối thư mục nằm trong repo.

Chỉ thư viện chuẩn ở cấp module. Thư viện engine (``vieneu``) được import bên
trong adapter, chỉ khi chọn engine đó. Kokoro không hỗ trợ tiếng Việt chính thức
nên bị bỏ qua có chủ đích, không import hay tải model.

Chạy trên server bằng ``bash scripts/voice-poc.sh`` (xem README Video Factory).
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import inspect
import json
import os
import platform
import re
import resource
import shutil
import sys
import time
from pathlib import Path
from typing import Callable, Mapping, Sequence

from timing import split_sentences
from tts import (
    SilentTTS,
    TTSEngine,
    TTSError,
    TTSResult,
    TTSUnavailableError,
    concat_wavs,
    wav_duration,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SDK_DEFAULT_VIENEU_MODEL = "pnnbao-ump/VieNeu-TTS-v3-Turbo"
DEFAULT_PACKAGES_ROOT = "/packages"
DEFAULT_ENGINES = "vieneu,kokoro,recorded"
WORDS_PER_SECOND = 4.2
SAIGON_TZ = dt.timezone(dt.timedelta(hours=7), "Asia/Saigon")

SAMPLE_TEXT = """Chuyện là thế này: thị trấn nhỏ giữ cuốn sổ ghi chuyện lạ.
Nghe có vẻ bịa, nhưng mình kể đúng những gì cuốn sổ ghi.
Trang đầu kể về chiếc đồng hồ ở tháp chuông luôn chậm đúng bảy phút.
Không ai sửa được, dù người thợ giỏi nhất vùng đã thử ba lần.
Rồi một buổi sáng, cả thị trấn thấy chiếc đồng hồ chạy đúng.
Cùng lúc, cái giếng giữa quảng trường cạn khô sau bốn mươi năm.
Người ta nói hai chuyện ấy chẳng liên quan gì đến nhau.
Nhưng cuốn sổ ghi chúng trên cùng một trang, cùng một nét mực.
Một cậu bé bán báo phát hiện ra điều lạ hơn.
Mỗi lần thị trấn có khách lạ, đồng hồ lại chậm thêm một phút.
Khách càng ở lâu, kim đồng hồ càng như ngập ngừng.
Dân làng để ý, rồi họ lập một bảng theo dõi nhỏ.
Sau ba tháng, bảng ấy cho thấy một quy luật rất rõ.
Không phải khách lạ làm đồng hồ chậm.
Chính nỗi lo của dân làng khiến kim đồng hồ ngập ngừng.
Hóa ra, chiếc đồng hồ chỉ phản chiếu điều cả thị trấn đang nghĩ.
Các bạn thử đoán xem, điều gì xảy ra khi cả làng nhìn một hướng.
Và câu chuyện cứ thế được ghi tiếp, cho tới khi chẳng ai nhớ nổi."""

PRESET_VOICE_HINT = (
    'SDK VieNeu báo cần giọng preset: chạy lại với --voice "<tên giọng>" '
    "(xem danh sách bằng vieneu.list_preset_voices() trong tài liệu SDK)."
)

KOKORO_NOTE = (
    "Kokoro (hexgrad/Kokoro-82M) không hỗ trợ tiếng Việt chính thức: model card "
    "chỉ liệt kê 8 ngôn ngữ en/es/fr/hi/it/ja/pt/zh. POC bỏ qua engine này và "
    "không tải model; muốn thử bản cộng đồng thì phải xác minh giấy phép/chất lượng riêng."
)


class PocError(RuntimeError):
    """POC không chạy được hoặc không có kết quả dùng được."""


class UnsafeOutputError(PocError):
    """Thư mục ra nằm trong repo, nơi không được ghi media."""


class EngineSkipped(PocError):
    """Engine bị bỏ qua có chủ đích (không hỗ trợ tiếng Việt, thiếu dữ liệu)."""


def _missing_preset_voice(exc: Exception) -> bool:
    """Nhận diện lỗi SDK đòi giọng preset (message chưa được xác minh)."""
    message = f"{type(exc).__name__}: {exc}".lower()
    if "voice" not in message and "giọng" not in message:
        return False
    if isinstance(exc, KeyError):
        return True
    return any(
        token in message
        for token in ("preset", "required", "not found", "missing", "provide", "invalid", "chưa", "cần")
    )


def _accepts_kwarg(callable_obj: object, name: str) -> bool:
    """True nếu constructor nhận tham số ``name`` (kể cả qua **kwargs)."""
    try:
        parameters = inspect.signature(callable_obj).parameters
    except (TypeError, ValueError):
        return False
    if any(param.kind is inspect.Parameter.VAR_KEYWORD for param in parameters.values()):
        return True
    return name in parameters


def split_sample_sentences(text: str = SAMPLE_TEXT) -> list[str]:
    return split_sentences(text)


def estimate_sample_seconds(
    text: str = SAMPLE_TEXT, words_per_second: float = WORDS_PER_SECOND
) -> float:
    """Ước tính độ dài lời kể, chỉ để ghi chú; số đo thật lấy từ WAV."""
    if words_per_second <= 0:
        raise ValueError("words_per_second phải > 0")
    return round(len(text.split()) / words_per_second, 1)


def ensure_outside_repo(out_dir: str | os.PathLike[str]) -> Path:
    """Đường dẫn tuyệt đối, không nằm trong repo (media không được commit)."""
    resolved = Path(out_dir).expanduser().resolve()
    repo = REPO_ROOT.resolve()
    if resolved == repo or repo in resolved.parents:
        raise UnsafeOutputError(
            f"thư mục ra {resolved} nằm trong repo; chọn thư mục ngoài repo, "
            "ví dụ $HOME/voice-poc/out"
        )
    return resolved


def default_out_dir() -> Path:
    """Mặc định dưới volume packages, không bao giờ trong repo."""
    return Path(os.environ.get("PACKAGES_ROOT", DEFAULT_PACKAGES_ROOT)) / "voice-poc"


def _meminfo_mb() -> tuple[int | None, int | None]:
    total = free = None
    try:
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                key, _, rest = line.partition(":")
                value = rest.strip().split()
                if not value:
                    continue
                if key == "MemTotal":
                    total = int(value[0]) // 1024
                elif key == "MemAvailable":
                    free = int(value[0]) // 1024
    except OSError:
        pass
    if total is None:
        try:
            total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") // (1024 * 1024)
        except (OSError, ValueError):
            total = None
    return total, free


def _peak_rss_mb() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return round(usage / (1024 * 1024), 1)
    return round(usage / 1024, 1)


def host_info(out_dir: Path) -> dict[str, object]:
    total_ram, free_ram = _meminfo_mb()
    try:
        disk_free_gb: float | None = round(shutil.disk_usage(out_dir).free / (1024**3), 1)
    except OSError:
        disk_free_gb = None
    return {
        "platform": platform.platform(),
        "system": platform.system(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "ram_mb": total_ram,
        "ram_free_mb": free_ram,
        "disk_free_gb": disk_free_gb,
    }


class RecordedEngine:
    """Đo file WAV do Giám đốc tự thu, sắp tự nhiên (1, 2, 10), bỏ qua output POC."""

    name = "recorded"

    def __init__(self, directory: str | os.PathLike[str]) -> None:
        self.directory = Path(directory).expanduser()
        self._files: list[Path] | None = None
        self._index = 0

    def _discover(self) -> list[Path]:
        if not self.directory.is_dir():
            raise EngineSkipped(
                f"không thấy thư mục thu âm {self.directory}; đặt file WAV vào đó "
                "theo đúng thứ tự câu (01.wav, 02.wav, ...) hoặc bỏ engine recorded"
            )
        files: list[Path] = []
        for path in self.directory.iterdir():
            if not path.is_file() or path.suffix.lower() != ".wav":
                continue
            name = path.name.lower()
            # Không đọc lại WAV do chính POC sinh ra trong lần chạy trước.
            if name == "full.wav" or name.startswith("sentence-"):
                continue
            files.append(path)
        files.sort(key=self._natural_key)
        if not files:
            raise EngineSkipped(
                f"không có file WAV trong {self.directory}; đặt file theo đúng thứ tự "
                "câu (01.wav, 02.wav, ...)"
            )
        return files

    @staticmethod
    def _natural_key(path: Path) -> tuple[tuple[int, object], ...]:
        parts = re.split(r"(\d+)", path.name.lower())
        return tuple((0, int(part)) if part.isdigit() else (1, part) for part in parts)

    def check_available(self) -> None:
        self._files = self._discover()
        for path in self._files:
            try:
                wav_duration(path)
            except TTSError as exc:
                raise EngineSkipped(f"file thu âm {path.name} không đọc được: {exc}") from exc

    def prepare(self, sentence_count: int) -> None:
        if self._files is None:
            self.check_available()
        assert self._files is not None
        if len(self._files) != sentence_count:
            raise EngineSkipped(
                f"cần đúng {sentence_count} file WAV cho {sentence_count} câu, "
                f"thư mục {self.directory} có {len(self._files)} file"
            )

    def tts(self, text: str, voice: str) -> TTSResult:
        if self._files is None:
            self.check_available()
        assert self._files is not None
        if self._index >= len(self._files):
            raise TTSError(
                f"hết file thu âm sau {self._index} câu; cần thêm WAV trong {self.directory}"
            )
        path = self._files[self._index]
        self._index += 1
        return TTSResult(path=path, duration=wav_duration(path))


class KokoroEngine:
    """Kokoro bị bỏ qua: không có tiếng Việt chính thức.

    Cố ý không import ``kokoro`` để không tải model hay kéo dependency.
    """

    name = "kokoro"

    def __init__(self, output_dir: str | os.PathLike[str] | None = None) -> None:
        self.output_dir = Path(output_dir) if output_dir is not None else None

    def check_available(self) -> None:
        raise EngineSkipped(KOKORO_NOTE)

    def tts(self, text: str, voice: str) -> TTSResult:
        raise EngineSkipped(KOKORO_NOTE)


class VieNeuEngine:
    """Adapter VieNeu-TTS qua SDK chính thức ``vieneu``, chạy CPU/ONNX.

    API đã đối chiếu tài liệu chính thức: ``from vieneu import Vieneu``,
    ``Vieneu(backend="onnx")``, ``infer(text=..., voice=...)``,
    ``save(audio, path)``. Mặc định để SDK chọn VieNeu-TTS **v3 Turbo**
    (``pnnbao-ump/VieNeu-TTS-v3-Turbo``, Apache-2.0); SDK cũng tải tokenizer
    ``OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX`` (giấy phép theo model card,
    **cần xác minh**). Không dùng biến thể 0.3B (CC BY-NC) làm mặc định.
    """

    name = "vieneu"

    def __init__(
        self,
        output_dir: str | os.PathLike[str],
        *,
        model_id: str | None = None,
        device: str = "cpu",
        threads: int | None = None,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.model_id = model_id or None
        self.device = device
        self.threads = threads
        self.threads_passed = False
        self._backend: object | None = None
        self._counter = 0

    def check_available(self) -> None:
        if self._backend is not None:
            return
        if self.device != "cpu":
            raise TTSUnavailableError("POC này chỉ đo CPU; dùng --device cpu")
        try:
            from vieneu import Vieneu  # type: ignore[import-not-found]
        except ImportError as exc:
            raise TTSUnavailableError(
                "chưa cài package 'vieneu'; chạy bash scripts/voice-poc.sh trên server "
                "(script cài bản pin ngoài repo) hoặc pip install 'vieneu==3.8.4' "
                "trong venv riêng"
            ) from exc
        kwargs: dict[str, object] = {"backend": "onnx"}
        if self.model_id:
            kwargs["backbone_repo"] = self.model_id
        self.threads_passed = False
        if self.threads is not None and _accepts_kwarg(Vieneu, "threads"):
            kwargs["threads"] = int(self.threads)
            self.threads_passed = True
        try:
            self._backend = Vieneu(**kwargs)
        except TypeError as exc:
            if "threads" in kwargs:
                kwargs.pop("threads")
                self.threads_passed = False
                try:
                    self._backend = Vieneu(**kwargs)
                except TypeError as retry_exc:
                    raise TTSUnavailableError(
                        "API package 'vieneu' không nhận tham số POC đang dùng "
                        f"({sorted(kwargs)}); bỏ --model-id hoặc xác minh lại "
                        f"phiên bản/API trên server: {retry_exc}"
                    ) from retry_exc
            else:
                raise TTSUnavailableError(
                    "API package 'vieneu' không nhận tham số POC đang dùng "
                    f"({sorted(kwargs)}); bỏ --model-id hoặc xác minh lại phiên bản/API "
                    f"trên server: {exc}"
                ) from exc
        except Exception as exc:  # noqa: BLE001 - lỗi model/quyền/mạng phải báo rõ
            raise TTSUnavailableError(f"không nạp được VieNeu: {exc}") from exc

    def tts(self, text: str, voice: str) -> TTSResult:
        self.check_available()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._counter += 1
        path = self.output_dir / f"vieneu-{self._counter:03d}.wav"
        kwargs: dict[str, object] = {"text": text}
        if voice and voice not in {"default", "vieneu-default"}:
            kwargs["voice"] = voice
        assert self._backend is not None
        try:
            audio = self._backend.infer(**kwargs)  # type: ignore[attr-defined]
            self._backend.save(audio, str(path))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 - lỗi tổng hợp phải dừng engine
            if _missing_preset_voice(exc):
                raise TTSError(f"{PRESET_VOICE_HINT} Lỗi gốc: {exc}") from exc
            raise TTSError(f"VieNeu không tổng hợp được câu {self._counter}: {exc}") from exc
        if not path.is_file():
            raise TTSError(f"VieNeu không ghi được WAV {path}")
        return TTSResult(path=path, duration=wav_duration(path))

    def close(self) -> None:
        backend = self._backend
        self._backend = None
        close = getattr(backend, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001 - đóng model lỗi không làm hỏng báo cáo
                pass


@dataclasses.dataclass(frozen=True)
class CliOptions:
    model_id: str | None = None
    device: str = "cpu"
    threads: int | None = None
    recorded_dir: Path | None = None


Factory = Callable[[Path, CliOptions], object]


def _engine_factories() -> dict[str, Factory]:
    return {
        "vieneu": lambda run_dir, options: VieNeuEngine(
            run_dir / "vieneu" / "raw",
            model_id=options.model_id,
            device=options.device,
            threads=options.threads,
        ),
        "kokoro": lambda run_dir, options: KokoroEngine(run_dir / "kokoro" / "raw"),
        "recorded": lambda run_dir, options: RecordedEngine(
            options.recorded_dir if options.recorded_dir is not None else run_dir / "recorded"
        ),
        # Chỉ để kiểm tra kit không cần model; không phải mẫu thật.
        "fake": lambda run_dir, options: SilentTTS(run_dir / "fake" / "raw"),
    }


def _engine_entry(label: str, engine: object, voice: str) -> dict[str, object]:
    return {
        "name": label,
        "engine": getattr(engine, "name", type(engine).__name__),
        "voice": voice or "(mặc định của engine)",
        "model_id": getattr(engine, "model_id", None),
        "threads": getattr(engine, "threads", None),
        "threads_passed": getattr(engine, "threads_passed", None),
        "status": "ok",
        "reason": "",
        "sentences": 0,
        "durations_s": [],
        "audio_s": 0.0,
        "load_s": 0.0,
        "wall_s": 0.0,
        "rtf": None,
        "speedup": None,
        "peak_rss_mb": 0.0,
        "duration_mismatch_s": 0.0,
        "files": [],
    }


def compare_engines(
    engines: Sequence[tuple[str, TTSEngine]],
    out_dir: str | os.PathLike[str],
    *,
    sample_text: str = SAMPLE_TEXT,
    voice: str = "",
) -> dict[str, object]:
    """Chạy từng engine trên cùng đoạn văn; ghi báo cáo rồi trả dict."""
    out = ensure_outside_repo(out_dir)
    sentences = split_sentences(sample_text)
    if not sentences:
        raise PocError("đoạn văn mẫu rỗng")
    if not engines:
        raise PocError("chưa chọn engine nào")
    out.mkdir(parents=True, exist_ok=True)
    report: dict[str, object] = {
        "version": 1,
        "generated_at": dt.datetime.now(SAIGON_TZ).isoformat(timespec="seconds"),
        "host": host_info(out),
        "sample": {
            "text": sample_text,
            "sentences": sentences,
            "estimated_seconds": estimate_sample_seconds(sample_text),
        },
        "measurement": {
            "rtf": "thời gian tổng hợp / tổng thời lượng WAV; nhỏ hơn là nhanh hơn",
            "peak_rss": "đỉnh của cả tiến trình (engine sau có thể kế thừa đỉnh trước)",
        },
        "engines": [],
    }
    entries: list[dict[str, object]] = report["engines"]  # type: ignore[assignment]
    failures: list[str] = []

    for label, engine in engines:
        entry = _engine_entry(label, engine, voice)
        engine_dir = out / label
        engine_dir.mkdir(parents=True, exist_ok=True)
        loaded_at = time.perf_counter()
        try:
            check = getattr(engine, "check_available", None)
            if callable(check):
                check()
            prepare = getattr(engine, "prepare", None)
            if callable(prepare):
                prepare(len(sentences))
        except EngineSkipped as exc:
            entry.update(status="skipped", reason=str(exc), load_s=0.0)
            entries.append(entry)
            print(f"⏭  {label}: bỏ qua — {exc}")
            continue
        except TTSUnavailableError as exc:
            entry.update(status="failed", reason=str(exc), fatal=True)
            entry["load_s"] = round(time.perf_counter() - loaded_at, 3)
            entries.append(entry)
            failures.append(f"{label}: {exc}")
            print(f"❌ {label}: {exc}", file=sys.stderr)
            continue
        except Exception as exc:  # noqa: BLE001 - adapter lỗi phải dừng engine
            entry.update(status="failed", reason=f"{type(exc).__name__}: {exc}", fatal=True)
            entry["load_s"] = round(time.perf_counter() - loaded_at, 3)
            entries.append(entry)
            failures.append(f"{label}: {exc}")
            print(f"❌ {label}: {exc}", file=sys.stderr)
            continue
        entry["load_s"] = round(time.perf_counter() - loaded_at, 3)

        durations: list[float] = []
        mismatch = 0.0
        files: list[str] = []
        synth_wall = 0.0
        try:
            for index, sentence in enumerate(sentences, start=1):
                started = time.perf_counter()
                result = engine.tts(sentence, voice)
                synth_wall += time.perf_counter() - started
                actual = wav_duration(result.path)
                mismatch += abs(float(result.duration) - actual)
                destination = engine_dir / f"sentence-{index:02d}.wav"
                if result.path.resolve() != destination.resolve():
                    shutil.copyfile(result.path, destination)
                durations.append(round(actual, 3))
                files.append(f"{label}/sentence-{index:02d}.wav")
        except EngineSkipped as exc:
            entry.update(
                status="skipped",
                reason=str(exc),
                sentences=len(durations),
                durations_s=durations,
                audio_s=round(sum(durations), 3),
                wall_s=round(synth_wall, 3),
                duration_mismatch_s=round(mismatch, 3),
                peak_rss_mb=_peak_rss_mb(),
                files=files,
            )
            entries.append(entry)
            print(f"⏭  {label}: bỏ qua — {exc}")
            continue
        except Exception as exc:  # noqa: BLE001 - một engine lỗi không được che engine khác
            entry.update(
                status="failed",
                reason=str(exc),
                fatal=True,
                sentences=len(durations),
                durations_s=durations,
                audio_s=round(sum(durations), 3),
                wall_s=round(synth_wall, 3),
                duration_mismatch_s=round(mismatch, 3),
                peak_rss_mb=_peak_rss_mb(),
                files=files,
            )
            entries.append(entry)
            failures.append(f"{label}: {exc}")
            print(f"❌ {label}: {exc}", file=sys.stderr)
            continue

        audio_s = sum(durations)
        full_error = ""
        try:
            concat_wavs([engine_dir / f"sentence-{index:02d}.wav" for index in range(1, len(sentences) + 1)], engine_dir / "full.wav")
            files.append(f"{label}/full.wav")
        except TTSError as exc:
            full_error = str(exc)
        entry.update(
            sentences=len(durations),
            durations_s=durations,
            audio_s=round(audio_s, 3),
            wall_s=round(synth_wall, 3),
            rtf=round(synth_wall / audio_s, 6) if audio_s > 0 else None,
            speedup=round(audio_s / synth_wall, 3) if synth_wall > 0 else None,
            peak_rss_mb=_peak_rss_mb(),
            duration_mismatch_s=round(mismatch, 3),
            files=files,
            full_wav_error=full_error,
        )
        entries.append(entry)
        if not audio_s:
            failures.append(f"{label}: không có WAV có thời lượng")
        print(
            f"✅ {label}: {len(durations)} câu, {audio_s:.1f}s audio, "
            f"RTF {entry['rtf']}, peak RSS {entry['peak_rss_mb']} MB"
        )

    write_reports(report, out)
    if failures:
        raise PocError("engine thất bại: " + "; ".join(failures))
    if not any(entry["status"] == "ok" for entry in entries):
        raise PocError(
            "không có engine nào tạo được mẫu; xem lý do bỏ qua trong report.md và "
            "đặt file thu âm/cài engine rồi chạy lại"
        )
    return report


def _md_cell(value: object) -> str:
    """Một ô bảng Markdown: không cho ``|`` hoặc xuống dòng phá bảng."""
    return str(value).replace("|", "\\|").replace("\n", "<br>")


def render_markdown(report: Mapping[str, object]) -> str:
    host = report["host"]  # type: ignore[assignment]
    sample = report["sample"]  # type: ignore[assignment]
    lines = [
        "# POC giọng đọc (T008)",
        "",
        f"- Thời điểm: {report['generated_at']}",
        (
            f"- Máy: {host['platform']} · {host['machine']} · {host['cpu_count']} vCPU · "
            f"RAM {host['ram_mb']} MB (trống {host['ram_free_mb'] if host['ram_free_mb'] is not None else '?'} MB) · "
            f"đĩa trống {host['disk_free_gb']} GB"
        ),
        (
            f"- Đoạn văn: {len(sample['sentences'])} câu · ước tính "
            f"{sample['estimated_seconds']} giây (số đo thật ở bảng dưới)"
        ),
        "- Cách đo: RTF = thời gian tổng hợp / tổng thời lượng WAV; nhỏ hơn là nhanh hơn.",
        "- Peak RSS là đỉnh của cả tiến trình; engine chạy sau có thể kế thừa đỉnh của engine trước.",
        "- Nghe: mỗi thư mục engine có `sentence-NN.wav` theo câu và `full.wav` cho cả đoạn.",
        "",
        "| Engine | Trạng thái | Câu | Audio (s) | Tổng hợp (s) | RTF | Peak RSS (MB) | Ghi chú |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for entry in report["engines"]:  # type: ignore[union-attr]
        note = entry["reason"] or "ok"
        if entry.get("duration_mismatch_s"):
            note += f"; lệch duration engine {entry['duration_mismatch_s']}s"
        lines.append(
            f"| {_md_cell(entry['name'])} | {_md_cell(entry['status'])} | "
            f"{_md_cell(entry['sentences'])} | {_md_cell(entry['audio_s'])} | "
            f"{_md_cell(entry['wall_s'])} | "
            f"{_md_cell(entry['rtf'] if entry['rtf'] is not None else '—')} | "
            f"{_md_cell(entry['peak_rss_mb'])} | {_md_cell(note)} |"
        )
    lines.extend(
        [
            "",
            "Ghi chú: engine `fake` chỉ sinh WAV im lặng để kiểm tra kit, không phải mẫu thật.",
            "Kết quả chỉ có nghĩa khi chạy trên server với engine thật và Giám đốc nghe lại.",
            "",
        ]
    )
    return "\n".join(lines)


def write_reports(report: Mapping[str, object], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "report.md").write_text(render_markdown(report), encoding="utf-8")


def _default_threads() -> int:
    raw = os.environ.get("VOICE_POC_THREADS", "2")
    try:
        value = int(raw)
    except ValueError:
        return 2
    return value if value > 0 else 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voice_poc",
        description="So sánh TTS tiếng Việt cho Shorts: VieNeu, Kokoro (bỏ qua), tự thu âm.",
    )
    parser.add_argument(
        "--engines",
        default=DEFAULT_ENGINES,
        help=f"danh sách engine, phân tách bằng dấu phẩy (mặc định {DEFAULT_ENGINES})",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="thư mục ghi WAV + report (mặc định PACKAGES_ROOT/voice-poc); phải ngoài repo",
    )
    parser.add_argument(
        "--recorded-dir",
        default=None,
        help="thư mục WAV tự thu, đúng thứ tự câu (mặc định <out>/recorded)",
    )
    parser.add_argument(
        "--model-id",
        default=None,
        help=(
            "chỉ truyền khi muốn đổi model VieNeu; mặc định để SDK chọn v3 Turbo "
            f"({SDK_DEFAULT_VIENEU_MODEL}, Apache-2.0)"
        ),
    )
    parser.add_argument(
        "--voice",
        default="",
        help="tên giọng preset của VieNeu; để trống dùng giọng mặc định của engine",
    )
    parser.add_argument("--device", choices=("cpu",), default="cpu")
    parser.add_argument(
        "--threads",
        type=int,
        default=_default_threads(),
        help="số thread truyền cho VieNeu nếu SDK hỗ trợ (mặc định VOICE_POC_THREADS hoặc 2)",
    )
    parser.add_argument(
        "--sample-text",
        default=None,
        help="chỉ dùng để thử kit; mặc định dùng đoạn văn cố định của T008",
    )
    return parser


def main(argv: Sequence[str] | None = None, *, factories: Mapping[str, Factory] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    labels = [label.strip() for label in args.engines.split(",") if label.strip()]
    if not labels:
        parser.error("--engines phải có ít nhất một engine")
    if args.threads < 1:
        parser.error("--threads phải >= 1")
    registry = dict(factories) if factories is not None else _engine_factories()
    unknown = [label for label in labels if label not in registry]
    if unknown:
        parser.error(f"engine không hỗ trợ: {', '.join(unknown)}; chọn trong {', '.join(sorted(registry))}")

    try:
        out = ensure_outside_repo(args.out if args.out is not None else default_out_dir())
    except UnsafeOutputError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"❌ không ghi được thư mục ra {out}: {exc}", file=sys.stderr)
        return 2
    options = CliOptions(
        model_id=(args.model_id or "").strip() or None,
        device=args.device,
        threads=args.threads,
        recorded_dir=Path(args.recorded_dir).expanduser() if args.recorded_dir else None,
    )
    engines: list[tuple[str, object]] = [(label, registry[label](out, options)) for label in labels]
    try:
        report = compare_engines(
            engines,  # type: ignore[arg-type]
            out,
            sample_text=args.sample_text or SAMPLE_TEXT,
            voice=args.voice,
        )
    except UnsafeOutputError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2
    except PocError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        print(f"Báo cáo một phần: {out / 'report.md'}", file=sys.stderr)
        return 1
    finally:
        for _, engine in engines:
            close = getattr(engine, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001 - đóng engine không được che kết quả
                    pass
    print("✅ Xong")
    print(f"   WAV + report: {out}")
    print(f"   Nghe thử: mở {out / 'report.md'} rồi nghe full.wav của từng engine")
    return 0


if __name__ == "__main__":
    sys.exit(main())
