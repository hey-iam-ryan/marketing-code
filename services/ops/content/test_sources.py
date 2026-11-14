"""Test bộ lấy ứng viên: Wikipedia API, RSS/Atom, bỏ HTML và chịu lỗi từng nguồn."""
import pathlib
import sys
import urllib.parse
import unittest
from datetime import date

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.http import USER_AGENT  # noqa: E402
from content.sources import (  # noqa: E402
    SourceError,
    Candidate,
    fetch_candidates,
    fetch_news_rss,
    fetch_wikipedia_references,
    fetch_wikipedia_featured,
    fetch_wikipedia_onthisday,
    fetch_wikipedia_random,
    filter_reference_urls,
)
from content.test_support import FakeTransport  # noqa: E402

DAY = date(2026, 11, 11)
ONTHISDAY_URL = "https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/selected/11/11"
FEATURED_URL = "https://api.wikimedia.org/feed/v1/wikipedia/en/featured/2026/11/11"
RANDOM_URL = "https://en.wikipedia.org/w/api.php?action=query&generator=random"
WIKIPEDIA_REFS_URL = "https://en.wikipedia.org/w/api.php?action=query&prop=extlinks"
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

RANDOM = {
    "query": {
        "pages": [
            {
                "title": "Bài ngẫu nhiên",
                "extract": "Mô tả ngẫu nhiên.",
                "pageid": 5,
            }
        ]
    }
}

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
        self.assertNotIn("/page/random/summary", transport.calls[0]["url"])
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(transport.calls[0]["url"]).query)
        self.assertEqual(params["generator"], ["random"])
        self.assertEqual(params["grnnamespace"], ["0"])
        self.assertEqual(params["prop"], ["extracts"])

    def test_wikipedia_references_use_action_api_and_filter_urls(self):
        candidate = Candidate(
            "Bài thử", "Tóm tắt", "https://en.wikipedia.org/wiki/Test", "Wikipedia"
        )
        payload = {
            "query": {
                "pages": [
                    {
                        "extlinks": [
                            {"*": "https://www.example.org/a"},
                            {"*": "https://news.example.org/b"},
                            {"*": "http://http.example/a"},
                            {"*": "https://wikimedia.org/a"},
                        ]
                    }
                ]
            }
        }
        transport = FakeTransport().add(WIKIPEDIA_REFS_URL, 200, payload)
        references = fetch_wikipedia_references(transport, candidate)
        self.assertEqual(references, ("https://www.example.org/a",))
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(transport.calls[0]["url"]).query)
        self.assertEqual(params["action"], ["query"])
        self.assertEqual(params["prop"], ["extlinks"])
        self.assertEqual(params["titles"], ["Test"])
        self.assertEqual(params["ellimit"], ["50"])
        self.assertEqual(params["elprotocol"], ["https"])
        self.assertEqual(params["redirects"], ["1"])
        self.assertEqual(transport.calls[0]["max_bytes"], 2 * 1024 * 1024)

    def test_wikipedia_references_follow_redirect_to_target_extlinks(self):
        candidate = Candidate(
            "Bài cũ", "Tóm tắt", "https://en.wikipedia.org/wiki/Old_title", "Wikipedia"
        )
        payload = {
            "query": {
                "redirects": [{"from": "Old title", "to": "New title"}],
                "pages": [
                    {
                        "title": "New title",
                        "extlinks": [{"*": "https://ref.example/a"}],
                    }
                ],
            }
        }
        transport = FakeTransport().add(WIKIPEDIA_REFS_URL, 200, payload)
        references = fetch_wikipedia_references(transport, candidate)
        self.assertEqual(references, ("https://ref.example/a",))
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(transport.calls[0]["url"]).query)
        self.assertEqual(params["redirects"], ["1"])
        self.assertEqual(params["titles"], ["Old title"])

    def test_reference_filter_drops_control_characters_and_overlong_urls(self):
        overlong = "https://long.example/" + "a" * 520
        references = filter_reference_urls(
            [
                "https://safe.example/a\nhttps://evil.example/b",
                "https://safe.example/a\r\nSet-Cookie: pwned=1",
                "https://safe.example/a\tb",
                overlong,
                "https://ok.example/a",
            ],
            "https://en.wikipedia.org/wiki/Candidate",
        )
        self.assertEqual(references, ("https://ok.example/a",))

    def test_reference_filter_honours_explicit_limit(self):
        urls = [f"https://source{index}.example/a" for index in range(5)]
        self.assertEqual(
            filter_reference_urls(
                urls, "https://en.wikipedia.org/wiki/Candidate", limit=2
            ),
            ("https://source0.example/a", "https://source1.example/a"),
        )
        self.assertEqual(
            filter_reference_urls(
                urls, "https://en.wikipedia.org/wiki/Candidate", limit=0
            ),
            (),
        )

    def test_reference_filter_requires_https_blocks_dedupes_and_caps(self):
        urls = [
            "http://insecure.example/a",
            "https://en.wikipedia.org/wiki/Another",
            "https://sub.wikimedia.org/a",
            "https://entity.wikidata.org/a",
            "https://www.youtube.com/watch?v=1",
            "https://www.tiktok.com/@user/video/1",
            "https://www.facebook.com/story/1",
            "https://x.com/user/status/1",
            "https://t.co/short",
            "https://first.example.co.uk/a",
            "https://second.example.co.uk/b",
        ] + [f"https://source{index}.example/article" for index in range(10)]
        references = filter_reference_urls(
            urls, "https://en.wikipedia.org/wiki/Candidate"
        )
        self.assertEqual(len(references), 8)
        self.assertNotIn("https://second.example.co.uk/b", references)
        self.assertTrue(all(url.startswith("https://") for url in references))
        self.assertFalse(
            any(
                blocked in url
                for url in references
                for blocked in ("youtube.com", "tiktok.com", "facebook.com", "x.com", "t.co")
            )
        )
        self.assertEqual(
            filter_reference_urls(
                ["https://www.example.co.uk/reference"],
                "https://news.example.co.uk/candidate",
            ),
            (),
        )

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

    def test_related_rss_items_get_cross_feed_reference_without_extra_request(self):
        first_feed = "https://feed-one.example/rss"
        second_feed = "https://feed-two.example/rss"
        first = """<rss><channel><title>Feed One</title><item>
          <title>Rare museum clock found in ancient library</title>
          <link>https://one-news.example/story</link>
          <description>Rare museum clock found in ancient library after decades.</description>
        </item></channel></rss>"""
        second = """<rss><channel><title>Feed Two</title><item>
          <title>Rare museum clock found in ancient library</title>
          <link>https://two-news.example/story</link>
          <description>Rare museum clock found in ancient library after decades.</description>
        </item></channel></rss>"""
        transport = FakeTransport().add(first_feed, 200, first).add(second_feed, 200, second)
        result = fetch_candidates(
            transport,
            limit=1,
            rss_feeds=[first_feed, second_feed],
            include_wikipedia=False,
            with_references=True,
        )
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(
            result.candidates[0].references, ("https://two-news.example/story",)
        )


