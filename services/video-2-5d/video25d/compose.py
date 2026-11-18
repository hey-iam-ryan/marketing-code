"""Upscale rendered frames and add text panels and scene progress."""
import os
import shutil
import subprocess
import threading
from pathlib import Path
from textwrap import wrap


def render(frames, shots, output, timeout):
    output = Path(output)
    text_dir = output.parent / "text"
    text_dir.mkdir(exist_ok=True)
    filters = ["scale=1080:1920:flags=lanczos"]
    scenes = []
    for shot in shots:
        if scenes and scenes[-1]["scene_id"] == shot["scene_id"]:
            scenes[-1]["end"] = shot["end"]
        else:
            scenes.append(dict(shot))
    count = len(scenes)
    for index, scene in enumerate(scenes):
        start, end = scene["start"], scene["end"]
        enable = f"between(t,{start:.3f},{end:.3f})"
        filters.append(f"drawbox=x=70:y=245:w=940:h=8:color=white@0.3:t=fill:enable='{enable}'")
        filters.append(f"drawbox=x=70:y=245:w={round(940 * (index + 1) / count)}:h=8:color=0xffbe55:t=fill:enable='{enable}'")
        if scene["text"]:
            textfile = text_dir / f"scene-{index}.txt"
            lines = wrap(" ".join(scene["text"].split()), width=28)
            if len(lines) > 3:
                lines = lines[:3]
                lines[-1] = lines[-1][:27].rstrip() + "…"
            textfile.write_text("\n".join(lines), encoding="utf-8")
            filters.append(f"drawbox=x=70:y=275:w=940:h=230:color=black@0.65:t=fill:enable='{enable}'")
            filters.append("drawtext=fontfile=/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf:"
                           f"textfile={textfile}:expansion=none:fontcolor=white:fontsize=46:"
                           f"line_spacing=8:x=(w-text_w)/2:y=300:enable='{enable}'")
    frame_files = sorted(Path(frames).glob("f_*.png"), key=lambda path: int(path.stem[2:]))
    if not frame_files:
        raise ValueError("no rendered frames")
    read_fd, write_fd = os.pipe()
    errors = []

    def feed():
        try:
            with os.fdopen(write_fd, "wb") as writer:
                for frame in frame_files:
                    with frame.open("rb") as source:
                        shutil.copyfileobj(source, writer, length=262144)
        except (OSError, ValueError) as exc:
            errors.append(exc)

    feeder = threading.Thread(target=feed, name="frame-pipe")
    feeder.start()
    command = ["ffmpeg", "-y", "-v", "error", "-f", "image2pipe", "-framerate", "15",
               "-vcodec", "png", "-i", "pipe:0", "-vf", ",".join(filters), "-an", "-c:v", "libx264",
               "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", str(output)]
    try:
        with os.fdopen(read_fd, "rb") as reader:
            subprocess.run(command, stdin=reader, check=True, timeout=timeout)
    finally:
        feeder.join()
    if errors:
        raise errors[0]
