#!/usr/bin/env python3
"""Worker Video Factory: tạo giọng và dựng video trong container không mạng.

Mỗi lần một việc, lượt giọng trước lượt dựng:

- **Lượt giọng** (``voice.request``): chạy cổng kịch bản, TTS từng câu, **đo độ dài WAV
  thật**, lưu ``voice/sentence-NN.wav`` + ``voice.json`` (digest kịch bản, thời lượng từng
  cảnh) rồi ``voice.done``; lỗi ghi ``voice.failed``. Ops dùng thời lượng này để viết
  composition khớp giọng.
- **Lượt dựng** (``render.request``):

1. Copy ``script.yaml``/``composition.html``/``assets``/``kit``/``fonts`` vào thư mục
   dựng riêng trong gói (``index.html`` + ``kit/`` + ``fonts/`` là những gì HyperFrames
   phục vụ); chạy cổng ``scripts/scene_script.py`` + nhãn AI trước khi TTS (clip > 5 giây
   hoặc bên thứ ba quá ngưỡng thì dừng ngay).
2. Dùng lại giọng đã lưu nếu ``voice.json`` thuộc đúng kịch bản và giọng (khác thì
   ``voice_stale``); gói không có lượt giọng thì TTS ngay. Tính timeline, ghi
   ``timing.json``. ``duration_s`` trong kịch bản chỉ là kế hoạch: lệch được ghi vào
   report; tổng giọng vượt giới hạn định dạng là ``too_long``.
3. Kiểm tra tĩnh **bản copy** composition: hình lệch giọng > 0,2 giây thì dừng; gọi
   renderer (HyperFrames) với bản copy đó và narration WAV; ghi ``captions.srt``,
   ``report.json``.
4. Ghi ``video.mp4``/``captions.srt``/``report.json`` bằng tên tạm rồi ``os.replace``;
   cuối cùng ghi ``render.done``. Lỗi ghi ``render.failed`` kèm lý do và cảnh lỗi.

Marker ``.render.inprogress`` còn sót nghĩa là lần chạy trước bị tắt giữa chừng: yêu
cầu được dựng lại, file dở không được tính là xong. Marker được giữ lại khi interrupt;
lần chạy sau dọn tệp/thư mục tạm còn sót. ``render.done`` cũ không che request mới hơn
(so mtime). Chỉ dùng thư viện chuẩn + PyYAML (cho scene_script/YAML).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml

try:
    import grp
except ImportError:  # Windows: không có nhóm POSIX, bỏ qua sửa quyền kho gói
    grp = None  # type: ignore[assignment]

import audio_mixer
import protocol
import scene_gate
import static_check
import timing
from renderer import (
    AudioRenderResult,
    HyperFramesRenderer,
    RENDER_ENTRY_NAME,
    RenderError,
    RendererProtocol,
)
from tts import (
    SilentTTS,
    TTSEngine,
    TTSError,
    TTSUnavailableError,
    VieNeuTTS,
    concat_wavs,
    wav_duration,
)

DEFAULT_POLL_SECONDS = 5.0
REQUEST_VERSION = protocol.REQUEST_VERSION
FALLBACK_THIRD_PARTY_TYPES = frozenset({"stock", "news_image", "news_clip"})
FALLBACK_AI_VISUAL_TYPES = frozenset({"ai_image", "ai_video"})
FALLBACK_MAX_THIRD_PARTY_RATIO = 0.5
REPORT_VERSION = 1
# GID cố định của nhóm dùng chung với Ops (Dockerfile hai image hardcode 10010).
SHARED_GID = 10010
SHARED_DIR_BITS = stat.S_IRGRP | stat.S_IWGRP | stat.S_IXGRP | stat.S_ISGID
# Chỉ dọn temp do chính worker tạo; không chạm `.manifest.*.tmp` của Ops.
VF_TEMP_PREFIXES = (
    ".render.done.",
    ".render.failed.",
    ".report.json.",
    ".timing.json.",
    ".captions.srt.",
    ".video.mp4.",
    ".voice.done.",
    ".voice.failed.",
    ".voice.json.",
)
VF_DIR_PREFIXES = (".render-work-", ".render-video-", ".voice-work-")
DEFAULT_VOICE = "vieneu-default"
# Font thương hiệu: image cài sẵn Be Vietnam Pro (OFL) tại đường dẫn mặc định.
# VIDEO_FACTORY_FONTS trỏ tới thư mục dùng được thì bản của người vận hành thắng;
# biến rỗng hoặc thư mục không dùng được thì rơi về font trong image (không phải DejaVu).
DEFAULT_FONTS_DIR = Path("/opt/video-factory/fonts")
FONTS_ENV = "VIDEO_FACTORY_FONTS"
# Composition cũ trỏ tuyệt đối vào /opt; HyperFrames chỉ phục vụ thư mục dựng nên bản
# copy dùng cho renderer phải đổi về đường dẫn tương đối (kit/styles.css, fonts/...).
LEGACY_KIT_PREFIX = "/opt/video-factory/kit/"
LEGACY_FONTS_PREFIX = "/opt/video-factory/fonts/"
RELATIVE_KIT_PREFIX = "kit/"
RELATIVE_FONTS_PREFIX = "fonts/"
# Image build nhúng animation vào runner; hash nguồn trong manifest bỏ đúng dòng này.
KIT_EMBEDDED_PREFIX = b"window.__VIDEO_FACTORY_LOTTIE_DATA__ = "
VOICE_FILE_RE = re.compile(r"^sentence-[0-9]{2,4}\.wav$", re.ASCII)


class WorkerError(Exception):
    """Lỗi có thể báo cho Ops bằng ``render.failed``."""

    reason = "worker_error"


class ScriptError(WorkerError):
    reason = "bad_script"


class RequestError(WorkerError):
    reason = "bad_request"


class ScriptGateError(WorkerError):
    reason = "script_gate"

    def __init__(self, message: str, *, failing_scenes: Sequence[str], details: Sequence[Mapping[str, object]]) -> None:
        self.failing_scenes = list(failing_scenes)
        self.details = [dict(item) for item in details]
        super().__init__(message)


class StaticCheckError(WorkerError):
    reason = "static_check"

    def __init__(self, message: str, *, failing_scenes: Sequence[str], details: Sequence[Mapping[str, object]]) -> None:
        self.failing_scenes = list(failing_scenes)
        self.details = [dict(item) for item in details]
        super().__init__(message)


class TooLongError(WorkerError):
    """Tổng thời lượng giọng thật vượt giới hạn định dạng (``short``: 180 giây)."""

    reason = "too_long"

    def __init__(
        self,
        message: str,
        *,
        total_s: float | None = None,
        limit_s: float | None = None,
    ) -> None:
        super().__init__(message)
        self.total_s = total_s
        self.limit_s = limit_s


class VoiceStaleError(WorkerError):
    """Giọng đã lưu không thuộc kịch bản/giọng hiện tại hoặc thiếu file; cần lượt giọng mới."""

    reason = "voice_stale"


@dataclass(frozen=True)
class RenderOutcome:
    content_id: str
    ok: bool
    reason: str
    failing_scenes: tuple[str, ...]
    resumed: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "content_id": self.content_id,
            "ok": self.ok,
            "reason": self.reason,
            "failing_scenes": list(self.failing_scenes),
            "resumed": self.resumed,
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _kit_asset_hashes(path: Path) -> tuple[str, str]:
    """``(hash file nguồn, hash file thực tế)`` của một tài nguyên kit.

    Runner trong image có thêm dòng dữ liệu Lottie do build nhúng; manifest ghi hash
    của file nguồn trong repo nên phải bỏ đúng dòng đó trước khi so sánh.
    """
    data = path.read_bytes()
    shipped = hashlib.sha256(data).hexdigest()
    if data.startswith(KIT_EMBEDDED_PREFIX):
        newline = data.find(b"\n")
        data = b"" if newline == -1 else data[newline + 1:]
    return hashlib.sha256(data).hexdigest(), shipped


def _normalize_render_paths(text: str) -> str:
    """Đổi URL tuyệt đối ``/opt/video-factory/{kit,fonts}/`` sang tương đối.

    HyperFrames phục vụ đúng thư mục dựng qua FileServer nội bộ, nên URL tuyệt đối
    không tải được trong lúc render. Composition mới đã dùng ``kit/...``; hàm này giữ
    composition cũ (và output LLM cũ) vẫn dựng được.
    """
    return text.replace(LEGACY_KIT_PREFIX, RELATIVE_KIT_PREFIX).replace(
        LEGACY_FONTS_PREFIX, RELATIVE_FONTS_PREFIX
    )


def _as_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    return default


def _as_sequence(value: object) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _as_mapping(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _visual(scene: Mapping[str, object]) -> Mapping[str, object]:
    visual = scene.get("visual")
    return visual if isinstance(visual, Mapping) else {}


def _asset_of(scene: Mapping[str, object]) -> Mapping[str, object]:
    asset = _visual(scene).get("asset")
    return asset if isinstance(asset, Mapping) else {}


def _license_key(value: object) -> str:
    return str(value or "").strip().casefold()


class RenderWorker:
    """Một worker tuần tự trên kho ``/packages``."""

    def __init__(
        self,
        packages_root: str | os.PathLike[str],
        *,
        tts: TTSEngine,
        renderer: RendererProtocol,
        scene_script: Any = None,
        audio_library_dir: str | os.PathLike[str] | None = None,
        now=_now_iso,
    ) -> None:
        self.root = Path(packages_root)
        self.tts = tts
        self.renderer = renderer
        self.scene_script = scene_script or scene_gate.load_scene_script()
        self.audio_library_dir = audio_library_dir
        self._now = now

    # -- vòng lặp ---------------------------------------------------------
    def run_once(self) -> RenderOutcome | None:
        """Xử lý tối đa một việc: yêu cầu giọng đang chờ trước, rồi tới yêu cầu dựng."""
        passes = (
            (protocol.list_voice_packages, protocol.read_voice_request, self._voice, protocol.VOICE_FAILED_NAME),
            (protocol.list_request_packages, protocol.read_request, self._render, protocol.FAILED_NAME),
        )
        for list_packages, read, handle, failed_name in passes:
            try:
                packages = list_packages(self.root)
            except protocol.ProtocolError as exc:
                print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr, flush=True)
                return None
            for content_id in packages:
                try:
                    request = read(self.root, content_id)
                except (protocol.ProtocolError, OSError) as exc:
                    message = f"{type(exc).__name__}: {exc}"
                    self._best_effort_failed(content_id, RequestError.reason, [], [message], failed_name)
                    return RenderOutcome(content_id, False, RequestError.reason, (), False)
                try:
                    return handle(content_id, request)
                except (KeyboardInterrupt, SystemExit):
                    raise
                except Exception as exc:  # noqa: BLE001 - một gói lỗi không làm chết loop
                    message = f"{type(exc).__name__}: {exc}"
                    self._best_effort_failed(content_id, "worker_error", [], [message], failed_name)
                    return RenderOutcome(content_id, False, "worker_error", (), False)
        return None

    def run_forever(self, *, poll_seconds: float = DEFAULT_POLL_SECONDS, once: bool = False) -> int:
        if poll_seconds <= 0:
            raise ValueError("poll_seconds phải > 0")
        while True:
            try:
                outcome = self.run_once()
            except KeyboardInterrupt:
                return 0
            except Exception as exc:  # noqa: BLE001 - giữ worker sống, Ops đọc render.failed
                print(
                    json.dumps(
                        {"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False
                    ),
                    file=sys.stderr,
                    flush=True,
                )
                outcome = None
            if outcome is not None:
                print(json.dumps(outcome.as_dict(), ensure_ascii=False), flush=True)
            if once:
                return 0
            try:
                time.sleep(poll_seconds)
            except KeyboardInterrupt:
                return 0

    # -- lượt giọng ---------------------------------------------------------
    def _voice(self, content_id: str, request: Mapping[str, Any]) -> RenderOutcome:
        """Tạo và lưu giọng từng câu cho gói; Ops đọc ``voice.json`` để viết composition."""
        directory: Path | None = None
        marker: Path | None = None
        resumed = False
        timeline: timing.Timeline | None = None
        workdir: Path | None = None
        produced: list[Path] = []
        interrupted = False
        try:
            directory = protocol.package_dir(self.root, content_id)
            marker, resumed = protocol.acquire_inprogress(directory)
            self._clean_leftovers(directory)
            script_src = protocol.safe_file(
                self.root,
                content_id,
                str(request.get("script") or protocol.SCRIPT_NAME),
                must_exist=True,
            )
            workdir = Path(tempfile.mkdtemp(prefix=".voice-work-", dir=str(directory)))
            doc, scenes, _findings, script_copy = self._load_script(script_src, workdir)
            voice = str(request.get("voice") or DEFAULT_VOICE)
            durations, items = self._synthesize(scenes, voice)
            produced = [path for _, _, path in items]
            timeline = timing.build_timeline(scenes, durations)
            self._check_length(doc, timeline.total_s)

            stage = workdir / protocol.VOICE_DIR_NAME
            stage.mkdir()
            sentences: list[dict[str, object]] = []
            for index, (scene_id, text, path) in enumerate(items, start=1):
                name = f"sentence-{index:02d}.wav"
                shutil.move(str(path), str(stage / name))
                (stage / name).chmod(0o644)
                sentences.append(
                    {
                        "scene_id": scene_id,
                        "text": text,
                        "file": name,
                        "duration_s": round(wav_duration(stage / name), 3),
                    }
                )
            produced = []

            # Bỏ manifest cũ trước khi thay thư mục giọng: không lúc nào manifest trỏ tới WAV
            # của lần tạo khác.
            manifest_path = directory / protocol.VOICE_MANIFEST_NAME
            if manifest_path.is_symlink() or manifest_path.exists():
                manifest_path.unlink()
            final = directory / protocol.VOICE_DIR_NAME
            if final.is_symlink() or final.is_file():
                final.unlink()
            elif final.exists():
                shutil.rmtree(final)
            os.replace(stage, final)

            protocol.atomic_write_json(
                manifest_path,
                {
                    "version": REQUEST_VERSION,
                    "content_id": content_id,
                    "script_hash": _digest(script_copy),
                    "voice": voice,
                    "engine": getattr(self.tts, "name", type(self.tts).__name__),
                    "scene_durations": {
                        scene.scene_id: round(scene.duration_s, 3) for scene in timeline.scenes
                    },
                    "total_s": round(timeline.total_s, 3),
                    "sentences": sentences,
                    "generated_at": self._now(),
                },
            )
            protocol.atomic_write_json(
                directory / protocol.VOICE_DONE_NAME,
                {
                    "version": REQUEST_VERSION,
                    "content_id": content_id,
                    "status": "done",
                    "generated_at": self._now(),
                    "resumed": resumed,
                    "duration_s": round(timeline.total_s, 3),
                },
            )
            (directory / protocol.VOICE_FAILED_NAME).unlink(missing_ok=True)
            return RenderOutcome(content_id, True, "voice_done", (), resumed)
        except (KeyboardInterrupt, SystemExit):
            interrupted = True
            raise
        except Exception as exc:  # noqa: BLE001 - mọi lỗi thành voice.failed, worker sống tiếp
            reason, failing, details, extra = _failure(exc)
            self._write_failed(
                content_id, directory, reason, failing, details, resumed, timeline,
                failed_name=protocol.VOICE_FAILED_NAME, extra=extra,
            )
            return RenderOutcome(content_id, False, reason, tuple(failing), resumed)
        finally:
            _remove_files(produced)
            if workdir is not None:
                shutil.rmtree(workdir, ignore_errors=True)
            if marker is not None and not interrupted:
                protocol.release_inprogress(marker)

    def _load_script(
        self, script_src: Path, workdir: Path
    ) -> tuple[Mapping[str, Any], list[Mapping[str, Any]], list[dict[str, object]], Path]:
        """Copy kịch bản vào thư mục làm việc, đọc YAML và chạy cổng trước khi TTS."""
        script_copy = workdir / protocol.SCRIPT_NAME
        self._copy_input(script_src, script_copy)
        try:
            doc = yaml.safe_load(script_copy.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise ScriptError(f"không đọc được kịch bản: {type(exc).__name__}: {exc}") from None
        scenes = doc.get("scenes") if isinstance(doc, Mapping) else None
        if not isinstance(scenes, list) or not scenes:
            raise ScriptError("kịch bản phải có scenes")
        try:
            findings = scene_gate.gate_script_for_worker(doc, self.scene_script, scenes)
        except scene_gate.PreRenderGateError as exc:
            raise ScriptGateError(
                "kịch bản không qua cổng trước khi dựng; không gọi renderer",
                failing_scenes=getattr(exc, "scene_ids", []),
                details=exc.findings,
            ) from None
        return doc, scenes, findings, script_copy

    def _synthesize(
        self, scenes: Sequence[Mapping[str, Any]], voice: str
    ) -> tuple[dict[str, list[float]], list[tuple[str, str, Path]]]:
        """TTS từng câu; trả thời lượng đo từ WAV thật và ``(cảnh, câu, file)`` theo thứ tự."""
        durations: dict[str, list[float]] = {}
        items: list[tuple[str, str, Path]] = []
        try:
            for scene in scenes:
                scene_id = str(scene.get("id") or "").strip()
                if not scene_id:
                    raise ScriptError("cảnh thiếu id")
                sentences = timing.split_sentences(str(scene.get("narration") or ""))
                if not sentences:
                    raise ScriptError(f"cảnh '{scene_id}' không có câu nào trong narration")
                scene_durations: list[float] = []
                for sentence in sentences:
                    result = self.tts.tts(sentence, voice)
                    if not isinstance(result.path, (str, os.PathLike)):
                        raise TTSError("TTS phải trả path tới file WAV")
                    path = Path(result.path)
                    if not path.is_file():
                        raise TTSError(f"TTS không tạo file WAV cho cảnh '{scene_id}'")
                    # Đưa vào danh sách xóa trước khi đo để file hỏng cũng được dọn.
                    items.append((scene_id, sentence, path))
                    # Đo độ dài thật của WAV; không tin duration do engine tự báo.
                    scene_durations.append(wav_duration(path))
                durations[scene_id] = scene_durations
        except BaseException:
            _remove_files(path for _, _, path in items)
            raise
        return durations, items

    def _saved_voice(
        self, directory: Path, script_digest: str, voice: str
    ) -> tuple[dict[str, list[float]], list[Path]] | None:
        """Giọng đã lưu của đúng kịch bản và giọng; ``None`` nếu gói chưa có lượt giọng.

        Có ``voice.json`` nhưng khác digest kịch bản, khác giọng hoặc thiếu WAV thì từ chối
        (``voice_stale``) thay vì tạo giọng mới: composition được viết theo giọng đã lưu.
        """
        manifest_path = directory / protocol.VOICE_MANIFEST_NAME
        if manifest_path.is_symlink():
            raise protocol.UnsafePathError("voice.json là symlink, từ chối")
        if not manifest_path.exists():
            return None
        try:
            manifest = protocol.read_json(manifest_path)
        except protocol.ProtocolError as exc:
            raise VoiceStaleError(f"không đọc được voice.json: {exc}") from None
        if not isinstance(manifest, Mapping):
            raise VoiceStaleError("voice.json phải là object JSON")
        if manifest.get("script_hash") != script_digest:
            raise VoiceStaleError("giọng đã lưu thuộc bản kịch bản khác; cần chạy lại lượt giọng")
        if manifest.get("voice") != voice:
            raise VoiceStaleError(
                f"giọng đã lưu là {manifest.get('voice')!r}, yêu cầu dựng dùng {voice!r}"
            )
        voice_dir = directory / protocol.VOICE_DIR_NAME
        if voice_dir.is_symlink() or not voice_dir.is_dir():
            raise VoiceStaleError("thiếu thư mục voice/ của lượt giọng")
        durations: dict[str, list[float]] = {}
        wavs: list[Path] = []
        for item in _as_sequence(manifest.get("sentences")):
            scene_id = item.get("scene_id") if isinstance(item, Mapping) else None
            name = item.get("file") if isinstance(item, Mapping) else None
            if not isinstance(scene_id, str) or not isinstance(name, str) or not VOICE_FILE_RE.fullmatch(name):
                raise VoiceStaleError("voice.json có câu sai định dạng")
            path = voice_dir / name
            if path.is_symlink() or not path.is_file():
                raise VoiceStaleError(f"thiếu file giọng {protocol.VOICE_DIR_NAME}/{name}")
            durations.setdefault(scene_id, []).append(wav_duration(path))
            wavs.append(path)
        if not wavs:
            raise VoiceStaleError("voice.json không có câu nào")
        return durations, wavs

    def _check_length(self, doc: Mapping[str, Any], total_s: float) -> None:
        """Chặn giọng vượt giới hạn định dạng; thiếu hàm giới hạn là lỗi, không bỏ qua."""
        video = doc.get("video") if isinstance(doc, Mapping) else None
        video_format = video.get("format") if isinstance(video, Mapping) else None
        limit_for = getattr(self.scene_script, "max_total_seconds", None)
        if not callable(limit_for):
            raise WorkerError(
                "scene_script thiếu max_total_seconds; không kiểm tra được giới hạn"
                " thời lượng của định dạng"
            )
        limit = limit_for(video_format)
        if limit is not None and total_s > limit + 1e-9:
            raise TooLongError(
                f"giọng dài {total_s:.1f} giây, định dạng {video_format} tối đa {limit:g} giây",
                total_s=total_s,
                limit_s=float(limit),
            )

    # -- dựng một gói -----------------------------------------------------
    def _render(self, content_id: str, request: Mapping[str, Any]) -> RenderOutcome:
        directory: Path | None = None
        marker: Path | None = None
        resumed = False
        timeline: timing.Timeline | None = None
        workdir: Path | None = None
        interrupted = False
        try:
            directory = protocol.package_dir(self.root, content_id)
            marker, resumed = protocol.acquire_inprogress(directory)
            self._clean_leftovers(directory)
            composition_src = protocol.safe_file(
                self.root,
                content_id,
                str(request.get("composition") or protocol.COMPOSITION_NAME),
                must_exist=True,
            )
            script_src = protocol.safe_file(
                self.root,
                content_id,
                str(request.get("script") or protocol.SCRIPT_NAME),
                must_exist=True,
            )

            workdir = Path(tempfile.mkdtemp(prefix=".render-work-", dir=str(directory)))
            doc, scenes, findings, script_copy = self._load_script(script_src, workdir)

            self._copy_assets(directory, workdir)
            self._copy_kit(workdir)
            self._copy_fonts(workdir)
            composition_copy = workdir / RENDER_ENTRY_NAME
            composition_text = self._copy_composition(composition_src, composition_copy)
            # Kiểm tra nguồn và hash tài nguyên kit trước khi gọi TTS: manifest hoặc tệp
            # sai thì dừng ngay, không đốt một lượt giọng rồi mới phát hiện.
            kit_assets = self._kit_assets_used(composition_text)

            voice = str(request.get("voice") or DEFAULT_VOICE)
            temporary: list[Path] = []
            try:
                saved = self._saved_voice(directory, _digest(script_copy), voice)
                if saved is not None:
                    durations, wavs = saved
                else:
                    durations, items = self._synthesize(scenes, voice)
                    wavs = temporary = [path for _, _, path in items]
                timeline = timing.build_timeline(scenes, durations)
                protocol.atomic_write_json(directory / protocol.TIMING_NAME, timing.timeline_report(timeline))
                self._check_length(doc, timeline.total_s)

                expected = [(scene.scene_id, scene.duration_s) for scene in timeline.scenes]
                static_findings = static_check.check_html(composition_text, expected)
                if static_findings:
                    raise StaticCheckError(
                        "composition không qua kiểm tra tĩnh; không gọi renderer",
                        failing_scenes=static_check.failing_scene_ids(static_findings),
                        details=[finding.as_dict() for finding in static_findings],
                    )

                narration = concat_wavs(wavs, workdir / "narration.wav")
            finally:
                # WAV tạo ngay trong lượt dựng chỉ cần tới lúc ghép narration; xóa để tmpfs
                # /tmp không tích lũy. Giọng đã lưu của lượt giọng được giữ nguyên.
                _remove_files(temporary)
            try:
                audio_plan = audio_mixer.select_audio(
                    doc, timeline, library_dir=self.audio_library_dir
                )
            except Exception as exc:  # noqa: BLE001 - optional audio must never fail a render
                # The library is operator-supplied data; an unexpected shape or I/O
                # error is reported as a warning and the render continues silently.
                logging.warning(
                    "Video Factory audio: audio library unusable (%s); "
                    "rendering without music or effects",
                    type(exc).__name__,
                )
                audio_plan = audio_mixer.AudioPlan(
                    mood=None,
                    music=None,
                    warnings=(
                        "audio library could not be read "
                        f"({type(exc).__name__}); rendered without music or effects",
                    ),
                )
            for warning in audio_plan.warnings:
                logging.warning("Video Factory audio: %s", warning)
            tmp_video = self._temp_path(directory, protocol.VIDEO_NAME)
            try:
                render_audio = self.renderer.render(
                    composition_copy,
                    tmp_video,
                    audio=workdir / "narration.wav",
                    audio_plan=audio_plan,
                    duration_s=timeline.total_s,
                )
            except RenderError:
                tmp_video.unlink(missing_ok=True)
                raise
            audio_mixed = render_audio.audio_mixed
            audio_warnings = render_audio.warnings
            for warning in audio_warnings:
                logging.warning("Video Factory audio: %s", warning)
            try:
                if tmp_video.stat().st_size <= 0:
                    raise RenderError("renderer tạo file video rỗng")
            except OSError:
                raise RenderError("renderer không tạo video.mp4") from None

            captions_text = timing.captions_srt(timeline)
            report = self._build_report(
                content_id=content_id,
                request=request,
                doc=doc,
                scenes=scenes,
                kit_assets=kit_assets,
                timeline=timeline,
                static_findings=static_findings,
                gate_findings=findings,
                resumed=resumed,
                narration_s=narration,
                tts_name=getattr(self.tts, "name", type(self.tts).__name__),
            )
            report_audio_plan = (
                replace(audio_plan, effects=render_audio.included_effects)
                if audio_mixed
                else audio_plan
            )
            report["audio"] = report_audio_plan.report(
                audio_mixed=audio_mixed,
                warnings=audio_warnings,
                loudness=render_audio.loudness,
            )
            report_path = self._temp_path(directory, protocol.REPORT_NAME)
            report_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            captions_path = self._temp_path(directory, protocol.CAPTIONS_NAME)
            captions_path.write_text(captions_text, encoding="utf-8")

            video_target = protocol.safe_file(self.root, content_id, protocol.VIDEO_NAME)
            captions_target = protocol.safe_file(self.root, content_id, protocol.CAPTIONS_NAME)
            report_target = protocol.safe_file(self.root, content_id, protocol.REPORT_NAME)
            for staged, target in (
                (tmp_video, video_target),
                (captions_path, captions_target),
                (report_path, report_target),
            ):
                staged.chmod(0o644)
                os.replace(staged, target)

            done = {
                "version": REQUEST_VERSION,
                "content_id": content_id,
                "status": "done",
                "generated_at": self._now(),
                "resumed": resumed,
                "duration_s": round(timeline.total_s, 3),
                "preset_scenes": list(_as_sequence(request.get("preset_scenes"))),
                "files": {
                    protocol.VIDEO_NAME: _digest(video_target),
                    protocol.CAPTIONS_NAME: _digest(captions_target),
                    protocol.REPORT_NAME: _digest(report_target),
                },
            }
            protocol.atomic_write_json(directory / protocol.DONE_NAME, done)
            (directory / protocol.FAILED_NAME).unlink(missing_ok=True)
            return RenderOutcome(content_id, True, "done", (), resumed)
        except (KeyboardInterrupt, SystemExit):
            interrupted = True
            raise
        except Exception as exc:  # noqa: BLE001 - báo lỗi rõ, không làm chết worker
            reason, failing, details, extra = _failure(exc)
            self._write_failed(
                content_id, directory, reason, failing, details, resumed, timeline,
                extra=extra,
            )
            return RenderOutcome(content_id, False, reason, tuple(failing), resumed)
        finally:
            if workdir is not None:
                shutil.rmtree(workdir, ignore_errors=True)
            if marker is not None and not interrupted:
                protocol.release_inprogress(marker)

    # -- report / failed --------------------------------------------------
    def _build_report(
        self,
        *,
        content_id: str,
        request: Mapping[str, Any],
        doc: Mapping[str, Any],
        scenes: Sequence[Mapping[str, object]],
        kit_assets: Sequence[Mapping[str, str]],
        timeline: timing.Timeline,
        static_findings: Sequence[static_check.Finding],
        gate_findings: Sequence[Mapping[str, object]],
        resumed: bool,
        narration_s: float,
        tts_name: str,
    ) -> dict[str, Any]:
        third_party_types = getattr(self.scene_script, "THIRD_PARTY_TYPES", FALLBACK_THIRD_PARTY_TYPES)
        ai_visual_types = getattr(self.scene_script, "AI_VISUALS", FALLBACK_AI_VISUAL_TYPES)
        max_ratio = float(
            getattr(self.scene_script, "MAX_THIRD_PARTY_RATIO", FALLBACK_MAX_THIRD_PARTY_RATIO)
        )
        by_scene = {scene.scene_id: scene for scene in timeline.scenes}
        third_party = 0.0
        assets: list[dict[str, object]] = []
        fair_use: list[str] = []
        report_scenes: list[dict[str, object]] = []
        has_ai_visual = False
        for index, scene in enumerate(scenes):
            scene_id = str(scene.get("id") or "").strip()
            span = by_scene[scene_id]
            visual = _visual(scene)
            visual_type = str(visual.get("type") or "")
            asset = _asset_of(scene)
            license_name = str(asset.get("license") or "")
            if visual_type in third_party_types:
                third_party += span.duration_s
            if visual_type in ai_visual_types:
                has_ai_visual = True
            if asset:
                item = {
                    "scene_id": scene_id,
                    "type": visual_type,
                    "source": str(asset.get("source") or ""),
                    "license": license_name,
                    "fair_use": _license_key(license_name) == "fair-use-claim",
                }
                assets.append(item)
                if item["fair_use"]:
                    fair_use.append(scene_id)
            report_scenes.append(
                {
                    "id": scene_id,
                    "index": index,
                    "visual_type": visual_type,
                    "duration_s": round(span.duration_s, 3),
                    "planned_s": round(span.planned_s, 3),
                    "actual_s": round(span.duration_s, 3),
                    "start_s": round(span.start_s, 3),
                    "end_s": round(span.end_s, 3),
                    "drift_s": round(span.drift_s, 3),
                    "sentences": len(span.sentences),
                    "on_screen_text": visual.get("on_screen_text"),
                }
            )
        total = timeline.total_s
        local_assets = self._local_assets(protocol.package_dir(self.root, content_id))
        ai_images = self._ai_images(protocol.package_dir(self.root, content_id), local_assets)
        motion = _as_mapping(request.get("motion"))
        director = _as_mapping(request.get("director"))
        disclosure = _as_mapping(doc.get("video", {}).get("ai_disclosure")) if isinstance(doc.get("video"), Mapping) else {}
        return {
            "version": REPORT_VERSION,
            "content_id": content_id,
            "status": "done",
            "generated_at": self._now(),
            "resumed": resumed,
            "renderer": getattr(self.renderer, "name", type(self.renderer).__name__),
            "tts": {
                "engine": tts_name,
                "voice": str(request.get("voice") or "vieneu-default"),
                "narration_s": round(narration_s, 3),
            },
            "durations": {
                "total_s": round(total, 3),
                "planned_total_s": round(sum(scene.planned_s for scene in timeline.scenes), 3),
                "max_drift_s": round(
                    max((abs(scene.drift_s) for scene in timeline.scenes), default=0.0), 3
                ),
                "tolerance_s": timeline.tolerance,
            },
            "scenes": report_scenes,
            "caption_count": sum(len(scene.sentences) for scene in timeline.scenes),
            "subtitles": {
                "file": protocol.CAPTIONS_NAME,
                "count": sum(len(scene.sentences) for scene in timeline.scenes),
            },
            "video": {"file": protocol.VIDEO_NAME},
            "ai_disclosure": {
                "synthetic_voice": True,
                "synthetic_images": bool(disclosure.get("synthetic_images")) or has_ai_visual or bool(ai_images),
                "label": disclosure.get("label"),
            },
            "motion": {
                "model": motion.get("model"),
                "requests": _as_int(motion.get("requests")),
                "tokens": motion.get("tokens"),
                "tokens_estimated": bool(motion.get("tokens_estimated")),
                "template_scenes": [
                    str(item) for item in _as_sequence(motion.get("template_scenes"))
                ],
                "custom_scenes": [
                    str(item) for item in _as_sequence(motion.get("custom_scenes"))
                ],
                "beat_scenes": [
                    str(item) for item in _as_sequence(motion.get("beat_scenes"))
                ],
            },
            # T070 slice 2: bản dựng lại sau Đạo diễn dựng mang khối ``director`` trong
            # ``render.request``; report giữ lại để người duyệt thấy model, số cảnh đã
            # xem/đổi và nhãn lỗi trình tự. Bản dựng không qua Đạo diễn có khối rỗng.
            "director": {
                "model": director.get("model") if director else None,
                "prompt_version": director.get("prompt_version") if director else None,
                "requests": _as_int(director.get("requests")),
                "scenes_reviewed": _as_int(director.get("scenes_reviewed")),
                "scenes_changed": _as_int(director.get("scenes_changed")),
                "issues": [
                    dict(item)
                    for item in _as_sequence(director.get("issues"))
                    if isinstance(item, Mapping)
                ],
            },
            "repairs": _as_int(request.get("repairs")),
            "preset_scenes": [str(item) for item in _as_sequence(request.get("preset_scenes"))],
            "third_party": {
                "duration_s": round(third_party, 3),
                "ratio": round(third_party / total, 4) if total > 0 else 0.0,
                "limit": max_ratio,
                "types": sorted(str(item) for item in third_party_types),
            },
            "assets": assets,
            "kit_assets": kit_assets,
            "local_assets": local_assets,
            "ai_images": ai_images,
            "ai_image_fallbacks": self._ai_image_fallbacks(protocol.package_dir(self.root, content_id), scenes, ai_images),
            "fair_use_scenes": fair_use,
            "static_check": {
                "passed": not static_findings,
                "findings": [finding.as_dict() for finding in static_findings],
            },
            "gate": {
                "passed": True,
                "warnings": [dict(item) for item in gate_findings if item.get("level") == "warning"],
            },
            "timing": timing.timeline_report(timeline),
        }

    def _kit_assets_used(self, composition_text: str) -> list[dict[str, str]]:
        """Nguồn, giấy phép và hash của tài nguyên kit mà composition dùng.

        Manifest trong kit là nguồn sự thật duy nhất. Worker kiểm tra tệp thật trong
        kit tồn tại và khớp hash nguồn **trước** khi gọi TTS/dựng; thiếu hoặc lệch là
        ``RequestError`` để ``report.json`` không bao giờ ghi giấy phép chưa kiểm chứng.
        Runner trong image có thêm dữ liệu Lottie do build nhúng nên hash nguồn bỏ đúng
        dòng đó; ``shipped_sha256`` ghi hash của tệp thực tế trong kit.
        """
        tracked = {
            path
            for path in static_check.referenced_kit_paths(composition_text)
            if path == "kit/lottie-runner.js"
            or path.startswith("kit/characters/")
            or path.startswith("kit/animations/")
        }
        if not tracked:
            return []

        kit_root = self._kit_directory()
        manifest_path = kit_root / "asset-manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RequestError(
                f"không đọc được manifest giấy phép kit: {type(exc).__name__}"
            ) from None

        if not isinstance(manifest, Mapping) or manifest.get("version") != 1:
            raise RequestError("manifest giấy phép kit sai phiên bản")
        entries = manifest.get("assets")
        if not isinstance(entries, list):
            raise RequestError("manifest giấy phép kit thiếu danh sách assets")

        by_path: dict[str, dict[str, str]] = {}
        required_fields = (
            "path",
            "source",
            "source_url",
            "version",
            "source_sha256",
            "license",
        )
        for entry in entries:
            if not isinstance(entry, Mapping):
                raise RequestError("manifest giấy phép kit có mục không hợp lệ")
            record = {key: entry.get(key) for key in required_fields}
            if not all(isinstance(value, str) and value for value in record.values()):
                raise RequestError("manifest giấy phép kit thiếu nguồn hoặc giấy phép")
            path = record["path"]
            if not path.startswith(RELATIVE_KIT_PREFIX):
                raise RequestError("manifest giấy phép kit có đường dẫn ngoài kit")
            if path in by_path:
                raise RequestError("manifest giấy phép kit có đường dẫn trùng")
            by_path[path] = record  # type: ignore[assignment]

        missing = tracked - by_path.keys()
        if missing:
            raise RequestError(
                "manifest giấy phép kit thiếu mục cho: " + ", ".join(sorted(missing))
            )

        resolved_root = kit_root.resolve()
        records: list[dict[str, str]] = []
        for path in sorted(tracked):
            asset_path = kit_root / path[len(RELATIVE_KIT_PREFIX):]
            resolved = asset_path.resolve()
            if resolved != resolved_root and resolved_root not in resolved.parents:
                raise RequestError(f"tài nguyên kit nằm ngoài kit: {path}")
            if asset_path.is_symlink() or not asset_path.is_file():
                raise RequestError(f"thiếu tài nguyên kit: {path}")
            source_hash, shipped_hash = _kit_asset_hashes(asset_path)
            record = dict(by_path[path])
            if source_hash != record["source_sha256"]:
                raise RequestError(f"hash tài nguyên kit không khớp manifest: {path}")
            record["shipped_sha256"] = shipped_hash
            records.append(record)
        return records

    def _local_assets(self, directory: Path) -> list[str]:
        assets_dir = directory / "assets"
        if not assets_dir.is_dir() or assets_dir.is_symlink():
            return []
        found: list[str] = []
        for entry in sorted(assets_dir.rglob("*")):
            if entry.is_symlink() or not entry.is_file():
                continue
            try:
                found.append(entry.relative_to(directory).as_posix())
            except ValueError:
                continue
        return found

    def _ai_images(self, directory: Path, local_assets: list[str]) -> list[dict[str, object]]:
        """Hình AI có trong gói, theo ``images.json`` của image-factory (cảnh, model, giấy phép, seed).

        Chỉ ghi hình còn nằm trong ``assets/`` của gói; thiếu hoặc hỏng ``images.json`` thì danh sách rỗng.
        """
        path = directory / protocol.IMAGE_MANIFEST_NAME
        if path.is_symlink() or not path.is_file():
            return []
        try:
            manifest = protocol.read_json(path)
        except protocol.ProtocolError:
            return []
        if not isinstance(manifest, Mapping):
            return []
        present = set(local_assets)
        found: list[dict[str, object]] = []
        for item in _as_sequence(manifest.get("images")):
            if not isinstance(item, Mapping) or str(item.get("file")) not in present:
                continue
            found.append({
                "scene_id": str(item.get("scene_id")),
                "file": str(item.get("file")),
                "seed": item.get("seed"),
                "model": manifest.get("model"),
                "license": manifest.get("license"),
            })
        return found

    def _ai_image_fallbacks(self, directory: Path, scenes: Sequence[Mapping[str, object]],
                            ai_images: list[dict[str, object]]) -> list[dict[str, str]]:
        scene_ids = [str(scene.get("id")) for scene in scenes if _visual(scene).get("type") == "ai_image"]
        present = {str(item["scene_id"]) for item in ai_images}
        reasons: dict[str, str] = {}
        path = directory / protocol.IMAGE_MANIFEST_NAME
        if not path.is_symlink() and path.is_file():
            try:
                manifest = protocol.read_json(path)
                for item in _as_sequence(_as_mapping(manifest).get("fallbacks")):
                    if isinstance(item, Mapping) and isinstance(item.get("scene_id"), str) and isinstance(item.get("reason"), str):
                        reasons[item["scene_id"]] = item["reason"]
            except protocol.ProtocolError:
                pass
        return [{"scene_id": scene_id, "reason": reasons.get(scene_id, "missing")}
                for scene_id in scene_ids if scene_id not in present]

    def _kit_directory(self) -> Path:
        configured = os.environ.get("VIDEO_FACTORY_KIT")
        if configured:
            return Path(configured)
        return Path(__file__).resolve().parent / "kit"

    def _copy_tree(self, source: Path, target: Path, *, strict: bool = True) -> None:
        """Copy cây file; ``strict`` từ chối symlink, ngược lại bỏ qua symlink.

        Kit là file của repo nên phải chặt. Font do người vận hành mount có thể chứa
        symlink; bản copy bỏ qua chúng và DejaVu dự phòng vẫn dùng được.
        """
        for root, dirs, files in os.walk(source, followlinks=False):
            root_path = Path(root)
            for name in list(dirs):
                if not (root_path / name).is_symlink():
                    continue
                if strict:
                    raise protocol.UnsafePathError(
                        f"thư mục tài nguyên là symlink, từ chối: {name}"
                    )
                dirs.remove(name)
            relative = root_path.relative_to(source)
            destination = target / relative
            try:
                destination.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise RequestError(f"không tạo được thư mục tạm: {exc}") from None
            for name in files:
                item = root_path / name
                if item.is_symlink() or not item.is_file():
                    if strict:
                        raise protocol.UnsafePathError(
                            f"file tài nguyên là symlink/không phải file, từ chối: {name}"
                        )
                    continue
                try:
                    shutil.copyfile(item, destination / name)
                except OSError as exc:
                    raise RequestError(f"không copy được tài nguyên {name}: {exc}") from None

    def _copy_input(self, source: Path, target: Path) -> None:
        try:
            target.write_bytes(source.read_bytes())
        except OSError as exc:
            raise RequestError(f"không copy được {source.name}: {exc}") from None

    def _copy_composition(self, source: Path, target: Path) -> str:
        """Ghi ``index.html`` cho HyperFrames và trả đúng nội dung đã ghi.

        Đường dẫn tuyệt đối ``/opt/video-factory/...`` của composition cũ được đổi sang
        tương đối trong **bản copy** (kit/ và fonts/ nằm cạnh index.html), nên checker
        tĩnh và renderer chạy trên cùng một chuỗi byte.
        """
        try:
            data = source.read_bytes()
        except OSError as exc:
            raise RequestError(f"không đọc được composition: {exc}") from None
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise RequestError("composition không phải UTF-8 hợp lệ") from None
        text = _normalize_render_paths(text)
        try:
            # BOM UTF-8 để tiếng Việt vẫn đúng khi không có <meta charset>.
            target.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
        except OSError as exc:
            raise RequestError(f"không copy được composition: {exc}") from None
        return text

    def _copy_assets(self, directory: Path, workdir: Path) -> None:
        source = directory / "assets"
        if source.is_symlink():
            raise protocol.UnsafePathError("thư mục assets là symlink, từ chối")
        if not source.exists():
            return
        if not source.is_dir():
            raise protocol.UnsafePathError("assets không phải thư mục")
        target = workdir / "assets"
        try:
            target.mkdir()
        except OSError as exc:
            raise RequestError(f"không tạo được thư mục assets tạm: {exc}") from None
        self._copy_tree(source, target)

    def _copy_kit(self, workdir: Path) -> None:
        source = self._kit_directory()
        if source.is_symlink() or not source.is_dir():
            return
        target = workdir / "kit"
        try:
            target.mkdir()
        except OSError as exc:
            raise RequestError(f"không tạo được thư mục kit tạm: {exc}") from None
        self._copy_tree(source, target)

    def _fonts_directory(self) -> Path:
        """Thư mục font: bản của người vận hành nếu dùng được, ngược lại font trong image.

        ``VIDEO_FACTORY_FONTS`` rỗng thì dùng font bake trong image. Biến trỏ tới
        thư mục không tồn tại, không phải thư mục hoặc symlink cũng rơi về font trong
        image; chỉ log tên thư mục, không log đường dẫn đầy đủ của host.
        """
        configured = os.environ.get(FONTS_ENV, "").strip()
        if not configured:
            return DEFAULT_FONTS_DIR
        candidate = Path(configured)
        if not candidate.is_symlink() and candidate.is_dir():
            return candidate
        logging.warning(
            "Font thương hiệu: thư mục %s không dùng được; dùng font trong image",
            candidate.name or "?",
        )
        return DEFAULT_FONTS_DIR

    def _copy_fonts(self, workdir: Path) -> None:
        """Copy font thương hiệu vào ``<workdir>/fonts`` để ``kit/styles.css`` trỏ tới.

        ``VIDEO_FACTORY_FONTS`` dùng được thì thắng đường dẫn mặc định trong image;
        biến rỗng hoặc trỏ sai thì dùng font trong image. Không có font nào (máy dev,
        image cũ) thì bỏ qua: CSS fallback DejaVu Sans.
        """
        source = self._fonts_directory()
        if source.is_symlink() or not source.is_dir():
            return
        target = workdir / "fonts"
        try:
            target.mkdir()
        except OSError as exc:
            raise RequestError(f"không tạo được thư mục fonts tạm: {exc}") from None
        self._copy_tree(source, target, strict=False)

    def _temp_path(self, directory: Path, final_name: str) -> Path:
        fd, tmp_name = tempfile.mkstemp(prefix=f".{final_name}.", suffix=".tmp", dir=str(directory))
        os.close(fd)
        return Path(tmp_name)

    def _write_failed(
        self,
        content_id: str,
        directory: Path | None,
        reason: str,
        failing_scenes: Sequence[str],
        details: Sequence[object],
        resumed: bool,
        timeline: timing.Timeline | None,
        *,
        failed_name: str = protocol.FAILED_NAME,
        extra: Mapping[str, object] | None = None,
    ) -> None:
        if directory is None:
            return
        payload = {
            "version": REQUEST_VERSION,
            "content_id": content_id,
            "status": "failed",
            "reason": reason,
            "failing_scenes": [str(item) for item in failing_scenes],
            "errors": [
                item if isinstance(item, Mapping) else {"message": str(item)}
                for item in details
            ],
            "resumed": resumed,
            "generated_at": self._now(),
        }
        if extra:
            payload.update(extra)
        if timeline is not None:
            payload["scene_durations"] = {
                scene.scene_id: round(scene.duration_s, 3) for scene in timeline.scenes
            }
        try:
            protocol.atomic_write_json(directory / failed_name, payload)
        except (OSError, protocol.ProtocolError):
            pass

    def _best_effort_failed(
        self,
        content_id: str,
        reason: str,
        failing_scenes: Sequence[str],
        details: Sequence[object],
        failed_name: str = protocol.FAILED_NAME,
    ) -> None:
        try:
            directory = protocol.package_dir(self.root, content_id)
            self._write_failed(
                content_id, directory, reason, failing_scenes, details, False, None,
                failed_name=failed_name,
            )
        except (OSError, protocol.ProtocolError):
            pass

    def _clean_leftovers(self, directory: Path) -> None:
        """Xóa thư mục/tệp tạm còn sót từ lần chạy trước (không xóa marker).

        Kho gói dùng chung với Ops nên chỉ xóa mục do chính user này sở hữu và có tiền
        tố temp của Video Factory; temp đang ghi của Ops (ví dụ ``.manifest.*.tmp``)
        phải được giữ nguyên.
        """
        try:
            entries = list(directory.iterdir())
        except OSError:
            return
        for entry in entries:
            name = entry.name
            try:
                entry_stat = entry.lstat()
            except OSError:
                continue
            if not _owned_by_current_user(entry_stat):
                continue
            try:
                if name.startswith(VF_DIR_PREFIXES):
                    if entry.is_symlink():
                        entry.unlink()
                    elif entry.is_dir():
                        shutil.rmtree(entry, ignore_errors=True)
                    elif entry.is_file():
                        entry.unlink()
                elif name.startswith(VF_TEMP_PREFIXES) and name.endswith(".tmp"):
                    if entry.is_symlink():
                        entry.unlink()
                    elif entry.is_file():
                        entry.unlink()
            except OSError:
                continue


def _failure(exc: Exception) -> tuple[str, list[str], list[object], dict[str, object]]:
    """``(reason, cảnh lỗi, chi tiết, trường thêm)`` để ghi ``render.failed``/``voice.failed``."""
    if isinstance(exc, (ScriptGateError, StaticCheckError)):
        return exc.reason, list(exc.failing_scenes), list(exc.details), {}
    if isinstance(exc, TTSUnavailableError):
        return "tts_unavailable", [], [str(exc)], {}
    if isinstance(exc, TTSError):
        return "tts_error", [], [str(exc)], {}
    if isinstance(exc, TooLongError):
        extra: dict[str, object] = {}
        if exc.total_s is not None:
            extra["total_s"] = round(float(exc.total_s), 3)
        if exc.limit_s is not None:
            extra["limit_s"] = round(float(exc.limit_s), 3)
        return exc.reason, [], [str(exc)], extra
    if isinstance(exc, WorkerError):
        return exc.reason, [], [str(exc)], {}
    if isinstance(exc, RenderError):
        return "render_error", [], [str(exc)], {}
    if isinstance(exc, protocol.ProtocolError):
        return "bad_request", [], [str(exc)], {}
    return "worker_error", [], [f"{type(exc).__name__}: {exc}"], {}


def _remove_files(paths: Iterable[Path]) -> None:
    for path in paths:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass


def _owned_by_current_user(st: os.stat_result) -> bool:
    """Mục do user hiện tại sở hữu; hệ không có uid POSIX (Windows) coi là của mình."""
    geteuid = getattr(os, "geteuid", None)
    return geteuid is None or st.st_uid == geteuid()


def _shared_gid() -> int | None:
    """GID nhóm dùng chung nếu host có nhóm; ``None`` để bỏ qua ``chgrp``."""
    if grp is None:
        return None
    try:
        grp.getgrgid(SHARED_GID)
    except (KeyError, OverflowError, ValueError, OSError):
        return None
    return SHARED_GID


def _share_directory(path: str | os.PathLike[str], st: os.stat_result, gid: int | None) -> None:
    """Sửa mục do user hiện tại sở hữu; kiểm tra lại inode và symlink trước khi đổi."""
    try:
        current = os.lstat(path)
    except OSError as exc:
        logging.warning('Kho gói dùng chung: bỏ qua %s (%s)', path, exc)
        return
    if stat.S_ISLNK(current.st_mode) or (
        (current.st_dev, current.st_ino) != (st.st_dev, st.st_ino)
    ):
        return
    if current.st_uid != os.geteuid():
        return
    if gid is not None and current.st_gid != gid:
        try:
            os.chown(path, -1, gid, follow_symlinks=False)
        except OSError as exc:
            logging.warning('Kho gói dùng chung: không đổi được nhóm %s (%s)', path, exc)
    mode = stat.S_IMODE(current.st_mode)
    wanted = mode | SHARED_DIR_BITS
    if wanted != mode:
        try:
            os.chmod(path, wanted)
        except OSError as exc:
            logging.warning('Kho gói dùng chung: không đổi được quyền %s (%s)', path, exc)


def ensure_shared_store(root: str | os.PathLike[str]) -> None:
    """Sửa phần do user hiện tại sở hữu trong kho gói dùng chung với Ops.

    Video Factory là bên thứ hai ghi volume ``content-data``: với volume đã tồn tại, tự
    chgrp (nếu host có nhóm ``SHARED_GID``) và bật group rwx + setgid trên kho gói và
    các thư mục gói cấp 1 do ``vf`` sở hữu. Không đi theo symlink, không đệ quy ra ngoài
    ``root``; lỗi từng mục được log và bỏ qua, không làm worker dừng. Trên hệ không có
    quyền sở hữu POSIX (Windows, khi chạy thử cục bộ) hàm không làm gì.
    """
    if not hasattr(os, "geteuid"):
        return
    try:
        base = Path(root)
        try:
            root_stat = os.lstat(base)
        except FileNotFoundError:
            return
        if not stat.S_ISDIR(root_stat.st_mode):
            return
        if root_stat.st_uid != os.geteuid() and not os.access(base, os.W_OK):
            logging.warning(
                'Kho gói %s không thuộc user hiện tại và không ghi được; kiểm tra volume content-data',
                base,
            )
        gid = _shared_gid()
        _share_directory(base, root_stat, gid)
        with os.scandir(base) as entries:
            for entry in entries:
                try:
                    entry_stat = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    logging.warning('Kho gói dùng chung: bỏ qua %s (%s)', entry.path, exc)
                    continue
                if stat.S_ISDIR(entry_stat.st_mode):
                    _share_directory(entry.path, entry_stat, gid)
    except Exception as exc:  # noqa: BLE001 - không được làm worker dừng
        logging.warning('Kho gói dùng chung: bỏ qua sửa quyền (%s)', exc)


def resolve_packages_root(raw: str | os.PathLike[str]) -> Path:
    """Đường dẫn kho gói luôn tuyệt đối, không phụ thuộc cwd của tiến trình."""
    return Path(raw).resolve()


def build_tts(kind: str, workdir: str | os.PathLike[str]) -> TTSEngine:
    if kind == "fake":
        return SilentTTS(workdir)
    if kind == "vieneu":
        return VieNeuTTS(workdir)
    raise ValueError(f"TTS không hỗ trợ: {kind!r}")


def main(argv: Sequence[str] | None = None) -> int:
    # Kho gói dùng chung với Ops (nhóm content): file/thư mục mới phải ghi được bởi group.
    os.umask(0o002)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--packages",
        default=os.environ.get("PACKAGES_ROOT", "/packages"),
        help="kho gói (mặc định PACKAGES_ROOT hoặc /packages)",
    )
    parser.add_argument("--tts", choices=("fake", "vieneu"), default="vieneu")
    parser.add_argument("--poll", type=float, default=DEFAULT_POLL_SECONDS)
    parser.add_argument("--once", action="store_true", help="xử lý tối đa một yêu cầu rồi thoát")
    parser.add_argument(
        "--fake-renderer",
        action="store_true",
        help="chỉ dùng khi thử cục bộ: tạo video rỗng thay vì gọi HyperFrames",
    )
    args = parser.parse_args(argv)
    packages = resolve_packages_root(args.packages)
    ensure_shared_store(packages)

    try:
        scene_script = scene_gate.load_scene_script()
    except scene_gate.GateError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    workdir = Path(tempfile.mkdtemp(prefix="video-factory-tts-"))
    try:
        tts = build_tts(args.tts, workdir)
        if args.fake_renderer:
            class _FakeRenderer:
                name = "fake"

                def render(
                    self,
                    composition,
                    out,
                    audio=None,
                    audio_plan=None,
                    duration_s=None,
                ):  # noqa: ANN001
                    Path(out).write_bytes(b"FAKE-MP4")
                    return AudioRenderResult()

            renderer = _FakeRenderer()
        else:
            renderer = HyperFramesRenderer()
        worker = RenderWorker(packages, tts=tts, renderer=renderer, scene_script=scene_script)
        return worker.run_forever(poll_seconds=args.poll, once=args.once)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