class FetchCandidatesTest(unittest.TestCase):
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
        self.assertEqual(len(result.warnings), 3)
        self.assertTrue(any("Featured" in warning for warning in result.warnings))

    def test_reference_failure_is_warning_and_other_candidates_continue(self):
        transport = FakeTransport()
        transport.add(ONTHISDAY_URL, 200, ONTHISDAY)
        transport.add(FEATURED_URL, 500, b"down")
        transport.add(RANDOM_URL, 500, b"down")
        transport.add(WIKIPEDIA_REFS_URL, 503, b"down")
        transport.add(FEED_URL, 200, RSS)
        result = fetch_candidates(
            transport,
            limit=3,
            rss_feeds=[FEED_URL],
            include_wikipedia=True,
            with_references=True,
            day=DAY,
        )
        self.assertEqual(len(result.candidates), 3)
        self.assertTrue(
            any("Wikipedia references" in warning for warning in result.warnings)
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

    def test_fetch_candidates_skips_references_by_default(self):
        transport = FakeTransport()
        transport.add(ONTHISDAY_URL, 200, ONTHISDAY)
        transport.add(FEED_URL, 200, RSS)
        result = fetch_candidates(transport, limit=2, rss_feeds=[FEED_URL], day=DAY)
        urls = [call["url"] for call in transport.calls]
        self.assertEqual(len(urls), 4)
        self.assertFalse(any("prop=extlinks" in url for url in urls))
        self.assertTrue(all(item.references == () for item in result.candidates))


if __name__ == "__main__":
    unittest.main()
