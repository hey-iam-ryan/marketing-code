#!/usr/bin/env python3
"""Nhạc nền và hiệu ứng âm thanh có giấy phép (T046).

Thư viện âm thanh nằm **ngoài repo**, mount chỉ đọc vào container và bật bằng
``VIDEO_FACTORY_AUDIO_LIBRARY`` (rỗng = tắt). Mỗi file dùng được phải có một mục
trong ``manifest.json`` của thư viện, ghi ``kind`` (``music`` hoặc ``sfx``), nhãn
cảm xúc/tag, nguồn và giấy phép; file không có mục bị bỏ qua. Đường dẫn được kiểm
tra: từ chối đường dẫn tuyệt đối, ``..`` và mọi symlink thoát khỏi thư viện.

Chọn nhạc theo cảm xúc/tag của kịch bản, **tất định** theo ``content_id`` (không
gọi LLM). Hiệu ứng đặt đúng mốc chuyển cảnh của timeline: mở đầu ``whoosh``, cảnh
thẻ chữ ``pop``, cảnh cuối ``hit``; thiếu vai thì rơi về hiệu ứng bất kỳ.

Trộn bằng ffmpeg một lượt: nhạc lặp/cắt đúng độ dài video, fade in/out, ducking
kiểu sidechain dưới giọng đọc, hiệu ứng đặt bằng ``adelay``, chuẩn hoá độ lớn
tổng hợp về ``TARGET_LUFS`` (-16 LUFS, true peak -1.5 dBTP) để giọng vẫn rõ.
Thiếu thư viện/rỗng/lỗi trộn thì worker dựng như cũ với giọng đọc và ghi cảnh
báo, không làm hỏng video.

Chỉ dùng thư viện chuẩn; ffmpeg là subprocess danh sách tham số, không shell.
"""
from __future__ import annotations

import json
import os
import random
import re
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

from renderer import minimal_environment

AUDIO_LIBRARY_ENV = "VIDEO_FACTORY_AUDIO_LIBRARY"
MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1
MUSIC_KIND = "music"
SFX_KIND = "sfx"
KINDS = (MUSIC_KIND, SFX_KIND)
SFX_ROLES = ("whoosh", "pop", "hit")
STATUS_DISABLED = "disabled"
STATUS_MISSING = "missing"
STATUS_EMPTY = "empty"
STATUS_READY = "ready"
STATUS_NO_TRACKS = "no_tracks"
STATUS_MIX_FAILED = "mix_failed"

# Độ lớn đích của bản trộn: -16 LUFS hợp video ngắn trên điện thoại, giọng đọc
# vẫn rõ khi có nhạc; true peak -1.5 dBTP chừa headroom cho AAC 128 kbps.
TARGET_LUFS = -16.0
TRUE_PEAK_DBTP = -1.5
LOUDNESS_RANGE = 11.0
SAMPLE_RATE = 48_000
CHANNELS = 2
MUSIC_GAIN_DB = -20.0
SFX_GAIN_DB = -12.0
MUSIC_FADE_IN_S = 1.5
MUSIC_FADE_OUT_S = 2.5
SFX_MAX_SECONDS = 2.0
# Ngưỡng sidechain: giọng đọc đi qua ngưỡng là nhạc bị nén mạnh (tỷ lệ 8:1) rồi
# nhả chậm 350 ms, đủ để không nghe nhạc "nhảy" giữa các câu.
DUCK_THRESHOLD = 0.03
DUCK_RATIO = 8.0
DUCK_ATTACK_MS = 20.0
DUCK_RELEASE_MS = 350.0
DEFAULT_MIX_TIMEOUT_SECONDS = 120.0
MAX_STDERR_CHARS = 2_000
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._/-]+$", re.ASCII)


class AudioError(Exception):
    """Không trộn được nhạc/hiệu ứng; worker dự phòng về giọng đọc."""


@dataclass(frozen=True)
class AudioFile:
    """Một file trong thư viện, đã qua kiểm tra đường dẫn và manifest."""

    path: Path
    relative_path: str
    kind: str
    moods: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    source: str = ""
    license: str = ""
    title: str = ""
    artist: str = ""


@dataclass(frozen=True)
class AudioLibrary:
    status: str
    music: tuple[AudioFile, ...] = ()
    sfx: tuple[AudioFile, ...] = ()
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def ready(self) -> bool:
        return self.status == STATUS_READY


@dataclass(frozen=True)
class MusicPick:
    entry: AudioFile
    matched: bool
    fade_in_s: float
    fade_out_s: float
    gain_db: float = MUSIC_GAIN_DB


