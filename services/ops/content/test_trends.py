"""Test nguồn xu hướng: YouTube, Google Trends, Reddit, báo lạ/khoa học và cách gộp điểm."""
import io
import json
import pathlib
from contextlib import redirect_stdout
import sys
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content import http as http_module  # noqa: E402
from content.http import USER_AGENT  # noqa: E402
from content.sources import Candidate, SourceError  # noqa: E402
from content.test_support import FakeTransport  # noqa: E402
from content import trends as trends_module  # noqa: E402
from content.trends import (  # noqa: E402
    TrendConfig,
    TrendFetchResult,
    build_trend_report,
    fetch_google_trends,
    fetch_reddit_trends,
    fetch_wikipedia_trends,
    fetch_trend_candidates,
    fetch_trend_news,
    fetch_youtube_trends,
    merge_candidates,
    merge_into_groups,
)

YOUTUBE_URL = "https://www.googleapis.com/youtube/v3/videos"
TOKEN_URL = "https://oauth2.googleapis.com/token"
TRENDS_URL = "https://trends.google.com/trending/rss"
REDDIT_URL = "https://www.reddit.com/r/todayilearned/top.json"
FEED_URL = "https://news.example.org/rss"
STATIC_TOKEN = {"YOUTUBE_ANALYST_ACCESS_TOKEN": "static-token-not-real"}

YOUTUBE_PAYLOAD = {
    "items": [
        {
            "id": "vid-one",
            "snippet": {
                "title": "Trend one",
                "description": "First description",
                "channelTitle": "Channel One",
            },
        },
        {
            "id": "vid-two",
            "snippet": {
                "title": "Trend two",
                "description": "Second description",
                "channelTitle": "Channel Two",
            },
        },
    ]
}

TRENDS_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:ht="https://trends.google.com/trending/rss">
  <channel>
    <title>Google Trends</title>
    <item>
      <title>Topic One</title>
      <ht:approx_traffic>20,000+</ht:approx_traffic>
      <description>Mô tả chủ đề một</description>
      <ht:news_item>
        <ht:news_item_title>News A</ht:news_item_title>
        <ht:news_item_url>https://newsone.example/a</ht:news_item_url>
        <ht:news_item_source>News One</ht:news_item_source>
      </ht:news_item>
      <ht:news_item>
        <ht:news_item_title>News B</ht:news_item_title>
        <ht:news_item_url>https://newstwo.example/b</ht:news_item_url>
      </ht:news_item>
    </item>
    <item>
      <title>Topic Two</title>
      <description>Mô tả chủ đề hai</description>
    </item>
  </channel>
</rss>
"""

REDDIT_PAYLOAD = {
    "data": {
        "children": [
            {
                "data": {
                    "title": "Odd story one",
                    "url_overridden_by_dest": "https://newsone.example/odd",
                    "permalink": "/r/todayilearned/comments/1/odd/",
                    "selftext": "",
                    "subreddit": "todayilearned",
                    "over_18": False,
                }
            },
            {
                "data": {
                    "title": "Odd story two",
                    "url": "https://www.youtube.com/watch?v=abc",
                    "permalink": "/r/todayilearned/comments/2/odd/",
                    "selftext": "Tự kể",
                    "subreddit": "todayilearned",
                    "over_18": False,
                }
            },
            {
                "data": {
                    "title": "Adult story",
                    "url": "https://adult.example/x",
                    "permalink": "/r/todayilearned/comments/3/odd/",
                    "selftext": "",
                    "subreddit": "todayilearned",
                    "over_18": True,
                }
            },
        ]
    }
}

FEED_RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Tin Lạ</title>
<item><title>Chuyện lạ một</title><link>https://newsone.example/la-mot</link><description>Mô tả</description></item>
<item><title>Chuyện lạ hai</title><link>https://newstwo.example/la-hai</link><description>Mô tả</description></item>
</channel></rss>
"""


