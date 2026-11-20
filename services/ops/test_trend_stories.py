"""Test tool tìm chuyện đang lên cho Hermes: cache, hạn mức ngày, làm sạch lỗi.

Không mạng: dây chuyền được thay bằng hàm giả trả ``StoryRun``; cache và hạn mức dùng
thư mục tạm. Lượt chạy thật dùng đúng ``source_stories`` như lệnh ``stories``.
"""
import json
import pathlib
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from content.factcheck import Fact  # noqa: E402
from content.pipeline import DEFAULT_CANDIDATES, Story, StoryRun  # noqa: E402
from content.sources import DEFAULT_RSS_CATALOG, Candidate  # noqa: E402
from content.trends import DEFAULT_TREND_NEWS_FEEDS  # noqa: E402
from trend_stories import (  # noqa: E402
    MAX_TOP,
    TrendStories,
    TrendStoriesError,
)

NOW = 1_760_000_000.0
HOUR = 3_600.0


def story(index, *, score=5, url=None):
    return Story(
        id=f"c{index}",
        candidate=Candidate(
            title=f"Chuyện {index}",
            summary="tóm tắt",
            url=url or f"https://news{index}.example/story",
            publisher="Báo Thử",
        ),
        score=score,
        story_score=4,
        hook_detail=f"Tình tiết {index}",
        reason=f"vì sao {index}",
        facts=(
            Fact(
                text=f"Tình tiết {index}",
                sources=("https://a.example/x", "https://b.example/y"),
            ),
        ),
    )


def run_of(count=2):
    return StoryRun(
        candidates_seen=count + 1,
        stories=tuple(story(index, score=6 - index) for index in range(1, count + 1)),
        warnings=("nguồn phụ lỗi",),
    )


class Client:
    requests_used = 0


class FakeClock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.clock = FakeClock()
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, **extra):
        return {
            "TREND_STORIES_CACHE_FILE": str(self.root / "cache.json"),
            "TREND_STORIES_STATE_DB": str(self.root / "state.db"),
            "REPORT_TIMEZONE": "Asia/Saigon",
            **extra,
        }

    def make(self, *, run=None, **extra):
        calls = self.calls

        def fake_pipeline(top, client, transport):
            calls.append(top)
            return (run or run_of)()

        return TrendStories(
            self.env(**extra),
            client=Client(),
            clock=self.clock,
            pipeline=fake_pipeline,
        )


