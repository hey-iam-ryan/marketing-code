"""Load a Video Factory package without following links out of it."""
import json
import math
import re
from pathlib import Path

import yaml

ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z", re.ASCII)
WAV = re.compile(r"sentence-[0-9]+\.wav\Z", re.ASCII)
SENTENCE = re.compile(r"[^.!?…\n]+(?:[.!?…]+(?=\s|$)|$)", re.UNICODE)


def checked_dir(root, name):
    root = Path(root).resolve(strict=True)
    if not ID.fullmatch(name):
        raise ValueError("invalid content id")
    path = root / name
    if path.is_symlink() or not path.is_dir() or path.resolve().parent != root:
        raise ValueError("unsafe package directory")
    return path


def checked_file(directory, name, required=True):
    if not isinstance(name, str) or name in ("", ".", "..") or Path(name).name != name or "\\" in name:
        raise ValueError("unsafe file name")
    path = directory / name
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("unsafe file")
    if required and not path.is_file():
        raise ValueError(f"missing file: {name}")
    return path


def load(root, content_id):
    directory = checked_dir(root, content_id)
    script = yaml.safe_load(checked_file(directory, "script.yaml").read_text(encoding="utf-8"))
    manifest = json.loads(checked_file(directory, "voice.json").read_text(encoding="utf-8"))
    voice_dir = directory / "voice"
    if voice_dir.is_symlink() or not voice_dir.is_dir():
        raise ValueError("unsafe voice directory")
    if not isinstance(script, dict) or not isinstance(script.get("scenes"), list) or not script["scenes"]:
        raise ValueError("invalid script scenes")
    scenes = {}
    for scene in script["scenes"]:
        if not isinstance(scene, dict) or not isinstance(scene.get("id"), str) or not scene["id"]:
            raise ValueError("invalid scene")
        scenes[scene["id"]] = scene
    if len(scenes) != len(script["scenes"]):
        raise ValueError("duplicate scene id")
    items = manifest.get("sentences", [])
    if not isinstance(items, list) or not items:
        raise ValueError("missing sentences")
    result = []
    narration = {}
    offsets = {}
    for scene_id, scene in scenes.items():
        text = re.sub(r"\s+", " ", str(scene.get("narration") or "")).strip()
        narration[scene_id] = [m.group(0).strip() for m in SENTENCE.finditer(text) if m.group(0).strip()]
        offsets[scene_id] = 0
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("invalid sentence")
        name = item.get("file", "")
        duration = float(item.get("duration_s", 0))
        if item.get("scene_id") not in scenes or not WAV.fullmatch(name) or not isinstance(item.get("text"), str) or not math.isfinite(duration) or duration <= 0:
            raise ValueError("invalid sentence")
        scene_id = item["scene_id"]
        offset = offsets[scene_id]
        if offset >= len(narration[scene_id]):
            raise ValueError("voice and narration sentence counts differ")
        result.append({**item, "text": narration[scene_id][offset], "duration_s": duration,
                       "path": str(checked_file(voice_dir, name))})
        offsets[scene_id] += 1
    if any(offsets[key] != len(value) for key, value in narration.items()):
        raise ValueError("voice and narration sentence counts differ")
    return directory, script, manifest, result
