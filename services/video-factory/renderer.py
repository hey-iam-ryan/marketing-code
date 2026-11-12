#!/usr/bin/env python3
"""Renderer HyperFrames: gọi CLI bằng subprocess với danh sách tham số, không shell.

HyperFrames nhận composition HTML và xuất MP4 (Node >= 22, ffmpeg). Lời gọi có timeout
và injectable để test dùng fake renderer, không cần Node/Chrome/ffmpeg trong CI.

Narration WAV được ghép bằng ffmpeg sau khi HyperFrames dựng video câm; cũng là
subprocess danh sách tham số, không shell.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Sequence

DEFAULT_TIMEOUT_SECONDS = 900.0
MAX_STDERR_CHARS = 2_000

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


def _tail(raw: object) -> str:
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", "replace")
    else:
        text = str(raw or "")
    text = text.strip()
    return text[-MAX_STDERR_CHARS:]


class HyperFramesRenderer:
    """``hyperframes render -c <composition> -o <out>`` + ffmpeg mux lời kể."""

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

    def build_render_command(self, composition: Path, out: Path) -> list[str]:
        return [self._binary, "render", "-c", str(composition), "-o", str(out)]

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
            str(out),
        ]

    def _run(self, command: Sequence[str], *, cwd: Path) -> None:
        try:
            completed = self._runner(
                list(command),
                cwd=str(cwd),
                capture_output=True,
                timeout=self._timeout,
                check=False,
                env=minimal_environment(),
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            raise RenderTimeout(
                f"lệnh dựng vượt quá {self._timeout:.0f} giây; dừng để không treo worker"
            ) from None
        except OSError as exc:
            raise RenderError(f"không chạy được {command[0]!r}: {type(exc).__name__}") from None
        if completed.returncode != 0:
            detail = _tail(completed.stderr) or _tail(completed.stdout)
            raise RenderFailed(
                f"{Path(command[0]).name} trả mã {completed.returncode}"
                + (f": {detail}" if detail else "")
            )

    @staticmethod
    def _require_output(path: Path) -> None:
        try:
            size = path.stat().st_size
        except OSError:
            raise RenderFailed(f"renderer không tạo file đầu ra: {path.name}") from None
        if size <= 0:
            raise RenderFailed(f"file đầu ra rỗng: {path.name}")

    def render(self, composition: str | Path, out: str | Path, *, audio: str | Path | None = None) -> None:
        """Dựng composition; nếu có ``audio`` thì ghép lời kể vào video."""
        source = Path(composition)
        target = Path(out)
        if not source.is_file():
            raise RenderError(f"không thấy composition: {source}")
        target.parent.mkdir(parents=True, exist_ok=True)
        cwd = source.parent

        if audio is None:
            self._run(self.build_render_command(source, target), cwd=cwd)
            self._require_output(target)
            return

        narration = Path(audio)
        if not narration.is_file():
            raise RenderError(f"không thấy file lời kể: {narration}")
        with tempfile.TemporaryDirectory(prefix=".render-video-", dir=str(target.parent)) as tmp:
            silent = Path(tmp) / "silent.mp4"
            self._run(self.build_render_command(source, silent), cwd=cwd)
            self._require_output(silent)
            self._run(self.build_mux_command(silent, narration, target), cwd=target.parent)
        self._require_output(target)
