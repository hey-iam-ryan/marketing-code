"""ASS captions and audio mux for the comparison video."""
import re
import subprocess

COMMON_WORDS = {"của", "và", "là", "những", "một", "các", "cho", "với", "này", "được", "theo"}


def timestamp(seconds):
    centis = round(max(0, seconds) * 100)
    hours, centis = divmod(centis, 360000)
    minutes, centis = divmod(centis, 6000)
    return f"{hours}:{minutes:02d}:{centis / 100:05.2f}"


def captions(words):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Noto Sans,90,&H00FFFFFF,&H00FFFFFF,&H00140F10,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,2,70,70,330,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for i in range(0, len(words), 2):
        group = words[i:i + 2]
        parts = [re.sub(r"[{}\\]", "", item["text"]) for item in group]
        candidates = [(len(re.sub(r"\W", "", word)), index) for index, word in enumerate(parts)
                      if re.sub(r"\W", "", word).casefold() not in COMMON_WORDS]
        if candidates:
            length, index = max(candidates)
            if length >= 4:
                parts[index] = r"{\c&H55BEFF&}" + parts[index] + r"{\c&HFFFFFF&}"
        text = " ".join(parts)
        start, end = group[0]["start"], group[-1]["end"]
        if end <= start:
            continue
        lines.append(f"Dialogue: 0,{timestamp(start)},{timestamp(end)},Cap,,0,0,0,,{text}")
    return header + "\n".join(lines) + "\n"


def mux(picture, audio, ass, output, duration, timeout):
    vf = f"tpad=stop_mode=clone:stop_duration={duration:.3f},fps=30,subtitles={ass}"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(picture), "-i", str(audio),
           "-vf", vf, "-map", "0:v:0", "-map", "1:a:0", "-t", f"{duration:.3f}",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
           "-r", "30", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)]
    subprocess.run(cmd, check=True, timeout=timeout)
