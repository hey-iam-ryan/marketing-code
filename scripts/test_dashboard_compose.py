"""Kiểm tra tĩnh manifest Compose của dashboard bằng Docker Compose thật.

Mục tiêu: giữ các bất biến hardening của service Caddy (read_only, cap_drop ALL,
cap_add NET_BIND_SERVICE) và mapping chỉ trên IP Tailscale. Test không cần Docker
daemon; chỉ cần Compose CLI. Trên CI, thiếu Compose là lỗi thay vì skip im lặng.
"""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
COMPOSE = ROOT / "infra" / "docker-compose.yml"

BASE_ENV = """\
HERMES_IMAGE=placeholder/hermes:ci
HERMES_INFERENCE_MODEL=openrouter/auto
SECRETS_MODE=file
"""


def _compose_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        result = subprocess.run(
            ["docker", "compose", "version"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


if os.environ.get("CI") and not _compose_available():
    raise RuntimeError("CI cần Docker Compose CLI để kiểm manifest dashboard")


@unittest.skipUnless(_compose_available(), "không có Docker Compose CLI")
class DashboardComposeTest(unittest.TestCase):
    def config(self, extra_env: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = pathlib.Path(tmp) / "env"
            env_file.write_text(BASE_ENV + extra_env, encoding="utf-8")
            result = subprocess.run(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    str(env_file),
                    "-f",
                    str(COMPOSE),
                    "config",
                    "--format",
                    "json",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
        if result.returncode != 0:
            self.fail(f"docker compose config lỗi: {result.stderr.strip()[:500]}")
        return json.loads(result.stdout)

    def test_caddy_hardening_and_tailnet_mapping(self):
        data = self.config(
            "HERMES_DASHBOARD=1\n"
            "COMPOSE_PROFILES=dashboard\n"
            "HERMES_DASHBOARD_BIND_IP=100.64.0.5\n"
            "HERMES_DASHBOARD_ALLOWED_IP_1=100.64.0.11\n"
        )
        services = data["services"]
        self.assertIn("caddy", services)
        caddy = services["caddy"]
        self.assertEqual(["ALL"], caddy.get("cap_drop"))
        self.assertIn("NET_BIND_SERVICE", caddy.get("cap_add") or [])
        self.assertTrue(caddy.get("read_only"))
        self.assertEqual(["no-new-privileges:true"], caddy.get("security_opt"))
        self.assertEqual("host", caddy.get("network_mode"))
        self.assertFalse(caddy.get("ports"))
        self.assertEqual(
            "100.64.0.5",
            caddy["environment"].get("HERMES_DASHBOARD_BIND_IP"),
        )

        hermes_env = services["hermes"]["environment"]
        self.assertEqual("1", hermes_env.get("HERMES_DASHBOARD"))
        self.assertEqual(
            "http://100.64.0.5:9119",
            hermes_env.get("HERMES_DASHBOARD_PUBLIC_URL"),
        )
        self.assertEqual(
            "10.250.0.10",
            (services["hermes"].get("networks") or {}).get("dashboard", {}).get("ipv4_address"),
        )

    def test_dashboard_off_has_no_caddy(self):
        data = self.config("HERMES_DASHBOARD=0\nCOMPOSE_PROFILES=\n")
        self.assertNotIn("caddy", data["services"])
        self.assertEqual("0", data["services"]["hermes"]["environment"].get("HERMES_DASHBOARD"))


if __name__ == "__main__":
    unittest.main()
