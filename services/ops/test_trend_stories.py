"""Test tool tìm chuyện đang lên cho Hermes: cache, hạn mức ngày, làm sạch lỗi.

Không mạng: dây chuyền được thay bằng hàm giả trả ``StoryRun``; cache và hạn mức dùng
thư mục tạm. Lượt chạy thật dùng đúng ``source_stories`` như lệnh ``stories``.
"""
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from content.factcheck import Fact  # noqa: E402
from content.pipeline import DEFAULT_CANDIDATES, Story, StoryRun  # noqa: E402
from content.sources import Candidate  # noqa: E402
from trend_stories import (  # noqa: E402
    MAX_TOP,
    TrendStories,
    TrendStoriesError,
)

NOW = 1_760_000_000.0
HOUR = 3_600.0


def story(index, *, score=5):
    return Story(
        id=f"c{index}",
        candidate=Candidate(
            title=f"Chuyện {index}",
            summary="tóm tắt",
            url=f"https://news{index}.example/story",
            publisher="Báo Thử",
        ),
        score=score,
        reason=f"vì sao {index}",
        facts=(
            Fact(
                text=f"Tình tiết {index}",
                sources=("https://a.example/x", "https://b.example/y"),
            ),
        ),
    )


def run_of(count=2):
    return StoryRun(
        candidates_seen=count + 1,
        stories=tuple(story(index, score=6 - index) for index in range(1, count + 1)),
        warnings=("nguồn phụ lỗi",),
    )


class FakeClock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.clock = FakeClock()
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, **extra):
        return {
            "TREND_STORIES_CACHE_FILE": str(self.root / "cache.json"),
            "TREND_STORIES_STATE_DB": str(self.root / "state.db"),
            "REPORT_TIMEZONE": "Asia/Saigon",
            **extra,
        }

    def make(self, *, run=None, **extra):
        calls = self.calls

        class Client:
            requests_used = 0

        def fake_pipeline(top, client, transport):
            calls.append(top)
            return (run or run_of)()

        return TrendStories(
            self.env(**extra),
            client=Client(),
            clock=self.clock,
            pipeline=fake_pipeline,
        )


