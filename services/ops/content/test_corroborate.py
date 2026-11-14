"""Đối chiếu chỉ dùng phản hồi API qua transport giả."""
import unittest
from urllib.parse import parse_qs, urlsplit

from content.corroborate import evidence_for
from content.http import USER_AGENT
from content.sources import Candidate, SourceError
from content.test_support import FakeTransport

API = "https://en.wikipedia.org/w/api.php"


class EvidenceTest(unittest.TestCase):
    def test_extlinks_filter_and_limit(self):
        urls = ["//one.example/a", "https://sub.one.example/b", "https://en.wikipedia.org/wiki/X",
                "https://commons.wikimedia.org/x", "https://www.youtube.com/x", "javascript:alert(1)",
                "https://long.example/" + "x" * 501]
        urls += [f"https://site{i}.example/a" for i in range(10)]
        transport = FakeTransport().add(API, 200, {"query": {"pages": [{"extlinks": [{"url": u} for u in urls]}]}})
        evidence = evidence_for(transport, Candidate("A", "", "https://en.wikipedia.org/wiki/A_B", "Wiki"), language="en", timeout=7)
        self.assertEqual(len(evidence), 8)
        self.assertEqual(evidence[0].url, "https://one.example/a")
        self.assertEqual(evidence[1].url, "https://site0.example/a")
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

    def test_fetch_and_shape_failures(self):
        candidate = Candidate("A", "", "https://news.example/a", "News")
        for status, body in ((500, b""), (200, b"invalid"), (200, {}), (200, {"query": {"search": {}}})):
            with self.subTest(body=body), self.assertRaises(SourceError):
                evidence_for(FakeTransport().add(API, status, body), candidate, language="en", timeout=20)
