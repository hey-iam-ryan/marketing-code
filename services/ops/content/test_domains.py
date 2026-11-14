"""Test chuẩn hóa tên miền: cùng ngữ nghĩa ``scripts/scene_script._source_key``."""
import importlib.util
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.domains import distinct_hosts, registrable_domain, source_host, source_key  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]

CASES = [
    "https://example.org/a",
    "example.org/a",
    "https://www.example.org/a",
    "https://example.org:8443/a",
    "http://EXAMPLE.ORG./a",
    "example.org",
    "www.example.org",
    "không phải url",
]


def _scene_script():
    path = ROOT / "scripts" / "scene_script.py"
    spec = importlib.util.spec_from_file_location("scene_script_for_parity", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except ImportError:
        return None
    return module


class DomainTest(unittest.TestCase):
    def test_host_rules(self):
        self.assertEqual(source_key("https://www.example.org/a"), "example.org")
        self.assertEqual(source_key("example.org/a"), "example.org")
        self.assertEqual(source_key("https://example.org:8443/a"), "example.org")
        self.assertEqual(source_key("http://EXAMPLE.ORG./a"), "example.org")

    def test_source_host_rejects_plain_words(self):
        self.assertEqual(source_host("theo lời kể"), "")
        self.assertEqual(source_host("BBC"), "")
        self.assertEqual(source_host("example.org"), "example.org")

    def test_distinct_hosts(self):
        self.assertEqual(
            distinct_hosts(
                ["https://a.example/x", "https://www.a.example/y", "b.example/z"]
            ),
            {"a.example", "b.example"},
        )

    def test_registrable_domains_group_subdomains_and_common_cctlds(self):
        self.assertEqual(
            distinct_hosts([
                "https://en.wikipedia.org/a", "https://vi.wikipedia.org/b",
                "https://news.bbc.co.uk/a", "https://bbc.co.uk/b",
                "https://news.vnexpress.com.vn/a", "https://vnexpress.com.vn/b",
            ]),
            {"wikipedia.org", "bbc.co.uk", "vnexpress.com.vn"},
        )

    def test_ip_addresses_and_localhost(self):
        self.assertEqual(
            distinct_hosts(["http://10.1.1.1/a", "http://10.2.1.1/b"]),
            {"10.1.1.1", "10.2.1.1"},
        )
        self.assertEqual(registrable_domain("2001:db8::1"), "2001:db8::1")
        self.assertEqual(source_host("http://[2001:db8::1]/a"), "2001:db8::1")
        self.assertEqual(source_host("http://localhost/a"), "")

    def test_japanese_second_level_domains_remain_distinct(self):
        self.assertEqual(
            distinct_hosts(["https://foo.ne.jp", "https://bar.ne.jp",
                            "https://foo.or.jp", "https://foo.go.jp"]),
            {"foo.ne.jp", "bar.ne.jp", "foo.or.jp", "foo.go.jp"},
        )

    def test_parity_with_scene_script(self):
        module = _scene_script()
        if module is None:
            self.skipTest("thiếu PyYAML nên không import được scripts/scene_script.py")
        for source in CASES:
            with self.subTest(source=source):
                self.assertEqual(source_key(source), module._source_key(source))


if __name__ == "__main__":
    unittest.main()