@dataclass(frozen=True)
class SfxPick:
    entry: AudioFile
    role: str
    at_s: float
    scene_id: str
    gain_db: float = SFX_GAIN_DB


@dataclass(frozen=True)
class AudioPlan:
    status: str
    music: MusicPick | None = None
    sfx: tuple[SfxPick, ...] = ()
    moods: tuple[str, ...] = ()
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def mixed(self) -> bool:
        return self.music is not None or bool(self.sfx)


def _fold(value: object) -> str:
    """Chuẩn hoá nhãn: bỏ dấu tiếng Việt, chữ thường, nối bằng dấu ``-``."""
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", text)
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", "-", stripped.casefold()).strip("-")


def _tokens(value: object) -> tuple[str, ...]:
    """Nhận chuỗi hoặc danh sách chuỗi; trả nhãn đã chuẩn hoá, không trùng."""
    values: Sequence[object]
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple)):
        values = list(value)
    else:
        values = []
    found: list[str] = []
    for item in values:
        token = _fold(item)
        if token and token not in found:
            found.append(token)
    return tuple(found)


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def library_root_from_env(environ: Mapping[str, str] | None = None) -> Path | None:
    """Thư mục thư viện từ biến môi trường; rỗng/không đặt nghĩa là tắt."""
    source = environ if environ is not None else os.environ
    raw = str(source.get(AUDIO_LIBRARY_ENV, "") or "").strip()
    return Path(raw).expanduser() if raw else None


def _warning(name: str, reason: str) -> str:
    return f"{name}: {reason}"


def _safe_entry_path(root: Path, name: object) -> Path:
    """Đường dẫn tương đối an toàn trong thư viện; từ chối ``..``/tuyệt đối/symlink."""
    text = _text(name)
    if text.startswith("/"):
        # pathlib ghép đường dẫn tuyệt đối vào root nên containment check vẫn qua;
        # report sẽ ghi đường dẫn tuyệt đối, trái với hợp đồng manifest.
        raise ValueError("không nhận đường dẫn tuyệt đối")
    if not text or not _SAFE_NAME_RE.fullmatch(text) or "\\" in text or "\x00" in text:
        raise ValueError("tên file không hợp lệ")
    parts = PurePosixPath(text).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise ValueError("tên file không hợp lệ")
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("file là symlink")
    if not current.is_file():
        raise ValueError("không thấy file")
    try:
        resolved_root = root.resolve()
        resolved = current.resolve()
    except OSError:
        raise ValueError("không kiểm tra được đường dẫn") from None
    if resolved_root not in resolved.parents:
        raise ValueError("file thoát khỏi thư viện")
    return current


def _parse_entry(root: Path, raw: object) -> AudioFile:
    if not isinstance(raw, Mapping):
        raise ValueError("mục manifest phải là object")
    name = _text(raw.get("file"))
    kind = _text(raw.get("kind"))
    if kind not in KINDS:
        raise ValueError(f"kind phải là {' hoặc '.join(KINDS)}")
    source = _text(raw.get("source"))
    license_name = _text(raw.get("license"))
    if not source:
        raise ValueError("thiếu source")
    if not license_name:
        raise ValueError("thiếu license")
    path = _safe_entry_path(root, name)
    return AudioFile(
        path=path,
        relative_path=PurePosixPath(name).as_posix(),
        kind=kind,
        moods=_tokens(raw.get("mood")),
        tags=_tokens(raw.get("tags")),
        source=source,
        license=license_name,
        title=_text(raw.get("title")),
        artist=_text(raw.get("artist")),
    )


def _load_manifest(root: Path) -> tuple[list[AudioFile], list[str]]:
    manifest_path = root / MANIFEST_NAME
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError(f"thiếu {MANIFEST_NAME}")
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"không đọc được {MANIFEST_NAME}: {type(exc).__name__}") from None
    if not isinstance(payload, Mapping):
        raise ValueError(f"{MANIFEST_NAME} phải là object JSON")
    if payload.get("version") != MANIFEST_VERSION:
        raise ValueError(f"{MANIFEST_NAME} version phải bằng {MANIFEST_VERSION}")
    entries = payload.get("files")
    if not isinstance(entries, list):
        raise ValueError(f"{MANIFEST_NAME} thiếu danh sách files")
    files: list[AudioFile] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for raw in entries:
        try:
            item = _parse_entry(root, raw)
        except ValueError as exc:
            name = _text(raw.get("file")) if isinstance(raw, Mapping) else "?"
            warnings.append(_warning(name or "?", str(exc)))
            continue
        if item.relative_path in seen:
            warnings.append(_warning(item.relative_path, "bị trùng trong manifest"))
            continue
        seen.add(item.relative_path)
        files.append(item)
    return files, warnings


