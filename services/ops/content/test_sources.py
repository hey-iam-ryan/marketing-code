"""Test bộ lấy ứng viên: Wikipedia API, RSS/Atom, bỏ HTML và chịu lỗi từng nguồn."""
import pathlib
import sys
import time
import unittest
from datetime import date
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.domains import source_host  # noqa: E402
from content.http import USER_AGENT  # noqa: E402
from content.sources import (  # noqa: E402
    DEFAULT_RSS_CATALOG,
    DEFAULT_RSS_FEEDS,
    SourceError,
    fetch_candidates,
    fetch_news_rss,
    fetch_wikipedia_featured,
    fetch_wikipedia_onthisday,
    fetch_wikipedia_random,
    same_event,
)
from content.test_support import FakeTransport  # noqa: E402
from content.trends import TrendConfig  # noqa: E402

DAY = date(2026, 11, 11)
ONTHISDAY_URL = "https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/selected/11/11"
FEATURED_URL = "https://api.wikimedia.org/feed/v1/wikipedia/en/featured/2026/11/11"
RANDOM_URL = "https://en.wikipedia.org/w/api.php?action=query&format=json&formatversion=2&generator=random"
FEED_URL = "https://news.example.org/rss"

ONTHISDAY = {
    "selected": [
        {
            "text": "Một sự kiện lạ",
            "year": 1888,
            "pages": [
                {
                    "title": "Su kien",
                    "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Su_kien"}},
                }
            ],
        },
        {"text": "Sự kiện không có trang", "year": 1900, "pages": []},
    ]
}

FEATURED = {
    "tfa": {
        "titles": {"normalized": "Bài nổi bật"},
        "extract": "Tóm tắt bài nổi bật.",
        "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Bai_noi_bat"}},
    },
    "news": [
        {
            "story": "Tin trong ngày",
            "links": [
                {
                    "title": "Tin",
                    "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Tin"}},
                }
            ],
        }
    ],
}

RANDOM = {"query": {"pages": [{"title": "Bài ngẫu nhiên", "extract": "Mô tả ngẫu nhiên.", "fullurl": "https://en.wikipedia.org/wiki/Bai_ngau_nhien"}]}}

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Báo Thử</title>
  <item>
    <title>Tiêu đề &amp; thử</title>
    <link>https://news.example.org/a</link>
    <description><![CDATA[<p>Đoạn <b>mô tả</b> có HTML.</p>]]></description>
  </item>
  <item>
    <title>Bài thứ hai</title>
    <link>https://news.example.org/b</link>
    <description>Mô tả hai</description>
  </item>
</channel></rss>
"""

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom Thử</title>
  <entry>
    <title>Bài Atom</title>
    <link rel="alternate" href="https://atom.example.org/a"/>
    <summary>Tóm tắt Atom</summary>
  </entry>
</feed>
"""


class WikipediaTest(unittest.TestCase):
    def test_onthisday_parses(self):
        transport = FakeTransport().add(ONTHISDAY_URL, 200, ONTHISDAY)
        items = fetch_wikipedia_onthisday(transport, day=DAY)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Một sự kiện lạ")
        self.assertIn("1888", items[0].summary)
        self.assertEqual(items[0].url, "https://en.wikipedia.org/wiki/Su_kien")

    def test_featured_parses_article_and_news(self):
        transport = FakeTransport().add(FEATURED_URL, 200, FEATURED)
        items = fetch_wikipedia_featured(transport, day=DAY)
        self.assertEqual([item.title for item in items], ["Bài nổi bật", "Tin trong ngày"])
        self.assertEqual(items[1].url, "https://en.wikipedia.org/wiki/Tin")

    def test_random_parses(self):
        transport = FakeTransport().add(RANDOM_URL, 200, RANDOM)
        items = fetch_wikipedia_random(transport)
        self.assertEqual(items[0].title, "Bài ngẫu nhiên")
        self.assertEqual(items[0].summary, "Mô tả ngẫu nhiên.")
        self.assertEqual(items[0].url, "https://en.wikipedia.org/wiki/Bai_ngau_nhien")
        self.assertEqual(transport.calls[0]["headers"]["User-Agent"], USER_AGENT)
        self.assertEqual(len(transport.calls), 1)
        request = urlsplit(transport.calls[0]["url"])
        self.assertEqual(request.path, "/w/api.php")
        self.assertEqual(parse_qs(request.query)["generator"], ["random"])
        self.assertNotIn("/page/random/summary", transport.calls[0]["url"])

    def test_random_shape_and_https(self):
        for payload in ([], {"query": {"pages": "bad"}}, {"query": {"pages": [None]}}):
            with self.subTest(payload=payload), self.assertRaises(SourceError):
                fetch_wikipedia_random(FakeTransport().add(RANDOM_URL, 200, payload))
        self.assertEqual(fetch_wikipedia_random(FakeTransport().add(RANDOM_URL, 200, {})), [])
        self.assertEqual(fetch_wikipedia_random(FakeTransport().add(RANDOM_URL, 200, {"query": {"pages": [{"title": "x", "fullurl": "http://en.wikipedia.org/wiki/X"}]}})), [])
        result = fetch_wikipedia_random(FakeTransport().add(RANDOM_URL, 200, {"query": {"pages": [{"title": "x", "canonicalurl": "https://en.wikipedia.org/wiki/X"}]}}))
        self.assertEqual(result[0].url, "https://en.wikipedia.org/wiki/X")

    def test_onthisday_bad_shape_raises_source_error(self):
        transport = FakeTransport().add(ONTHISDAY_URL, 200, {"selected": "sai"})
        with self.assertRaises(SourceError):
            fetch_wikipedia_onthisday(transport, day=DAY)