class YoutubeTrendTest(unittest.TestCase):
    def test_most_popular_per_region_uses_static_token_and_rank_score(self):
        transport = FakeTransport().add(YOUTUBE_URL, 200, YOUTUBE_PAYLOAD)
        items = fetch_youtube_trends(transport, ("US",), environ=STATIC_TOKEN)

        self.assertEqual([item.title for item in items], ["Trend one", "Trend two"])
        self.assertEqual(items[0].url, "https://www.youtube.com/watch?v=vid-one")
        self.assertEqual(items[0].publisher, "Channel One")
        self.assertEqual(items[0].trend_score, 1.0)
        self.assertEqual(items[1].trend_score, 0.5)
        self.assertEqual(items[0].trend_sources, ("YouTube US",))

        call = transport.calls[0]
        self.assertEqual(call["headers"]["Authorization"], "Bearer static-token-not-real")
        query = parse_qs(urlsplit(call["url"]).query)
        self.assertEqual(query["chart"], ["mostPopular"])
        self.assertEqual(query["regionCode"], ["US"])
        self.assertEqual(query["part"], ["snippet,statistics"])

    def test_one_request_per_region(self):
        def route(call):
            region = parse_qs(urlsplit(call["url"]).query)["regionCode"][0]
            return 200, json.dumps(
                {
                    "items": [
                        {
                            "id": region.lower(),
                            "snippet": {"title": f"Trend {region}", "description": ""},
                        }
                    ]
                }
            ).encode()

        transport = FakeTransport().add_callable(YOUTUBE_URL, route)
        items = fetch_youtube_trends(transport, ("US", "VN"), environ=STATIC_TOKEN)
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(
            [source for item in items for source in item.trend_sources],
            ["YouTube US", "YouTube VN"],
        )
        self.assertEqual(items[0].trend_score, 1.0)

    def test_refresh_token_flow_is_reused(self):
        transport = FakeTransport()
        transport.add(TOKEN_URL, 200, {"access_token": "refreshed-token", "expires_in": 3600})
        transport.add(YOUTUBE_URL, 200, YOUTUBE_PAYLOAD)
        environ = {
            "YOUTUBE_REFRESH_TOKEN": "refresh-not-real",
            "YOUTUBE_CLIENT_ID": "client-not-real",
            "YOUTUBE_CLIENT_SECRET": "secret-not-real",
        }
        items = fetch_youtube_trends(transport, ("US",), environ=environ)
        self.assertEqual(len(items), 2)
        token_call = next(call for call in transport.calls if call["url"] == TOKEN_URL)
        self.assertEqual(token_call["method"], "POST")
        self.assertIn(b"grant_type=refresh_token", token_call["body"])
        video_call = next(call for call in transport.calls if call["url"].startswith(YOUTUBE_URL))
        self.assertEqual(video_call["headers"]["Authorization"], "Bearer refreshed-token")

    def test_missing_credentials_raise_source_error_without_network(self):
        transport = FakeTransport()
        with self.assertRaises(SourceError):
            fetch_youtube_trends(transport, ("US",), environ={})
        self.assertEqual(transport.calls, [])


class GoogleTrendsTest(unittest.TestCase):
    def test_rss_parses_title_news_link_and_rank_score(self):
        transport = FakeTransport().add(TRENDS_URL, 200, TRENDS_RSS)
        items = fetch_google_trends(transport, ("US",))

        self.assertEqual([item.title for item in items], ["Topic One", "Topic Two"])
        self.assertEqual(items[0].url, "https://newsone.example/a")
        self.assertEqual(items[0].publisher, "Google Trends")
        self.assertEqual(items[0].trend_score, 1.0)
        self.assertEqual(items[1].trend_score, 0.5)
        self.assertEqual(items[0].trend_sources, ("Google Trends US",))
        self.assertIn("News A", items[0].summary)
        self.assertIn("trends.google.com", items[1].url)
        self.assertIn("geo=US", items[1].url)

    def test_control_whitespace_is_collapsed_in_trend_titles(self):
        # XML 1.0 không biểu diễn được ESC/NUL; tab/xuống dòng vẫn phải được gộp.
        rss = TRENDS_RSS.replace("Topic One", "Topic \t&#10;One")
        transport = FakeTransport().add(TRENDS_URL, 200, rss)
        items = fetch_google_trends(transport, ("US",))
        self.assertEqual(items[0].title, "Topic One")

    def test_broken_rss_raises_source_error(self):
        transport = FakeTransport().add(TRENDS_URL, 200, b"<rss><channel>")
        with self.assertRaises(SourceError):
            fetch_google_trends(transport, ("US",))