def load_library(root: str | os.PathLike[str] | None) -> AudioLibrary:
    """Đọc và kiểm tra thư viện; mọi lỗi thành trạng thái + cảnh báo, không raise."""
    if root is None:
        return AudioLibrary(STATUS_DISABLED)
    try:
        base = Path(root)
    except (TypeError, ValueError):
        return AudioLibrary(STATUS_DISABLED)
    if base.is_symlink() or not base.is_dir():
        return AudioLibrary(
            STATUS_MISSING,
            warnings=(_warning(base.name or "?", "không thấy thư viện âm thanh"),),
        )
    try:
        # Chuẩn hoá một lần: ffmpeg chạy với cwd là thư mục đích, nên mọi đường dẫn
        # file phải tuyệt đối thì mới trộn được (biến môi trường có thể là tương đối).
        base = base.resolve()
    except OSError:
        return AudioLibrary(
            STATUS_MISSING,
            warnings=(_warning(base.name or "?", "không kiểm tra được đường dẫn"),),
        )
    try:
        files, warnings = _load_manifest(base)
    except ValueError as exc:
        return AudioLibrary(STATUS_MISSING, warnings=(str(exc),))
    music = tuple(item for item in files if item.kind == MUSIC_KIND)
    sfx = tuple(item for item in files if item.kind == SFX_KIND)
    if not music and not sfx:
        return AudioLibrary(
            STATUS_EMPTY,
            warnings=tuple(warnings) + ("manifest không có file dùng được",),
        )
    return AudioLibrary(STATUS_READY, music, sfx, tuple(warnings))


def script_moods(doc: Mapping[str, Any] | None) -> tuple[str, ...]:
    """Cảm xúc/tag của kịch bản; thiếu thì dùng ``frame`` + ``channel`` làm nhãn."""
    video = doc.get("video") if isinstance(doc, Mapping) else None
    if not isinstance(video, Mapping):
        return ()
    found = list(_tokens(video.get("mood"))) + list(_tokens(video.get("tags")))
    if not found:
        found = list(_tokens(video.get("frame"))) + list(_tokens(video.get("channel")))
    return tuple(dict.fromkeys(token for token in found if token))


def _visual_type(scene: Mapping[str, object]) -> str:
    visual = scene.get("visual")
    return _text(visual.get("type")) if isinstance(visual, Mapping) else ""


def _sfx_role(index: int, last_index: int, visual_type: str) -> str:
    if index == last_index and last_index > 0:
        return "hit"
    if visual_type == "text_card":
        return "pop"
    return "whoosh"


def choose_music(library: AudioLibrary, moods: Sequence[str], *, seed: str) -> MusicPick | None:
    """Một bản nhạc tất định theo ``seed``; ưu tiên bản khớp cảm xúc/tag kịch bản."""
    if not library.music:
        return None
    wanted = set(moods)
    matching = [
        item
        for item in library.music
        if wanted.intersection(item.moods) or wanted.intersection(item.tags)
    ]
    pool = sorted(matching or library.music, key=lambda item: item.relative_path)
    rng = random.Random(f"{seed}:music")
    return MusicPick(
        entry=pool[rng.randrange(len(pool))],
        matched=bool(matching),
        fade_in_s=MUSIC_FADE_IN_S,
        fade_out_s=MUSIC_FADE_OUT_S,
    )


def _choose_sfx(library: AudioLibrary, role: str, *, seed: str, index: int) -> AudioFile | None:
    if not library.sfx:
        return None
    matching = [item for item in library.sfx if role in item.tags]
    pool = sorted(matching or library.sfx, key=lambda item: item.relative_path)
    rng = random.Random(f"{seed}:sfx:{index}:{role}")
    return pool[rng.randrange(len(pool))]


