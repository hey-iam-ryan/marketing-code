#!/usr/bin/env python3
"""Kiểm tra tài nguyên nhân vật/Lottie đã tải trong image (không cần mạng).

Chạy trong CI sau khi build image::

    /opt/video-factory/venv/bin/python /app/check_media.py

Mỗi file bên thứ ba phải có mặt, đúng sha256 trong manifest và file giấy phép đi kèm;
Lottie JSON tự soạn phải đúng cấu trúc tối thiểu; player phải có phần khởi động
``data-lottie``. Lệch hoặc thiếu file làm bước smoke fail rõ ràng.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping

import illustrations

LICENSE_MARKERS = {
    "CC-BY-4.0": "Attribution 4.0 International",
    "CC-BY-SA-4.0": "Attribution-ShareAlike 4.0 International",
    "MIT": "MIT License",
}
LOTTIE_KEYS = ("v", "fr", "ip", "op", "w", "h", "layers")


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _asset_path(kit: Path, relative: str) -> Path:
    path = Path(relative)
    if path.parts and path.parts[0] == "kit":
        return kit.joinpath(*path.parts[1:])
    return kit / path


def _check_regular(path: Path, label: str, problems: list[str]) -> bool:
    if path.is_symlink():
        problems.append(f"{label}: là symlink, từ chối")
        return False
    if not path.is_file():
        problems.append(f"{label}: thiếu file {path}")
        return False
    if path.stat().st_size <= 0:
        problems.append(f"{label}: file rỗng {path}")
        return False
    return True


def check_kit(kit: str | Path) -> list[str]:
    """Trả danh sách lỗi; rỗng nghĩa là tài nguyên và giấy phép đầy đủ, đúng hash."""
    root = Path(kit)
    problems: list[str] = []
    try:
        manifest = illustrations.load_manifest(root)
    except illustrations.MediaError as exc:
        return [f"manifest: {exc}"]
    sources = {
        str(source.get("id")): source
        for source in manifest.get("sources", [])
        if isinstance(source, Mapping)
    }
    for source_id, source in sources.items():
        licence = _asset_path(root, str(source.get("license_file") or ""))
        if not _check_regular(licence, f"giấy phép {source_id}", problems):
            continue
        expected = str(source.get("license_sha256") or "")
        if _digest(licence) != expected:
            problems.append(f"giấy phép {source_id}: sha256 không khớp {licence}")
            continue
        marker = LICENSE_MARKERS.get(str(source.get("license") or ""))
        if marker and marker not in licence.read_text(encoding="utf-8", errors="replace"):
            problems.append(
                f"giấy phép {source_id}: không thấy dòng {marker!r} trong {licence}"
            )
    for item in manifest.get("files", []):
        if not isinstance(item, Mapping):
            continue
        item_id = str(item.get("id") or "")
        path = _asset_path(root, str(item.get("path") or ""))
        if not _check_regular(path, f"tài nguyên {item_id}", problems):
            continue
        if item.get("source") != illustrations.LOCAL_SOURCE:
            expected = str(item.get("sha256") or "")
            if _digest(path) != expected:
                problems.append(f"tài nguyên {item_id}: sha256 không khớp {path}")
        if item.get("kind") == "lottie":
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                problems.append(f"lottie {item_id}: JSON lỗi: {exc}")
                continue
            if not isinstance(doc, dict) or any(key not in doc for key in LOTTIE_KEYS):
                problems.append(f"lottie {item_id}: thiếu khóa {', '.join(LOTTIE_KEYS)}")
            elif not isinstance(doc.get("layers"), list) or not doc["layers"]:
                problems.append(f"lottie {item_id}: layers rỗng")
    player = manifest.get("player")
    if isinstance(player, Mapping):
        path = _asset_path(root, str(player.get("path") or ""))
        if _check_regular(path, "lottie player", problems):
            # Player trong image là lottie_light.min.js + boot.js nên hash khác file
            # upstream; Dockerfile kiểm hash upstream trước khi nối boot. Ở đây chỉ
            # cần marker boot và kích thước tối thiểu để chắc file không bị rỗng.
            minimum = int(player.get("min_bytes") or 0)
            if path.stat().st_size < minimum:
                problems.append(f"lottie player: file nhỏ hơn {minimum} byte: {path}")
            if "data-lottie" not in path.read_text(encoding="utf-8", errors="replace"):
                problems.append("lottie player: thiếu phần khởi động data-lottie")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    default_kit = os.environ.get("VIDEO_FACTORY_KIT", "")
    parser.add_argument(
        "--kit",
        default=default_kit or str(Path(__file__).resolve().parent / "kit"),
        help="thư mục kit (mặc định VIDEO_FACTORY_KIT hoặc kit/ cạnh script)",
    )
    args = parser.parse_args(argv)
    problems = check_kit(args.kit)
    if problems:
        for problem in problems:
            print(f"::error::media: {problem}", file=sys.stderr)
        print(f"❌ {len(problems)} lỗi tài nguyên nhân vật/Lottie", file=sys.stderr)
        return 1
    print("✅ Tài nguyên nhân vật/Lottie và giấy phép đầy đủ, đúng sha256")
    return 0


if __name__ == "__main__":
    sys.exit(main())
