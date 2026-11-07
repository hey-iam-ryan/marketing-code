"""Kiểm thử link X Web Intent (T016).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Không gọi mạng: chỉ dựng và giải mã URL.
"""
import pathlib
import sys
import unittest
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from x_intent import (  # noqa: E402
    INTENT_ENDPOINT,
    MAX_TEXT_LENGTH,
    IntentError,
    build_intent,
    build_intent_url,
    contains_link,
)


def text_param(url):
    return parse_qs(urlsplit(url).query)["text"][0]


class BuildIntentUrlTest(unittest.TestCase):
    def test_opens_exact_approved_text(self):
        text = "Bài đã duyệt: 100% xong\n#marketing #ai"

        url = build_intent_url(text)

        self.assertTrue(url.startswith(INTENT_ENDPOINT + "?"))
        self.assertEqual(text_param(url), text)

    def test_encodes_reserved_characters(self):
        text = "a&b=c?d#e+f"

        url = build_intent_url(text)

        self.assertEqual(text_param(url), text)
        self.assertNotIn("#e", url)
        self.assertNotIn(" ", url)

    def test_keeps_unicode_and_emoji(self):
        text = "Xin chào 👋 Việt Nam"

        self.assertEqual(text_param(build_intent_url(text)), text)

    def test_exact_max_length_is_allowed(self):
        text = "x" * MAX_TEXT_LENGTH

        self.assertEqual(text_param(build_intent_url(text)), text)

    def test_over_max_length_is_blocked(self):
        with self.assertRaises(IntentError):
            build_intent_url("x" * (MAX_TEXT_LENGTH + 1))

    def test_empty_or_whitespace_is_blocked(self):
        for text in ("", "   ", "\n\t"):
            with self.subTest(text=text):
                with self.assertRaises(IntentError):
                    build_intent_url(text)

    def test_non_string_is_blocked(self):
        with self.assertRaises(IntentError):
            build_intent_url(None)

    def test_rejects_links_because_x_post_has_no_link(self):
        for text in ("xem https://example.com", "xem http://example.com", "xem www.example.com"):
            with self.subTest(text=text):
                with self.assertRaises(IntentError):
                    build_intent_url(text)

    def test_custom_max_length(self):
        self.assertTrue(build_intent_url("abcd", max_length=4).startswith(INTENT_ENDPOINT))
        with self.assertRaises(IntentError):
            build_intent_url("abcde", max_length=4)


class BuildIntentTest(unittest.TestCase):
    def test_returns_content_id_text_and_url(self):
        link = build_intent("content-1", "Nội dung")

        self.assertEqual(link.content_id, "content-1")
        self.assertEqual(link.text, "Nội dung")
        self.assertEqual(text_param(link.url), "Nội dung")

    def test_empty_content_id_is_blocked(self):
        with self.assertRaises(IntentError):
            build_intent("  ", "Nội dung")


class ContainsLinkTest(unittest.TestCase):
    def test_detects_common_link_forms(self):
        self.assertTrue(contains_link("https://a.vn"))
        self.assertTrue(contains_link("HTTP://A.VN"))
        self.assertTrue(contains_link("www.a.vn"))
        self.assertFalse(contains_link("không có link, chỉ chữ"))


if __name__ == "__main__":
    unittest.main()