def plan_audio(
    library: AudioLibrary,
    doc: Mapping[str, Any] | None,
    timeline: Any,
    *,
    seed: str,
) -> AudioPlan:
    """Chọn nhạc + hiệu ứng; không gọi mạng/LLM và không đọc nội dung file âm thanh."""
    moods = script_moods(doc)
    if not library.ready:
        return AudioPlan(library.status, moods=moods, warnings=library.warnings)

    total_s = float(timeline.total_s)
    music: MusicPick | None = None
    chosen = choose_music(library, moods, seed=seed)
    if chosen is not None:
        # Video ngắn hơn tổng fade thì thu fade lại để không chồng lên nhau.
        music = MusicPick(
            entry=chosen.entry,
            matched=chosen.matched,
            fade_in_s=round(min(MUSIC_FADE_IN_S, total_s * 0.25), 3),
            fade_out_s=round(min(MUSIC_FADE_OUT_S, total_s * 0.25), 3),
            gain_db=chosen.gain_db,
        )

    visuals = {}
    scenes = doc.get("scenes") if isinstance(doc, Mapping) else None
    if isinstance(scenes, Sequence):
        for scene in scenes:
            if isinstance(scene, Mapping):
                visuals[_text(scene.get("id"))] = _visual_type(scene)

    picks: list[SfxPick] = []
    timeline_scenes = list(getattr(timeline, "scenes", ()))
    for index, scene in enumerate(timeline_scenes):
        role = _sfx_role(
            index, len(timeline_scenes) - 1, visuals.get(scene.scene_id, "")
        )
        entry = _choose_sfx(library, role, seed=seed, index=index)
        if entry is None:
            continue
        picks.append(
            SfxPick(
                entry=entry,
                role=role,
                at_s=round(float(scene.start_s), 3),
                scene_id=scene.scene_id,
            )
        )

    warnings = list(library.warnings)
    status = STATUS_READY
    if music is None and not picks:
        status = STATUS_NO_TRACKS
        warnings.append("thư viện không có bản nhạc hay hiệu ứng dùng được")
    return AudioPlan(status, music, tuple(picks), moods, tuple(warnings))


def _music_index(plan: AudioPlan) -> int | None:
    return 1 if plan.music is not None else None


def _sfx_first_index(plan: AudioPlan) -> int:
    return 2 if plan.music is not None else 1


def _format_db(value: float) -> str:
    return f"{value:g}"


def build_filter_graph(plan: AudioPlan, total_s: float) -> str:
    """Chuỗi ``-filter_complex``: ducking sidechain, fade, adelay, loudnorm."""
    if not plan.mixed:
        raise AudioError("không có nhạc hay hiệu ứng để trộn")
    if total_s <= 0:
        raise AudioError("thời lượng video phải > 0")
    chains: list[str] = []
    tail: list[str] = []
    if plan.music is not None:
        fade_in = min(plan.music.fade_in_s, total_s)
        fade_out = min(plan.music.fade_out_s, total_s)
        fade_out_start = max(0.0, total_s - fade_out)
        music_input = _music_index(plan)
        chains.append(
            "[0:a]aformat=sample_rates=48000:channel_layouts=stereo,"
            f"apad=whole_dur={total_s:.3f},atrim=0:{total_s:.3f},asplit=2[voice][side]"
        )
        chains.append(
            f"[{music_input}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
            f"atrim=0:{total_s:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d={fade_in:.3f},"
            f"afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f},"
            f"volume={_format_db(plan.music.gain_db)}dB[music]"
        )
        chains.append(
            f"[music][side]sidechaincompress=threshold={DUCK_THRESHOLD:g}:"
            f"ratio={DUCK_RATIO:g}:attack={DUCK_ATTACK_MS:g}:"
            f"release={DUCK_RELEASE_MS:g}:makeup=1[ducked]"
        )
        tail.extend(["[voice]", "[ducked]"])
    else:
        chains.append(
            "[0:a]aformat=sample_rates=48000:channel_layouts=stereo,"
            f"apad=whole_dur={total_s:.3f},atrim=0:{total_s:.3f}[voice]"
        )
        tail.append("[voice]")

    first = _sfx_first_index(plan)
    for offset, pick in enumerate(plan.sfx):
        index = first + offset
        delay_ms = max(0, int(round(pick.at_s * 1000)))
        chains.append(
            f"[{index}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
            f"atrim=0:{SFX_MAX_SECONDS:.3f},asetpts=PTS-STARTPTS,"
            f"volume={_format_db(pick.gain_db)}dB,"
            f"adelay=delays={delay_ms}:all=1[sfx{offset}]"
        )
        tail.append(f"[sfx{offset}]")

    chains.append(
        "".join(tail)
        + f"amix=inputs={len(tail)}:duration=first:dropout_transition=0:"
        "normalize=0[mixed]"
    )
    chains.append(
        f"[mixed]loudnorm=I={TARGET_LUFS:g}:TP={TRUE_PEAK_DBTP:g}:"
        f"LRA={LOUDNESS_RANGE:g}[out]"
    )
    return ";".join(chains)


