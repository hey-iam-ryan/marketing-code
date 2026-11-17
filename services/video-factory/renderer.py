#!/usr/bin/env python3
"""Renderer HyperFrames: gọi CLI bằng subprocess với danh sách tham số, không shell.

HyperFrames nhận **thư mục dự án** (phải có ``index.html``) và xuất MP4 (Node >= 22,
ffmpeg). Lời gọi có timeout và injectable để test dùng fake renderer, không cần
Node/Chrome/ffmpeg trong CI.

Container chạy ``--read-only``: cache HyperFrames nằm trong image (chỉ đọc) nên render
lock của HyperFrames phải tắt (``HYPERFRAMES_RENDER_LOCK=off``; worker dựng một video
một lúc). Bộ kiểm tra dung lượng của HyperFrames nhìn ``TMPDIR``; ``/tmp`` trong container
là tmpfs 1 GB nên renderer tạo thư mục tạm trên volume gói và chỉ truyền ``TMPDIR`` đó
cho subprocess ``hyperframes``, rồi dọn sạch.

Narration WAV được ghép bằng ffmpeg sau khi HyperFrames dựng video câm; cũng là
subprocess danh sách tham số, không shell.
"""
from __future__ import annotations

import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol, Sequence

import audio_mixer

DEFAULT_TIMEOUT_SECONDS = 2700.0
MAX_STDERR_CHARS = 2_000
MAX_ERROR_LINES_CHARS = 1_200
_ERROR_LINE = re.compile(r"error|fail|exception|cannot|not found|ENOENT|invalid|unsupported", re.IGNORECASE)
# HyperFrames luôn dựng <DIR>/index.html; entry khác tên sẽ render nội dung cũ/không có.
RENDER_ENTRY_NAME = "index.html"
# Render lock cần ghi vào HYPERFRAMES_CACHE_DIR (baked, chỉ đọc trong container).
RENDER_LOCK_ENV = "HYPERFRAMES_RENDER_LOCK"
RENDER_LOCK_OFF = "off"
TMPDIR_ENV = "TMPDIR"
RENDER_TEMPDIR_PREFIX = ".hyperframes-tmp-"

# Biến môi trường được truyền thêm cho subprocess ngoài PATH/HOME/LANG. Mọi tên
# bắt đầu bằng HYPERFRAMES_ đều qua (cache/config/telemetry của image), cùng các
# biến locale/temp/font cần cho Chrome headless.
ENV_PASSTHROUGH_PREFIXES = ("HYPERFRAMES_",)
ENV_PASSTHROUGH_NAMES = (
    "TZ",
    "LC_ALL",
    "TMPDIR",
    "FONTCONFIG_PATH",
    "FONTCONFIG_FILE",
    "XDG_CONFIG_HOME",
    "XDG_CACHE_HOME",
)
# Chặn cả biến khớp allowlist nếu tên có dấu hiệu bí mật
# (không phân biệt hoa thường).
ENV_FORBIDDEN_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "AUTH")


class RenderError(Exception):
    """Dựng video thất bại."""


class RenderTimeout(RenderError):
    """Renderer vượt quá thời gian cho phép."""


class RenderFailed(RenderError):
    """CLI trả mã khác 0 hoặc không tạo file đầu ra."""


@dataclass(frozen=True)
class AudioRenderResult:
    """Whether optional library audio was included in the final video.

    ``loudness`` is the measured output of the normalisation pass applied to the
    audio stream that was muxed (mix or voice-only), or ``None`` when the render
    kept un-normalised narration after a fallback.
    """

    audio_mixed: bool = False
    warnings: tuple[str, ...] = ()
    included_effects: tuple[audio_mixer.ScheduledEffect, ...] = ()
    loudness: audio_mixer.Loudness | None = None


class RendererProtocol(Protocol):
    """Contract implemented by production and test renderers used by the worker."""

    def render(
        self,
        composition: str | Path,
        out: str | Path,
        *,
        audio: str | Path | None = None,
        audio_plan: audio_mixer.AudioPlan | None = None,
        duration_s: float | None = None,
    ) -> AudioRenderResult: ...


