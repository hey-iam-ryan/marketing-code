"""Kiểm tra cách ly mạng: chỉ chạy khi có Docker và biến môi trường bật.

Đây là kiểm tra thủ công/thưa (build image vài phút, cần daemon Docker), không chạy
trong CI mặc định. Xem README mục "Kiểm tra cách ly mạng".
"""
import os
import shutil
import subprocess
import unittest


def docker_ready() -> bool:
    if os.environ.get("VIDEO_FACTORY_DOCKER_TEST") != "1":
        return False
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(
            ["docker", "info"], capture_output=True, timeout=20, check=False
        ).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(
    docker_ready(),
    "kiểm tra thủ công: đặt VIDEO_FACTORY_DOCKER_TEST=1 và chạy Docker daemon",
)
class NetworkIsolationTest(unittest.TestCase):
    def test_network_none_container_cannot_reach_internet(self):
        command = [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "python:3.12.8-slim",
            "python",
            "-c",
            "import socket; socket.create_connection(('1.1.1.1', 53), 2)",
        ]
        completed = subprocess.run(command, capture_output=True, timeout=180, check=False)
        self.assertNotEqual(
            completed.returncode,
            0,
            "container --network none vẫn kết nối được ra ngoài; kiểm tra lại cấu hình",
        )


if __name__ == "__main__":
    unittest.main()
