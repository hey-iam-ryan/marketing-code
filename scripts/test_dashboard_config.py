"""Kiểm thử scripts/dashboard_config.py: flag/profile, tailnet, allowlist, credentials.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import dashboard_config  # noqa: E402

VALID_SETTINGS = [
    "SECRETS_MODE=file",
    "HERMES_INFERENCE_MODEL=openrouter/auto",
    "HERMES_DASHBOARD=1",
    "COMPOSE_PROFILES=dashboard",
    "HERMES_DASHBOARD_BIND_IP=100.64.0.5",
    "HERMES_DASHBOARD_ALLOWED_IP_1=100.64.0.11",
    "HERMES_DASHBOARD_ALLOWED_IP_2=100.64.0.12",
    "HERMES_DASHBOARD_ALLOWED_IP_3=100.64.0.13",
    "HERMES_DASHBOARD_ALLOWED_IP_4=100.64.0.14",
]
FAKE_SECRETS = [
    "HERMES_DASHBOARD_BASIC_AUTH_USERNAME=test-user",
    "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=not-a-real-password",
    "HERMES_DASHBOARD_BASIC_AUTH_SECRET=not-a-real-session-secret",
]


class DashboardConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.secrets = self.root / "secrets"
        self.secrets.mkdir()
        self.secrets.chmod(0o700)
        self.settings = self.root / "settings.env"

    def write_settings(self, lines):
        self.settings.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def write_secrets(self, lines=None, mode=0o600):
        path = self.secrets / "dashboard.env"
        path.write_text("\n".join(lines or FAKE_SECRETS) + "\n", encoding="utf-8")
        path.chmod(mode)
        return path

    def check(self, lines=None, **kwargs):
        self.write_settings(lines if lines is not None else VALID_SETTINGS)
        return dashboard_config.check_dashboard(self.settings, self.secrets, **kwargs)

    def assert_all_ok(self, results):
        self.assertTrue(results)
        self.assertEqual([], [line for line in results if line[0] != "OK"], results)

    def reasons(self, results):
        return " ".join(f"{line[1]} {line[2]}" for line in results if line[0] == "FAIL")

    def test_disabled_needs_no_ip_or_secret(self):
        self.write_settings(["HERMES_DASHBOARD=0", "COMPOSE_PROFILES="])
        results = dashboard_config.check_dashboard(self.settings, self.secrets)
        self.assert_all_ok(results)
        self.assertEqual(1, len(results))
        self.assertIn("Dashboard tắt", results[0][1])

    def test_other_profile_without_dashboard_is_disabled(self):
        self.write_settings(["HERMES_DASHBOARD=0", "COMPOSE_PROFILES=video"])
        results = dashboard_config.check_dashboard(self.settings, self.secrets)
        self.assert_all_ok(results)
        self.assertEqual(1, len(results))

    def test_valid_enabled_config(self):
        self.write_secrets()
        results = self.check()
        self.assert_all_ok(results)
        self.assertEqual(4, len(results))

    def test_flag_without_profile_fails(self):
        self.write_secrets()
        results = self.check([line for line in VALID_SETTINGS if not line.startswith("COMPOSE_PROFILES")])
        self.assertEqual(1, sum(1 for line in results if line[0] == "FAIL"))
        self.assertIn("flag và profile", self.reasons(results))

    def test_profile_without_flag_fails(self):
        self.write_secrets()
        lines = [line.replace("HERMES_DASHBOARD=1", "HERMES_DASHBOARD=0") for line in VALID_SETTINGS]
        results = self.check(lines)
        self.assertIn("flag và profile", self.reasons(results))

    def test_space_separated_profile_is_not_dashboard(self):
        self.write_settings(["HERMES_DASHBOARD=0", "COMPOSE_PROFILES=video dashboard"])
        results = dashboard_config.check_dashboard(self.settings, self.secrets)
        self.assert_all_ok(results)
        self.assertIn("Dashboard tắt", results[0][1])
        self.assertEqual(
            "0", dashboard_config.runtime_values(self.settings)["enabled"]
        )

    def test_invalid_flag_value_fails(self):
        results = self.check(["HERMES_DASHBOARD=maybe", "COMPOSE_PROFILES=dashboard"])
        self.assertEqual(1, len(results))
        self.assertEqual("FAIL", results[0][0])
        self.assertIn("HERMES_DASHBOARD", results[0][1])

    def test_bind_outside_tailnet_fails(self):
        self.write_secrets()
        for bad in ("192.168.1.10", "127.0.0.1", "100.64.0.0/10", "*", "0.0.0.0", "not-an-ip"):
            with self.subTest(bad=bad):
                lines = [f"HERMES_DASHBOARD_BIND_IP={bad}" if line.startswith("HERMES_DASHBOARD_BIND_IP=") else line
                         for line in VALID_SETTINGS]
                results = self.check(lines)
                self.assertIn("bind IPv4 thuộc tailnet", self.reasons(results))
                self.assertIn("HERMES_DASHBOARD_BIND_IP", self.reasons(results))

    def test_allowlist_accepts_one_to_four_ips(self):
        self.write_secrets()
        one_ip = [line for line in VALID_SETTINGS if not line.startswith(("HERMES_DASHBOARD_ALLOWED_IP_2=", "HERMES_DASHBOARD_ALLOWED_IP_3=", "HERMES_DASHBOARD_ALLOWED_IP_4="))]
        self.assert_all_ok(self.check(one_ip))
        two_ips = [line for line in VALID_SETTINGS if not line.startswith(("HERMES_DASHBOARD_ALLOWED_IP_3=", "HERMES_DASHBOARD_ALLOWED_IP_4="))]
        self.assert_all_ok(self.check(two_ips))
        self.assert_all_ok(self.check(VALID_SETTINGS))

    def test_allowlist_accepts_cidr_inside_tailnet(self):
        self.write_secrets()
        for cidr in ("100.64.0.0/10", "100.64.0.0/16"):
            with self.subTest(cidr=cidr):
                lines = [f"HERMES_DASHBOARD_ALLOWED_IP_1={cidr}" if line.startswith("HERMES_DASHBOARD_ALLOWED_IP_1=") else line
                         for line in VALID_SETTINGS]
                self.assert_all_ok(self.check(lines))

    def test_allowlist_tolerates_gaps(self):
        self.write_secrets()
        lines = [line if not line.startswith("HERMES_DASHBOARD_ALLOWED_IP_2=") else "HERMES_DASHBOARD_ALLOWED_IP_2="
                 for line in VALID_SETTINGS]
        self.assert_all_ok(self.check(lines))

    def test_allowlist_rejects_zero_duplicate_and_invalid(self):
        self.write_secrets()
        zero = [line for line in VALID_SETTINGS if not line.startswith("HERMES_DASHBOARD_ALLOWED_IP_")]
        cases = {
            "zero": zero,
            "duplicate": ["HERMES_DASHBOARD_ALLOWED_IP_4=100.64.0.11" if line.startswith("HERMES_DASHBOARD_ALLOWED_IP_4=") else line
                          for line in VALID_SETTINGS],
            "outside": ["HERMES_DASHBOARD_ALLOWED_IP_4=10.0.0.4" if line.startswith("HERMES_DASHBOARD_ALLOWED_IP_4=") else line
                        for line in VALID_SETTINGS],
            "cidr-outside": ["HERMES_DASHBOARD_ALLOWED_IP_3=10.0.0.0/8" if line.startswith("HERMES_DASHBOARD_ALLOWED_IP_3=") else line
                             for line in VALID_SETTINGS],
            "cidr-all": ["HERMES_DASHBOARD_ALLOWED_IP_3=0.0.0.0/0" if line.startswith("HERMES_DASHBOARD_ALLOWED_IP_3=") else line
                         for line in VALID_SETTINGS],
            "cidr-wider": ["HERMES_DASHBOARD_ALLOWED_IP_3=100.0.0.0/8" if line.startswith("HERMES_DASHBOARD_ALLOWED_IP_3=") else line
                           for line in VALID_SETTINGS],
            "cidr-host-bits": ["HERMES_DASHBOARD_ALLOWED_IP_3=100.64.0.1/16" if line.startswith("HERMES_DASHBOARD_ALLOWED_IP_3=") else line
                               for line in VALID_SETTINGS],
            "not-ip": ["HERMES_DASHBOARD_ALLOWED_IP_2=not-an-ip" if line.startswith("HERMES_DASHBOARD_ALLOWED_IP_2=") else line
                       for line in VALID_SETTINGS],
        }
        for name, lines in cases.items():
            with self.subTest(case=name):
                results = self.check(lines)
                self.assertIn("1–4 IP allowlist", self.reasons(results))

    def test_on_is_rejected_as_flag(self):
        self.write_secrets()
        lines = [line.replace("HERMES_DASHBOARD=1", "HERMES_DASHBOARD=on") for line in VALID_SETTINGS]
        results = self.check(lines)
        self.assertIn("HERMES_DASHBOARD", self.reasons(results))
        self.assertIn("on", self.reasons(results))

    def test_mixed_case_truthy_is_rejected(self):
        self.write_secrets()
        lines = [line.replace("HERMES_DASHBOARD=1", "HERMES_DASHBOARD=tRuE") for line in VALID_SETTINGS]
        results = self.check(lines)
        self.assertIn("HERMES_DASHBOARD", self.reasons(results))

    def test_profiles_split_on_comma_only(self):
        cases = {
            "video dashboard": {"video dashboard"},
            "dashboard, video": {"dashboard", "video"},
            " dashboard ": {"dashboard"},
            "video,dashboard": {"dashboard", "video"},
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(expected, dashboard_config.parse_profiles(raw))

    def test_missing_secret_file_fails(self):
        results = self.check()
        self.assertIn("dashboard.env", self.reasons(results))

    def test_secret_file_wrong_mode_fails(self):
        self.write_secrets(mode=0o644)
        results = self.check()
        self.assertIn("quyền 600", self.reasons(results))

    def test_secrets_directory_wrong_mode_fails(self):
        self.write_secrets()
        self.secrets.chmod(0o755)
        results = self.check()
        self.assertIn("quyền 700", self.reasons(results))

    def test_missing_credentials_fails_without_leaking_values(self):
        self.write_secrets([
            "HERMES_DASHBOARD_BASIC_AUTH_USERNAME=test-user",
            "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=not-a-real-password",
        ])
        results = self.check()
        reason = self.reasons(results)
        self.assertIn("HERMES_DASHBOARD_BASIC_AUTH_SECRET", reason)
        self.assertNotIn("not-a-real-password", reason)

    def test_password_hash_is_accepted(self):
        self.write_secrets([
            "HERMES_DASHBOARD_BASIC_AUTH_USERNAME=test-user",
            "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD_HASH=scrypt$fake$hash",
            "HERMES_DASHBOARD_BASIC_AUTH_SECRET=not-a-real-session-secret",
        ])
        results = self.check()
        self.assert_all_ok(results)

    def test_bitwarden_skips_file_checks(self):
        results = self.check(mode="bitwarden")
        self.assert_all_ok(results)
        self.assertIn("Bitwarden", results[-1][1])

    def test_runtime_values(self):
        self.write_settings(VALID_SETTINGS)
        values = dashboard_config.runtime_values(self.settings)
        self.assertEqual("1", values["enabled"])
        self.assertEqual("100.64.0.5", values["bind_ip"])
        self.assertEqual("file", values["mode"])

    def test_runtime_disabled_with_profile_only(self):
        self.write_settings(["HERMES_DASHBOARD=0", "COMPOSE_PROFILES=video"])
        values = dashboard_config.runtime_values(self.settings)
        self.assertEqual("0", values["enabled"])


if __name__ == "__main__":
    unittest.main()
