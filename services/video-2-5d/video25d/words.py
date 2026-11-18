"""Use Whisper only for timing; caption text always comes from the script."""
import difflib
import re


def split(text):
    return re.findall(r"\S+", text)


def normalize(word):
    return re.sub(r"[^\w]", "", word.casefold(), flags=re.UNICODE)


def align(text, duration, recognized):
    original = split(text)
    if not original:
        return []
    evenly = [{"text": word, "start": duration * i / len(original),
               "end": duration * (i + 1) / len(original)} for i, word in enumerate(original)]
    heard = [item for item in recognized if item.get("word", "").strip()]
    if not heard:
        return evenly
    matcher = difflib.SequenceMatcher(a=[normalize(w) for w in original],
                                      b=[normalize(w["word"]) for w in heard], autojunk=False)
    matches = [(a + k, b + k) for a, b, n in matcher.get_matching_blocks() for k in range(n)]
    if len(matches) < max(1, len(original) // 2):
        return evenly
    anchors = {a: (max(0.0, min(duration, float(heard[b]["start"]))),
                   max(0.0, min(duration, float(heard[b]["end"])))) for a, b in matches}
    for i, (start, end) in anchors.items():
        evenly[i]["start"], evenly[i]["end"] = start, max(start, end)
    # Interpolate unmatched runs between matched words so captions never run backwards.
    bounds = [(-1, 0.0)] + [(i, anchors[i][1]) for i in sorted(anchors)]
    for index, (left, left_end) in enumerate(bounds):
        right = bounds[index + 1][0] if index + 1 < len(bounds) else len(original)
        right_start = anchors[right][0] if right < len(original) else duration
        right_start = max(left_end, right_start)
        count = right - left - 1
        for offset in range(count):
            item = evenly[left + offset + 1]
            item["start"] = left_end + (right_start - left_end) * offset / count
            item["end"] = left_end + (right_start - left_end) * (offset + 1) / count
    return evenly


def transcribe(sentences, model_dir):
    from faster_whisper import WhisperModel
    model = WhisperModel(str(model_dir), device="cpu", compute_type="int8", cpu_threads=2,
                         num_workers=1, local_files_only=True)
    output = []
    cursor = 0.0
    for sentence in sentences:
        segments, _ = model.transcribe(sentence["path"], language="vi", word_timestamps=True, vad_filter=False)
        heard = [{"word": word.word, "start": word.start, "end": word.end}
                 for segment in segments for word in (segment.words or [])]
        for word in align(sentence["text"], sentence["duration_s"], heard):
            output.append({**word, "start": word["start"] + cursor, "end": word["end"] + cursor,
                           "scene_id": sentence["scene_id"]})
        cursor += sentence["duration_s"]
    return output


if __name__ == "__main__":
    import json
    import sys
    from pathlib import Path
    sentence_list = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    result = transcribe(sentence_list, "/models/whisper")
    Path(sys.argv[2]).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
