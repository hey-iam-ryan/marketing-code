"""Test cấu hình Planner: mặc định, biến môi trường và Bible tối thiểu."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.domains import source_host  # noqa: E402
from content.sources import DEFAULT_RSS_FEEDS  # noqa: E402
from planner.labels import DEFAULT_CONTENT_REPO  # noqa: E402
from planner.settings import (  # noqa: E402
    BibleFrame,
    BibleProfile,
    DEFAULT_BIBLE,
    DEFAULT_BIBLE_PATH,
    DEFAULT_SLOTS,
    MAX_SLOTS,
    PlannerSettings,
    load_bible_profile,
    planner_settings_from_env,
    token_from_env,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
BIBLE_PATH = REPO_ROOT / "templates" / "channel-bible.vn.md"
NOT_A_BIBLE_PATH = REPO_ROOT / "README.md"


class PlannerSettingsTest(unittest.TestCase):
    def test_defaults_are_dry_run_friendly(self):
        settings = planner_settings_from_env({})
        self.assertEqual(settings.slots, DEFAULT_SLOTS)
        self.assertEqual(settings.timezone, "Asia/Saigon")
        self.assertEqual(settings.repo, DEFAULT_CONTENT_REPO)
        self.assertEqual(settings.slot_budget_usd, 0.0)
        self.assertIsNone(settings.rss_feeds)
        self.assertIn("wikipedia.org", settings.allowed_domains)
        self.assertTrue({source_host(feed) for feed in DEFAULT_RSS_FEEDS} <= set(settings.allowed_domains))

    def test_env_overrides(self):
        settings = planner_settings_from_env(
            {
                "PLANNER_SLOTS": "5",
                "PLANNER_TIMEZONE": "UTC",
                "PLANNER_REPO": "owner/marketing-code",
                "PLANNER_SLOT_BUDGET_USD": "0.25",
                "PLANNER_RSS_FEEDS": "https://a.example/rss, https://b.example/rss",
                "PLANNER_ALLOWED_DOMAINS": "a.example,b.example",
            }
        )
        self.assertEqual(settings.slots, 5)
        self.assertEqual(settings.timezone, "UTC")
        self.assertEqual(settings.repo, "owner/marketing-code")
        self.assertEqual(settings.slot_budget_usd, 0.25)
        self.assertEqual(
            settings.rss_feeds,
            ("https://a.example/rss", "https://b.example/rss"),
        )
        self.assertEqual(settings.allowed_domains, ("a.example", "b.example"))

    def test_report_timezone_is_a_fallback(self):
        settings = planner_settings_from_env({"REPORT_TIMEZONE": "Asia/Tokyo"})
        self.assertEqual(settings.timezone, "Asia/Tokyo")

    def test_slots_must_be_between_one_and_max(self):
        with self.assertRaises(ValueError):
            PlannerSettings(slots=0)
        with self.assertRaises(ValueError):
            PlannerSettings(slots=MAX_SLOTS + 1)
        with self.assertRaises(ValueError):
            planner_settings_from_env({"PLANNER_SLOTS": "ba"})

    def test_negative_budget_is_rejected(self):
        with self.assertRaises(ValueError):
            PlannerSettings(slot_budget_usd=-0.01)

    def test_invalid_repo_is_rejected(self):
        with self.assertRaises(ValueError):
            PlannerSettings(repo="khong-co-dau-gach")

    def test_invalid_timezone_is_rejected(self):
        with self.assertRaises(ValueError):
            planner_settings_from_env({"PLANNER_TIMEZONE": "Sai/Mui"})

    def test_token_is_read_by_name_and_never_stored(self):
        env = {"PLANNER_GITHUB_TOKEN": "secret-value-for-test"}
        self.assertEqual(token_from_env(env), "secret-value-for-test")
        settings = planner_settings_from_env(env)
        self.assertNotIn("secret-value-for-test", repr(settings))
        self.assertEqual(token_from_env({}), "")


class BibleTest(unittest.TestCase):
    def test_default_bible_has_five_frames_and_friday_segment(self):
        self.assertEqual(len(DEFAULT_BIBLE.frames), 5)
        self.assertIsNotNone(DEFAULT_BIBLE.recurring)
        self.assertEqual(DEFAULT_BIBLE.recurring.name, "Tội phạm ngớ ngẩn nhất tuần")
        self.assertIn(DEFAULT_BIBLE.recurring.frame, DEFAULT_BIBLE.frame_codes)

    def test_default_source_path_is_the_single_bible_file(self):
        self.assertEqual(DEFAULT_BIBLE.source_path, DEFAULT_BIBLE_PATH)
        self.assertEqual(DEFAULT_BIBLE_PATH, "templates/channel-bible.vn.md")

    def test_bible_requires_at_least_three_frames(self):
        with self.assertRaises(ValueError):
            BibleProfile(
                version="test",
                frames=(
                    BibleFrame(code="a", label="A", keywords=("a",)),
                    BibleFrame(code="b", label="B", keywords=("b",)),
                ),
            )

    def test_frame_code_must_be_safe_ascii_slug(self):
        with self.assertRaises(ValueError):
            BibleFrame(code="@claude", label="X", keywords=("x",))
        with self.assertRaises(ValueError):
            BibleFrame(code="khung 0", label="X", keywords=("x",))

    def test_duplicate_frame_codes_are_rejected(self):
        with self.assertRaises(ValueError):
            BibleProfile(
                version="test",
                frames=(
                    BibleFrame(code="a", label="A", keywords=("a",)),
                    BibleFrame(code="a", label="B", keywords=("b",)),
                    BibleFrame(code="c", label="C", keywords=("c",)),
                ),
            )

    def test_match_prefers_the_frame_with_most_keywords(self):
        frame, hits = DEFAULT_BIBLE.match("Một vụ lừa đảo và gian lận")
        self.assertEqual(frame, "cu-lua")
        self.assertGreaterEqual(len(hits), 2)


class BibleFileTest(unittest.TestCase):
    def test_load_bible_profile_reads_version_frames_and_segment(self):
        bible = load_bible_profile(BIBLE_PATH)
        self.assertEqual(bible.version, "1.4")
        self.assertEqual(
            bible.frame_codes,
            ("chuyen-la", "cu-lua", "doi-doi", "cai-ket-bat-ngo", "su-that-dang-sau"),
        )
        self.assertIsNotNone(bible.recurring)
        self.assertEqual(bible.recurring.name, "Tội phạm ngớ ngẩn nhất tuần")
        self.assertEqual(bible.recurring.weekday, 4)
        self.assertEqual(bible.recurring.frame, "cu-lua")
        self.assertTrue(all(frame.keywords for frame in bible.frames))

    def test_default_settings_read_the_bible_file(self):
        settings = planner_settings_from_env({})
        self.assertEqual(settings.bible.version, "1.4")
        self.assertEqual(settings.bible.source_path, "templates/channel-bible.vn.md")

    def test_missing_bible_falls_back_with_one_warning_naming_only_the_file(self):
        missing = str(BIBLE_PATH.parent / "khong-co" / BIBLE_PATH.name)
        with self.assertLogs("planner.settings", level="WARNING") as captured:
            settings = planner_settings_from_env({}, bible_path=missing)
        self.assertEqual(settings.bible.version, DEFAULT_BIBLE.version)
        self.assertEqual(settings.bible.frame_codes, DEFAULT_BIBLE.frame_codes)
        self.assertEqual(len(captured.records), 1)
        message = captured.output[0]
        self.assertIn(BIBLE_PATH.name, message)
        self.assertNotIn("khong-co", message)

    def test_unparseable_bible_falls_back_with_one_warning(self):
        with self.assertLogs("planner.settings", level="WARNING") as captured:
            settings = planner_settings_from_env({}, bible_path=NOT_A_BIBLE_PATH)
        self.assertEqual(settings.bible.version, DEFAULT_BIBLE.version)
        self.assertEqual(len(captured.records), 1)
        self.assertIn(NOT_A_BIBLE_PATH.name, captured.output[0])
        self.assertNotIn(str(NOT_A_BIBLE_PATH), captured.output[0])


if __name__ == "__main__":
    unittest.main()