class FindTrendingStoriesTest(Base):
    def test_returns_stories_from_a_fake_run(self):
        service = self.make()
        result = service.find_trending_stories(top=2)

        self.assertFalse(result["cached"])
        self.assertEqual(result["cache_age_seconds"], 0)
        self.assertEqual(result["candidates_seen"], 3)
        self.assertEqual(result["warnings"], ["nguồn phụ lỗi"])
        self.assertEqual([item["rank"] for item in result["stories"]], [1, 2])
        self.assertEqual(result["stories"][0]["title"], "Chuyện 1")
        self.assertEqual(result["stories"][0]["score"], 5)
        self.assertEqual(result["stories"][0]["why"], "vì sao 1")
        self.assertEqual(
            result["stories"][0]["facts"][0]["sources"],
            ["https://a.example/x", "https://b.example/y"],
        )
        self.assertTrue(result["generated_at"].endswith("+00:00"))

    def test_cache_hit_within_ttl_does_not_run_the_pipeline(self):
        service = self.make()
        first = service.find_trending_stories(top=2)
        self.clock.advance(HOUR)
        second = service.find_trending_stories(top=2)

        self.assertEqual(len(self.calls), 1)
        self.assertTrue(second["cached"])
        self.assertEqual(second["cache_age_seconds"], int(HOUR))
        self.assertEqual(second["generated_at"], first["generated_at"])
        self.assertEqual(second["stories"], first["stories"])

    def test_cache_expiry_reruns_the_pipeline(self):
        service = self.make()
        service.find_trending_stories(top=2)
        self.clock.advance(121 * 60)
        second = service.find_trending_stories(top=2)

        self.assertEqual(len(self.calls), 2)
        self.assertFalse(second["cached"])

    def test_daily_cap_stops_before_the_pipeline_runs(self):
        service = self.make(TREND_STORIES_CACHE_MINUTES="0", TREND_STORIES_DAILY_LIMIT="1")
        service.find_trending_stories(top=1)
        with self.assertRaises(TrendStoriesError) as caught:
            service.find_trending_stories(top=1)

        self.assertEqual(len(self.calls), 1)
        self.assertEqual(caught.exception.stage, "quota")
        self.assertIn("hết lượt", str(caught.exception))
        self.assertIn("1", caught.exception.detail)

    def test_top_is_clamped_to_one_through_ten(self):
        service = self.make(TREND_STORIES_CACHE_MINUTES="0")
        for value, expected in ((99, MAX_TOP), (0, 1), (-4, 1), (3, 3)):
            with self.subTest(top=value):
                result = service.find_trending_stories(top=value)
                self.assertEqual(self.calls[-1], expected)
                self.assertEqual(result["top"], expected)

    def test_non_integer_top_is_rejected_without_running(self):
        service = self.make()
        for value in ("5", True, None, 2.5):
            with self.subTest(top=value):
                with self.assertRaises(TrendStoriesError) as caught:
                    service.find_trending_stories(top=value)
                self.assertEqual(caught.exception.stage, "request")
        self.assertEqual(self.calls, [])

    def test_default_pipeline_uses_the_stories_command_path(self):
        captured = {}

        class Client:
            requests_used = 0

        transport = object()

        def fake_source(transport_arg, client_arg, **kwargs):
            captured.update(transport=transport_arg, client=client_arg, **kwargs)
            return run_of(1)

        service = TrendStories(
            self.env(
                STORY_TREND_ENABLED="0",
                STORY_FEED_BUDGET_SECONDS="12.5",
                STORY_GDELT_ENABLED="0",
            ),
            transport=transport,
            client=Client(),
            clock=self.clock,
        )
        with mock.patch("trend_stories.source_stories", side_effect=fake_source):
            result = service.find_trending_stories(top=3)

        self.assertIs(captured["transport"], transport)
        self.assertIs(captured["client"], service.client)
        self.assertEqual(captured["limit"], DEFAULT_CANDIDATES)
        self.assertEqual(captured["top"], 3)
        self.assertEqual(captured["feed_budget_seconds"], 12.5)
        self.assertFalse(captured["gdelt_enabled"])
        self.assertFalse(captured["trend_config"].enabled)
        self.assertIsNone(captured["rss_feeds"])
        self.assertEqual(result["top"], 3)

    def test_pipeline_error_keeps_no_exception_text_or_key(self):
        def boom():
            raise RuntimeError("OPENROUTER_API_KEY=sk-or-v1-secret-value")

        service = self.make(run=boom)
        with self.assertRaises(TrendStoriesError) as caught:
            service.find_trending_stories(top=2)

        error = caught.exception
        self.assertEqual(error.stage, "pipeline")
        self.assertNotIn("sk-or-v1-secret-value", str(error))
        self.assertNotIn("OPENROUTER_API_KEY", str(error))
        self.assertNotIn("sk-or-v1-secret-value", error.detail or "")

    def test_quota_is_refunded_when_the_pipeline_fails_before_any_request(self):
        class Client:
            requests_used = 0

        def boom():
            raise RuntimeError("hỏng trước khi gọi model")

        service = TrendStories(
            self.env(TREND_STORIES_CACHE_MINUTES="0", TREND_STORIES_DAILY_LIMIT="1"),
            client=Client(),
            clock=self.clock,
            pipeline=lambda top, client, transport: boom(),
        )
        with self.assertRaises(TrendStoriesError):
            service.find_trending_stories(top=1)

        self.calls = []

        def ok(top, client, transport):
            self.calls.append(top)
            return run_of(1)

        service.pipeline = ok
        result = service.find_trending_stories(top=1)
        self.assertEqual(result["top"], 1)
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
