#!/usr/bin/env python3
"""Worker Video Factory: nhận ``render.request`` và dựng video trong container không mạng.

Mỗi lần một video. Trình tự:

1. Đọc ``render.request``, copy ``script.yaml``/``composition.html``/``assets``/``kit``
   vào thư mục dựng riêng trong gói; chạy cổng ``scripts/scene_script.py`` + nhãn AI
   trước khi TTS (clip > 5 giây hoặc bên thứ ba quá ngưỡng thì dừng ngay).
2. TTS từng câu, **đo độ dài WAV thật** (không tin duration engine báo), tính timeline;
   lệch > 0,2 giây là ``timing_drift`` và dừng trước khi dựng. Ghi ``timing.json``.
3. Kiểm tra tĩnh **bản copy** composition; gọi renderer (HyperFrames) với bản copy đó
   và narration WAV; ghi ``captions.srt``, ``report.json``.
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
import shutil
import stat
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

try:
    import grp
except ImportError:  # Windows: không có nhóm POSIX, bỏ qua sửa quyền kho gói
    grp = None  # type: ignore[assignment]

import protocol
import scene_gate
import static_check
import timing
from renderer import HyperFramesRenderer, RenderError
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
)
VF_DIR_PREFIXES = (".render-work-", ".render-video-")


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


class TimingDriftError(WorkerError):
    reason = "timing_drift"

    def __init__(self, message: str, *, drifts: Sequence[timing.Drift]) -> None:
        self.drifts = tuple(drifts)
        self.failing_scenes = [drift.scene_id for drift in drifts]
        self.details = [drift.as_dict() for drift in drifts]
        super().__init__(message)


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
        renderer: Any,
        scene_script: Any = None,
        now=_now_iso,
    ) -> None:
        self.root = Path(packages_root)
        self.tts = tts
        self.renderer = renderer
        self.scene_script = scene_script or scene_gate.load_scene_script()
        self._now = now

    # -- vòng lặp ---------------------------------------------------------
    def run_once(self) -> RenderOutcome | None:
        try:
            packages = protocol.list_request_packages(self.root)
        except protocol.ProtocolError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr, flush=True)
            return None
        for content_id in packages:
            try:
                request = protocol.read_request(self.root, content_id)
            except (protocol.ProtocolError, OSError) as exc:
                message = f"{type(exc).__name__}: {exc}"
                self._best_effort_failed(content_id, RequestError.reason, [], [message])
                return RenderOutcome(content_id, False, RequestError.reason, (), False)
            try:
                return self._render(content_id, request)
            except (KeyboardInterrupt, SystemExit):
                raise
            except Exception as exc:  # noqa: BLE001 - một gói lỗi không làm chết loop
                message = f"{type(exc).__name__}: {exc}"
                self._best_effort_failed(content_id, "worker_error", [], [message])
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

            self._copy_assets(directory, workdir)
            self._copy_kit(workdir)
            composition_copy = workdir / protocol.COMPOSITION_NAME
            composition_text = self._copy_composition(composition_src, composition_copy)

            voice = str(request.get("voice") or "vieneu-default")
            durations: dict[str, list[float]] = {}
            wavs: list[Path] = []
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
                        if not isinstance(result.path, Path) and not isinstance(result.path, (str, os.PathLike)):
                            raise TTSError("TTS phải trả path tới file WAV")
                        path = Path(result.path)
                        if not path.is_file():
                            raise TTSError(f"TTS không tạo file WAV cho cảnh '{scene_id}'")
                        # Đưa vào danh sách xóa trước khi đo để file hỏng cũng được dọn.
                        wavs.append(path)
                        # Đo độ dài thật của WAV; không tin duration do engine tự báo.
                        length = wav_duration(path)
                        scene_durations.append(length)
                    durations[scene_id] = scene_durations
                timeline = timing.build_timeline(scenes, durations)
                protocol.atomic_write_json(directory / protocol.TIMING_NAME, timing.timeline_report(timeline))

                drifts = timeline.drifts()
                if drifts:
                    raise TimingDriftError(
                        "thời lượng TTS lệch kịch bản quá dung sai; dừng trước khi dựng",
                        drifts=drifts,
                    )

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
                # WAV từng câu chỉ cần tới lúc ghép narration; xóa ngay để tmpfs /tmp
                # không tích lũy qua nhiều lần dựng (thành công hay lỗi).
                for path in wavs:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass
            tmp_video = self._temp_path(directory, protocol.VIDEO_NAME)
            try:
                self.renderer.render(composition_copy, tmp_video, audio=workdir / "narration.wav")
            except RenderError:
                tmp_video.unlink(missing_ok=True)
                raise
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
                timeline=timeline,
                static_findings=static_findings,
                gate_findings=findings,
                resumed=resumed,
                narration_s=narration,
                tts_name=getattr(self.tts, "name", type(self.tts).__name__),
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
        except TimingDriftError as exc:
            self._write_failed(content_id, directory, exc.reason, exc.failing_scenes, exc.details, resumed, timeline)
            return RenderOutcome(content_id, False, exc.reason, tuple(exc.failing_scenes), resumed)
        except ScriptGateError as exc:
            self._write_failed(content_id, directory, exc.reason, exc.failing_scenes, exc.details, resumed, timeline)
            return RenderOutcome(content_id, False, exc.reason, tuple(exc.failing_scenes), resumed)
        except StaticCheckError as exc:
            self._write_failed(content_id, directory, exc.reason, exc.failing_scenes, exc.details, resumed, timeline)
            return RenderOutcome(content_id, False, exc.reason, tuple(exc.failing_scenes), resumed)
        except TTSUnavailableError as exc:
            self._write_failed(content_id, directory, "tts_unavailable", [], [str(exc)], resumed, timeline)
            return RenderOutcome(content_id, False, "tts_unavailable", (), resumed)
        except TTSError as exc:
            self._write_failed(content_id, directory, "tts_error", [], [str(exc)], resumed, timeline)
            return RenderOutcome(content_id, False, "tts_error", (), resumed)
        except (ScriptError, RequestError) as exc:
            self._write_failed(content_id, directory, exc.reason, [], [str(exc)], resumed, timeline)
            return RenderOutcome(content_id, False, exc.reason, (), resumed)
        except RenderError as exc:
            self._write_failed(content_id, directory, "render_error", [], [str(exc)], resumed, timeline)
            return RenderOutcome(content_id, False, "render_error", (), resumed)
        except protocol.ProtocolError as exc:
            self._write_failed(content_id, directory, "bad_request", [], [str(exc)], resumed, timeline)
            return RenderOutcome(content_id, False, "bad_request", (), resumed)
        except Exception as exc:  # noqa: BLE001 - báo lỗi rõ, không làm chết worker
            message = f"{type(exc).__name__}: {exc}"
            self._write_failed(content_id, directory, "worker_error", [], [message], resumed, timeline)
            return RenderOutcome(content_id, False, "worker_error", (), resumed)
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
        motion = _as_mapping(request.get("motion"))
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
                "synthetic_images": bool(disclosure.get("synthetic_images")) or has_ai_visual,
                "label": disclosure.get("label"),
            },
            "motion": {
                "model": motion.get("model"),
                "requests": _as_int(motion.get("requests")),
                "tokens": motion.get("tokens"),
                "tokens_estimated": bool(motion.get("tokens_estimated")),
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
            "local_assets": local_assets,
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

    def _kit_directory(self) -> Path:
        configured = os.environ.get("VIDEO_FACTORY_KIT")
        if configured:
            return Path(configured)
        return Path(__file__).resolve().parent / "kit"

    def _copy_tree(self, source: Path, target: Path) -> None:
        for root, dirs, files in os.walk(source, followlinks=False):
            root_path = Path(root)
            for name in list(dirs):
                if (root_path / name).is_symlink():
                    raise protocol.UnsafePathError(
                        f"thư mục tài nguyên là symlink, từ chối: {name}"
                    )
            relative = root_path.relative_to(source)
            destination = target / relative
            try:
                destination.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise RequestError(f"không tạo được thư mục tạm: {exc}") from None
            for name in files:
                item = root_path / name
                if item.is_symlink() or not item.is_file():
                    raise protocol.UnsafePathError(
                        f"file tài nguyên là symlink/không phải file, từ chối: {name}"
                    )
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
        try:
            data = source.read_bytes()
        except OSError as exc:
            raise RequestError(f"không đọc được composition: {exc}") from None
        if not data.startswith(b"\xef\xbb\xbf"):
            data = b"\xef\xbb\xbf" + data
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise RequestError("composition không phải UTF-8 hợp lệ") from None
        try:
            target.write_bytes(data)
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
        if timeline is not None:
            payload["scene_durations"] = {
                scene.scene_id: round(scene.duration_s, 3) for scene in timeline.scenes
            }
        try:
            protocol.atomic_write_json(directory / protocol.FAILED_NAME, payload)
        except (OSError, protocol.ProtocolError):
            pass

    def _best_effort_failed(
        self, content_id: str, reason: str, failing_scenes: Sequence[str], details: Sequence[object]
    ) -> None:
        try:
            directory = protocol.package_dir(self.root, content_id)
            self._write_failed(content_id, directory, reason, failing_scenes, details, False, None)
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

                def render(self, composition, out, audio=None):  # noqa: ANN001
                    Path(out).write_bytes(b"FAKE-MP4")
                    return None

            renderer = _FakeRenderer()
        else:
            renderer = HyperFramesRenderer()
        worker = RenderWorker(packages, tts=tts, renderer=renderer, scene_script=scene_script)
        return worker.run_forever(poll_seconds=args.poll, once=args.once)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
