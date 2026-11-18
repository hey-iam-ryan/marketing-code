#!/usr/bin/env python3
"""Render and compare two offline video pipelines for one content package."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "infra" / "docker-compose.yml"
DEFAULT_OUT = "/home/haukun/marketing-deploy/shared/compare"
ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z", re.ASCII)
MEMORY_PATTERN = re.compile(r"\s*([\d.]+)\s*(B|kB|MB|GB|TB|KiB|MiB|GiB|TiB)\s*", re.I)

# This helper executes without network, with /packages mounted read-only by Compose.
# Only scalar metadata and a digest leave the container; package content stays data.
PACKAGE_HELPER = r'''
import hashlib, json, os, re, shutil, sys
from pathlib import Path
name, action = sys.argv[1:]
root = Path('/packages') / name
if root.is_symlink() or not root.is_dir():
    raise ValueError('invalid package directory')
for filename in ('render.done', 'video.mp4'):
    p = root / filename
    if p.is_symlink() or not p.is_file():
        raise ValueError('package must contain regular render.done and video.mp4')
if action == 'copy':
    out = Path('/out') / name
    if out.is_symlink() or not out.is_dir():
        raise ValueError('invalid output directory')
    with (root / 'video.mp4').open('rb') as src, (out / 'video-factory.mp4').open('xb') as dst:
        shutil.copyfileobj(src, dst)
else:
    entries = []
    for base, dirs, files in os.walk(root, followlinks=False):
        for item in dirs + files:
            p = Path(base) / item
            if p.is_symlink():
                entries.append((str(p.relative_to(root)), p, True))
            elif p.is_file():
                entries.append((str(p.relative_to(root)), p, False))
            elif not p.is_dir():
                raise ValueError('unsupported package entry')
    digest = hashlib.sha256()
    for name, p, link in sorted(entries):
        encoded = name.encode('utf-8')
        digest.update(len(encoded).to_bytes(8, 'big') + encoded)
        if link:
            content = os.readlink(p).encode('utf-8')
            digest.update(b'link\0' + hashlib.sha256(content).digest())
        else:
            digest.update(b'file\0')
            file_digest = hashlib.sha256()
            with p.open('rb') as handle:
                for chunk in iter(lambda: handle.read(1048576), b''):
                    file_digest.update(chunk)
            digest.update(file_digest.digest())
    elapsed = None
    engine = None
    for filename in ('report.json', 'timing.json'):
        p = root / filename
        if p.is_symlink() or not p.is_file():
            continue
        try:
            obj = json.loads(p.read_text(encoding='utf-8'))
            renderer = obj.get('renderer') if isinstance(obj, dict) else None
            if isinstance(renderer, str) and re.fullmatch(r'[A-Za-z0-9_. -]{1,40}', renderer):
                engine = renderer
            candidates = [obj] + [obj.get(k) for k in ('render', 'renderer', 'timings') if isinstance(obj, dict)]
            for candidate in candidates:
                if isinstance(candidate, dict):
                    for key in ('render_duration_s', 'render_seconds', 'render_elapsed_s'):
                        value = candidate.get(key)
                        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e9:
                            elapsed = value
                            break
                if elapsed is not None:
                    break
        except (OSError, UnicodeError, ValueError, TypeError):
            pass
        if elapsed is not None:
            break
    print(json.dumps({'sha256': digest.hexdigest(), 'render_seconds': elapsed, 'engine': engine}))
'''


def validate_content_id(value: str) -> str:
    if not ID_PATTERN.fullmatch(value):
        raise ValueError("content_id must match ^[a-z0-9][a-z0-9-]{0,63}$")
    return value


def compose_command() -> list[str]:
    return ["docker", "compose", "--env-file", "/dev/null", "-f", str(COMPOSE), "--profile", "video-2-5d"]


def render_command(content_id: str, name: str) -> list[str]:
    validate_content_id(content_id)
    return compose_command() + ["run", "--rm", "--no-deps", "--name", name, "video-2-5d", "python", "-m",
                                "video25d.run", "--package", f"/packages/{content_id}", "--out", f"/out/{content_id}"]


def comparison_command(factory: Path, alternative: Path, output: Path) -> list[str]:
    left = "[0:v]scale=540:960,setsar=1,drawbox=x=0:y=0:w=iw:h=65:color=black@0.7:t=fill,drawtext=font=DejaVu\\ Sans:text='Video Factory':fontcolor=white:fontsize=30:x=(w-text_w)/2:y=16[left]"
    right = "[1:v]scale=540:960,setsar=1,drawbox=x=0:y=0:w=iw:h=65:color=black@0.7:t=fill,drawtext=font=DejaVu\\ Sans:text='2.5D':fontcolor=white:fontsize=30:x=(w-text_w)/2:y=16[right]"
    return ["ffmpeg", "-y", "-v", "error", "-i", str(factory), "-i", str(alternative), "-filter_complex",
            left + ";" + right + ";[left][right]hstack=inputs=2[v]", "-map", "[v]", "-map", "0:a:0",
            "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-movflags", "+faststart", "-shortest", str(output)]


def parse_memory(value: str) -> int:
    match = MEMORY_PATTERN.fullmatch(value.split("/", 1)[0])
    if not match:
        raise ValueError("unrecognised docker memory value")
    number, unit = match.groups()
    factors = {"b": 1, "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4,
               "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4}
    return int(float(number) * factors[unit.lower()])


def factory_time(report: object) -> float | None:
    if not isinstance(report, dict):
        return None
    value = report.get("render_seconds")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
        return float(value)
    return None


def helper(content_id: str, action: str) -> dict:
    cmd = compose_command() + ["run", "--rm", "--no-deps", "--entrypoint", "python", "video-2-5d", "-c",
                               PACKAGE_HELPER, content_id, action]
    result = subprocess.run(cmd, check=True, text=True, capture_output=True, timeout=180)
    return {} if action == "copy" else json.loads(result.stdout)


def gpu_memory(gpu: int) -> int:
    result = subprocess.run(["nvidia-smi", f"--id={gpu}", "--query-gpu=memory.used",
                             "--format=csv,noheader,nounits"], check=True, capture_output=True, text=True, timeout=5)
    return int(result.stdout.strip())


def container_memory(name: str) -> int:
    result = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", name],
                            check=True, capture_output=True, text=True, timeout=5)
    return parse_memory(result.stdout.strip())


def _sample(stop: threading.Event, function, values: list) -> None:
    pending = set()

    def collect(future):
        try:
            values.append(future.result())
        except (OSError, subprocess.SubprocessError, ValueError):
            pass

    with ThreadPoolExecutor(max_workers=3) as executor:
        while not stop.is_set():
            done = {future for future in pending if future.done()}
            for future in done:
                collect(future)
            pending.difference_update(done)
            if len(pending) < 3:
                pending.add(executor.submit(function))
            stop.wait(1)
        for future in pending:
            collect(future)


def verify_render_log(path: str) -> None:
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if "Traceback (most recent call last)" in line or "Error executing Python script" in line:
                raise RuntimeError(f"render logged an error; log: {path}")


def run_renderer(content_id: str, gpu: int, deadline: float) -> dict:
    name = "video25d-" + uuid.uuid4().hex[:12]
    gpu_samples, memory_samples = [], []
    baseline = gpu_memory(gpu)
    stop = threading.Event()
    log = tempfile.NamedTemporaryFile(prefix="video25d-render-", suffix=".log", delete=False)
    log_path = log.name
    start = time.monotonic()
    try:
        process = subprocess.Popen(render_command(content_id, name), stdout=log, stderr=subprocess.STDOUT)
    except BaseException:
        log.close()
        os.unlink(log_path)
        raise
    threads = [threading.Thread(target=_sample, args=(stop, lambda: gpu_memory(gpu), gpu_samples)),
               threading.Thread(target=_sample, args=(stop, lambda: container_memory(name), memory_samples))]
    for thread in threads:
        thread.start()
    try:
        try:
            code = process.wait(timeout=deadline + 120)
        except BaseException:
            try:
                subprocess.run(["docker", "stop", "--timeout", "15", name], capture_output=True,
                               timeout=30, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise
        elapsed = time.monotonic() - start
    finally:
        stop.set()
        for thread in threads:
            thread.join()
        log.close()
    if code:
        raise RuntimeError(f"render failed (exit {code}); log: {log_path}")
    verify_render_log(log_path)
    if not gpu_samples or not memory_samples:
        raise RuntimeError(f"could not sample GPU and container memory during render; log: {log_path}")
    os.unlink(log_path)
    return {"render_seconds": round(elapsed, 3), "gpu_baseline_mib": baseline,
            "gpu_peak_mib": max(baseline, *gpu_samples), "ram_peak_bytes": max(memory_samples)}


def probe(path: Path) -> dict:
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration,size:stream=codec_type,width,height,r_frame_rate,duration",
           "-of", "json", str(path)]
    data = json.loads(subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60).stdout)
    video = next(stream for stream in data["streams"] if stream.get("codec_type") == "video")
    return {"size_bytes": int(data["format"]["size"]), "duration_s": float(data["format"]["duration"]),
            "width": int(video["width"]), "height": int(video["height"]),
            "fps": float(Fraction(video["r_frame_rate"]))}


def write_json(path: Path, data: dict) -> None:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=".compare-", delete=False) as handle:
        name = handle.name
        try:
            json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
        except BaseException:
            os.unlink(name)
            raise
    try:
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def markdown(data: dict) -> str:
    factory, alt, metrics = data["video_factory"], data["video_2_5d"], data["resources"]
    seconds = factory["render_seconds"]
    factory_duration = "không có" if seconds is None else f"{seconds:.2f} s"
    def describe(info):
        return f'{info["width"]}×{info["height"]}, {info["fps"]:g} fps, {info["duration_s"]:.2f} s, {info["size_bytes"]:,} byte'
    return ("# So sánh pipeline video — chỉ dùng nội bộ\n\n"
            f'| Chỉ số | Video Factory | 2.5D |\n|---|---|---|\n'
            f'| Video | {describe(factory)} | {describe(alt)} |\n'
            f'| Thời gian dựng | {factory_duration} | {metrics["render_seconds"]:.2f} s |\n'
            f'| Engine | {factory.get("engine") or "không có"} | {alt["engine"]} |\n\n'
            f'GPU dùng chung: nền {metrics["gpu_baseline_mib"]} MiB, đỉnh tổng {metrics["gpu_peak_mib"]} MiB; '
            f'RAM container đỉnh {metrics["ram_peak_bytes"]:,} byte. Các số là mẫu theo thời gian, không phải chấm chất lượng.\n')


def main() -> None:
    def terminate(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    parser = argparse.ArgumentParser(description="Dựng và so sánh nội bộ hai pipeline video")
    parser.add_argument("content_id")
    args = parser.parse_args()
    content_id = validate_content_id(args.content_id)
    if os.getuid() == 0:
        raise ValueError("run as a non-root host user")
    gpu = int(os.environ.get("VIDEO_2_5D_GPU", "1"))
    deadline = float(os.environ.get("VIDEO_2_5D_DEADLINE_S", "3600"))
    if gpu < 0 or not math.isfinite(deadline) or deadline <= 0:
        raise ValueError("invalid GPU or deadline")
    out_root = Path(os.environ.get("VIDEO_2_5D_OUT_HOST_DIR", DEFAULT_OUT)).resolve(strict=True)
    output = out_root / content_id
    if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        raise ValueError("output directory must be empty")
    os.environ["VIDEO_2_5D_UID"] = str(os.getuid())
    os.environ["VIDEO_2_5D_GID"] = str(os.getgid())
    os.environ["VIDEO_2_5D_OUT_HOST_DIR"] = str(out_root)
    os.environ.setdefault("HERMES_IMAGE", "placeholder/hermes:ci")
    subprocess.run(["docker", "volume", "inspect", "marketing_content-data"], check=True,
                   stdout=subprocess.DEVNULL, timeout=30)
    before = helper(content_id, "info")
    resources = run_renderer(content_id, gpu, deadline)
    after = helper(content_id, "info")
    if before["sha256"] != after["sha256"]:
        raise RuntimeError("package changed during render")
    render_report = json.loads((output / "report.json").read_text(encoding="utf-8"))
    if render_report.get("internal_comparison_only") is not True:
        raise ValueError("render report is not marked for internal comparison")
    helper(content_id, "copy")
    factory_path, alt_path = output / "video-factory.mp4", output / "video-2-5d.mp4"
    subprocess.run(comparison_command(factory_path, alt_path, output / "side-by-side.mp4"), check=True, timeout=900)
    factory = {**probe(factory_path), "render_seconds": factory_time(before), "engine": before.get("engine")}
    alternative = {**probe(alt_path), "engine": render_report["engine"]}
    data = {"internal_comparison_only": True, "content_id": content_id, "package_unchanged": True,
            "video_factory": factory, "video_2_5d": alternative, "resources": resources,
            "side_by_side": probe(output / "side-by-side.mp4")}
    write_json(output / "compare.json", data)
    (output / "compare.md").write_text(markdown(data), encoding="utf-8")
    print(f"Đã tạo kết quả so sánh nội bộ tại {output}")


if __name__ == "__main__":
    main()
