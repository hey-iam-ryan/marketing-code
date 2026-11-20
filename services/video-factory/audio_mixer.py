#!/usr/bin/env python3
"""Select licensed audio assets and build a bounded FFmpeg mix command.

The library is mounted outside the repository and is treated as data. Its manifest
contains one source and license per file; paths are constrained to regular files
under that read-only mount before they are passed to FFmpeg.
"""
from __future__ import annotations

import json
import math
import os
import re
import struct
import wave
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

DEFAULT_AUDIO_DIR = Path("/opt/video-factory/audio")
AUDIO_DIR_ENV = "VIDEO_FACTORY_AUDIO_DIR"
MANIFEST_NAME = "manifest.json"
SUPPORTED_AUDIO_SUFFIXES = frozenset({".aac", ".flac", ".m4a", ".mp3", ".ogg", ".wav"})
MAX_MANIFEST_ITEMS = 256
MUSIC_VOLUME = 0.14
EFFECT_VOLUME = 0.24
# REVIEW measured the graph at level_sc=1: ducking collapses to about 1 dB at
# -27.1 dBFS and 3.64 dB at -23.1 dBFS, so below QUIET_NARRATION_DBFS the bed no
# longer audibly ducks. SIDECHAIN_LEVEL=4 lifts the sidechain 12 dB and the
# shipped graph ducks deeper at the same narration level; the guard deliberately
# follows the reviewed table because the real VieNeu level is unmeasured and a
# warning is cheaper than an inaudible bed.
SIDECHAIN_LEVEL = 4
QUIET_NARRATION_DBFS = -25.0
# A transition whoosh longer than this runs under the next scene's first words;
# 1.5 s with a short fade keeps the transition audible without masking speech.
EFFECT_MAX_SECONDS = 1.5
EFFECT_FADE_OUT_SECONDS = 0.25
# The bed is hard-cut by -t today; fade it under the last words instead.
MUSIC_FADE_OUT_SECONDS = 1.5
# Effects duck under narration (same sidechain idea as the music bed) so the first
# syllable of a scene is never masked by a whoosh.
EFFECT_DUCK_THRESHOLD = 0.05
EFFECT_DUCK_RATIO = 8
# Keep in sync with scripts/scene_script.py: package QA normalizes audio licences
# against that catalogue, so the mixer must warn about exactly the same values.
# tests/test_audio_mixer.py::LicenceCatalogueSyncTest asserts the two catalogues
# stay identical without coupling this module to the Ops image.
AUDIO_LICENSES = frozenset(
    {"public-domain", "cc-by", "cc-by-sa", "licensed", "press-kit", "fair-use-claim"}
)
AUDIO_LICENSE_ALIASES = {
    "cc0": "public-domain",
    "cc0-1.0": "public-domain",
    "cc by 4.0": "cc-by",
    "cc-by-4.0": "cc-by",
    "cc-by-sa-4.0": "cc-by-sa",
    "pexels license": "licensed",
    "pixabay license": "licensed",
}


@dataclass(frozen=True)
class AudioAsset:
    path: Path
    relative_path: str
    source: str
    license: str
    category: str
    attribution: str = ""
    title: str = ""
    license_name: str = ""


@dataclass(frozen=True)
class ScheduledEffect:
    asset: AudioAsset
    start_s: float
    scene_id: str


@dataclass(frozen=True)
class LoudnessMeasurement:
    """First-pass loudnorm numbers reused by the linear second pass."""

    integrated_lufs: float
    true_peak_dbtp: float
    lra: float
    threshold_lufs: float
    offset: float


@dataclass(frozen=True)
class Loudness:
    """Measured output loudness recorded in ``report.json.audio``."""

    integrated_lufs: float
    true_peak_dbtp: float
    mode: str


