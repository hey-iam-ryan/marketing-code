"""Test kiểm chứng 2 nguồn: loại fact một nguồn và hai đường dẫn cùng tên miền."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.factcheck import (  # noqa: E402
    Fact,
    check_facts,
    is_verified,
    source_summary,
    verified_facts,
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

    def test_allowlist_is_per_url_and_returns_canonical_urls(self):
        candidate = "https://www.a.example/story"
        evidence = "https://b.example/reference"
        invented = Fact("invented", (candidate, "https://b.example/another"))
        self.assertFalse(is_verified(invented, candidate_url=candidate, allowed_sources=[candidate, evidence]))
        valid = Fact("valid", ("http://a.example/story/#part", "//WWW.b.example/reference/#section", "https://evil.example/x"))
        expected = Fact("valid", (candidate, evidence))
        self.assertEqual(verified_facts([valid], candidate_url=candidate, allowed_sources=[candidate, evidence]), (expected,))
        self.assertEqual(check_facts([valid], candidate_url=candidate, allowed_sources=[candidate, evidence]), (expected,))
        self.assertTrue(is_verified(invented, candidate_url=candidate))

    def test_explicit_none_preserves_original_sources_and_legacy_matching(self):
        candidate = "https://a.example/original"
        fact = Fact("legacy", ("a.example/another", "https://b.example/other"))
        self.assertTrue(is_verified(fact, candidate_url=candidate, allowed_sources=None))
        self.assertEqual(verified_facts([fact], candidate_url=candidate, allowed_sources=None), (fact,))
        self.assertEqual(check_facts([fact], candidate_url=candidate, allowed_sources=None), (fact,))

    def test_trend_links_never_count_as_fact_sources(self):
        permalink = "https://www.reddit.com/r/nottheonion/comments/1/odd/"
        watch = "https://www.youtube.com/watch?v=abc"
        article = "https://news.example.org/story"
        self.assertFalse(is_verified(Fact("A", (permalink, article))))
        self.assertFalse(is_verified(Fact("B", (watch, article))))
        self.assertFalse(is_verified(Fact("B2", ("https://redd.it/abc", article))))
        self.assertFalse(
            is_verified(
                Fact("C", (permalink, article)), allowed_sources=[permalink, article]
            )
        )
        # Ứng viên trend không có URL bài báo: chỉ cần hai host bài báo thật, không
        # bắt host Reddit/YouTube phải nằm trong danh sách nguồn.
        self.assertTrue(
            is_verified(
                Fact("D", (article, "https://en.wikipedia.org/wiki/News")),
                candidate_url=permalink,
            )
        )
        self.assertEqual(
            verified_facts(
                [Fact("E", (permalink, article, "https://en.wikipedia.org/wiki/News"))]
            ),
            (Fact("E", (article, "https://en.wikipedia.org/wiki/News")),),
        )

    def test_google_reference_hosts_still_verify(self):
        article = "https://news.example.org/story"
        for reference in (
            "https://books.google.com/books?id=abc",
            "https://research.google.com/pubs/abc.html",
            "https://scholar.google.com/citations?user=abc",
            "https://patents.google.com/patent/US1234567B2/en",
        ):
            with self.subTest(reference=reference):
                fact = Fact("Tài liệu tham khảo", (reference, article))
                self.assertTrue(is_verified(fact))
                self.assertTrue(is_verified(fact, candidate_url=reference))
                self.assertEqual(verified_facts([fact]), (fact,))

    def test_google_trend_and_search_links_never_verify(self):
        article = "https://news.example.org/story"
        for trend in (
            "https://trends.google.com/trends/explore?q=abc",
            "https://trends.google.com/trending/rss?geo=US",
            "https://news.google.com/rss/articles/CBMiabc",
            "https://news.google.com/articles/CBMiabc",
            "https://www.google.com/search?q=abc",
            "https://google.com/search?q=abc",
            "https://www.google.com/url?q=https://news.example.org/story",
            "https://www.google.com/imgres?imgurl=https://news.example.org/x.png",
        ):
            with self.subTest(trend=trend):
                self.assertFalse(
                    is_verified(Fact("Tín hiệu xu hướng", (trend, article)))
                )
                self.assertFalse(
                    is_verified(
                        Fact("Tín hiệu xu hướng", (article,)), candidate_url=trend
                    )
                )

    def test_youtube_short_links_never_verify(self):
        article = "https://news.example.org/story"
        for link in (
            "https://yt.be/abc",
            "https://youtu.be/abc",
            "https://www.youtu.be/abc",
        ):
            with self.subTest(link=link):
                self.assertFalse(is_verified(Fact("Video ngắn", (link, article))))

    def test_check_facts_preserves_order_and_summary(self):
        first = Fact("A", ("https://a.example/x", "https://b.example/y"))
        second = Fact("B", ("https://a.example/z",))
        third = Fact("C", ("https://c.example/x", "https://d.example/y"))
        self.assertEqual(check_facts([first, second, third]), (first, third))
        self.assertEqual(source_summary(first), "a.example, b.example")


if __name__ == "__main__":
    unittest.main()