class RedditTrendTest(unittest.TestCase):
    def test_top_day_uses_external_link_and_generic_user_agent(self):
        transport = FakeTransport().add(REDDIT_URL, 200, REDDIT_PAYLOAD)
        items = fetch_reddit_trends(transport, ("todayilearned",))

        self.assertEqual([item.title for item in items], ["Odd story one", "Odd story two"])
        self.assertEqual(items[0].url, "https://newsone.example/odd")
        self.assertEqual(items[0].publisher, "Reddit r/todayilearned")
        self.assertEqual(items[0].trend_sources, ("Reddit r/todayilearned",))
        self.assertEqual(items[0].trend_score, 1.0)
        self.assertEqual(items[1].trend_score, 0.5)
        # Link bị chặn (YouTube) được thay bằng permalink Reddit.
        self.assertEqual(
            items[1].url,
            "https://www.reddit.com/r/todayilearned/comments/2/odd/",
        )
        self.assertEqual(items[1].summary, "Tự kể")

        call = transport.calls[0]
        self.assertEqual(call["headers"]["User-Agent"], USER_AGENT)
        query = parse_qs(urlsplit(call["url"]).query)
        self.assertEqual(query["t"], ["day"])
        self.assertEqual(urlsplit(call["url"]).path, "/r/todayilearned/top.json")

    def test_http_error_becomes_source_error(self):
        transport = FakeTransport().add(REDDIT_URL, 403, b"blocked")
        with self.assertRaises(SourceError) as caught:
            fetch_reddit_trends(transport, ("todayilearned",))
        self.assertIn("403", str(caught.exception))


WIKI_URL = "https://wikimedia.org/api/rest_v1/metrics/pageviews/top/"
WIKI_PAYLOAD = {
    "items": [{
        "articles": [
            {"article": "Main_Page", "views": 9},
            {"article": "Special:Search", "views": 8},
            {"article": "Leonid_meteor_shower", "views": 7},
            {"article": "Trang_Chính", "views": 6},
            {"article": "Tháp_Eiffel", "views": 5},
        ],
    }],
}


class WikipediaTrendTest(unittest.TestCase):
    def test_yesterday_top_skips_main_and_special_pages(self):
        transport = FakeTransport().add(WIKI_URL, 200, WIKI_PAYLOAD)
        now = 1_795_100_000.0  # 2026-11-19 UTC
        items = fetch_wikipedia_trends(transport, ("en.wikipedia",), now=now)

        self.assertEqual([item.title for item in items], ["Leonid meteor shower", "Tháp Eiffel"])
        self.assertEqual(items[0].url, "https://en.wikipedia.org/wiki/Leonid_meteor_shower")
        self.assertEqual(items[0].trend_sources, ("Wikipedia en",))
        self.assertEqual(items[0].trend_score, 1.0)
        call = transport.calls[0]
        self.assertTrue(call["url"].endswith("/top/en.wikipedia/all-access/2026/11/18"))
        self.assertEqual(call["headers"]["User-Agent"], USER_AGENT)

    def test_http_error_only_warns(self):
        transport = FakeTransport().add(WIKI_URL, 404, b"no data")
        warnings = []
        items = fetch_wikipedia_trends(
            transport, ("vi.wikipedia",), now=1_795_100_000.0, warnings=warnings
        )
        self.assertEqual(items, [])
        self.assertTrue(warnings[0].startswith("Wikipedia vi:"))