def _usable_audio_plan(
    plan: audio_mixer.AudioPlan | None, duration_s: float | None
) -> tuple[audio_mixer.AudioPlan | None, tuple[str, ...]]:
    """Remove malformed/unreadable effects before they can abort the music mix."""
    if plan is None:
        return None, ()
    try:
        duration = float(duration_s) if duration_s is not None else None
    except (TypeError, ValueError):
        return plan, ()
    if duration is None or not math.isfinite(duration) or duration <= 0:
        return plan, ()

    valid: list[audio_mixer.ScheduledEffect] = []
    warnings: list[str] = []
    for effect in plan.effects:
        try:
            start_s = float(effect.start_s)
            asset_path = Path(effect.asset.path)
            with asset_path.open("rb") as handle:
                readable = bool(handle.read(1))
            usable = math.isfinite(start_s) and 0 <= start_s < duration and readable
        except (OSError, TypeError, ValueError):
            usable = False
        if usable:
            valid.append(effect)
        else:
            warnings.append(
                f"dropped an unusable sound effect at scene {effect.scene_id}"
            )
    if not warnings:
        return plan, ()
    return replace(plan, effects=tuple(valid)), tuple(warnings)


def _looks_secret(name: str) -> bool:
    """Tên biến có dấu hiệu chứa bí mật, không phân biệt hoa thường."""
    upper = name.upper()
    return any(marker in upper for marker in ENV_FORBIDDEN_MARKERS)


def minimal_environment() -> dict[str, str]:
    """Môi trường tối thiểu cho subprocess: PATH, HOME, LANG và allowlist tường minh.

    Ngoài ba biến nền, chỉ truyền các biến bắt đầu bằng ``HYPERFRAMES_`` (image đặt
    cache/config/telemetry/update-check) và các biến locale/temp/font trong
    ``ENV_PASSTHROUGH_NAMES``. Biến rỗng bị bỏ qua; biến có tên chứa KEY, TOKEN,
    SECRET, PASSWORD, CREDENTIAL hoặc AUTH bị loại kể cả khi khớp allowlist. Kết quả
    sắp xếp theo tên nên ổn định giữa các lần chạy.
    """
    environment = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME") or str(Path.home()),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
    }
    for name, value in sorted(os.environ.items()):
        if not value or name in environment or _looks_secret(name):
            continue
        if name in ENV_PASSTHROUGH_NAMES or name.startswith(ENV_PASSTHROUGH_PREFIXES):
            environment[name] = value
    return environment


def render_environment(tmpdir: str | Path) -> dict[str, str]:
    """Môi trường cho subprocess ``hyperframes``: TMPDIR trên volume gói, lock tắt.

    ``minimal_environment`` vẫn truyền ``TMPDIR`` của container (``/tmp`` tmpfs nhỏ), nên
    ở đây ghi đè bằng thư mục tạm nằm trong thư mục dựng để bộ kiểm tra dung lượng và
    Chrome ghi file tạm trên volume gói. Render lock của HyperFrames tạo file trong
    ``HYPERFRAMES_CACHE_DIR`` (baked, chỉ đọc) nên phải tắt: worker chỉ dựng một job
    một lúc, lock không bảo vệ thêm gì.
    """
    environment = minimal_environment()
    environment[TMPDIR_ENV] = str(tmpdir)
    environment[RENDER_LOCK_ENV] = RENDER_LOCK_OFF
    return environment


def _tail(raw: object) -> str:
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", "replace")
    else:
        text = str(raw or "")
    text = text.strip()
    tail = text[-MAX_STDERR_CHARS:]
    # Log trace [INFO] thường lấp mất dòng lỗi thật ở đầu stderr: giữ riêng các dòng lỗi.
    errors: list[str] = []
    for line in text.splitlines():
        if _ERROR_LINE.search(line) and "[INFO]" not in line and line not in tail:
            errors.append(line.strip()[:300])
    if not errors:
        return tail
    return ("; ".join(errors)[:MAX_ERROR_LINES_CHARS] + " … " + tail)[: MAX_STDERR_CHARS + MAX_ERROR_LINES_CHARS]


