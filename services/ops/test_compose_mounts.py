"""Mount của Video Factory và các skill Hermes chỉ đọc trong compose (T052).

``content.motion._load_tool`` nạp ``<VIDEO_FACTORY_DIR>/<name>.py`` bằng importlib, nên
file nào không được mount chỉ đọc vào ``/app/video-factory`` sẽ làm cả lượt motion ném
``VideoFactoryToolsError`` trong container và mọi video thành preset (0 request).
Skill của Hermes cũng phải mount chỉ đọc dưới ``/opt/skills`` để
``skills.external_dirs`` thấy đủ ba skill. Plugin tab Pipeline của dashboard và volume
``ops-status`` cũng phải mount chỉ đọc vào service ``hermes``.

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
HERMES_SKILL_MOUNTS = (
    "../skills/truong-phong:/opt/skills/truong-phong:ro",
    "../skills/copywriting:/opt/skills/copywriting:ro",
    "../skills/marketing:/opt/skills/marketing:ro",
)
HERMES_PIPELINE_PLUGIN_MOUNT = (
    "./hermes/plugins/marketing-pipeline:/opt/hermes/plugins/marketing-pipeline:ro"
)
HERMES_PIPELINE_STATUS_MOUNT = "ops-status:/ops-status:ro"
HERMES_TASKS_PLUGIN_MOUNT = (
    "./hermes/plugins/marketing-tasks:/opt/hermes/plugins/marketing-tasks:ro"
)
HERMES_TASKS_DATA_MOUNTS = (
    "../tasks:/opt/repo/tasks:ro",
    "../streams:/opt/repo/streams:ro",
)

_LOAD_TOOL_RE = re.compile(r'_load_tool\(\s*"([A-Za-z0-9_.-]+)"\s*\)')


def compose_text() -> str:
    return COMPOSE.read_text(encoding="utf-8")


def loaded_tool_names() -> set[str]:
    """Mọi tên module ``content/motion.py`` nạp qua ``_load_tool``."""
    source = (OPS_DIR / "content" / "motion.py").read_text(encoding="utf-8")
    return set(_LOAD_TOOL_RE.findall(source))


def service_volume_lines(service: str) -> list[str]:
    """Các dòng volume của ``service`` (từ ``volumes:`` tới hết danh sách)."""
    lines = compose_text().splitlines()
    start = next(
        (
            index
            for index, line in enumerate(lines)
            if line.rstrip() == f"  {service}:"
        ),
        None,
    )
    if start is None:
        raise AssertionError(f"compose không có service {service}")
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
        raise AssertionError(f"service {service} không có volumes")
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


def ops_volume_lines() -> list[str]:
    return service_volume_lines("ops")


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


class HermesSkillMountTest(unittest.TestCase):
    def test_each_skill_is_mounted_read_only(self):
        volumes = service_volume_lines("hermes")
        for mount in HERMES_SKILL_MOUNTS:
            with self.subTest(mount=mount):
                self.assertIn(mount, volumes)

    def test_no_skill_mount_is_writable(self):
        for volume in service_volume_lines("hermes"):
            if volume.startswith("../skills/"):
                with self.subTest(volume=volume):
                    self.assertTrue(volume.endswith(":ro"), f"{volume} phải mount chỉ đọc")


class HermesPipelinePluginMountTest(unittest.TestCase):
    """Dashboard Hermes đọc plugin Pipeline và bản trạng thái Ops, chỉ đọc.

    Plugin phải nằm trong thư mục plugin đóng gói của image (``/opt/hermes/plugins``),
    không mount vào ``/opt/data`` (HERMES_HOME) để Docker không tạo thư mục root trong
    home dùng chung. Volume ``ops-status`` vẫn do Ops ghi; Hermes chỉ đọc.
    """

    def test_plugin_is_mounted_read_only(self):
        self.assertIn(HERMES_PIPELINE_PLUGIN_MOUNT, service_volume_lines("hermes"))

    def test_plugin_is_not_mounted_into_hermes_home(self):
        for volume in service_volume_lines("hermes"):
            if "marketing-pipeline" in volume:
                with self.subTest(volume=volume):
                    self.assertNotIn("/opt/data", volume)

    def test_ops_status_is_mounted_read_only(self):
        self.assertIn(HERMES_PIPELINE_STATUS_MOUNT, service_volume_lines("hermes"))

    def test_pipeline_mounts_are_read_only(self):
        for volume in service_volume_lines("hermes"):
            if "marketing-pipeline" in volume or volume.startswith("ops-status:"):
                with self.subTest(volume=volume):
                    self.assertTrue(volume.endswith(":ro"), f"{volume} phải mount chỉ đọc")

    def test_status_file_env_points_at_the_read_only_mount(self):
        text = compose_text()
        self.assertIn(
            "PIPELINE_STATUS_FILE: ${PIPELINE_STATUS_FILE:-/ops-status/dispatcher-status.json}",
            text,
        )
        self.assertIn(
            "PIPELINE_ACTIVITY_FILE: ${PIPELINE_ACTIVITY_FILE:-/ops-status/dispatcher-activity.json}",
            text,
        )


class HermesTasksTabMountTest(unittest.TestCase):
    """T083: tab Tasks đọc tasks/ và streams/ của repo, chỉ đọc, plugin ngoài HERMES_HOME."""

    def test_plugin_is_mounted_read_only(self):
        self.assertIn(HERMES_TASKS_PLUGIN_MOUNT, service_volume_lines("hermes"))

    def test_plugin_is_not_mounted_into_hermes_home(self):
        for volume in service_volume_lines("hermes"):
            if "marketing-tasks" in volume:
                with self.subTest(volume=volume):
                    self.assertNotIn("/opt/data", volume)

    def test_tasks_and_streams_are_mounted_read_only(self):
        lines = service_volume_lines("hermes")
        for mount in HERMES_TASKS_DATA_MOUNTS:
            with self.subTest(mount=mount):
                self.assertIn(mount, lines)

    def test_every_tasks_tab_mount_is_read_only(self):
        for volume in service_volume_lines("hermes"):
            if "marketing-tasks" in volume or "/opt/repo/" in volume:
                with self.subTest(volume=volume):
                    self.assertTrue(volume.endswith(":ro"), f"{volume} phải mount chỉ đọc")

    def test_env_points_at_the_read_only_mounts(self):
        text = compose_text()
        self.assertIn("TASKS_DIR: /opt/repo/tasks", text)
        self.assertIn("STREAMS_DIR: /opt/repo/streams", text)


class OpsSchedulingEnvTest(unittest.TestCase):
    """T075: hai biến hẹn giờ đi vào container Ops với mặc định rỗng (đăng ngay như cũ).

    Thiếu dòng passthrough thì biến đặt trong ``shared/settings.env`` không tới được tiến
    trình Ops; mặc định phải rỗng để production giữ hành vi đăng ngay cho tới khi chủ dự án
    đặt giá trị.
    """

    def test_publish_schedule_env_is_passed_through_with_empty_default(self):
        text = compose_text()
        self.assertIn("PUBLISH_SLOTS_VN: ${PUBLISH_SLOTS_VN:-}", text)
        self.assertIn("PUBLISH_TIMEZONE_VN: ${PUBLISH_TIMEZONE_VN:-}", text)


if __name__ == "__main__":
    unittest.main()