class TrendNewsTest(unittest.TestCase):
    def test_news_rss_keeps_publisher_and_adds_trend_label(self):
        transport = FakeTransport().add(FEED_URL, 200, FEED_RSS)
        items = fetch_trend_news(transport, [FEED_URL])

        self.assertEqual([item.title for item in items], ["Chuyện lạ một", "Chuyện lạ hai"])
        self.assertEqual(items[0].publisher, "Tin Lạ")
        self.assertEqual(items[0].trend_sources, ("Báo Tin Lạ",))
        self.assertEqual(items[0].trend_score, 1.0)


class MergeTrendTest(unittest.TestCase):
    def test_duplicate_topic_combines_sources_and_boosts_score(self):
        first = Candidate(
            "Global coffee shortage hits cafes",
            "",
            "https://youtube.example/watch",
            "YouTube",
            trend_score=0.6,
            trend_sources=("YouTube US",),
        )
        second = Candidate(
            "Global coffee shortage hits cafes",
            "",
            "https://newsone.example/coffee",
            "Google Trends",
            trend_score=0.5,
            trend_sources=("Google Trends VN",),
        )
        merged = merge_candidates([first, second])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].trend_score, 0.7)
        self.assertEqual(
            set(merged[0].trend_sources), {"YouTube US", "Google Trends VN"}
        )
        self.assertEqual(merged[0].url, first.url)

    def test_merge_into_groups_keeps_editorial_candidate_url(self):
        base = Candidate(
            "Global coffee shortage hits cafes",
            "Bản gốc",
            "https://news.example/coffee",
            "News",
        )
        trend = Candidate(
            "Global coffee shortage hits cafes",
            "",
            "https://youtube.example/watch",
            "YouTube",
            trend_score=0.8,
            trend_sources=("YouTube US",),
        )
        groups = [[base]]
        remaining = merge_into_groups(groups, [trend])
        self.assertEqual(remaining, [])
        self.assertEqual(groups[0][0].url, base.url)
        self.assertEqual(groups[0][0].summary, "Bản gốc")
        self.assertEqual(groups[0][0].trend_score, 0.8)
        self.assertEqual(groups[0][0].trend_sources, ("YouTube US",))

    def test_unmatched_trend_stays_separate(self):
        trend = Candidate(
            "A completely different topic about volcanoes",
            "",
            "https://newsone.example/volcano",
            "News",
            trend_score=1.0,
            trend_sources=("Báo Tin Lạ",),
        )
        groups = [[Candidate("Odd story one", "", "https://newsone.example/odd", "News")]]
        remaining = merge_into_groups(groups, [trend])
        self.assertEqual(remaining, [trend])


