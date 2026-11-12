"""Kiểm thử cấu hình Analyst: tắt mặc định, đọc đúng tên biến, không chứa token."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from analyst.settings import (  # noqa: E402
    AnalystSettings,
    access_token_from_env,
    analyst_settings_from_env,
    cli_settings_from_env,
    parse_queues,
)

TOKEN = "ya29.this-value-must-never-be-logged"


class SettingsTest(unittest.TestCase):
    def test_disabled_by_default(self):
        self.assertIsNone(analyst_settings_from_env({}))
        for value in ("0", "false", "no", "off", ""):
            with self.subTest(value=value):
                self.assertIsNone(
                    analyst_settings_from_env({"ANALYST_ENABLED": value})
                )

    def test_enabled_with_defaults(self):
        settings = analyst_settings_from_env({"ANALYST_ENABLED": "1"})
        self.assertIsNotNone(settings)
        assert settings is not None
        self.assertEqual(settings.db_path, "/data/analyst.db")
        self.assertEqual(settings.queues, {"ops": "/data/ops.db"})
        self.assertEqual(settings.proposals_dir, "/data/analyst-proposals")
        self.assertEqual(settings.timezone, "Asia/Saigon")

    def test_queue_fallback_and_overrides(self):
        settings = analyst_settings_from_env(
            {
                "ANALYST_ENABLED": "true",
                "OPS_REPORT_QUEUES": "youtube=/data/yt.db",
                "REPORT_TIMEZONE": "UTC",
            }
        )
        assert settings is not None
        self.assertEqual(settings.queues, {"youtube": "/data/yt.db"})
        self.assertEqual(settings.timezone, "UTC")

        explicit = analyst_settings_from_env(
            {
                "ANALYST_ENABLED": "yes",
                "OPS_REPORT_QUEUES": "youtube=/data/yt.db",
                "ANALYST_QUEUES": "telegram=/data/tg.db,youtube=/data/yt.db",
                "ANALYST_DB": "analyst.db",
                "ANALYST_PROPOSALS_DIR": "proposals",
            }
        )
        assert explicit is not None
        self.assertEqual(
            explicit.queues,
            {"telegram": "/data/tg.db", "youtube": "/data/yt.db"},
        )
        self.assertEqual(explicit.proposals_dir, "proposals")

    def test_invalid_configuration_is_rejected(self):
        for overrides in (
            {"ANALYST_ENABLED": "1", "ANALYST_QUEUES": "no-separator"},
            {"ANALYST_ENABLED": "1", "ANALYST_QUEUES": "a=/x,a=/y"},
            {"ANALYST_ENABLED": "1", "REPORT_TIMEZONE": "Not/AZone"},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    analyst_settings_from_env(overrides)

    def test_cli_settings_work_without_enabled_flag(self):
        settings = cli_settings_from_env({})
        self.assertEqual(settings.db_path, "/data/analyst.db")

    def test_settings_repr_does_not_contain_token(self):
        settings = analyst_settings_from_env(
            {
                "ANALYST_ENABLED": "1",
                "YOUTUBE_ANALYST_ACCESS_TOKEN": TOKEN,
            }
        )
        self.assertNotIn(TOKEN, repr(settings))
        self.assertIsInstance(settings, AnalystSettings)

    def test_access_token_is_read_by_name_only(self):
        self.assertEqual(access_token_from_env({}), "")
        self.assertEqual(
            access_token_from_env({"YOUTUBE_ANALYST_ACCESS_TOKEN": f"  {TOKEN}  "}),
            TOKEN,
        )
        self.assertNotIn(
            TOKEN,
            repr(
                analyst_settings_from_env(
                    {"ANALYST_ENABLED": "1", "YOUTUBE_ANALYST_ACCESS_TOKEN": TOKEN}
                )
            ),
        )

    def test_parse_queues(self):
        self.assertEqual(parse_queues("a=/x"), {"a": "/x"})
        with self.assertRaises(ValueError):
            parse_queues("")
        with self.assertRaises(ValueError):
            parse_queues("a=/x,a=/y")


if __name__ == "__main__":
    unittest.main()
