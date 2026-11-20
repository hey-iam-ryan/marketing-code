"""Test CLI ``python -m content``: in top chuyện, JSON, lỗi cấu hình và lệnh tài nguyên."""
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content import assets  # noqa: E402
from content.__main__ import main  # noqa: E402
from content.test_support import FakeTransport, openrouter_envelope  # noqa: E402

try:
    import yaml  # noqa: F401
except ImportError:  # pragma: no cover
    yaml = None

ONTHISDAY_URL = "https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/selected/11/11"
FEED_URL = "https://news.example.org/rss"
API_URL = "https://openrouter.ai/api/v1/chat/completions"
UPLOAD_URL = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Example.jpg"
MODEL = "openrouter/test-model:free"
KEY = "test-key-not-real"

ONTHISDAY = {
    "selected": [
        {"text": "Chuyện một", "year": 1901, "pages": [{"content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/A"}}}]},
        {"text": "Chuyện hai", "year": 1902, "pages": [{"content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/B"}}}]},
    ]
}
RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>Báo Thử</title>
<item><title>Chuyện RSS</title><link>https://news.example.org/a</link>
<description>Mô tả</description></item></channel></rss>"""

SCORES = {
    "candidates": [
        {
            "id": "c1",
            "score": 5,
            "story": 4,
            "hook": "Tình tiết một",
            "reason": "hay",
            "facts": [
                {
                    "text": "Tình tiết một",
                    "sources": ["https://en.wikipedia.org/wiki/A", "https://b.example/y"],
                }
            ],
        },
        {
            "id": "c2",
            "score": 4,
            "story": 2,
            "hook": "Tình tiết hai",
            "reason": "khá",
            "facts": [
                {
                    "text": "Tình tiết hai",
                    "sources": ["https://news.example.org/a", "https://en.wikipedia.org/wiki/News"],
                }
            ],
        },
    ]
}


def transport_for_stories():
    transport = FakeTransport()
    transport.add(ONTHISDAY_URL, 200, ONTHISDAY)
    transport.add(FEED_URL, 200, RSS)
    transport.add("https://en.wikipedia.org/w/api.php?action=query&format=json&formatversion=2&titles=", 200, {"query": {"pages": [{"revisions": [{"slots": {"main": {"content": "Fact<ref>[https://b.example/y source]</ref>"}}}]}]}})
    transport.add("https://en.wikipedia.org/w/api.php?action=query&format=json&formatversion=2&list=search", 200, {"query": {"search": [{"title": "News", "snippet": "Mô tả"}]}})
    transport.add(API_URL, 200, openrouter_envelope(json.dumps(SCORES)))
    return transport


REDDIT_URL = "https://www.reddit.com/r/nottheonion/top.json"
WIKIPEDIA_SEARCH = (
    "https://en.wikipedia.org/w/api.php?action=query&format=json&formatversion=2&list=search"
)
REDDIT = {
    "data": {
        "children": [
            {
                "data": {
                    "title": "Odd story one",
                    "url_overridden_by_dest": "https://one.example/story",
                    "permalink": "/r/nottheonion/comments/1/odd/",
                    "selftext": "",
                    "over_18": False,
                }
            }
        ]
    }
}
TREND_SCORES = {
    "candidates": [
        {
            "id": "c1",
            "score": 4,
            "story": 3,
            "hook": "Tình tiết trending",
            "reason": "hay",
            "facts": [
                {
                    "text": "Tình tiết trending",
                    "sources": [
                        "https://one.example/story",
                        "https://en.wikipedia.org/wiki/News",
                    ],
                }
            ],
        }
    ]
}


def env():
    return {
        "OPENROUTER_API_KEY": KEY,
        "MODEL_CHEAP": MODEL,
        "STORY_LLM_MAX_REQUESTS": "1",
        "STORY_TREND_ENABLED": "0",
    }


def trend_env():
    return {
        **env(),
        "STORY_TREND_ENABLED": "1",
        "STORY_TREND_YOUTUBE": "0",
        "STORY_TREND_GOOGLE_TRENDS": "0",
        "STORY_TREND_REDDIT": "1",
        "STORY_TREND_REDDIT_SUBREDDITS": "nottheonion",
        "STORY_TREND_NEWS": "0",
        "STORY_RSS_FEEDS": FEED_URL,
    }


class StoriesCliTest(unittest.TestCase):
    def test_main_wraps_only_default_transport(self):
        default, wrapped, injected = object(), object(), FakeTransport()
        with unittest.mock.patch("content.__main__.default_transport", return_value=default) as make_default, \
             unittest.mock.patch("content.__main__.wikimedia_throttled", return_value=wrapped) as throttle, \
             unittest.mock.patch("content.__main__.gdelt_throttled", side_effect=lambda value: value) as gdelt_throttle, \
             unittest.mock.patch("content.__main__._run_stories", return_value=0) as run:
            self.assertEqual(main(["stories"], environ={}), 0)
            make_default.assert_called_once_with()
            throttle.assert_called_once_with(default)
            gdelt_throttle.assert_called_once_with(wrapped)
            self.assertIs(run.call_args.kwargs["transport"], wrapped)
            self.assertEqual(main(["stories"], transport=injected, environ={}), 0)
            self.assertEqual(make_default.call_count, 1)
            self.assertEqual(throttle.call_count, 1)
            self.assertIs(run.call_args.kwargs["transport"], injected)

    def run_cli(self, argv, transport=None, environ=None):
        out, err = io.StringIO(), io.StringIO()
        code = main(
            argv,
            transport=transport or FakeTransport(),
            environ=env() if environ is None else environ,
            out=out,
            err=err,
        )
        return code, out.getvalue(), err.getvalue()

    def test_gdelt_can_be_disabled(self):
        for setting in ("0", "1"):
            with self.subTest(setting=setting):
                transport = FakeTransport().add(FEED_URL, 200, RSS.replace("Chuyện RSS", "Government signs Paris climate deal"))
                transport.add(WIKIPEDIA_SEARCH, 200, {"query": {"search": [{"title": "News"}]}})
                transport.add(API_URL, 200, openrouter_envelope(json.dumps(SCORES)))
                self.run_cli(["stories", "--limit", "1", "--no-wikipedia", "--rss", FEED_URL],
                             transport=transport, environ={**env(), "STORY_GDELT_ENABLED": setting})
                self.assertTrue(any(call["url"].startswith(WIKIPEDIA_SEARCH) for call in transport.calls))
                self.assertEqual(any(call["url"].startswith("https://api.gdeltproject.org/") for call in transport.calls), setting == "1")

    def test_feed_budget_configuration(self):
        with unittest.mock.patch("content.__main__.source_stories", return_value=unittest.mock.Mock(warnings=(), stories=())) as source:
            self.run_cli(["stories"], environ={**env(), "STORY_FEED_BUDGET_SECONDS": "12.5"})
            self.assertEqual(source.call_args.kwargs["feed_budget_seconds"], 12.5)
        for value in ("0", "nan", "oops"):
            fake = FakeTransport()
            code, _, err = self.run_cli(["stories"], transport=fake, environ={**env(), "STORY_FEED_BUDGET_SECONDS": value})
            self.assertEqual(code, 2)
            self.assertIn("STORY_FEED_BUDGET_SECONDS", err)
            self.assertFalse(fake.calls)

    def test_unknown_story_provider_exits_2_without_network(self):
        transport = FakeTransport()
        code, _, err = self.run_cli(["stories"], transport=transport, environ={"STORY_LLM_PROVIDER": "unknown"})
        self.assertEqual(code, 2)
        self.assertIn("STORY_LLM_PROVIDER", err)
        self.assertEqual(transport.calls, [])

    def test_prints_top_stories_with_facts_and_sources(self):
        transport = transport_for_stories()
        code, out, err = self.run_cli(
            ["stories", "--limit", "2", "--top", "2", "--rss", FEED_URL, "--today", "2026-11-11"],
            transport=transport,
        )
        self.assertEqual(code, 0, err)
        self.assertIn("Top 2", out)
        self.assertIn("Chuyện một", out)
        self.assertIn("Tình tiết một", out)
        self.assertIn("https://en.wikipedia.org/wiki/A", out)
        self.assertNotIn(KEY, out)
        self.assertNotIn(KEY, err)

    def test_acceptance_shape_ten_candidates_to_top_five(self):
        """Đúng hình dạng nghiệm thu T030: 10 ứng viên -> top 5, in người đọc và JSON."""
        selected = [
            {
                "text": f"Chuyện {index}",
                "year": 1900 + index,
                "pages": [
                    {"content_urls": {"desktop": {"page": f"https://en.wikipedia.org/wiki/S{index}"}}}
                ],
            }
            for index in range(1, 11)
        ]
        points = (3, 5, 2, 4, 1, 5, 3, 2, 4, 1)
        scores = {
            "candidates": [
                {
                    "id": f"c{index}",
                    "score": score,
                    "story": 3,
                    "hook": f"Tình tiết {index}",
                    "reason": "lý do",
                    "facts": [
                        {
                            "text": f"Tình tiết {index}",
                            "sources": [
                                f"https://en.wikipedia.org/wiki/S{index}",
                                f"https://nguon-{index}.example/bai",
                            ],
                        }
                    ],
                }
                for index, score in enumerate(points, start=1)
            ]
        }
        empty_feed = (
            '<?xml version="1.0"?><rss version="2.0"><channel><title>Báo Thử</title></channel></rss>'
        )
        transport = FakeTransport()
        transport.add(ONTHISDAY_URL, 200, {"selected": selected})
        from urllib.parse import parse_qs, urlsplit
        def evidence_route(call):
            title = parse_qs(urlsplit(call["url"]).query)["titles"][0]
            index = int(title[1:])
            return 200, json.dumps({"query": {"pages": [{"revisions": [{"slots": {"main": {"content": f"Fact<ref>[https://nguon-{index}.example/bai source]</ref>"}}}]}]}}).encode()
        transport.add_callable("https://en.wikipedia.org/w/api.php?action=query&format=json&formatversion=2&titles=", evidence_route)
        transport.add(FEED_URL, 200, empty_feed)
        transport.add(API_URL, 200, openrouter_envelope(json.dumps(scores)))

        argv = ["stories", "--limit", "10", "--top", "5", "--rss", FEED_URL, "--today", "2026-11-11"]
        code, out, err = self.run_cli(argv, transport=transport)
        self.assertEqual(code, 0, err)
        self.assertIn("Ứng viên đã lấy: 10", out)
        self.assertIn("Top 5", out)
        self.assertEqual(out.count("   Nguồn: https://en.wikipedia.org/wiki/S"), 5)

        code, out, err = self.run_cli(argv + ["--json"], transport=transport)
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["candidates_seen"], 10)
        self.assertEqual([story["rank"] for story in payload["stories"]], [1, 2, 3, 4, 5])
        self.assertEqual(
            [story["id"] for story in payload["stories"]], ["c2", "c6", "c4", "c9", "c1"]
        )
        self.assertTrue(all(story["facts"] for story in payload["stories"]))

    def test_json_output_is_stable(self):
        transport = transport_for_stories()
        code, out, _ = self.run_cli(
            [
                "stories",
                "--limit",
                "2",
                "--top",
                "2",
                "--rss",
                FEED_URL,
                "--today",
                "2026-11-11",
                "--json",
            ],
            transport=transport,
        )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(set(payload), {"candidates_seen", "warnings", "stories"})
        self.assertEqual(payload["stories"][0]["rank"], 1)
        self.assertEqual(payload["stories"][0]["facts"][0]["sources"][0], "https://en.wikipedia.org/wiki/A")

    def test_prints_trend_column_and_trend_sources(self):
        transport = FakeTransport()
        transport.add(REDDIT_URL, 200, REDDIT)
        transport.add(WIKIPEDIA_SEARCH, 200, {"query": {"search": [{"title": "News", "snippet": "nguồn"}]}})
        transport.add(FEED_URL, 200, '<?xml version="1.0"?><rss version="2.0"><channel><title>Báo Thử</title></channel></rss>')
        transport.add(API_URL, 200, openrouter_envelope(json.dumps(TREND_SCORES)))

        argv = ["stories", "--limit", "1", "--top", "1", "--no-wikipedia"]
        code, out, err = self.run_cli(argv, transport=transport, environ=trend_env())
        self.assertEqual(code, 0, err)
        self.assertIn("xu hướng 1.00", out)
        self.assertIn("Nguồn xu hướng: Reddit r/nottheonion", out)

        code, out, err = self.run_cli(argv + ["--json"], transport=transport, environ=trend_env())
        self.assertEqual(code, 0, err)
        story = json.loads(out)["stories"][0]
        self.assertEqual(story["trend_score"], 1.0)
        self.assertEqual(story["trend_sources"], ["Reddit r/nottheonion"])
        self.assertEqual(story["final_score"], 7.3)
        self.assertEqual(story["score"], 4)

    def test_missing_env_returns_2_without_network(self):
        transport = FakeTransport()
        code, _, err = self.run_cli(
            ["stories", "--limit", "1", "--no-wikipedia"],
            transport=transport,
            environ={},
        )
        self.assertEqual(code, 2)
        self.assertIn("OPENROUTER_API_KEY", err)
        self.assertEqual(transport.calls, [])

    def test_invalid_timeout_and_max_bytes_are_clean(self):
        cases = (
            ["stories", "--timeout", "0", "--limit", "1", "--no-wikipedia"],
            ["stories", "--timeout", "abc", "--limit", "1", "--no-wikipedia"],
            ["assets-fetch", "--package", "pkg", "--query", "x", "--max-bytes", "0"],
            ["assets-fetch", "--package", "pkg", "--query", "x", "--timeout", "-1"],
        )
        for argv in cases:
            with self.subTest(argv=argv):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as ctx:
                    main(argv, transport=FakeTransport(), environ=env())
                self.assertNotEqual(ctx.exception.code, 0)
                self.assertNotIn("Traceback", stderr.getvalue())

    def test_assets_fetch_oserror_is_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = pathlib.Path(tmp) / "vn-0001"
            out, err = io.StringIO(), io.StringIO()
            with unittest.mock.patch.object(
                assets, "fetch_commons_asset", side_effect=OSError("disk full")
            ):
                code = main(
                    ["assets-fetch", "--package", str(package), "--query", "x"],
                    transport=FakeTransport(),
                    out=out,
                    err=err,
                )
        self.assertEqual(code, 1)
        self.assertIn("disk full", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_without_verified_stories_returns_1(self):
        transport = FakeTransport()
        transport.add(ONTHISDAY_URL, 200, ONTHISDAY)
        transport.add(FEED_URL, 200, RSS)
        single_source = {
            "candidates": [
                {
                    "id": "c1",
                    "score": 5,
                    "story": 3,
                    "hook": "chỉ một nguồn",
                    "reason": "hay",
                    "facts": [
                        {"text": "chỉ một nguồn", "sources": ["https://en.wikipedia.org/wiki/A"]}
                    ],
                }
            ]
        }
        transport.add(API_URL, 200, openrouter_envelope(json.dumps(single_source)))
        code, out, _ = self.run_cli(
            ["stories", "--limit", "1", "--rss", FEED_URL, "--today", "2026-11-11"],
            transport=transport,
        )
        self.assertEqual(code, 1)
        self.assertIn("Không có chuyện", out)


@unittest.skipUnless(yaml is not None, "cần PyYAML để đọc sidecar YAML")
class AssetsCliTest(unittest.TestCase):
    def test_assets_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = pathlib.Path(tmp) / "vn-0001"
            (package / "assets").mkdir(parents=True)
            (package / "assets" / "photo.jpg").write_bytes(b"photo")
            (package / "assets" / "assets.yaml").write_text(
                "assets:\n"
                "  - file: photo.jpg\n"
                "    source: https://example.org/a\n"
                "    license: cc-by\n"
                "    credit: Tác giả\n",
                encoding="utf-8",
            )
            out, err = io.StringIO(), io.StringIO()
            code = main(["assets-check", str(package)], out=out, err=err)
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("1 tài nguyên hợp lệ", out.getvalue())

    def test_assets_fetch_writes_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = pathlib.Path(tmp) / "vn-0001"
            commons = {
                "query": {
                    "pages": [
                        {
                            "pageid": 1,
                            "index": 0,
                            "title": "File:Example.jpg",
                            "imageinfo": [
                                {
                                    "url": UPLOAD_URL,
                                    "descriptionurl": "https://commons.wikimedia.org/wiki/File:Example.jpg",
                                    "mime": "image/jpeg",
                                    "size": 11,
                                    "extmetadata": {
                                        "LicenseShortName": {"value": "Public domain"},
                                        "Artist": {"value": "Tác giả"},
                                    },
                                }
                            ],
                        }
                    ]
                }
            }
            transport = FakeTransport()
            transport.add("https://commons.wikimedia.org/w/api.php", 200, commons)
            transport.add(UPLOAD_URL, 200, b"image-bytes")
            out, err = io.StringIO(), io.StringIO()
            code = main(
                [
                    "assets-fetch",
                    "--package",
                    str(package),
                    "--query",
                    "Example",
                    "--json",
                ],
                transport=transport,
                out=out,
                err=err,
            )
            self.assertEqual(code, 0, err.getvalue())
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["license"], "public-domain")
            self.assertTrue(pathlib.Path(payload["sidecar"]).is_file())


if __name__ == "__main__":
    unittest.main()
