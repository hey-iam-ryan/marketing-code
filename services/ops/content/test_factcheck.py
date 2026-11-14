"""Test kiểm chứng 2 nguồn: loại fact một nguồn và hai đường dẫn cùng tên miền."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.factcheck import (  # noqa: E402
    Fact,
    check_facts,
    is_verified,
    normalize_source_url,
    restrict_fact_sources,
    source_summary,
    verified_facts,
)


class NormalizeSourceUrlTest(unittest.TestCase):
    def test_equivalent_urls_share_one_normal_form(self):
        cases = {
            "https://www.example.org/a": "https://example.org/a",
            "https://example.org:443/a": "https://example.org/a",
            "https://example.org/a/": "https://example.org/a",
            "https://example.org/a#section": "https://example.org/a",
            "https://example.org": "https://example.org/",
            "http://example.org:80/": "http://example.org/",
            "https://example.org:8443/a": "https://example.org:8443/a",
            "https://münchen.example/a": "https://xn--mnchen-3ya.example/a",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_source_url(raw), expected)

    def test_credentials_and_non_web_schemes_are_rejected(self):
        for raw in (
            "https://user:secret@example.org/a",
            "https://user@example.org/a",
            "ftp://example.org/a",
            "javascript:alert(1)",
            "mailto:ai@example.org",
            "//example.org/a",
            "https://example.org:99999/a",
            "",
            "   ",
            123,
        ):
            with self.subTest(raw=raw):
                self.assertIsNone(normalize_source_url(raw))


class RestrictFactSourcesTest(unittest.TestCase):
    def test_keeps_only_fetched_urls_after_normalization(self):
        fact = Fact(
            "Tình tiết",
            (
                "https://www.example.org/a/",
                "https://www.example.org/a#duplicate",
                "https://invented.example/x",
                "nguồn không phải URL",
            ),
        )
        restricted = restrict_fact_sources(
            fact, ("https://example.org/a", "https://second.example/b")
        )
        self.assertEqual(restricted.text, "Tình tiết")
        self.assertEqual(restricted.sources, ("https://example.org/a",))

    def test_credentials_cannot_match_even_when_declared(self):
        restricted = restrict_fact_sources(
            Fact("x", ("https://user:secret@example.org/a",)),
            ("https://user:secret@example.org/a",),
        )
        self.assertEqual(restricted.sources, ())

    def test_preserves_order_and_original_allowed_form(self):
        restricted = restrict_fact_sources(
            Fact(
                "x",
                ("https://b.example/y", "https://a.example/x"),
            ),
            ("https://www.a.example/x/", "https://b.example/y"),
        )
        self.assertEqual(
            restricted.sources, ("https://b.example/y", "https://www.a.example/x/")
        )


class FactCheckTest(unittest.TestCase):
    def test_single_source_is_dropped(self):
        fact = Fact("Một tình tiết", ("https://a.example/x",))
        self.assertFalse(is_verified(fact))
        self.assertEqual(verified_facts([fact]), ())

    def test_two_paths_on_one_domain_are_dropped(self):
        fact = Fact(
            "Một tình tiết",
            ("https://a.example/x", "https://a.example/y"),
        )
        self.assertFalse(is_verified(fact))

    def test_two_domains_are_kept(self):
        fact = Fact(
            "Một tình tiết",
            ("https://a.example/x", "https://b.example/y"),
        )
        self.assertTrue(is_verified(fact))
        self.assertEqual(verified_facts([fact]), (fact,))

    def test_www_port_and_scheme_are_normalized(self):
        same_domain = Fact(
            "Cùng tên miền",
            ("a.example:8443/x", "https://www.a.example/y"),
        )
        self.assertFalse(is_verified(same_domain))
        different = Fact(
            "Khác tên miền",
            ("a.example/x", "https://b.example:8443/y"),
        )
        self.assertTrue(is_verified(different))

    def test_non_web_sources_do_not_count(self):
        fact = Fact("Theo lời kể", ("BBC", "nguồn khác"))
        self.assertFalse(is_verified(fact))

    def test_candidate_host_must_match_one_declared_source(self):
        invented = Fact(
            "Hai host bịa",
            ("https://invented-one.example/x", "https://invented-two.example/y"),
        )
        self.assertFalse(
            is_verified(invented, candidate_url="https://en.wikipedia.org/wiki/A")
        )
        mixed = Fact(
            "Một nguồn thật",
            ("https://en.wikipedia.org/wiki/A", "https://invented-two.example/y"),
        )
        self.assertTrue(
            is_verified(mixed, candidate_url="https://en.wikipedia.org/wiki/A")
        )

    def test_candidate_host_matching_normalizes_www_and_port(self):
        fact = Fact(
            "Nguồn thật",
            ("https://www.example.org:8443/a", "https://other.example/b"),
        )
        self.assertTrue(
            is_verified(fact, candidate_url="https://example.org/article")
        )

    def test_subdomains_are_counted_by_registrable_domain(self):
        wiki = "https://en.wikipedia.org/a"
        wiki_sibling = "https://vi.wikipedia.org/b"
        bbc = "https://bbc.co.uk/a"
        self.assertFalse(is_verified(Fact("A", (wiki, wiki_sibling))))
        self.assertTrue(is_verified(Fact("B", (wiki, bbc))))
        self.assertFalse(is_verified(Fact("C", ("https://news.bbc.co.uk/a", bbc))))
        self.assertTrue(
            is_verified(Fact("D", (wiki_sibling, bbc)), candidate_url=wiki)
        )

    def test_check_facts_preserves_order_and_summary(self):
        first = Fact("A", ("https://a.example/x", "https://b.example/y"))
        second = Fact("B", ("https://a.example/z",))
        third = Fact("C", ("https://c.example/x", "https://d.example/y"))
        self.assertEqual(check_facts([first, second, third]), (first, third))
        self.assertEqual(source_summary(first), "a.example, b.example")


if __name__ == "__main__":
    unittest.main()