class TrendConfigTest(unittest.TestCase):
    def test_defaults_and_overrides(self):
        config = TrendConfig.from_env({})
        self.assertTrue(config.enabled)
        self.assertEqual(config.weight, 0.3)
        self.assertEqual(
            config.regions, ("US", "GB", "VN", "IN", "JP", "KR", "CA", "AU", "PH", "SG")
        )
        self.assertFalse(config.reddit)
        self.assertTrue(config.wikipedia)
        self.assertEqual(config.wikipedia_projects, ("en.wikipedia", "vi.wikipedia"))
        self.assertEqual(config.total_timeout, 60.0)
        self.assertEqual(config.request_timeout, 10.0)

        config = TrendConfig.from_env(
            {
                "STORY_TREND_ENABLED": "0",
                "STORY_TREND_REGIONS": "us, gb",
                "STORY_TREND_WEIGHT": "0.5",
                "STORY_TREND_REDDIT": "0",
                "STORY_TREND_NEWS_FEEDS": "https://newsone.example/rss",
                "STORY_TREND_TOTAL_TIMEOUT": "30",
                "STORY_TREND_REQUEST_TIMEOUT": "5",
            }
        )
        self.assertFalse(config.enabled)
        self.assertEqual(config.regions, ("US", "GB"))
        self.assertEqual(config.weight, 0.5)
        self.assertFalse(config.reddit)
        self.assertEqual(config.news_feeds, ("https://newsone.example/rss",))
        self.assertEqual(config.total_timeout, 30.0)
        self.assertEqual(config.request_timeout, 5.0)

    def test_invalid_values_raise_value_error(self):
        for environ in (
            {"STORY_TREND_WEIGHT": "abc"},
            {"STORY_TREND_WEIGHT": "-1"},
            {"STORY_TREND_REGIONS": "USA"},
            {"STORY_TREND_REDDIT_SUBREDDITS": "bad name"},
            {"STORY_TREND_WIKIPEDIA_PROJECTS": "en.wikipedia.org"},
            {"STORY_TREND_WIKIPEDIA": "maybe"},
            {"STORY_TREND_YOUTUBE": "maybe"},
            {"STORY_TREND_TOTAL_TIMEOUT": "abc"},
            {"STORY_TREND_TOTAL_TIMEOUT": "0"},
            {"STORY_TREND_REQUEST_TIMEOUT": "-5"},
        ):
            with self.subTest(environ=environ), self.assertRaises(ValueError):
                TrendConfig.from_env(environ)


class FetchTrendCandidatesTest(unittest.TestCase):
    def test_failing_source_warns_and_other_sources_continue(self):
        transport = FakeTransport()
        transport.add(TRENDS_URL, 500, b"down")
        transport.add(REDDIT_URL, 200, REDDIT_PAYLOAD)
        config = TrendConfig(
            youtube=False,
            google_trends=True,
            reddit=True,
            reddit_subreddits=("todayilearned",),
            news=False,
        )
        result = fetch_trend_candidates(transport, config)
        self.assertTrue(result.candidates)
        self.assertTrue(any("Google Trends" in warning for warning in result.warnings))
        self.assertEqual(
            {source for item in result.candidates for source in item.trend_sources},
            {"Reddit r/todayilearned"},
        )

    def test_disabled_config_makes_no_network_call(self):
        transport = FakeTransport()
        result = fetch_trend_candidates(transport, TrendConfig(enabled=False))
        self.assertEqual(result.candidates, ())
        self.assertEqual(result.warnings, ())
        self.assertEqual(transport.calls, [])