class RssTest(unittest.TestCase):
    def test_rss_strips_html_and_keeps_link(self):
        transport = FakeTransport().add(FEED_URL, 200, RSS)
        items = fetch_news_rss(transport, FEED_URL)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].title, "Tiêu đề & thử")
        self.assertEqual(items[0].summary, "Đoạn mô tả có HTML.")
        self.assertEqual(items[0].publisher, "Báo Thử")
        self.assertEqual(items[0].url, "https://news.example.org/a")

    def test_atom_parses(self):
        transport = FakeTransport().add("https://atom.example.org/feed", 200, ATOM)
        items = fetch_news_rss(transport, "https://atom.example.org/feed")
        self.assertEqual(items[0].title, "Bài Atom")
        self.assertEqual(items[0].url, "https://atom.example.org/a")

    def test_broken_xml_raises_source_error(self):
        transport = FakeTransport().add(FEED_URL, 200, b"<rss><channel>")
        with self.assertRaises(SourceError):
            fetch_news_rss(transport, FEED_URL)

    def test_declarations_are_rejected_and_other_feeds_continue(self):
        for declaration in ("<!DOCTYPE rss>", "<!entity x 'value'>", "<!DoCtYpE rss>"):
            with self.subTest(declaration=declaration):
                bad_url = "https://bad.example.org/feed"
                transport = FakeTransport().add(bad_url, 200, declaration + RSS)
                transport.add(FEED_URL, 200, RSS)
                with self.assertRaises(SourceError):
                    fetch_news_rss(transport, bad_url)
                result = fetch_candidates(
                    transport, rss_feeds=[bad_url, FEED_URL], include_wikipedia=False
                )
                self.assertEqual(len(result.candidates), 2)
                self.assertEqual(len(result.warnings), 1)
                self.assertIn("DOCTYPE hoặc ENTITY", result.warnings[0])
                self.assertIn("bad.example.org", result.warnings[0])

    def test_invalid_feed_url_rejected_before_network(self):
        transport = FakeTransport()
        with self.assertRaises(SourceError):
            fetch_news_rss(transport, "javascript:alert(1)")
        self.assertEqual(transport.calls, [])

    def test_blocked_platform_feed_rejected_before_network(self):
        transport = FakeTransport()
        for feed in (
            "https://www.youtube.com/feeds/videos.xml?channel_id=abc",
            "https://youtu.be/abc",
            "https://rss.tiktok.com/feed",
            "https://www.facebook.com/feed",
            "https://t.co/abc",
        ):
            with self.subTest(feed=feed):
                with self.assertRaises(SourceError):
                    fetch_news_rss(transport, feed)
        self.assertEqual(transport.calls, [])

    def test_control_characters_are_stripped_from_titles_and_summaries(self):
        payload = {
            "selected": [
                {
                    "text": "S\u1ef1 \u001b[31mki\u1ec7n\u0000 l\u1ea1",
                    "year": 1900,
                    "pages": [
                        {
                            "content_urls": {
                                "desktop": {"page": "https://en.wikipedia.org/wiki/Control"}
                            }
                        }
                    ],
                }
            ]
        }
        transport = FakeTransport().add(ONTHISDAY_URL, 200, payload)
        items = fetch_wikipedia_onthisday(transport, day=DAY)
        self.assertEqual(items[0].title, "Sự kiện lạ")
        self.assertEqual(items[0].summary, "Năm 1900: Sự kiện lạ")
        self.assertIn(USER_AGENT, transport.calls[0]["headers"].values())


