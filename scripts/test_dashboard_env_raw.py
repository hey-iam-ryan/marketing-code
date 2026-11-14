"""Đối chiếu ``parse_secret_file`` với Compose thật cho ``env_file: format: raw``.

Hợp đồng cần giữ: ``scripts/dashboard_config.py`` phải đọc ``secrets/dashboard.env``
đúng như Compose đưa giá trị vào container khi ``format: raw`` — không nội suy ``$``,
không cắt ``#``, không bỏ nháy, không trim khoảng trắng.

Dùng Compose CLI làm oracle với dữ liệu tổng hợp trong thư mục tạm; không cần Docker
daemon, không đọc file secrets thật. Nếu môi trường không có Compose, test skip có
kiểm soát (được ghi rõ trong báo cáo).
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import dashboard_config  # noqa: E402

# Giá trị giả, không phải credential thật. Khoảng trắng đầu/cuối dùng \x20 để
# không tạo trailing whitespace trong chính file nguồn.
SYNTHETIC_ENV = (
    "LOWER=simple-value\n"
    "D_SINGLE=Fake$word\n"
    "D_DOUBLE=Fake$$word\n"
    "BRACE=Fake${HOME}\n"
    "COMMENT=Fake #not-comment\n"
    "SINGLE_Q='Fake word'\n"
    'DOUBLE_Q="Fake word"\n'
    "SPACE_LEAD=  spaced lead\n"
    "SPACE_TRAIL=trailing space\x20\x20\x20\n"
    "SPACE_BOTH=\x20\x20both sides\x20\x20\n"
    "SCRYPT=scrypt$16384$8$1$salt$hash\n"
    "QUOTES=a'b\"c\n"
    "EMPTY=\n"
    "  INDENTED=indented-value\n"
    "CONTROL=a\x0bb\x0cc\n"
)
EXPECTED = {
    "LOWER": "simple-value",
    "D_SINGLE": "Fake$word",
    "D_DOUBLE": "Fake$$word",
    "BRACE": "Fake${HOME}",
    "COMMENT": "Fake #not-comment",
    "SINGLE_Q": "'Fake word'",
    "DOUBLE_Q": '"Fake word"',
    "SPACE_LEAD": "  spaced lead",
    "SPACE_TRAIL": "trailing space   ",
    "SPACE_BOTH": "  both sides  ",
    "SCRYPT": "scrypt$16384$8$1$salt$hash",
    "QUOTES": "a'b\"c",
    "EMPTY": "",
    "INDENTED": "indented-value",
    "CONTROL": "a\x0bb\x0cc",
}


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
    raise RuntimeError("CI cần Docker Compose CLI để kiểm hợp đồng env_file format: raw")


@unittest.skipUnless(_compose_available(), "không có Docker Compose CLI để làm oracle")
class ComposeRawContractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        secrets = self.root / "secrets"
        secrets.mkdir()
        self.secret_file = secrets / "dashboard.env"
        self.secret_file.write_text(SYNTHETIC_ENV, encoding="utf-8")
        (self.root / "compose.yml").write_text(
            "\n".join(
                [
                    "services:",
                    "  probe:",
                    "    image: busybox",
                    "    env_file:",
                    "      - path: ./secrets/dashboard.env",
                    "        format: raw",
                    '    command: ["true"]',
                    "",
                ]
            ),
            encoding="utf-8",
        )

    def _compose_env(self):
        result = subprocess.run(
            ["docker", "compose", "-f", "compose.yml", "config", "--format", "json"],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            self.skipTest(f"docker compose config không chạy được: {result.stderr.strip()[:300]}")
        data = json.loads(result.stdout)
        environment = data["services"]["probe"]["environment"]
        # `config` re-escape `$` thành `$$` để output đọc lại được; giải mã để so với
        # giá trị container thật nhận.
        return {key: str(value).replace("$$", "$") for key, value in environment.items()}

    def test_helper_matches_compose_raw(self):
        compose_env = self._compose_env()
        helper = dashboard_config.parse_secret_file(self.secret_file)
        for key, expected in EXPECTED.items():
            with self.subTest(key=key):
                self.assertEqual(expected, compose_env[key])
                self.assertEqual(compose_env[key], helper[key])

    def test_quotes_spaces_and_hash_are_literal(self):
        helper = dashboard_config.parse_secret_file(self.secret_file)
        self.assertEqual("Fake$word", helper["D_SINGLE"])
        self.assertEqual("Fake$$word", helper["D_DOUBLE"])
        self.assertIn("#", helper["COMMENT"])
        self.assertTrue(helper["SINGLE_Q"].startswith("'"))
        self.assertEqual("  spaced lead", helper["SPACE_LEAD"])
        self.assertTrue(helper["SPACE_TRAIL"].endswith("   "))

    def test_crlf_value_is_trimmed_only_at_line_end(self):
        self.secret_file.write_bytes(b"KEY=winvalue\r\nNEXT=ok\r\n")
        helper = dashboard_config.parse_secret_file(self.secret_file)
        self.assertEqual("winvalue", helper["KEY"])
        self.assertEqual("ok", helper["NEXT"])

    def test_control_chars_are_not_line_breaks(self):
        self.secret_file.write_bytes(b"KEY=a\x0bb\x0cc\n")
        helper = dashboard_config.parse_secret_file(self.secret_file)
        self.assertEqual("a\x0bb\x0cc", helper["KEY"])


if __name__ == "__main__":
    unittest.main()