class PerItemFailureTest(unittest.TestCase):
    def test_one_failing_region_does_not_abort_youtube(self):
        def route(call):
            region = parse_qs(urlsplit(call["url"]).query)["regionCode"][0]
            if region == "US":
                return 500, b"down"
            return 200, json.dumps(
                {
                    "items": [
                        {
                            "id": "vn-one",
                            "snippet": {"title": "Trend VN", "description": ""},
                        }
                    ]
                }
            ).encode()

        transport = FakeTransport().add_callable(YOUTUBE_URL, route)
        warnings: list[str] = []
        items = fetch_youtube_trends(
            transport, ("US", "VN"), environ=STATIC_TOKEN, warnings=warnings
        )
        self.assertEqual([item.title for item in items], ["Trend VN"])
        self.assertEqual(len(warnings), 1)
        self.assertIn("US", warnings[0])

    def test_one_failing_geo_does_not_abort_google_trends(self):
        def route(call):
            geo = parse_qs(urlsplit(call["url"]).query)["geo"][0]
            return (500, b"down") if geo == "US" else (200, TRENDS_RSS.encode())

        transport = FakeTransport().add_callable(TRENDS_URL, route)
        warnings: list[str] = []
        items = fetch_google_trends(transport, ("US", "VN"), warnings=warnings)
        self.assertEqual([item.title for item in items], ["Topic One", "Topic Two"])
        self.assertEqual(len(warnings), 1)
        self.assertIn("US", warnings[0])

    def test_one_failing_subreddit_does_not_abort_reddit(self):
        def route(call):
            if "/r/broken/" in call["url"]:
                return 403, b"blocked"
            return 200, json.dumps(REDDIT_PAYLOAD).encode()

        transport = FakeTransport().add_callable("https://www.reddit.com/r/", route)
        warnings: list[str] = []
        items = fetch_reddit_trends(
            transport, ("broken", "todayilearned"), warnings=warnings
        )
        self.assertEqual(
            [item.title for item in items], ["Odd story one", "Odd story two"]
        )
        self.assertEqual(len(warnings), 1)
        self.assertIn("broken", warnings[0])

    def test_one_failing_feed_does_not_abort_news(self):
        bad_feed = "https://bad.example.org/rss"
        transport = FakeTransport().add(bad_feed, 500, b"down").add(
            FEED_URL, 200, FEED_RSS
        )
        warnings: list[str] = []
        items = fetch_trend_news(transport, [bad_feed, FEED_URL], warnings=warnings)
        self.assertEqual(
            [item.title for item in items], ["Chuyện lạ một", "Chuyện lạ hai"]
        )
        self.assertEqual(len(warnings), 1)

    def test_candidate_fetch_continues_after_one_geo_fails(self):
        def route(call):
            geo = parse_qs(urlsplit(call["url"]).query)["geo"][0]
            return (500, b"down") if geo == "US" else (200, TRENDS_RSS.encode())

        transport = FakeTransport().add_callable(TRENDS_URL, route)
        config = TrendConfig(
            youtube=False,
            google_trends=True,
            reddit=False,
            news=False,
            regions=("US", "VN"),
        )
        result = fetch_trend_candidates(transport, config)
        self.assertTrue(result.candidates)
        self.assertTrue(any("US" in warning for warning in result.warnings))


class TimeoutBudgetTest(unittest.TestCase):
    class Clock:
        def __init__(self, step: float) -> None:
            self.step = step
            self.value = 0.0

        def __call__(self) -> float:
            current = self.value
            self.value += self.step
            return current

    def test_total_budget_stops_remaining_requests(self):
        transport = FakeTransport().add_callable(
            TRENDS_URL, lambda call: (200, TRENDS_RSS.encode())
        )
        config = TrendConfig(
            youtube=False,
            google_trends=True,
            reddit=False,
            news=False,
            regions=("US", "VN", "GB"),
            total_timeout=5.0,
            request_timeout=2.0,
        )
        with mock.patch("content.trends._monotonic", self.Clock(3.0)):
            result = fetch_trend_candidates(transport, config)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(transport.calls[0]["timeout"], 2.0)
        self.assertTrue(any("ngân sách" in warning for warning in result.warnings))

    def test_request_timeout_is_capped_by_config(self):
        transport = FakeTransport().add(TRENDS_URL, 200, TRENDS_RSS)
        config = TrendConfig(
            youtube=False,
            google_trends=True,
            reddit=False,
            news=False,
            regions=("US",),
            total_timeout=60.0,
            request_timeout=5.0,
        )
        fetch_trend_candidates(transport, config, timeout=20.0)
        self.assertEqual(transport.calls[0]["timeout"], 5.0)

    def test_budget_passes_hard_deadline_to_http_layer(self):
        seen = []

        def transport(method, url, headers, data, timeout, max_bytes):  # noqa: ANN001
            seen.append(http_module._DEADLINE.get())
            return 200, TRENDS_RSS.encode()

        config = TrendConfig(
            youtube=False,
            google_trends=True,
            reddit=False,
            news=False,
            wikipedia=False,
            regions=("US",),
            total_timeout=7.0,
            request_timeout=2.0,
        )
        with mock.patch("content.trends._monotonic", self.Clock(1.0)):
            result = fetch_trend_candidates(transport, config)
        self.assertTrue(result.candidates)
        self.assertEqual(len(seen), 1)
        self.assertIsNotNone(seen[0])
        remaining = seen[0] - time.monotonic()
        self.assertGreater(remaining, 0)
        self.assertLessEqual(remaining, 6.0)

    def test_slow_drip_source_is_dropped_with_budget_warning(self):
        class ManualClock:
            def __init__(self) -> None:
                self.value = 0.0

            def __call__(self) -> float:
                return self.value

        clock = ManualClock()

        class Drip:
            def __init__(self) -> None:
                self.chunks = 10

            def read(self, size):  # noqa: ANN001
                if self.chunks <= 0:
                    return b""
                self.chunks -= 1
                clock.value += 1.0
                return b"x"

        def transport(method, url, headers, data, timeout, max_bytes):  # noqa: ANN001
            drip = Drip()
            return 200, http_module._read_body(
                url, drip, max_bytes, http_module._DEADLINE.get()
            )

        config = TrendConfig(
            youtube=False,
            google_trends=True,
            reddit=False,
            news=False,
            regions=("US",),
            total_timeout=2.0,
            request_timeout=5.0,
        )
        with mock.patch("content.trends._monotonic", clock), mock.patch.object(
            http_module, "_clock", clock
        ):
            result = fetch_trend_candidates(transport, config)
        self.assertEqual(result.candidates, ())
        self.assertTrue(
            any("hết thời gian" in warning for warning in result.warnings)
        )