def audio_report(plan: AudioPlan, *, mixed: bool) -> dict[str, object]:
    """Phần ``report.json``: mọi file đã dùng kèm nguồn và giấy phép."""
    music: dict[str, object] | None = None
    if plan.music is not None:
        music = {
            "file": plan.music.entry.relative_path,
            "kind": MUSIC_KIND,
            "title": plan.music.entry.title,
            "artist": plan.music.entry.artist,
            "mood": list(plan.music.entry.moods),
            "tags": list(plan.music.entry.tags),
            "source": plan.music.entry.source,
            "license": plan.music.entry.license,
            "matched": plan.music.matched,
            "loop": True,
            "ducking": True,
            "fade_in_s": round(plan.music.fade_in_s, 3),
            "fade_out_s": round(plan.music.fade_out_s, 3),
            "gain_db": plan.music.gain_db,
        }
    return {
        "mixed": mixed,
        "status": plan.status,
        "target_lufs": TARGET_LUFS,
        "true_peak_dbtp": TRUE_PEAK_DBTP,
        "moods": list(plan.moods),
        "music": music,
        "sfx": [
            {
                "file": pick.entry.relative_path,
                "kind": SFX_KIND,
                "role": pick.role,
                "scene_id": pick.scene_id,
                "at_s": pick.at_s,
                "source": pick.entry.source,
                "license": pick.entry.license,
                "gain_db": pick.gain_db,
            }
            for pick in plan.sfx
        ],
        "warnings": list(plan.warnings),
    }


def failed_report(plan: AudioPlan | None, exc: BaseException) -> dict[str, object]:
    """Report khi trộn lỗi: không file nào được tính là đã dùng, video dùng giọng đọc."""
    moods = list(plan.moods) if plan is not None else []
    warnings = list(plan.warnings) if plan is not None else []
    warnings.append(f"{type(exc).__name__}: {exc}")
    return {
        "mixed": False,
        "status": STATUS_MIX_FAILED,
        "target_lufs": TARGET_LUFS,
        "true_peak_dbtp": TRUE_PEAK_DBTP,
        "moods": moods,
        "music": None,
        "sfx": [],
        "warnings": warnings,
    }


def _tail(raw: object) -> str:
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", "replace")
    else:
        text = str(raw or "")
    return text.strip()[-MAX_STDERR_CHARS:]


class FfmpegMixer:
    """Trộn giọng đọc + nhạc + hiệu ứng thành một WAV bằng ffmpeg."""

    name = "ffmpeg"

    def __init__(
        self,
        binary: str = "ffmpeg",
        *,
        timeout: float = DEFAULT_MIX_TIMEOUT_SECONDS,
        runner=None,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout phải > 0")
        self._binary = binary
        self._timeout = float(timeout)
        self._runner = runner or subprocess.run

    def build_command(
        self, voice: Path, plan: AudioPlan, out: Path, total_s: float
    ) -> list[str]:
        """Lệnh ffmpeg dạng danh sách: giọng là input 0, nhạc lặp vô hạn rồi atrim."""
        command = [self._binary, "-y", "-loglevel", "error", "-i", str(voice)]
        if plan.music is not None:
            # Nhạc ngắn hơn video được lặp; atrim cắt đúng độ dài video.
            command += ["-stream_loop", "-1", "-i", str(plan.music.entry.path)]
        for pick in plan.sfx:
            command += ["-i", str(pick.entry.path)]
        command += [
            "-filter_complex",
            build_filter_graph(plan, total_s),
            "-map",
            "[out]",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            str(CHANNELS),
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            str(out),
        ]
        return command

    def mix(self, voice: Path, plan: AudioPlan, out: Path, total_s: float) -> None:
        target = Path(out)
        target.parent.mkdir(parents=True, exist_ok=True)
        command = self.build_command(Path(voice), plan, target, total_s)
        try:
            completed = self._runner(
                command,
                cwd=str(target.parent),
                capture_output=True,
                timeout=self._timeout,
                check=False,
                env=minimal_environment(),
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            raise AudioError(
                f"trộn audio vượt quá {self._timeout:.0f} giây; bỏ nhạc để video vẫn xong"
            ) from None
        except OSError as exc:
            raise AudioError(
                f"không chạy được {Path(command[0]).name!r}: {type(exc).__name__}"
            ) from None
        if completed.returncode != 0:
            detail = _tail(completed.stderr) or _tail(completed.stdout)
            raise AudioError(
                f"ffmpeg trả mã {completed.returncode}"
                + (f": {detail}" if detail else "")
            )
        try:
            size = target.stat().st_size
        except OSError:
            raise AudioError("ffmpeg không tạo file audio đã trộn") from None
        if size <= 0:
            raise AudioError("file audio đã trộn rỗng")