class HyperFramesRenderer:
    """``hyperframes render <thư mục dựng> -o <out>`` + ffmpeg ghép lời kể."""

    name = "hyperframes"

    def __init__(
        self,
        binary: str = "hyperframes",
        *,
        ffmpeg: str = "ffmpeg",
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        runner=None,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout phải > 0")
        self._binary = binary
        self._ffmpeg = ffmpeg
        self._timeout = float(timeout)
        self._runner = runner or subprocess.run

    def build_render_command(self, project_dir: Path, out: Path) -> list[str]:
        """Lệnh HyperFrames: DIR dạng positional (chứa ``index.html``) + ``-o``."""
        return [self._binary, "render", str(project_dir), "-o", str(out)]

    def build_mux_command(self, video: Path, audio: Path, out: Path) -> list[str]:
        return [
            self._ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-i",
            str(audio),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            # Đích là file tạm ".video.mp4.<rand>.tmp" (os.replace sau đó); ffmpeg đoán
            # container theo đuôi file nên phải nói rõ MP4, không thì ".tmp" bị từ chối.
            "-f",
            "mp4",
            str(out),
        ]

    def _run(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        env: dict[str, str],
        deadline: float,
    ) -> subprocess.CompletedProcess[bytes]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RenderTimeout(
                f"render vượt quá tổng giới hạn {self._timeout:.0f} giây"
            )
        try:
            completed = self._runner(
                list(command),
                cwd=str(cwd),
                capture_output=True,
                timeout=remaining,
                check=False,
                env=env,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            raise RenderTimeout(
                f"render vượt quá tổng giới hạn {self._timeout:.0f} giây; dừng để không treo worker"
            ) from None
        except OSError as exc:
            raise RenderError(f"không chạy được {command[0]!r}: {type(exc).__name__}") from None
        if completed.returncode != 0:
            detail = _tail(completed.stderr) or _tail(completed.stdout)
            raise RenderFailed(
                f"{Path(command[0]).name} trả mã {completed.returncode}"
                + (f": {detail}" if detail else "")
            )
        return completed

    def _render_silent(self, project_dir: Path, target: Path, *, deadline: float) -> None:
        """Dựng video câm từ ``project_dir``; TMPDIR tạm nằm trong thư mục dựng, dọn sau."""
        try:
            tmpdir = Path(
                tempfile.mkdtemp(prefix=RENDER_TEMPDIR_PREFIX, dir=str(project_dir))
            )
        except OSError as exc:
            raise RenderError(f"không tạo được thư mục tạm trong thư mục dựng: {exc}") from None
        try:
            self._run(
                self.build_render_command(project_dir, target),
                cwd=project_dir,
                env=render_environment(tmpdir),
                deadline=deadline,
            )
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    @staticmethod
    def _require_output(path: Path) -> None:
        try:
            size = path.stat().st_size
        except OSError:
            raise RenderFailed(f"renderer không tạo file đầu ra: {path.name}") from None
        if size <= 0:
            raise RenderFailed(f"file đầu ra rỗng: {path.name}")

    def _normalise_audio(
        self, source: Path, target: Path, *, deadline: float
    ) -> audio_mixer.Loudness:
        """Chuẩn hoá ``source`` về -14 LUFS / -1.5 dBTP và trả số đo đầu ra.

        Hai lượt loudnorm: lượt đầu chỉ đo (null muxer) để lượt hai scale tuyến
        tính, tránh bơm/nén động lực lời kể. Với ffmpeg 9.0.2, cả hai lượt đo được
        khoảng 0,4 giây cho clip 13 giây và 1,4 giây cho clip 60 giây, vẫn nằm
        trong ngân sách 900 giây.
        """
        environment = minimal_environment()
        measured = self._run(
            audio_mixer.build_loudness_measure_command(source, ffmpeg=self._ffmpeg),
            cwd=target.parent,
            env=environment,
            deadline=deadline,
        )
        measurement = audio_mixer.parse_loudnorm_measurement(measured.stderr)
        applied = self._run(
            audio_mixer.build_loudnorm_command(
                source, target, measurement=measurement, ffmpeg=self._ffmpeg
            ),
            cwd=target.parent,
            env=environment,
            deadline=deadline,
        )
        self._require_output(target)
        loudness = audio_mixer.parse_loudness(
            applied.stderr, mode="two-pass" if measurement else "single-pass"
        )
        if loudness is None:
            raise audio_mixer.AudioMixError(
                "không đọc được số đo loudness sau khi chuẩn hoá"
            )
        return loudness

    def render(
        self,
        composition: str | Path,
        out: str | Path,
        *,
        audio: str | Path | None = None,
        audio_plan: audio_mixer.AudioPlan | None = None,
        duration_s: float | None = None,
    ) -> AudioRenderResult:
        """Dựng composition; nếu có ``audio`` thì ghép lời kể vào video.

        ``composition`` là ``index.html`` trong thư mục dựng; HyperFrames nhận cả thư mục
        nên kit/assets/fonts cạnh nó được phục vụ qua FileServer nội bộ. ``audio_plan``
        thêm nhạc/hiệu ứng tùy chọn; lỗi khi trộn thư viện chỉ phát cảnh báo và giữ lời kể.
        Một deadline chung giới hạn tổng thời gian HyperFrames, trộn và mux ở 900 giây.
        """
        source = Path(composition)
        target = Path(out)
        if not source.is_file():
            raise RenderError(f"không thấy composition: {source}")
        if source.name != RENDER_ENTRY_NAME:
            raise RenderError(
                f"composition phải là {RENDER_ENTRY_NAME} trong thư mục dựng, không phải {source.name!r}"
            )
        project_dir = source.parent
        target.parent.mkdir(parents=True, exist_ok=True)

        narration: Path | None = None
        if audio is not None:
            narration = Path(audio)
            if not narration.is_file():
                raise RenderError(f"không thấy file lời kể: {narration}")

        deadline = time.monotonic() + self._timeout
        # HyperFrames đoán container theo đuôi file, mà đích thật của worker là
        # ".video.mp4.<rand>.tmp"; dựng vào silent.mp4 rồi thay thế.
        with tempfile.TemporaryDirectory(prefix=".render-video-", dir=str(target.parent)) as tmp:
            silent = Path(tmp) / "silent.mp4"
            self._render_silent(project_dir, silent, deadline=deadline)
            self._require_output(silent)
            audio_input = narration
            audio_warnings: list[str] = []
            audio_mixed = False
            included_effects: tuple[audio_mixer.ScheduledEffect, ...] = ()
            loudness: audio_mixer.Loudness | None = None
            if audio_plan is not None:
                try:
                    # Planning, effect pruning, the mix subprocess and its output
                    # check all live in one fallback: a wedged or slow ffmpeg must
                    # only lose the optional library audio, never the package.
                    audio_plan, effect_warnings = _usable_audio_plan(audio_plan, duration_s)
                    audio_warnings.extend(effect_warnings)
                    if audio_plan.music is not None and narration is not None:
                        narration_dbfs = audio_mixer.narration_rms_dbfs(narration)
                        if narration_dbfs is None:
                            audio_warnings.append(
                                "could not measure narration loudness; sidechain ducking may be weak"
                            )
                        elif narration_dbfs < audio_mixer.QUIET_NARRATION_DBFS:
                            audio_warnings.append(
                                "narration is below the reviewed ducking threshold "
                                f"({narration_dbfs:.1f} dBFS < "
                                f"{audio_mixer.QUIET_NARRATION_DBFS:g} dBFS); check the music bed"
                            )
                    if audio_plan.has_audio:
                        if narration is None or duration_s is None:
                            audio_warnings.append(
                                "audio mix needs narration and measured duration; kept original audio"
                            )
                        else:
                            mixed = Path(tmp) / "mixed.wav"
                            command = audio_mixer.build_mix_command(
                                narration,
                                mixed,
                                duration_s=duration_s,
                                music=audio_plan.music,
                                effects=audio_plan.effects,
                                ffmpeg=self._ffmpeg,
                            )
                            self._run(
                                command,
                                cwd=target.parent,
                                env=minimal_environment(),
                                deadline=deadline,
                            )
                            self._require_output(mixed)
                            audio_input = mixed
                            audio_mixed = True
                            included_effects = audio_plan.effects
                except Exception as exc:  # noqa: BLE001 - optional audio must never fail a render
                    warning = (
                        "audio mix timed out; rendered with narration only"
                        if isinstance(exc, RenderTimeout)
                        else "audio mixing failed; rendered with narration only"
                    )
                    logging.warning("Video Factory: %s (%s)", warning, type(exc).__name__)
                    audio_warnings.append(warning)
                    audio_input = narration
                    audio_mixed = False
                    included_effects = ()

            if narration is not None:
                normalised = Path(tmp) / "normalised.wav"
                try:
                    # Cùng một chuẩn -14 LUFS cho bản có thư viện và bản chỉ lời
                    # kể, để video đổi độ lớn đúng một lần dù thư viện có hay không.
                    loudness = self._normalise_audio(
                        audio_input, normalised, deadline=deadline
                    )
                    audio_input = normalised
                except Exception as exc:  # noqa: BLE001 - loudness is best-effort
                    warning = (
                        "loudness normalisation timed out; rendered with narration only"
                        if isinstance(exc, RenderTimeout)
                        else "loudness normalisation failed; rendered with narration only"
                    )
                    logging.warning("Video Factory: %s (%s)", warning, type(exc).__name__)
                    audio_warnings.append(warning)
                    audio_input = narration
                    audio_mixed = False
                    included_effects = ()
                    loudness = None

            audio_result = AudioRenderResult(
                audio_mixed=audio_mixed,
                warnings=tuple(audio_warnings),
                included_effects=included_effects,
                loudness=loudness,
            )
            if narration is None:
                os.replace(silent, target)
            else:
                self._run(
                    self.build_mux_command(silent, audio_input or narration, target),
                    cwd=target.parent,
                    env=minimal_environment(),
                    deadline=deadline,
                )
        self._require_output(target)
        return audio_result