class FindTrendingStoriesTest(Base):
    def test_returns_stories_from_a_fake_run(self):
        service = self.make()
        result = service.find_trending_stories(top=2)

        self.assertFalse(result["cached"])
        self.assertEqual(result["cache_age_seconds"], 0)
        self.assertEqual(result["candidates_seen"], 3)
        self.assertEqual(result["warnings"], ["nguồn phụ lỗi"])
        self.assertEqual([item["rank"] for item in result["stories"]], [1, 2])
        self.assertEqual(result["stories"][0]["title"], "Chuyện 1")
        self.assertEqual(result["stories"][0]["score"], 5)
        self.assertEqual(result["stories"][0]["why"], "vì sao 1")
        self.assertEqual(result["stories"][0]["story_score"], 4)
        self.assertEqual(result["stories"][0]["hook_detail"], "Tình tiết 1")
        self.assertEqual(
            result["stories"][0]["facts"][0]["sources"],
            ["https://a.example/x", "https://b.example/y"],
        )
        self.assertEqual(result["focus"], "mixed")
        self.assertEqual(result["source_groups"], {"other": 2})
        self.assertTrue(result["generated_at"].endswith("+00:00"))

    def test_default_focus_is_mixed_and_hot_needs_an_explicit_request(self):
        service = self.make(TREND_STORIES_CACHE_MINUTES="0")

        default = service.find_trending_stories(top=1)
        hot = service.find_trending_stories(top=1, focus="hot")

        self.assertEqual(default["focus"], "mixed")
        self.assertEqual(hot["focus"], "hot")
        self.assertEqual(len(self.calls), 2)

    def test_cache_hit_within_ttl_does_not_run_the_pipeline(self):
        service = self.make()
        first = service.find_trending_stories(top=2)
        self.clock.advance(HOUR)
        second = service.find_trending_stories(top=2)

        self.assertEqual(len(self.calls), 1)
        self.assertTrue(second["cached"])
        self.assertEqual(second["cache_age_seconds"], int(HOUR))
        self.assertEqual(second["generated_at"], first["generated_at"])
        self.assertEqual(second["stories"], first["stories"])

    def test_cache_expiry_reruns_the_pipeline(self):
        service = self.make()
        service.find_trending_stories(top=2)
        self.clock.advance(121 * 60)
        second = service.find_trending_stories(top=2)

        self.assertEqual(len(self.calls), 2)
        self.assertFalse(second["cached"])

    def test_daily_cap_stops_before_the_pipeline_runs(self):
        service = self.make(TREND_STORIES_CACHE_MINUTES="0", TREND_STORIES_DAILY_LIMIT="1")
        service.find_trending_stories(top=1)
        with self.assertRaises(TrendStoriesError) as caught:
            service.find_trending_stories(top=1)

        self.assertEqual(len(self.calls), 1)
        self.assertEqual(caught.exception.stage, "quota")
        self.assertIn("hết lượt", str(caught.exception))
        self.assertIn("1", caught.exception.detail)

    def test_top_is_clamped_to_one_through_ten(self):
        service = self.make(TREND_STORIES_CACHE_MINUTES="0")
        for value, expected in ((99, MAX_TOP), (0, 1), (-4, 1), (3, 3)):
            with self.subTest(top=value):
                result = service.find_trending_stories(top=value)
                self.assertEqual(self.calls[-1], expected)
                self.assertEqual(result["top"], expected)

    def test_non_integer_top_is_rejected_without_running(self):
        service = self.make()
        for value in ("5", True, None, 2.5):
            with self.subTest(top=value):
                with self.assertRaises(TrendStoriesError) as caught:
                    service.find_trending_stories(top=value)
                self.assertEqual(caught.exception.stage, "request")
        self.assertEqual(self.calls, [])

    def test_default_pipeline_uses_the_stories_command_path(self):
        captured = {}

        transport = object()

        def fake_source(transport_arg, client_arg, **kwargs):
            captured.update(transport=transport_arg, client=client_arg, **kwargs)
            return run_of(1)

        service = TrendStories(
            self.env(
                STORY_TREND_ENABLED="0",
                STORY_FEED_BUDGET_SECONDS="12.5",
                STORY_GDELT_ENABLED="0",
            ),
            transport=transport,
            client=Client(),
            clock=self.clock,
        )
        with mock.patch("trend_stories.source_stories", side_effect=fake_source):
            result = service.find_trending_stories(top=3, focus="mixed")

        self.assertIs(captured["transport"], transport)
        self.assertIs(captured["client"], service.client)
        self.assertEqual(captured["limit"], DEFAULT_CANDIDATES)
        self.assertEqual(captured["top"], 3)
        self.assertEqual(captured["feed_budget_seconds"], 12.5)
        self.assertFalse(captured["gdelt_enabled"])
        self.assertFalse(captured["trend_config"].enabled)
        self.assertIsNone(captured["rss_feeds"])
        self.assertTrue(captured["include_wikipedia"])
        self.assertEqual(result["top"], 3)
        self.assertEqual(result["focus"], "mixed")

    def test_run_past_the_deadline_returns_timeout_without_cache(self):
        def slow(top, client, transport):
            self.clock.advance(601)
            return run_of(1)

        service = TrendStories(
            self.env(TREND_STORIES_RUN_TIMEOUT_SECONDS="600"),
            client=Client(),
            clock=self.clock,
            pipeline=slow,
        )
        with self.assertRaises(TrendStoriesError) as caught:
            service.find_trending_stories(top=1)

        self.assertEqual(caught.exception.stage, "timeout")
        self.assertIn("600", caught.exception.detail)
        self.assertFalse((self.root / "cache.json").exists())

        self.calls = []

        def ok(top, client, transport):
            self.calls.append(top)
            return run_of(1)

        service.pipeline = ok
        result = service.find_trending_stories(top=1)
        self.assertEqual(result["top"], 1)
        self.assertEqual(len(self.calls), 1)

    def test_concurrent_call_gets_busy_while_a_run_holds_the_lock(self):
        started, release = threading.Event(), threading.Event()

        def slow(top, client, transport):
            started.set()
            release.wait(5)
            return run_of(1)

        service = TrendStories(
            self.env(), client=Client(), clock=self.clock, pipeline=slow
        )
        thread = threading.Thread(target=service.find_trending_stories, kwargs={"top": 1})
        thread.start()
        try:
            self.assertTrue(started.wait(5))
            with self.assertRaises(TrendStoriesError) as caught:
                service.find_trending_stories(top=1)
            self.assertEqual(caught.exception.stage, "busy")
        finally:
            release.set()
            thread.join(5)

    def test_invalid_daily_limit_is_a_config_error(self):
        service = self.make(TREND_STORIES_DAILY_LIMIT="six")
        with self.assertRaises(TrendStoriesError) as caught:
            service.find_trending_stories(top=1)

        self.assertEqual(caught.exception.stage, "config")
        self.assertEqual(self.calls, [])

    def test_database_failure_is_storage_not_quota(self):
        (self.root / "state.db").mkdir()
        service = self.make()
        with self.assertRaises(TrendStoriesError) as caught:
            service.find_trending_stories(top=1)

        self.assertEqual(caught.exception.stage, "storage")
        self.assertNotIn("hết lượt", str(caught.exception).casefold())
        self.assertEqual(self.calls, [])

    def test_invalid_run_timeout_is_a_config_error(self):
        service = self.make(TREND_STORIES_RUN_TIMEOUT_SECONDS="0")
        with self.assertRaises(TrendStoriesError) as caught:
            service.find_trending_stories(top=1)

        self.assertEqual(caught.exception.stage, "config")
        self.assertEqual(self.calls, [])

    def test_pipeline_error_keeps_no_exception_text_or_key(self):
        def boom():
            raise RuntimeError("OPENROUTER_API_KEY=sk-or-v1-secret-value")

        service = self.make(run=boom)
        with self.assertRaises(TrendStoriesError) as caught:
            service.find_trending_stories(top=2)

        error = caught.exception
        self.assertEqual(error.stage, "pipeline")
        self.assertNotIn("sk-or-v1-secret-value", str(error))
        self.assertNotIn("OPENROUTER_API_KEY", str(error))
        self.assertNotIn("sk-or-v1-secret-value", error.detail or "")

    def test_quota_is_refunded_when_the_pipeline_fails_before_any_request(self):
        def boom():
            raise RuntimeError("hỏng trước khi gọi model")

        service = TrendStories(
            self.env(TREND_STORIES_CACHE_MINUTES="0", TREND_STORIES_DAILY_LIMIT="1"),
            client=Client(),
            clock=self.clock,
            pipeline=lambda top, client, transport: boom(),
        )
        with self.assertRaises(TrendStoriesError):
            service.find_trending_stories(top=1)

        self.calls = []

        def ok(top, client, transport):
            self.calls.append(top)
            return run_of(1)

        service.pipeline = ok
        result = service.find_trending_stories(top=1)
        self.assertEqual(result["top"], 1)
        self.assertEqual(len(self.calls), 1)


