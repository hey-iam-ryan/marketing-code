"""Đối chiếu chỉ dùng phản hồi API qua transport giả."""
import time
import unittest
from urllib.parse import parse_qs, urlsplit

from content.corroborate import _ref_target, _wikitext_references, evidence_for
from content.http import USER_AGENT
from content.sources import Candidate, SourceError
from content.test_support import FakeTransport

API = "https://en.wikipedia.org/w/api.php"
WIKI = Candidate("Apollo mission", "Moon landing", "https://en.wikipedia.org/wiki/A_B", "Wiki")


def page(content):
    return {"query": {"pages": [{"revisions": [{"slots": {"main": {"content": content}}}]}]}}


class EvidenceTest(unittest.TestCase):
    def test_reference_forms_names_and_context(self):
        text = ("Earlier sentence. '''Apollo''' [[Moon|landing]] {{ignored|x={{nested}}}} "
                "<ref name='x'>{{Cite web |url=https://a.example/a |title=First source}}</ref> "
                "Another claim<ref>[https://b.example/b Second source]</ref>\n"
                "Third claim<ref>https://c.example/c</ref> "
                "Reuse claim<ref name=x /> No link<ref>nothing</ref>")
        refs = _wikitext_references(text)
        self.assertEqual([(url, title) for url, title, _ in refs], [
            ("https://a.example/a", "First source"), ("https://b.example/b", "Second source"),
            ("https://c.example/c", ""), ("https://a.example/a", "First source")])
        self.assertEqual(refs[0][2], "Apollo landing")
        self.assertEqual(refs[-1][2], "Reuse claim")
        self.assertEqual(len(_wikitext_references("x" * 400 + "<ref>https://x.example</ref>")[0][2]), 300)

    def test_large_nested_wikitext_is_bounded(self):
        text = "{{outer|" + "x" * 1_000_000 + "{{nested}}}} Claim<ref>https://a.example</ref>"
        start = time.monotonic()
        self.assertEqual(len(_wikitext_references(text)), 1)
        # Smoke bound only: quadratic parsing of this input takes minutes.
        self.assertLess(time.monotonic() - start, 5.0)
        self.assertEqual(len(_wikitext_references("Fact<ref>https://a.example</ref>" * 600)), 500)

    def test_unclosed_reference_recovers_and_consecutive_refs_reuse_context(self):
        text = ("Broken<ref>bad text. Valid claim [[File:a.jpg|thumb|[[Link]] text]]"
                "<ref>https://a.example</ref>, <ref>https://b.example</ref>")
        self.assertEqual(_wikitext_references(text), [
            ("https://a.example", "", "Valid claim"),
            ("https://b.example", "", "Valid claim"),
        ])
        text = "First<ref>https://a.example</ref> Second<ref>no URL</ref><ref>https://b.example</ref>"
        self.assertEqual(_wikitext_references(text)[-1][2], "Second")

    def test_malformed_reference_bodies_finish_quickly(self):
        # Smoke bound only: the backtracking versions took tens of seconds on these inputs.
        bodies = ("[http://a" * 23000, "{{cite web|" + "|" * 200000,
                  ("[http://" + "x" * 493 + " " * 3400) * 1)
        start = time.monotonic()
        for body in bodies:
            _wikitext_references("Claim<ref>" + body + "</ref>")
        _wikitext_references(("<ref>[http://" + "x" * 493 + " " * 3400 + "</ref>") * 400)
        self.assertLess(time.monotonic() - start, 5.0)

    def test_refs_after_markup_reuse_sentence_but_not_across_paragraphs(self):
        text = ("Apollo 11 landed on the Moon in 1969.<ref>[https://a.example/a A]</ref>"
                "[[File:Apollo11.jpg|thumb|Crew of Apollo 11]]<ref>[https://b.example/b B]</ref>"
                "{{citation needed}}<ref>[https://c.example/c C]</ref>\n"
                "[[File:x.jpg]]<ref>[https://d.example/d D]</ref>")
        self.assertEqual([context for _, _, context in _wikitext_references(text)], [
            "Apollo 11 landed on the Moon in 1969.", "Apollo 11 landed on the Moon in 1969.",
            "Apollo 11 landed on the Moon in 1969.", ""])

    def test_unclosed_file_link_ends_at_line_break(self):
        text = "Broken [[File:a.jpg|thumb text\nKept claim<ref>https://b.example</ref>"
        self.assertEqual(_wikitext_references(text)[0][2], "Kept claim")

    def test_reference_target_length_limits(self):
        url = "https://example.org/" + "x" * (500 - len("https://example.org/"))
        self.assertEqual(_ref_target(f"[{url} title]"), (url, "title"))
        self.assertEqual(_ref_target(f"{{{{cite web|url={url}x|title=long}}}}"), ("", ""))
        self.assertEqual(_ref_target(f"{{{{cite web|url={url}|title=" + "t" * 400 + "}}"), (url, "t" * 300))
        self.assertEqual(_ref_target("x" * 4000 + " https://example.org"), ("", ""))

    def test_wikipedia_ranks_and_filters_references(self):
        text = ("Unrelated history<ref>{{cite web|url=https://first.example/a|title=First}}</ref> "
                "Apollo Moon landing<ref>{{cite web|url=https://best.example/a|title=Best}}</ref> "
                "Apollo Moon landing<ref>[https://sub.best.example/b duplicate]</ref> "
                "Apollo Moon landing<ref>[https://en.wikipedia.org/wiki/X wiki]</ref> "
                "Apollo Moon landing<ref>[https://www.youtube.com/x blocked]</ref> "
                "Apollo Moon landing<ref>{{cite web|url=javascript:alert(1)|title=bad}}</ref> "
                "Apollo Moon landing<ref>[https://long.example/" + "x" * 501 + " long]</ref>")
        transport = FakeTransport().add(API, 200, page(text))
        result = evidence_for(transport, WIKI, language="en", timeout=7)
        self.assertEqual([item.url for item in result], ["https://best.example/a", "https://first.example/a"])
        self.assertEqual((result[0].title, result[0].snippet), ("Best", "Apollo Moon landing"))
        call = transport.calls[0]
        query = parse_qs(urlsplit(call["url"]).query)
        self.assertEqual(query["titles"], ["A B"])
        self.assertEqual((query["prop"], query["rvprop"], query["rvslots"]), (["revisions"], ["content"], ["main"]))
        self.assertNotIn("extlinks", query)
        self.assertEqual(call["headers"]["User-Agent"], USER_AGENT)
        self.assertEqual(call["timeout"], 7)
        self.assertEqual(len(transport.calls), 1)

    def test_wikipedia_limit_missing_and_invalid_payloads(self):
        refs = " ".join(f"Fact<ref>[https://site{i}.example/a title]</ref>" for i in range(10))
        self.assertEqual(len(evidence_for(FakeTransport().add(API, 200, page(refs)), WIKI, language="en", timeout=1)), 8)
        self.assertEqual(evidence_for(FakeTransport().add(API, 200, {"query": {"pages": [{"missing": True}]}}), WIKI, language="en", timeout=1), ())
        for body in ({}, {"query": {"pages": []}}, {"query": {"pages": [{}]}}, page(None), {"query": {"pages": [{"revisions": {}}]}}):
            with self.subTest(body=body), self.assertRaises(SourceError):
                evidence_for(FakeTransport().add(API, 200, body), WIKI, language="en", timeout=1)
        with self.assertRaises(SourceError):
            evidence_for(FakeTransport(), Candidate("A", "", "https://en.wikipedia.org/w/index.php", "Wiki"), language="en", timeout=1)

    def test_rss_matches_proper_names_and_deduplicates_domains(self):
        candidate = Candidate("Government signs Paris climate deal", "", "https://bbc.example/a", "BBC")
        pool = [candidate,
                Candidate("Leaders sign Paris climate deal", "Guardian summary", "https://guardian.example/a", "Guardian"),
                Candidate("Officials sign Paris climate deal", "", "https://sub.guardian.example/b", "Guardian"),
                Candidate("Officials sign Paris climate deal", "", "https://bbc.example/b", "BBC"),
                Candidate("Officials sign climate deal", "", "https://ordinary.example/a", "Other"),
                *[Candidate("Officials sign Paris climate deal", "s" * 400, f"https://site{i}.example/a", "Other") for i in range(5)]]
        transport = FakeTransport().add(API, 200, {"query": {"search": [{"title": "Paris", "snippet": "<b>Wiki</b>"}]}})
        result = evidence_for(transport, candidate, language="en", timeout=1, pool=pool)
        self.assertEqual([e.url for e in result], ["https://guardian.example/a", "https://site0.example/a", "https://site1.example/a", "https://en.wikipedia.org/wiki/Paris"])
        self.assertEqual(result[0].snippet, "Guardian summary")
        self.assertEqual(len(result[1].snippet), 300)
        query = parse_qs(urlsplit(transport.calls[0]["url"]).query)
        self.assertEqual(query["srlimit"], ["3"])
        self.assertEqual(query["srsearch"], [candidate.title])

    def test_search_filters_bad_results_and_fetch_errors(self):
        candidate = Candidate("News", "", "https://news.example/a", "News")
        results = [{"title": "Some topic/é", "snippet": '<span>One</span> &amp; two ' + 'x' * 400}, None, {"title": " "}, {"title": 42}, {"title": "Some topic/é"}]
        result = evidence_for(FakeTransport().add(API, 200, {"query": {"search": results}}), candidate, language="en", timeout=20)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].url, "https://en.wikipedia.org/wiki/Some_topic%2F%C3%A9")
        self.assertTrue(result[0].snippet.startswith("One & two"))
        self.assertLessEqual(len(result[0].snippet), 300)
        for status, body in ((500, b""), (200, b"invalid"), (200, {}), (200, {"query": {"search": {}}})):
            with self.subTest(body=body), self.assertRaises(SourceError):
                evidence_for(FakeTransport().add(API, status, body), candidate, language="en", timeout=20)


class GdeltEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.candidate = Candidate("Government signs Paris climate deal", "", "https://bbc.example/a", "BBC")
        self.title = "Leaders sign Paris climate deal"
        self.gdelt = "https://api.gdeltproject.org/"

    def run_evidence(self, fake, **kwargs):
        return evidence_for(fake, self.candidate, language="en", timeout=1, **kwargs)

    def test_filters_and_caps_gdelt_only(self):
        urls = ["https://bbc.example/other", "https://youtube.com/a", "https://news.google.com/a",
                "https://foo.blogspot.com/a", "https://baijiahao.baidu.com/a", "https://miragenews.com/a",
                "https://good.example/a", "https://sub.good.example/b", "https://second.example/a",
                "https://third.example/a", "https://fourth.example/a"]
        articles = [{"url": url, "title": self.title} for url in urls]
        articles.insert(6, {"url": "https://wrong.example/a", "title": "Completely unrelated article"})
        fake = FakeTransport().add(self.gdelt, 200, {"articles": articles}).add(API, 200, {"query": {"search": []}})
        result = self.run_evidence(fake)
        self.assertEqual([item.url for item in result], ["https://good.example/a", "https://second.example/a", "https://third.example/a"])
        self.assertTrue(all(item.snippet == "" for item in result))
        self.assertTrue(fake.calls[0]["url"].startswith(self.gdelt))

    def test_pool_skips_gdelt_and_survives_wikipedia_failure(self):
        for url in ("https://foo.blogspot.com/a", "https://baijiahao.baidu.com/a", "https://miragenews.com/a"):
            with self.subTest(url=url):
                pool = [Candidate(self.title, "summary", url, "Publisher")]
                fake = FakeTransport().add(API, 500, b"")
                warnings = []
                result = self.run_evidence(fake, pool=pool, warnings=warnings)
                self.assertEqual([item.url for item in result], [url])
                self.assertTrue(warnings and "Wikipedia" in warnings[0])
                self.assertFalse(any(call["url"].startswith(self.gdelt) for call in fake.calls))

    def test_gdelt_evidence_survives_wikipedia_failure(self):
        fake = FakeTransport().add(self.gdelt, 200, {"articles": [{"url": "https://other.example/a", "title": self.title}]}).add(API, 500, b"")
        warnings = []
        result = self.run_evidence(fake, warnings=warnings)
        self.assertEqual([item.url for item in result], ["https://other.example/a"])
        self.assertTrue(warnings and "Wikipedia" in warnings[0])

    def test_gdelt_failure_keeps_wikipedia_and_warns(self):
        from content.http import gdelt_throttled
        fake = FakeTransport().add(self.gdelt, 200, b"Please limit requests").add(API, 200, {"query": {"search": [{"title": "Paris"}]}})
        sleeps = []
        wrapped = gdelt_throttled(fake, sleep=sleeps.append, clock=lambda: 0, retry_delay=10, min_interval=0)
        warnings = []
        result = self.run_evidence(wrapped, warnings=warnings)
        self.assertEqual([item.url for item in result], ["https://en.wikipedia.org/wiki/Paris"])
        self.assertEqual(sleeps, [10])
        self.assertEqual(sum(call["url"].startswith(self.gdelt) for call in fake.calls), 2)
        self.assertTrue(warnings and "GDELT" in warnings[0])

    def test_failures_without_evidence_raise_and_disabled_skips(self):
        fake = FakeTransport().add(self.gdelt, 500, b"").add(API, 500, b"")
        with self.assertRaisesRegex(SourceError, "GDELT.*Wikipedia"):
            self.run_evidence(fake)
        fake = FakeTransport().add(API, 200, {"query": {"search": []}})
        self.assertEqual(self.run_evidence(fake, gdelt_enabled=False), ())
        self.assertEqual(len(fake.calls), 1)
