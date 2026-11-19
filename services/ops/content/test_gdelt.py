"""Kiểm tra GDELT offline."""
import unittest
from urllib.parse import parse_qs, urlsplit

from content.gdelt import GDELT_API, search_articles
from content.http import USER_AGENT
from content.sources import SourceError
from content.test_support import FakeTransport


class GdeltTest(unittest.TestCase):
    def test_query_and_parse(self):
        fake = FakeTransport().add(GDELT_API, 200, {"articles": [
            {"url": "https://news.example/a", "title": "<b>Paris</b> &amp; climate"},
            {"url": "javascript:bad", "title": "bad"}, None,
        ]})
        result = search_articles(fake, 'Paris climate summit: leaders sign historic agreement!', timeout=3)
        self.assertEqual([(item.url, item.title) for item in result], [("https://news.example/a", "Paris & climate")])
        call = fake.calls[0]
        query = parse_qs(urlsplit(call["url"]).query)
        self.assertEqual(query["query"], ["agreement climate historic leaders paris sign"])
        self.assertEqual((query["mode"], query["sort"], query["maxrecords"], query["timespan"]),
                         (["artlist"], ["hybridrel"], ["25"], ["7d"]))
        self.assertEqual(call["headers"]["User-Agent"], USER_AGENT)
        self.assertEqual(call["timeout"], 3)

    def test_short_title_empty_and_invalid(self):
        fake = FakeTransport()
        self.assertEqual(search_articles(fake, 'Paris', timeout=1), [])
        self.assertFalse(fake.calls)
        for body in ({}, {"articles": []}):
            self.assertEqual(search_articles(FakeTransport().add(GDELT_API, 200, body), "Paris climate", timeout=1), [])
        for status, body in ((500, b""), (200, b"limit"), (200, []), (200, {"articles": {}})):
            with self.subTest(body=body), self.assertRaisesRegex(SourceError, "GDELT:"):
                search_articles(FakeTransport().add(GDELT_API, status, body), "Paris climate", timeout=1)