class FocusTest(Base):
    def run_default_pipeline(self, *, focus="hot", **extra):
        captured = {}

        def fake_source(transport_arg, client_arg, **kwargs):
            captured.update(kwargs)
            return run_of(1)

        service = TrendStories(
            self.env(**extra),
            transport=object(),
            client=Client(),
            clock=self.clock,
        )
        with mock.patch("trend_stories.source_stories", side_effect=fake_source):
            result = service.find_trending_stories(top=2, focus=focus)
        return captured, result

    def test_hot_focus_uses_world_and_vietnam_feeds_without_wikipedia(self):
        captured, result = self.run_default_pipeline(focus="hot")

        expected = [
            url
            for group, url in DEFAULT_RSS_CATALOG
            if group in {"world", "vietnam"}
            and "khoa-hoc" not in url
            and "science" not in url
        ]
        self.assertEqual(captured["rss_feeds"], expected)
        self.assertFalse(captured["include_wikipedia"])
        self.assertFalse(captured["trend_config"].wikipedia)
        self.assertEqual(
            captured["trend_config"].news_feeds,
            ("https://vnexpress.net/rss/chuyen-la.rss",),
        )
        self.assertEqual(result["focus"], "hot")
        for group, url in DEFAULT_RSS_CATALOG:
            if group in {"science", "culture"}:
                self.assertNotIn(url, captured["rss_feeds"])
        self.assertNotIn(
            "https://vnexpress.net/rss/khoa-hoc-cong-nghe.rss",
            captured["rss_feeds"],
        )

    def test_hot_excludes_science_and_tech_feeds_in_world_or_vietnam_groups(self):
        catalog = (
            ("world", "https://news.example/rss/world.rss"),
            ("world", "https://news.example/rss/technology.rss"),
            ("vietnam", "https://vnexpress.net/rss/khoa-hoc-cong-nghe.rss"),
            ("vietnam", "https://vnexpress.net/rss/the-gioi.rss"),
        )
        with mock.patch("trend_stories.DEFAULT_RSS_CATALOG", catalog):
            captured, _ = self.run_default_pipeline(focus="hot")

        self.assertEqual(
            captured["rss_feeds"],
            [
                "https://news.example/rss/world.rss",
                "https://vnexpress.net/rss/the-gioi.rss",
            ],
        )

    def test_hot_filters_operator_trend_news_feeds(self):
        captured, _ = self.run_default_pipeline(
            focus="hot",
            STORY_TREND_NEWS_FEEDS="https://feeds.bbci.co.uk/news/world/rss.xml,"
                                   "https://www.theguardian.com/science/rss",
        )

        self.assertEqual(
            captured["trend_config"].news_feeds,
            ("https://feeds.bbci.co.uk/news/world/rss.xml",),
        )

    def test_hot_focus_honours_operator_feeds(self):
        captured, _ = self.run_default_pipeline(
            focus="hot",
            STORY_RSS_FEEDS="https://feeds.bbci.co.uk/news/world/rss.xml,"
                            "https://vnexpress.net/rss/the-gioi.rss",
        )

        self.assertEqual(
            captured["rss_feeds"],
            [
                "https://feeds.bbci.co.uk/news/world/rss.xml",
                "https://vnexpress.net/rss/the-gioi.rss",
            ],
        )
        self.assertFalse(captured["include_wikipedia"])

    def test_mixed_focus_keeps_the_full_catalog_and_wikipedia(self):
        captured, result = self.run_default_pipeline(
            focus="mixed", STORY_TREND_WEIGHT="0.45"
        )

        self.assertIsNone(captured["rss_feeds"])
        self.assertTrue(captured["include_wikipedia"])
        self.assertTrue(captured["trend_config"].wikipedia)
        self.assertEqual(
            captured["trend_config"].news_feeds, DEFAULT_TREND_NEWS_FEEDS
        )
        self.assertEqual(captured["trend_config"].weight, 0.45)
        self.assertEqual(result["focus"], "mixed")

    def test_hot_trend_weight_defaults_to_point_six(self):
        captured, _ = self.run_default_pipeline(focus="hot")

        self.assertEqual(captured["trend_config"].weight, 0.6)

    def test_hot_trend_weight_is_clamped_to_zero_and_one(self):
        for raw, expected in (("5", 1.0), ("-3", 0.0), ("0.9", 0.9)):
            with self.subTest(raw=raw):
                captured, _ = self.run_default_pipeline(
                    focus="hot",
                    TREND_STORIES_CACHE_MINUTES="0",
                    TREND_STORIES_HOT_TREND_WEIGHT=raw,
                )
                self.assertEqual(captured["trend_config"].weight, expected)

    def test_invalid_hot_trend_weight_is_a_config_error(self):
        service = TrendStories(
            self.env(TREND_STORIES_HOT_TREND_WEIGHT="heavy"),
            client=Client(),
            clock=self.clock,
            pipeline=lambda top, client, transport: self.calls.append(top) or run_of(1),
        )
        with self.assertRaises(TrendStoriesError) as caught:
            service.find_trending_stories(top=1, focus="hot")

        self.assertEqual(caught.exception.stage, "config")
        self.assertIn("TREND_STORIES_HOT_TREND_WEIGHT", caught.exception.detail)
        self.assertEqual(self.calls, [])

    def test_hot_drops_wikipedia_and_science_stories_but_mixed_keeps_them(self):
        stories = (
            story(1, url="https://en.wikipedia.org/wiki/Most_viewed"),
            story(2, url="https://www.theguardian.com/science/2026/nov/20/x"),
            story(3, url="https://www.bbc.com/news/science-environment-123"),
            story(4, url="https://www.aljazeera.com/news/2026/11/20/x"),
            story(5, url="https://vnexpress.net/khoa-hoc-cong-nghe/x.html"),
            story(6, url="https://vnexpress.net/the-gioi/x.html"),
        )
        run = StoryRun(candidates_seen=6, stories=stories, warnings=())
        service = self.make(run=lambda: run)

        hot = service.find_trending_stories(top=6, focus="hot")

        self.assertEqual(
            [item["title"] for item in hot["stories"]],
            ["Chuyện 4", "Chuyện 6"],
        )
        mixed = service.find_trending_stories(top=6, focus="mixed")
        self.assertEqual(len(mixed["stories"]), 6)

    def test_cache_is_separated_by_focus(self):
        service = self.make()

        first = service.find_trending_stories(top=1, focus="hot")
        mixed = service.find_trending_stories(top=1, focus="mixed")
        again_hot = service.find_trending_stories(top=1, focus="hot")
        again_mixed = service.find_trending_stories(top=1, focus="mixed")

        self.assertEqual(len(self.calls), 2)
        self.assertEqual(first["focus"], "hot")
        self.assertEqual(mixed["focus"], "mixed")
        self.assertTrue(again_hot["cached"])
        self.assertTrue(again_mixed["cached"])
        self.assertEqual(again_hot["generated_at"], first["generated_at"])
        self.assertEqual(again_mixed["generated_at"], mixed["generated_at"])

    def test_daily_cap_is_shared_by_focus(self):
        service = self.make(
            TREND_STORIES_CACHE_MINUTES="0", TREND_STORIES_DAILY_LIMIT="1"
        )
        service.find_trending_stories(top=1, focus="hot")
        with self.assertRaises(TrendStoriesError) as caught:
            service.find_trending_stories(top=1, focus="mixed")

        self.assertEqual(caught.exception.stage, "quota")
        self.assertEqual(len(self.calls), 1)

    def test_invalid_focus_is_a_request_error(self):
        for value in ("hot-news", "", 5, None):
            with self.subTest(focus=value):
                service = self.make()
                with self.assertRaises(TrendStoriesError) as caught:
                    service.find_trending_stories(top=1, focus=value)
                self.assertEqual(caught.exception.stage, "request")
                self.assertIn("focus", str(caught.exception))
        self.assertEqual(self.calls, [])

    def test_source_group_counts_are_returned(self):
        stories = (
            story(1, url="https://www.aljazeera.com/news/2026/11/20/x"),
            story(2, url="https://www.theguardian.com/world/2026/nov/20/x"),
            story(3, url="https://vnexpress.net/the-gioi/x.html"),
            story(4, url="https://en.wikipedia.org/wiki/X"),
            story(5, url="https://www.nasa.gov/news-release/x/"),
            story(6, url="https://example.org/story"),
            story(7, url="https://www.bbc.com/news/world-123"),
        )
        run = StoryRun(candidates_seen=7, stories=stories, warnings=())
        service = self.make(run=lambda: run)

        result = service.find_trending_stories(top=7, focus="mixed")

        self.assertEqual(
            result["source_groups"],
            {
                "world": 2,
                "mixed-host": 1,
                "vietnam": 1,
                "wikipedia": 1,
                "science": 1,
                "other": 1,
            },
        )

    def test_old_flat_cache_is_migrated_to_the_mixed_focus(self):
        legacy = {
            "saved_at": NOW - 60,
            "generated_at": "2026-11-20T00:00:00+00:00",
            "candidates_seen": 1,
            "stories": [
                {
                    "rank": 1,
                    "title": "Chuyện cũ",
                    "url": "https://vnexpress.net/the-gioi/x.html",
                    "facts": [],
                }
            ],
            "warnings": [],
        }
        (self.root / "cache.json").write_text(
            json.dumps(legacy, ensure_ascii=False), encoding="utf-8"
        )
        service = self.make()

        hot = service.find_trending_stories(top=1, focus="hot")
        mixed = service.find_trending_stories(top=1, focus="mixed")

        self.assertFalse(hot["cached"])
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(mixed["cached"])
        self.assertEqual(mixed["stories"][0]["title"], "Chuyện cũ")
        payload = json.loads((self.root / "cache.json").read_text(encoding="utf-8"))
        self.assertIn("hot", payload["focuses"])
        self.assertIn("mixed", payload["focuses"])

    def test_cached_story_without_hook_is_normalised_from_sourced_fact(self):
        entry = {
            "saved_at": NOW - 60,
            "generated_at": "2026-11-20T00:00:00+00:00",
            "candidates_seen": 1,
            "stories": [
                {
                    "rank": 1,
                    "title": "Chuyện cũ",
                    "url": "https://vnexpress.net/the-gioi/x.html",
                    "facts": [
                        {"text": "một nguồn", "sources": ["https://a.example/x"]},
                        {
                            "text": "chi tiết lạ",
                            "sources": ["https://a.example/x", "https://b.example/y"],
                        },
                    ],
                }
            ],
            "warnings": [],
        }
        (self.root / "cache.json").write_text(
            json.dumps({"focuses": {"mixed": entry}}, ensure_ascii=False),
            encoding="utf-8",
        )
        service = self.make()

        result = service.find_trending_stories(top=1)

        self.assertTrue(result["cached"])
        self.assertEqual(result["stories"][0]["hook_detail"], "chi tiết lạ")
        self.assertEqual(result["stories"][0]["story_score"], 0)
        self.assertEqual(self.calls, [])

    def test_cached_hook_requires_two_distinct_domains(self):
        entry = {
            "saved_at": NOW - 60,
            "generated_at": "2026-11-20T00:00:00+00:00",
            "candidates_seen": 1,
            "stories": [
                {
                    "rank": 1,
                    "title": "Chuyện cũ",
                    "url": "https://vnexpress.net/the-gioi/x.html",
                    "facts": [
                        {
                            "text": "ba nguồn cùng tên miền",
                            "sources": [
                                "https://a.example/x",
                                "https://www.a.example/y",
                                "https://news.a.example/z",
                            ],
                        },
                        {"text": "chỉ một nguồn", "sources": ["https://c.example/x"]},
                    ],
                }
            ],
            "warnings": [],
        }
        (self.root / "cache.json").write_text(
            json.dumps({"focuses": {"mixed": entry}}, ensure_ascii=False),
            encoding="utf-8",
        )
        service = self.make()

        result = service.find_trending_stories(top=1)

        self.assertTrue(result["cached"])
        self.assertEqual(result["stories"][0]["hook_detail"], "")
        self.assertEqual(self.calls, [])

    def test_cached_hot_entry_still_drops_wikipedia_and_science(self):
        entry = {
            "saved_at": NOW - 60,
            "generated_at": "2026-11-20T00:00:00+00:00",
            "candidates_seen": 3,
            "stories": [
                {
                    "rank": 1,
                    "title": "Wiki",
                    "url": "https://en.wikipedia.org/wiki/X",
                    "facts": [],
                },
                {
                    "rank": 2,
                    "title": "Science",
                    "url": "https://www.theguardian.com/science/x",
                    "facts": [],
                },
                {
                    "rank": 3,
                    "title": "News",
                    "url": "https://vnexpress.net/the-gioi/x.html",
                    "facts": [],
                },
            ],
            "warnings": [],
        }
        (self.root / "cache.json").write_text(
            json.dumps({"focuses": {"hot": entry}}, ensure_ascii=False),
            encoding="utf-8",
        )
        service = self.make()

        result = service.find_trending_stories(top=3, focus="hot")

        self.assertTrue(result["cached"])
        self.assertEqual([item["title"] for item in result["stories"]], ["News"])
        self.assertEqual(result["source_groups"], {"vietnam": 1})
        self.assertEqual(self.calls, [])

    def test_cached_result_keeps_focus_and_group_counts(self):
        service = self.make()
        service.find_trending_stories(top=2)

        cached = service.find_trending_stories(top=1)

        self.assertTrue(cached["cached"])
        self.assertEqual(cached["focus"], "mixed")
        self.assertEqual(cached["source_groups"], {"other": 1})


if __name__ == "__main__":
    unittest.main()
