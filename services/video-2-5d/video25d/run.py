"""One-shot offline renderer for a Video Factory package."""
import argparse
import json
import math
import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from . import compose, final, package, shots

# File trung gian của một lượt dựng; xoá sau khi thành công để thư mục kết quả chỉ còn
# video-2-5d.mp4, report.json và words.json.
INTERMEDIATE_FILES = ("picture.mp4", "captions.ass")


def atomic_json(path, value):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("output file is symlink")
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".report-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def probe(path, stream, timeout):
    result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", "stream=duration",
                             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                            check=True, capture_output=True, text=True, timeout=timeout)
    duration = float(result.stdout.strip())
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("invalid stream duration")
    return duration


def discard_tree(path, parent):
    """Delete a directory this run created, without following symlinks."""
    path = Path(path)
    parent = Path(parent).resolve(strict=True)
    if path.is_symlink():
        raise ValueError("refusing to delete a symlink")
    resolved = path.resolve()
    if resolved.parent != parent:
        raise ValueError("refusing to delete outside output")
    if resolved.exists():
        # rmtree bỏ symlink bên trong thay vì đi theo chúng.
        shutil.rmtree(resolved)


def discard_file(path, parent):
    """Delete an intermediate file of this run, without following symlinks."""
    path = Path(path)
    parent = Path(parent).resolve(strict=True)
    if path.is_symlink():
        raise ValueError("refusing to delete a symlink")
    if path.exists():
        if path.resolve().parent != parent:
            raise ValueError("refusing to delete outside output")
        path.unlink()


def execute(output, out_root, render_function):
    """Run one render: discard partial output on failure, intermediates on success.

    `output` phải là thư mục rỗng ngay dưới `out_root` (/out/<id>) trước khi gọi.
    """
    try:
        render_function()
    except BaseException:
        # Thư mục dở sẽ chặn lượt sau (yêu cầu /out/<id> rỗng), nên xoá cả lượt này.
        discard_tree(output, out_root)
        raise
    discard_tree(Path(output) / "work", output)
    for name in INTERMEDIATE_FILES:
        discard_file(Path(output) / name, output)


def render(source, output):
    """Render the package into an empty output directory; caller owns cleanup."""
    # Pillow chỉ có trong image; import ở đây để test dọn thư mục chạy được trên CI không có Pillow.
    from . import chars, textures

    directory, script, manifest, sentences = package.load("/packages", source.name)
    work_dir = output / "work"
    work_dir.mkdir()
    frames = work_dir / "frames"
    frames.mkdir()
    deadline = time.monotonic() + float(os.environ.get("VIDEO_2_5D_DEADLINE_S", "3600"))
    timings = {}

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError("render deadline exceeded")
        return seconds

    def step(name, function):
        start = time.monotonic()
        result = function()
        remaining()
        timings[name] = round(time.monotonic() - start, 3)
        return result

    atomic_json(work_dir / "sentences.json", sentences)
    timed_words_path = output / "words.json"
    step("words", lambda: subprocess.run(["python", "-m", "video25d.words", str(work_dir / "sentences.json"),
                                           str(timed_words_path)], check=True, timeout=remaining()))
    timed_words = json.loads(timed_words_path.read_text(encoding="utf-8"))
    shot_list = shots.make(sentences, script, source.name)
    duration = sum(item["duration_s"] for item in sentences)
    characters = step("assets", lambda: chars.make(work_dir / "chars"))
    texture_files = textures.make(work_dir / "textures")
    atomic_json(work_dir / "scene.json", {"shots": shot_list, "characters": characters,
                                           "textures": texture_files, "duration": duration, "frames": str(frames)})
    blender_script = Path(__file__).parent / "blender" / "scene.py"
    step("render", lambda: subprocess.run(["blender", "-b", "--python-exit-code", "1", "--python",
                                           str(blender_script), "--", str(work_dir / "scene.json")],
                                          check=True, timeout=remaining()))
    picture = output / "picture.mp4"
    step("compose", lambda: compose.render(frames, shot_list, picture, remaining()))
    video = package.checked_file(directory, "video.mp4", required=False)
    if video.exists():
        audio = video
        audio_source = "video.mp4"
    else:
        audio = work_dir / "voice.wav"
        command = ["ffmpeg", "-y", "-v", "error"]
        for sentence in sentences:
            command.extend(["-i", sentence["path"]])
        command.extend(["-filter_complex", f"concat=n={len(sentences)}:v=0:a=1", str(audio)])
        subprocess.run(command, check=True, timeout=remaining())
        audio_source = "voice"
    audio_duration = probe(audio, "a:0", remaining())
    ass = output / "captions.ass"
    ass.write_text(final.captions(timed_words), encoding="utf-8")
    result = output / "video-2-5d.mp4"
    step("final", lambda: final.mux(picture, audio, ass, result, audio_duration, remaining()))
    video_duration = probe(result, "v:0", remaining())
    final_audio_duration = probe(result, "a:0", remaining())
    if abs(video_duration - final_audio_duration) > .2 or abs(final_audio_duration - audio_duration) > .2:
        raise ValueError("audio/video duration mismatch")
    atomic_json(output / "report.json", {"internal_comparison_only": True, "engine": "CYCLES_CUDA",
                "timings_s": timings, "shots": len(shot_list), "frames": len(list(frames.glob("f_*.png"))),
                "duration_s": video_duration, "audio_duration_s": final_audio_duration,
                "audio_delta_s": abs(video_duration - final_audio_duration), "audio_source": audio_source,
                "ai_disclosure": script.get("video", {}).get("ai_disclosure")})


def _interrupt(_signum, _frame):
    raise KeyboardInterrupt


def main():
    # Python là PID 1 trong container nên SIGTERM mặc định bị bỏ qua; đổi thành ngoại lệ
    # để lượt dựng dở vẫn đi qua bước dọn /out/<id> (docker stop của lệnh so sánh).
    signal.signal(signal.SIGTERM, _interrupt)
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    source = Path(args.package)
    if source != Path("/packages") / source.name:
        raise ValueError("package must be /packages/<id>")
    out_root = Path("/out").resolve(strict=True)
    output = Path(args.out)
    if output != Path("/out") / source.name or output.is_symlink():
        raise ValueError("output must be /out/<id> and not a symlink")
    output.mkdir(exist_ok=True)
    if output.resolve().parent != out_root or any(output.iterdir()):
        raise ValueError("output must be an empty directory inside /out")
    execute(output, out_root, lambda: render(source, output))


if __name__ == "__main__":
    main()
