"""Đối chiếu chỉ dùng phản hồi API qua transport giả."""
import unittest
from urllib.parse import parse_qs, urlsplit

from content.corroborate import evidence_for
from content.http import USER_AGENT
from content.sources import Candidate, SourceError
from content.test_support import FakeTransport

API = "https://en.wikipedia.org/w/api.php"


class EvidenceTest(unittest.TestCase):
    def test_extlinks_filter_each_domain_and_length_boundary(self):
        at_limit = "https://limit.example/" + "x" * (500 - len("https://limit.example/"))
        urls = [
            "//first.example/a", "https://sub.first.example/other",
            "https://en.wikipedia.org/wiki/A", "https://commons.wikimedia.org/x",
            "https://www.wikidata.org/x", "https://en.wiktionary.org/x",
            "https://www.mediawiki.org/x", "https://www.youtube.com/x",
            "https://long.example/" + "x" * 501, at_limit,
            "https://second.example/b",
        ]
        transport = FakeTransport().add(API, 200, {"query": {"pages": [
            {"extlinks": [{"url": url} for url in urls]}
        ]}})
        evidence = evidence_for(transport, Candidate("A", "", "https://en.wikipedia.org/wiki/A", "Wiki"), language="en", timeout=7)
        self.assertEqual([item.url for item in evidence], [
            "https://first.example/a", at_limit, "https://second.example/b",
        ])
        self.assertEqual(len(transport.calls), 1)

    def test_extlinks_filter_and_limit(self):
        urls = ["//one.example/a", "https://sub.one.example/b", "https://en.wikipedia.org/wiki/X",
                "https://commons.wikimedia.org/x", "https://www.youtube.com/x", "javascript:alert(1)",
                "https://long.example/" + "x" * 501]
        urls += [f"https://site{i}.example/a" for i in range(10)]
        transport = FakeTransport().add(API, 200, {"query": {"pages": [{"extlinks": [{"url": u} for u in urls]}]}})
        evidence = evidence_for(transport, Candidate("A", "", "https://en.wikipedia.org/wiki/A_B", "Wiki"), language="en", timeout=7)
        self.assertEqual(len(evidence), 8)
        self.assertEqual([item.url for item in evidence], [
            "https://one.example/a", *[f"https://site{i}.example/a" for i in range(7)]
        ])
        call = transport.calls[0]
        self.assertEqual(parse_qs(urlsplit(call["url"]).query)["titles"], ["A B"])
        self.assertEqual(call["headers"]["User-Agent"], USER_AGENT)
        self.assertEqual(call["timeout"], 7)

    def test_search_builds_escaped_article_and_strips_html(self):
        transport = FakeTransport().add(API, 200, {"query": {"search": [{"title": "Some topic/é", "snippet": '<span>One</span> &amp; two ' + 'x' * 400}]}})
        evidence = evidence_for(transport, Candidate("News", "", "https://news.example/a", "News"), language="en", timeout=20)
        self.assertEqual(evidence[0].url, "https://en.wikipedia.org/wiki/Some_topic%2F%C3%A9")
        self.assertTrue(evidence[0].snippet.startswith("One & two"))
        self.assertLessEqual(len(evidence[0].snippet), 300)
        self.assertNotIn("<", evidence[0].snippet)
        self.assertNotIn(">", evidence[0].snippet)
        query = parse_qs(urlsplit(transport.calls[0]["url"]).query)
        self.assertEqual(query["srsearch"], ["News"])
        self.assertEqual(query["srlimit"], ["3"])

    def test_search_keeps_distinct_articles_and_skips_bad_results(self):
        results = [
            {"title": "First", "snippet": "<b>One</b>"},
            None, {"title": " "}, {"title": 42},
            {"title": "Second", "snippet": "Two"},
            {"title": "First", "snippet": "Duplicate"},
            {"title": "Third", "snippet": "Three"},
        ]
        transport = FakeTransport().add(API, 200, {"query": {"search": results}})
        evidence = evidence_for(transport, Candidate("News", "", "https://news.example/a", "News"), language="en", timeout=20)
        self.assertEqual([(item.url, item.snippet) for item in evidence], [
            ("https://en.wikipedia.org/wiki/First", "One"),
            ("https://en.wikipedia.org/wiki/Second", "Two"),
            ("https://en.wikipedia.org/wiki/Third", "Three"),
        ])

    def test_empty_results_return_no_evidence(self):
        cases = (
            (Candidate("A", "", "https://en.wikipedia.org/wiki/A", "Wiki"), {"query": {"pages": [{"extlinks": []}]}}),
            (Candidate("A", "", "https://en.wikipedia.org/wiki/A", "Wiki"), {"query": {"pages": [{}]}}),
            (Candidate("News", "", "https://news.example/a", "News"), {"query": {"search": []}}),
        )
        for candidate, body in cases:
            with self.subTest(body=body):
                self.assertEqual(evidence_for(FakeTransport().add(API, 200, body), candidate, language="en", timeout=20), ())

    def test_extlinks_drop_other_wikimedia_projects(self):
        urls = ["https://en.wikinews.org/x", "https://en.wikisource.org/x", "https://en.wikiquote.org/x",
                "https://wikimediafoundation.org/x", "https://kept.example/a"]
        transport = FakeTransport().add(API, 200, {"query": {"pages": [{"extlinks": [{"url": u} for u in urls]}]}})
        evidence = evidence_for(transport, Candidate("A", "", "https://en.wikipedia.org/wiki/A", "Wiki"), language="en", timeout=20)
        self.assertEqual([item.url for item in evidence], ["https://kept.example/a"])

    def test_wikipedia_url_without_page_title_is_an_error(self):
        candidate = Candidate("A", "", "https://en.wikipedia.org/w/index.php?title=A", "Wiki")
        with self.assertRaises(SourceError):
            evidence_for(FakeTransport(), candidate, language="en", timeout=20)

    def test_fetch_and_shape_failures(self):
        candidate = Candidate("A", "", "https://news.example/a", "News")
        for status, body in ((500, b""), (200, b"invalid"), (200, {}), (200, {"query": {"search": {}}})):
            with self.subTest(body=body), self.assertRaises(SourceError):
                evidence_for(FakeTransport().add(API, status, body), candidate, language="en", timeout=20)
