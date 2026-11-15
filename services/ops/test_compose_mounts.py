"""Mount của Video Factory trong compose phải đủ cho mọi module vai trò motion nạp (T052).

``content.motion._load_tool`` nạp ``<VIDEO_FACTORY_DIR>/<name>.py`` bằng importlib, nên
file nào không được mount chỉ đọc vào ``/app/video-factory`` sẽ làm cả lượt motion ném
``VideoFactoryToolsError`` trong container và mọi video thành preset (0 request).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
"""
import pathlib
import re
import sys
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
OPS_DIR = REPO_ROOT / "services" / "ops"
COMPOSE = REPO_ROOT / "infra" / "docker-compose.yml"
VIDEO_FACTORY_HOST = "../services/video-factory"
VIDEO_FACTORY_MOUNT = "/app/video-factory"

_LOAD_TOOL_RE = re.compile(r'_load_tool\(\s*"([A-Za-z0-9_.-]+)"\s*\)')


def compose_text() -> str:
    return COMPOSE.read_text(encoding="utf-8")


def loaded_tool_names() -> set[str]:
    """Mọi tên module ``content/motion.py`` nạp qua ``_load_tool``."""
    source = (OPS_DIR / "content" / "motion.py").read_text(encoding="utf-8")
    return set(_LOAD_TOOL_RE.findall(source))


def ops_volume_lines() -> list[str]:
    """Các dòng volume của service ``ops`` (từ ``volumes:`` tới hết danh sách)."""
    lines = compose_text().splitlines()
    start = next(
        index for index, line in enumerate(lines) if line.rstrip() == "  ops:"
    )
    end = next(
        (
            index
            for index in range(start + 1, len(lines))
            if re.match(r"^  [A-Za-z0-9_-]+:\s*$", lines[index])
        ),
        len(lines),
    )
    block = lines[start:end]
    volumes = next(
        (index for index, line in enumerate(block) if line.rstrip() == "    volumes:"),
        None,
    )
    if volumes is None:
        raise AssertionError("service ops không có volumes")
    collected: list[str] = []
    for line in block[volumes + 1 :]:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            continue
        if not line.startswith("      - "):
            break
        collected.append(line.split("- ", 1)[1].split("#", 1)[0].strip())
    return collected


class OpsVideoFactoryMountTest(unittest.TestCase):
    def test_every_module_motion_loads_is_mounted_read_only(self):
        volumes = ops_volume_lines()
        names = loaded_tool_names()
        self.assertIn("scene_templates", names)
        self.assertIn("static_check", names)
        self.assertIn("presets", names)
        self.assertIn("protocol", names)
        for name in sorted(names):
            expected = f"{VIDEO_FACTORY_HOST}/{name}.py:{VIDEO_FACTORY_MOUNT}/{name}.py:ro"
            with self.subTest(module=name):
                self.assertIn(expected, volumes)

    def test_the_motion_kit_is_mounted_read_only(self):
        self.assertIn(f"{VIDEO_FACTORY_HOST}/kit:{VIDEO_FACTORY_MOUNT}/kit:ro", ops_volume_lines())

    def test_video_factory_dir_points_at_the_mount_target(self):
        text = compose_text()
        self.assertIn("VIDEO_FACTORY_DIR: ${VIDEO_FACTORY_DIR:-/app/video-factory}", text)

    def test_no_video_factory_mount_writes_into_the_container(self):
        for volume in ops_volume_lines():
            if VIDEO_FACTORY_HOST in volume:
                with self.subTest(volume=volume):
                    self.assertTrue(volume.endswith(":ro"), f"{volume} phải mount chỉ đọc")


if __name__ == "__main__":
    unittest.main()