@dataclass(frozen=True)
class AudioPlan:
    mood: str | None
    music: AudioAsset | None
    effects: tuple[ScheduledEffect, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def has_audio(self) -> bool:
        return self.music is not None or bool(self.effects)

    def report(
        self,
        *,
        audio_mixed: bool,
        warnings: Sequence[str] = (),
        loudness: Loudness | None = None,
    ) -> dict[str, object]:
        """Return the additive ``report.json.audio`` object.

        List only assets actually included in the final mixed stream; a failed mix
        must not claim that the selected licensed files were used. ``loudness`` is
        the measured output of the normalisation pass (``None`` when it could not
        be measured and the un-normalised audio was muxed instead).
        """
        files: list[dict[str, object]] = []
        if audio_mixed and self.music is not None:
            files.append(
                {
                    "kind": "music",
                    "file": self.music.relative_path,
                    "source": self.music.source,
                    "license": self.music.license,
                    "license_name": self.music.license_name,
                    "title": self.music.title,
                    "attribution": self.music.attribution,
                    "mood": self.music.category,
                }
            )
        if audio_mixed:
            files.extend(
                {
                    "kind": effect.asset.category,
                    "file": effect.asset.relative_path,
                    "source": effect.asset.source,
                    "license": effect.asset.license,
                    "license_name": effect.asset.license_name,
                    "title": effect.asset.title,
                    "attribution": effect.asset.attribution,
                    "scene_id": effect.scene_id,
                    "start_s": round(effect.start_s, 3),
                }
                for effect in self.effects
            )
        return {
            "mood": self.mood,
            "mixed": audio_mixed,
            "files": files,
            "warnings": list(dict.fromkeys((*self.warnings, *warnings))),
            "loudness": None
            if loudness is None
            else {
                "target_lufs": LOUDNESS_TARGET_LUFS,
                "target_true_peak_dbtp": TRUE_PEAK_TARGET_DBTP,
                "integrated_lufs": round(loudness.integrated_lufs, 2),
                "true_peak_dbtp": round(loudness.true_peak_dbtp, 2),
                "mode": loudness.mode,
            },
        }


class AudioMixError(Exception):
    """Unable to construct or run the optional music/effect mix."""


def configured_audio_dir() -> Path:
    configured = os.environ.get(AUDIO_DIR_ENV, "").strip()
    return Path(configured) if configured else DEFAULT_AUDIO_DIR


def _slug(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().casefold()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", text, flags=re.ASCII):
        return None
    return text


def _license_key(value: str) -> str:
    text = value.strip().casefold()
    return AUDIO_LICENSE_ALIASES.get(text, text)


def narration_rms_dbfs(path: str | os.PathLike[str]) -> float | None:
    """Measure PCM16 WAV narration loudness without loading the whole voice track.

    The worker's TTS contract writes uncompressed PCM WAV. Other encodings return
    ``None`` so the renderer can surface that it could not assess the ducking guard.
    """
    try:
        with wave.open(str(path), "rb") as handle:
            if handle.getcomptype() != "NONE" or handle.getsampwidth() != 2:
                return None
            squared_sum = 0
            sample_count = 0
            while frames := handle.readframes(max(handle.getframerate(), 1)):
                usable = len(frames) - (len(frames) % 2)
                for (sample,) in struct.iter_unpack("<h", frames[:usable]):
                    squared_sum += sample * sample
                sample_count += usable // 2
    except (OSError, EOFError, wave.Error, struct.error):
        return None
    if sample_count == 0:
        return None
    rms = math.sqrt(squared_sum / sample_count) / 32768.0
    return 20.0 * math.log10(max(rms, 1e-12))


def _inside_library(root: Path, relative: object) -> tuple[Path, str] | None:
    if not isinstance(relative, str) or not relative or "\\" in relative or "\x00" in relative:
        return None
    posix = PurePosixPath(relative)
    if posix.is_absolute() or any(part in {"", ".", ".."} for part in posix.parts):
        return None
    if posix.suffix.casefold() not in SUPPORTED_AUDIO_SUFFIXES:
        return None
    candidate = root.joinpath(*posix.parts)
    cursor = root
    for part in posix.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            return None
    try:
        root_resolved = root.resolve(strict=True)
        resolved = candidate.resolve(strict=True)
        if root_resolved not in resolved.parents or not resolved.is_file():
            return None
    except OSError:
        return None
    return resolved, posix.as_posix()


def _asset(
    root: Path, raw: object, *, section: str
) -> tuple[AudioAsset | None, str | None]:
    if not isinstance(raw, Mapping):
        return None, f"ignored an invalid {section} manifest entry"
    source = raw.get("source")
    license_name = raw.get("license")
    category = _slug(raw.get("mood" if section == "music" else "kind"))
    if not isinstance(source, str) or not source.strip() or not isinstance(license_name, str) or not license_name.strip():
        return None, f"ignored a {section} entry without source or license"
    if category is None:
        return None, f"ignored a {section} entry with an invalid category"
    license_key = _license_key(license_name)
    attribution = raw.get("attribution")
    title = raw.get("title")
    license_display = raw.get("license_name")
    file = _inside_library(root, raw.get("file"))
    if file is None:
        return None, f"ignored an unsafe or missing {section} file"
    path, relative_path = file
    return (
        AudioAsset(
            path=path,
            relative_path=relative_path,
            source=source.strip(),
            license=license_name.strip(),
            category=category,
            attribution=attribution.strip() if isinstance(attribution, str) else "",
            title=title.strip() if isinstance(title, str) else "",
            license_name=license_display.strip() if isinstance(license_display, str) else "",
        ),
        None
        if license_key in AUDIO_LICENSES
        else f"unknown audio license '{license_name.strip()}' on {section} entry",
    )


def _read_library(root: Path) -> tuple[list[AudioAsset], list[AudioAsset], list[str]]:
    warnings: list[str] = []
    manifest = root / MANIFEST_NAME
    if root.is_symlink() or not root.is_dir() or manifest.is_symlink() or not manifest.is_file():
        return [], [], ["audio library manifest unavailable; rendering without music or effects"]
    try:
        document = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return [], [], ["audio library manifest invalid; rendering without music or effects"]
    version = document.get("version") if isinstance(document, Mapping) else None
    if (
        not isinstance(document, Mapping)
        or isinstance(version, bool)
        or not isinstance(version, int)
        or version != 1
    ):
        return [], [], ["audio library manifest version unsupported; rendering without music or effects"]

    result: dict[str, list[AudioAsset]] = {"music": [], "effects": []}
    for section in ("music", "effects"):
        raw_entries = document.get(section, [])
        if not isinstance(raw_entries, list):
            warnings.append(f"audio library {section} section must be a list")
            continue
        if len(raw_entries) > MAX_MANIFEST_ITEMS:
            warnings.append(f"audio library {section} section exceeds the entry limit")
            raw_entries = raw_entries[:MAX_MANIFEST_ITEMS]
        for raw in raw_entries:
            entry, warning = _asset(root, raw, section=section)
            if entry is not None:
                result[section].append(entry)
            if warning:
                warnings.append(warning)
    return result["music"], result["effects"], list(dict.fromkeys(warnings))


def _video_mood(script: Mapping[str, Any], warnings: list[str]) -> str | None:
    video = script.get("video")
    if not isinstance(video, Mapping) or "mood" not in video:
        return None
    value = _slug(video.get("mood"))
    if value is not None:
        return value
    warnings.append("rejected video.mood as an audio mood slug")
    return None


def _effect_kind(scene: Mapping[str, Any], *, is_transition: bool) -> str | None:
    audio = scene.get("audio")
    requested = _slug(audio.get("effect")) if isinstance(audio, Mapping) else None
    if requested == "none":
        return None
    return requested or ("transition" if is_transition else None)


def select_audio(
    script: Mapping[str, Any], timeline: Any, library_dir: str | os.PathLike[str] | None = None
) -> AudioPlan:
    """Choose a mood-matched bed and scene-start effects from a local manifest.

    ``video.mood`` is optional. When it is absent, only a manifest track tagged
    ``default`` is eligible. Each scene after the first gets a ``transition``
    effect at its measured timeline start unless the scene overrides
    ``audio.effect`` or sets it to ``none``.
    """
    root = Path(library_dir) if library_dir is not None else configured_audio_dir()
    music, effects, warnings = _read_library(root)
    mood = _video_mood(script, warnings)
    requested_mood = mood or "default"
    music.sort(key=lambda item: item.relative_path)
    matching = [item for item in music if item.category == requested_mood]
    if not matching and requested_mood != "default":
        matching = [item for item in music if item.category == "default"]
        if matching:
            warnings.append("no music matched the script mood; used the default track")
    chosen_music = matching[0] if matching else None
    if music and chosen_music is None:
        if mood is None:
            warnings.append("no default music track matched; rendered without background music")
        else:
            warnings.append("no music matched the script mood; rendered without background music")

    effects.sort(key=lambda item: (item.category, item.relative_path))
    by_kind: dict[str, AudioAsset] = {}
    for effect in effects:
        by_kind.setdefault(effect.category, effect)
    aliases = {"transition": ("transition", "whoosh"), "emphasis": ("emphasis", "hit")}
    scheduled: list[ScheduledEffect] = []
    scenes = script.get("scenes")
    scenes = scenes if isinstance(scenes, list) else []
    timeline_scenes = getattr(timeline, "scenes", ())
    for index, span in enumerate(timeline_scenes):
        scene = scenes[index] if index < len(scenes) and isinstance(scenes[index], Mapping) else {}
        requested_kind = _effect_kind(scene, is_transition=index > 0)
        if requested_kind is None:
            continue
        candidates = aliases.get(requested_kind, (requested_kind,))
        asset = next((by_kind[kind] for kind in candidates if kind in by_kind), None)
        if asset is not None:
            scheduled.append(ScheduledEffect(asset, float(span.start_s), str(span.scene_id)))
    if effects and any(
        _effect_kind(scene, is_transition=index > 0) is not None
        for index, scene in enumerate(scenes)
        if isinstance(scene, Mapping)
    ) and not scheduled:
        warnings.append("no sound effect matched a requested scene marker")
    if not music and not effects and not warnings:
        warnings.append("audio library contains no usable music or effects")
    return AudioPlan(
        mood=mood,
        music=chosen_music,
        effects=tuple(scheduled),
        warnings=tuple(dict.fromkeys(warnings)),
    )


# Shorts/Reels target: mono/stereo mix at -14 LUFS integrated, true peak -1.5 dBTP.
# loudnorm two-pass (measure then linear gain) keeps narration from pumping; with
# ffmpeg 9.0.2 the two passes measured ~0.4 s for a 13 s clip and ~1.4 s for 60 s,
# cheap enough for the 900 s render budget.
LOUDNESS_TARGET_LUFS = -14.0
TRUE_PEAK_TARGET_DBTP = -1.5
LOUDNESS_LRA = 11.0

_LOUDNORM_TARGET = (
    f"loudnorm=I={LOUDNESS_TARGET_LUFS:g}:TP={TRUE_PEAK_TARGET_DBTP:g}:"
    f"LRA={LOUDNESS_LRA:g}"
)
_LOUDNORM_JSON = re.compile(r"\{[^{}]*\}", re.DOTALL)
_LOUDNORM_NUMBER_KEYS = (
    "input_i",
    "input_tp",
    "input_lra",
    "input_thresh",
    "output_i",
    "output_tp",
    "target_offset",
)


def build_loudness_measure_command(
    source: str | os.PathLike[str], *, ffmpeg: str = "ffmpeg"
) -> list[str]:
    """Build the loudnorm analysis pass used to feed a linear second pass.

    Output goes to the null muxer, so this only decodes ``source``; loudnorm prints
    the measured values as JSON on stderr.
    """
    return [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-i",
        str(source),
        "-af",
        f"{_LOUDNORM_TARGET}:print_format=json",
        "-f",
        "null",
        "-",
    ]


def build_loudnorm_command(
    source: str | os.PathLike[str],
    output: str | os.PathLike[str],
    *,
    measurement: LoudnessMeasurement | None = None,
    ffmpeg: str = "ffmpeg",
) -> list[str]:
    """Build the loudness normalisation pass that writes ``output``.

    With a first-pass measurement loudnorm runs in linear mode, so the whole mix is
    scaled instead of having its dynamics reshaped. Without one it falls back to a
    single dynamic pass (still bounded by the true-peak target).
    """
    audio_filter = _LOUDNORM_TARGET
    if measurement is not None:
        audio_filter += (
            f":measured_I={measurement.integrated_lufs:.2f}"
            f":measured_TP={measurement.true_peak_dbtp:.2f}"
            f":measured_LRA={measurement.lra:.2f}"
            f":measured_thresh={measurement.threshold_lufs:.2f}"
            f":offset={measurement.offset:.2f}:linear=true"
        )
    audio_filter += ":print_format=json"
    # print_format=json is emitted at info level; the caller captures stderr.
    return [
        ffmpeg,
        "-y",
        "-nostdin",
        "-loglevel",
        "info",
        "-i",
        str(source),
        "-af",
        audio_filter,
        "-ar",
        "48000",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        str(output),
    ]


def _loudnorm_values(raw: object) -> dict[str, float]:
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")
    values: dict[str, float] = {}
    for match in _LOUDNORM_JSON.finditer(text):
        try:
            document = json.loads(match.group(0))
        except json.JSONDecodeError:
            continue
        if not isinstance(document, Mapping):
            continue
        for key in _LOUDNORM_NUMBER_KEYS:
            try:
                value = float(document[key])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(value):
                values[key] = value
    return values


def parse_loudnorm_measurement(raw: object) -> LoudnessMeasurement | None:
    """Read the first-pass numbers from ffmpeg stderr; ``None`` when unusable.

    Silent input reports ``-inf`` for integrated loudness and true peak, so it has
    no linear measurement and the caller must use the dynamic single-pass command.
    """
    values = _loudnorm_values(raw)
    required = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if not all(key in values for key in required):
        return None
    return LoudnessMeasurement(
        integrated_lufs=values["input_i"],
        true_peak_dbtp=values["input_tp"],
        lra=values["input_lra"],
        threshold_lufs=values["input_thresh"],
        offset=values["target_offset"],
    )


def parse_loudness(raw: object, *, mode: str) -> Loudness | None:
    """Read the measured output loudness from the normalisation pass stderr."""
    values = _loudnorm_values(raw)
    if "output_i" not in values or "output_tp" not in values:
        return None
    return Loudness(
        integrated_lufs=values["output_i"],
        true_peak_dbtp=values["output_tp"],
        mode=mode,
    )


def build_mix_command(
    narration: str | os.PathLike[str],
    output: str | os.PathLike[str],
    *,
    duration_s: float,
    music: AudioAsset | None,
    effects: Sequence[ScheduledEffect],
    ffmpeg: str = "ffmpeg",
) -> list[str]:
    """Build a non-shell FFmpeg command that ducks music and effects under narration.

    Narration is the first/primary input and controls output duration. Background
    music is kept low, fades out at the end and is sidechain-compressed by
    narration. Effects are delayed to measured scene starts, capped with a short
    fade-out and ducked under narration so the first word of a scene stays clear;
    the whole mix passes a final peak limiter.
    """
    try:
        duration = float(duration_s)
    except (TypeError, ValueError):
        raise AudioMixError("audio mix duration must be a finite positive number") from None
    if not math.isfinite(duration) or duration <= 0:
        raise AudioMixError("audio mix duration must be a finite positive number")
    if music is None and not effects:
        raise AudioMixError("audio mix needs at least one music track or sound effect")

    command = [ffmpeg, "-y", "-nostdin", "-loglevel", "error", "-i", str(narration)]
    input_index = 1
    music_index: int | None = None
    if music is not None:
        command.extend(["-stream_loop", "-1", "-i", str(music.path)])
        music_index = input_index
        input_index += 1
    effect_indexes: list[int] = []
    for effect in effects:
        command.extend(["-i", str(effect.asset.path)])
        effect_indexes.append(input_index)
        input_index += 1

    graph: list[str] = []
    # Music and every effect need their own narration copy for sidechain ducking,
    # so the narration is split once into the dry mix plus one sidechain per input.
    sidechain_count = (1 if music_index is not None else 0) + len(effects)
    if sidechain_count:
        labels = "".join(f"[sc{index}]" for index in range(sidechain_count))
        graph.append(
            "[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"asetpts=PTS-STARTPTS,asplit={sidechain_count + 1}[narr]{labels}"
        )
    else:
        graph.append(
            "[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            "asetpts=PTS-STARTPTS[narr]"
        )
    mix_inputs = ["[narr]"]
    if music_index is not None:
        fade = min(MUSIC_FADE_OUT_SECONDS, duration)
        fade_start = max(0.0, duration - fade)
        graph.append(
            f"[{music_index}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume={MUSIC_VOLUME:g},atrim=duration={duration:.3f},"
            f"asetpts=PTS-STARTPTS,afade=t=out:st={fade_start:.3f}:d={fade:.3f}[music]"
        )
        graph.append(
            "[music][sc0]sidechaincompress=threshold=0.04:ratio=8:attack=20:release=300:"
            f"level_sc={SIDECHAIN_LEVEL}[ducked]"
        )
        mix_inputs.append("[ducked]")

    for index, (effect, source_index) in enumerate(zip(effects, effect_indexes)):
        start_s = float(effect.start_s)
        if not math.isfinite(start_s) or start_s < 0 or start_s >= duration:
            raise AudioMixError("sound effect start must be inside the narration timeline")
        delay_ms = int(round(start_s * 1000))
        capped = min(EFFECT_MAX_SECONDS, duration - start_s)
        fade = min(EFFECT_FADE_OUT_SECONDS, capped / 2)
        graph.append(
            f"[{source_index}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume={EFFECT_VOLUME:g},atrim=end={capped:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={capped - fade:.3f}:d={fade:.3f},"
            f"adelay=delays={delay_ms}:all=1,atrim=duration={duration:.3f},"
            f"asetpts=PTS-STARTPTS[sfxraw{index}]"
        )
        graph.append(
            f"[sfxraw{index}][sc{index + (1 if music_index is not None else 0)}]"
            f"sidechaincompress=threshold={EFFECT_DUCK_THRESHOLD:g}:ratio={EFFECT_DUCK_RATIO}:"
            f"attack=5:release=150:level_sc={SIDECHAIN_LEVEL}[sfx{index}]"
        )
        mix_inputs.append(f"[sfx{index}]")

    graph.append(
        f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:"
        "dropout_transition=0:normalize=0,alimiter=limit=0.95:level=disabled[out]"
    )
    command.extend(
        [
            "-filter_complex",
            ";".join(graph),
            "-map",
            "[out]",
            "-c:a",
            "pcm_s16le",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-t",
            f"{duration:.3f}",
            "-f",
            "wav",
            str(output),
        ]
    )
    return command