class TrendReportTest(unittest.TestCase):
    def candidate(self, title, *sources):
        return Candidate(
            title=title, summary="", url=f"https://example.org/{len(title)}",
            publisher="x", trend_score=0.5, trend_sources=sources,
        )

    def test_counts_per_label_multi_source_and_warnings_per_family(self):
        result = TrendFetchResult(
            (
                self.candidate("A", "YouTube US", "Google Trends US"),
                self.candidate("B", "YouTube US"),
                self.candidate("C", "Reddit r/todayilearned"),
            ),
            (
                "Reddit r/nottheonion: HTTP 403",
                "Reddit r/interestingasfuck: HTTP 403",
                "Google Trends JP: hết ngân sách thời gian, bỏ phần còn lại",
                "BBC: RSS lỗi | xyz",
            ),
        )
        report = build_trend_report(result, TrendConfig(regions=("US", "JP")), 12.34)

        self.assertIn("nước: US, JP", report)
        self.assertIn("chạy 12.3 s", report)
        self.assertIn("Ứng viên sau gộp: 3 · nhiều nguồn (≥ 2 nhãn): 1 · cảnh báo: 4", report)
        self.assertIn("| YouTube | YouTube US | 2 |", report)
        self.assertIn("| Google Trends | Google Trends US | 1 |", report)
        self.assertIn("| Reddit | 2 | Reddit r/nottheonion: HTTP 403;", report)
        self.assertIn("| Báo/RSS | 1 | BBC: RSS lỗi / xyz |", report)
        self.assertIn("| YouTube | 0 | — |", report)

    def test_cli_requires_report_flag_and_prints_the_report(self):
        out = io.StringIO()
        with mock.patch.object(trends_module, "fetch_trend_candidates",
                               return_value=TrendFetchResult((), ("Reddit r/x: HTTP 403",))), \
                redirect_stdout(out):
            self.assertEqual(trends_module.main([], environ={}), 2)
            self.assertEqual(trends_module.main(["--report"], environ={}), 0)
        self.assertIn("Ứng viên sau gộp: 0", out.getvalue())
        self.assertIn("| Reddit | 1 |", out.getvalue())

    def test_cli_reports_bad_config_without_fetching(self):
        out = io.StringIO()
        with mock.patch.object(trends_module, "fetch_trend_candidates") as fetch, \
                redirect_stdout(out):
            code = trends_module.main(["--report"], environ={"STORY_TREND_REGIONS": "USA"})
        self.assertEqual(code, 2)
        fetch.assert_not_called()
        self.assertIn("Cấu hình trend không hợp lệ", out.getvalue())


if __name__ == "__main__":
    unittest.main()