class FetchCandidatesTest(unittest.TestCase):
    def test_same_event_matches_only_qualified_titles(self):
        cases = [
            (True, "Microsoft says services fully restored after day-long global outage", "Microsoft outage: company scrambles to fix global issue"),
            (True, "Paris climate deal signed by leaders", "Leaders sign Paris climate deal"),
            (False, "Trump Signs Executive Order On Tariffs", "Biden Signs Executive Order On Immigration"),
            (False, "Apple Reports Record Quarterly Profit", "Microsoft Reports Record Quarterly Profit"),
            (False, "Leaders hail Paris climate deal", "Analysis: Paris climate accord splits allies"),
            (False, "Zelensky meets Trump in Paris", "Analysis: Trump Paris visit ends abruptly"),
            (False, "Biden signs executive order on immigration", "Trump Signs Executive Order On Tariffs"),
            (False, "Paris climate deal breaks apart during historic international summit negotiations", "Paris climate deal signed by leaders across multiple nations today"),
            (False, "Officials Welcome Historic Climate Deal", "Leaders Welcome Historic Climate Deal"),
            (False, "global trade war escalates sharply", "global trade war talks stall completely"),
        ]
        for expected, a, b in cases:
            with self.subTest(a=a, b=b):
                self.assertEqual(same_event(a, b), expected)
                self.assertEqual(same_event(b, a), expected)

    def test_prioritizes_correlated_rss_and_keeps_pool(self):
        feed_b = "https://other.example.net/feed"

        def rss(items):
            return "<rss><channel>" + "".join(
                f"<item><title>{title}</title><link>{url}</link></item>" for title, url in items
            ) + "</channel></rss>"
        feed_a_items = [("Unrelated local story", "https://news.example.org/a"),
                        ("Paris climate deal signed by leaders", "https://news.example.org/b"),
                        ("Another local story", "https://news.example.org/c")]
        feed_b_items = [("Unrelated other news", "https://other.example.net/a"),
                        ("Leaders sign Paris climate deal", "https://other.example.net/b")]
        transport = FakeTransport().add(ONTHISDAY_URL, 200, ONTHISDAY).add(FEATURED_URL, 200, FEATURED).add(RANDOM_URL, 200, RANDOM)
        transport.add(FEED_URL, 200, rss(feed_a_items)).add(feed_b, 200, rss(feed_b_items))
        result = fetch_candidates(transport, limit=8, rss_feeds=[FEED_URL, feed_b], day=DAY)
        self.assertEqual({item.url for item in result.pool}, {url for _, url in feed_a_items + feed_b_items})
        urls = [item.url for item in result.candidates]
        matched = [item for item in (feed_a_items[1], feed_b_items[1]) if item[1] in urls]
        self.assertEqual(len(matched), 1)
        other = feed_a_items[0] if matched[0] == feed_a_items[1] else feed_b_items[0]
        self.assertLess(urls.index(matched[0][1]), urls.index(other[1]))
        self.assertEqual(len(transport.calls), 4)

    def test_wikipedia_fills_remaining_slots_after_rss(self):
        transport = FakeTransport().add(ONTHISDAY_URL, 200, ONTHISDAY)
        transport.add(FEATURED_URL, 200, FEATURED).add(FEED_URL, 200, RSS)
        result = fetch_candidates(transport, limit=6, rss_feeds=[FEED_URL], day=DAY)
        self.assertEqual([item.url for item in result.candidates], [
            "https://en.wikipedia.org/wiki/Su_kien",
            "https://news.example.org/a", "https://news.example.org/b",
            "https://en.wikipedia.org/wiki/Bai_noi_bat", "https://en.wikipedia.org/wiki/Tin",
        ])
        self.assertEqual(result.warnings, ())

    def test_pool_contains_unselected_rss_items(self):
        transport = FakeTransport().add(FEED_URL, 200, RSS)
        result = fetch_candidates(transport, limit=1, rss_feeds=[FEED_URL], include_wikipedia=False)
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual([item.url for item in result.pool], ["https://news.example.org/a", "https://news.example.org/b"])
        self.assertEqual(len(transport.calls), 1)

    def test_continues_when_some_sources_fail(self):
        transport = FakeTransport()
        transport.add(ONTHISDAY_URL, 200, ONTHISDAY)
        transport.add(FEATURED_URL, 500, b"down")
        transport.add(RANDOM_URL, 500, b"down")
        transport.add("https://bad.example.org/rss", 500, b"down")
        transport.add(FEED_URL, 200, RSS)

        result = fetch_candidates(
            transport,
            limit=3,
            rss_feeds=["https://bad.example.org/rss", FEED_URL],
            day=DAY,
        )

        self.assertGreaterEqual(len(result.candidates), 2)
        self.assertEqual(len(result.warnings), 2)
        self.assertTrue(any("Featured" in warning for warning in result.warnings))

    def test_default_catalog_diversity_and_day_rotation(self):
        self.assertGreaterEqual(len(DEFAULT_RSS_FEEDS), 20)
        def fetch(day):
            transport = FakeTransport()
            for index, (_, feed) in enumerate(DEFAULT_RSS_CATALOG):
                host = source_host(feed)
                xml = (f"<rss><channel><item><title>Story number {index}</title>"
                       f"<link>https://{host}/story-{index}</link></item></channel></rss>")
                transport.add(feed, 200, xml)
            transport.add(ONTHISDAY_URL, 200, ONTHISDAY).add(FEATURED_URL, 200, FEATURED)
            return fetch_candidates(transport, limit=10, day=day)
        first = fetch(DAY)
        self.assertEqual(first, fetch(DAY))
        other = fetch(date(2026, 11, 12))
        rss = [item for item in first.candidates if item.publisher != "Wikipedia"]
        self.assertLessEqual(len(first.candidates) - len(rss), 2)
        self.assertEqual(len(first.candidates), 10)
        self.assertGreaterEqual(len({source_host(item.url) for item in rss}), 4)
        categories = {source_host(url): category for category, url in DEFAULT_RSS_CATALOG}
        self.assertGreaterEqual(len({categories[source_host(item.url)] for item in rss}), 3)
        self.assertNotEqual(rss[0].url, next(item.url for item in other.candidates if item.publisher != "Wikipedia"))

    def test_no_rss_fills_limit_from_wikipedia(self):
        transport = FakeTransport().add(ONTHISDAY_URL, 200, ONTHISDAY).add(FEATURED_URL, 200, FEATURED)
        result = fetch_candidates(transport, limit=3, rss_feeds=[], day=DAY)
        self.assertEqual(len(result.candidates), 3)
        self.assertTrue(all(item.publisher == "Wikipedia" for item in result.candidates))
        self.assertEqual(len(transport.calls), 2)

    def test_feed_budget_caps_timeout_and_reports_skipped_feeds(self):
        now = [0.0]
        transport = FakeTransport()
        def respond(call):
            now[0] += 4
            return 200, RSS.encode()
        transport.add_callable("https://", respond)
        result = fetch_candidates(transport, limit=2, rss_feeds=[FEED_URL, "https://two.example/rss", "https://three.example/rss"],
                                  include_wikipedia=False, timeout=10, feed_budget_seconds=5, clock=lambda: now[0], day=DAY)
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual([call["timeout"] for call in transport.calls], [5, 1])
        self.assertEqual(len(result.candidates), 2)
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("bỏ qua 1 feed", result.warnings[0])

    def test_large_pool_finishes_quickly(self):
        transport = FakeTransport()
        feeds = [f"https://feed{i}.example/rss" for i in range(30)]
        for i, feed in enumerate(feeds):
            xml = "<rss><channel>" + "".join(
                f"<item><title>Article {i} item {j}</title><link>https://feed{i}.example/{j}</link></item>"
                for j in range(20)) + "</channel></rss>"
            transport.add(feed, 200, xml)
        start = time.monotonic()
        result = fetch_candidates(transport, rss_feeds=feeds, include_wikipedia=False, day=DAY)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(len(result.pool), 600)
        self.assertEqual(len(result.candidates), 10)

    def test_limit_one_prefers_verifiable_candidate_over_trend_permalink(self):
        reddit_url = "https://www.reddit.com/r/todayilearned/top.json"
        transport = FakeTransport()
        transport.add(FEED_URL, 200, RSS)
        transport.add(
            reddit_url,
            200,
            {
                "data": {
                    "children": [
                        {
                            "data": {
                                "title": "Odd story one",
                                "url": "https://www.youtube.com/watch?v=abc",
                                "permalink": "/r/todayilearned/comments/1/odd/",
                                "over_18": False,
                            }
                        }
                    ]
                }
            },
        )
        config = TrendConfig(
            youtube=False,
            google_trends=False,
            reddit=True,
            reddit_subreddits=("todayilearned",),
            news=False,
        )
        result = fetch_candidates(
            transport,
            limit=1,
            rss_feeds=[FEED_URL],
            include_wikipedia=False,
            trend_config=config,
        )
        self.assertEqual(
            [item.url for item in result.candidates], ["https://news.example.org/a"]
        )

    def test_limit_dedupes_by_url(self):
        transport = FakeTransport()
        transport.add(ONTHISDAY_URL, 200, ONTHISDAY)
        transport.add(FEATURED_URL, 200, FEATURED)
        transport.add(RANDOM_URL, 200, RANDOM)
        result = fetch_candidates(
            transport, limit=1, rss_feeds=[], include_wikipedia=True, day=DAY
        )
        self.assertEqual(len(result.candidates), 1)


if __name__ == "__main__":
    unittest.main()
