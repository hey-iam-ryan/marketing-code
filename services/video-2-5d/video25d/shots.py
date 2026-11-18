"""Derive reproducible shots from sentence timing and scene metadata."""
import hashlib
import math


def make(sentences, script, content_id):
    scenes = {scene["id"]: scene for scene in script["scenes"]}
    mood = str(script.get("video", {}).get("mood", ""))
    frame = str(script.get("video", {}).get("frame", ""))
    shots, cursor = [], 0.0
    for sentence_index, sentence in enumerate(sentences):
        duration = sentence["duration_s"]
        count = min(3, max(1, math.ceil(duration / 2)))
        scene = scenes[sentence["scene_id"]]
        visual = scene.get("visual") or {}
        for index in range(count):
            start = cursor + duration * index / count
            if shots:
                start -= min(0.12, (start - shots[-1]["start"]) / 2)
            seed = hashlib.sha256(f'{content_id}:{sentence["scene_id"]}:{sentence_index}:{index}:{visual.get("type", "")}:{mood}:{frame}'.encode()).digest()
            shots.append({"start": round(start, 3), "scene_id": sentence["scene_id"],
                          "set": seed[0] % 3, "expression": seed[1] % 3, "camera": seed[2] % 3,
                          "text": str(visual.get("on_screen_text") or "")[:120]})
        cursor += duration
    for index, shot in enumerate(shots):
        shot["end"] = shots[index + 1]["start"] if index + 1 < len(shots) else cursor
    return shots
