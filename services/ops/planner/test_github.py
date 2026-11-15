"""Test tạo Issue idempotent và báo cáo lỗi một phần của Planner (không gọi mạng)."""
import datetime as dt
import io
import json
import pathlib
import sys
import unittest
import urllib.parse
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.sources import Candidate  # noqa: E402
from planner.__main__ import main  # noqa: E402
from planner.cards import render_cards  # noqa: E402
from planner.github import apply_cards  # noqa: E402
from planner.labels import CONTENT_LABEL, DEFAULT_CONTENT_REPO  # noqa: E402
from planner.plan import build_plan  # noqa: E402
from planner.settings import PlannerSettings  # noqa: E402
from planner.trends import detect_trends  # noqa: E402

TZ = ZoneInfo("Asia/Saigon")
NOW = dt.datetime(2026, 11, 12, 10, 0, tzinfo=TZ).timestamp()
TOKEN = "secret-value-for-test"


class FakeGitHub:
    """Transport giả lưu Issue trong bộ nhớ; không có lời gọi mạng."""

    def __init__(self, fail_post_numbers=()):
        self.issues = []
        self.calls = []
        self.post_count = 0
        self.fail_post_numbers = set(fail_post_numbers)

    def __call__(self, method, url, headers, data, timeout, max_bytes):  # noqa: ANN001
        self.calls.append((method, url, dict(headers), data))
        parsed = urllib.parse.urlsplit(url)
        if method == "GET" and parsed.path.endswith("/issues"):
            query = urllib.parse.parse_qs(parsed.query)
            page = int(query.get("page", ["1"])[0])
            start = (page - 1) * 100
            return 200, json.dumps(self.issues[start : start + 100]).encode("utf-8")
        if method == "POST" and parsed.path.endswith("/issues"):
            self.post_count += 1
            payload = json.loads(data.decode("utf-8"))
            if self.post_count in self.fail_post_numbers:
                return 500, b"post failed"
            issue = {
                "number": len(self.issues) + 1,
                "title": payload["title"],
                "body": payload["body"],
                "labels": [{"name": name} for name in payload.get("labels", [])],
            }
            self.issues.append(issue)
            return 201, json.dumps(issue).encode("utf-8")
        return 404, b"not found"


def cards_for(count=2):
    candidates = [
        Candidate(
            title=f"Chuyện lạ số {index}",
            summary="Một chuyện kỳ lạ.",
            url=f"https://en.wikipedia.org/wiki/Chuyen_{index}",
            publisher="Wikipedia",
        )
        for index in range(1, count + 1)
    ]
    plan = build_plan(
        detect_trends(candidates),
        PlannerSettings(slots=count),
        reference_epoch=NOW,
    )
    return render_cards(plan)


class ApplyIdempotencyTest(unittest.TestCase):
    def test_rerun_skips_existing_markers_and_creates_nothing(self):
        transport = FakeGitHub()
        cards = cards_for(2)
        first = apply_cards(
            transport, repo="owner/marketing-code", token=TOKEN, cards=cards
        )
        self.assertEqual(first.counts(), (2, 0, 0))
        self.assertEqual(sum(1 for call in transport.calls if call[0] == "POST"), 2)

        second = apply_cards(
            transport, repo="owner/marketing-code", token=TOKEN, cards=cards
        )
        self.assertEqual(second.counts(), (0, 2, 0))
        self.assertEqual(sum(1 for call in transport.calls if call[0] == "POST"), 2)
        self.assertEqual(transport.calls[-1][0], "GET")
        self.assertNotIn(TOKEN, repr(first))

    def test_partial_failure_is_reported_and_rerun_does_not_duplicate(self):
        transport = FakeGitHub(fail_post_numbers={1})
        cards = cards_for(2)
        first = apply_cards(
            transport, repo="owner/marketing-code", token=TOKEN, cards=cards
        )
        self.assertEqual(first.counts(), (1, 0, 1))
        self.assertFalse(first.ok)
        self.assertEqual(sum(1 for call in transport.calls if call[0] == "POST"), 2)

        transport.fail_post_numbers.clear()
        second = apply_cards(
            transport, repo="owner/marketing-code", token=TOKEN, cards=cards
        )
        self.assertEqual(second.counts(), (1, 1, 0))
        self.assertTrue(second.ok)
        bodies = [issue["body"] for issue in transport.issues]
        for card in cards:
            self.assertEqual(sum(card.marker in body for body in bodies), 1)

    def test_cli_apply_returns_non_zero_and_reports_counts_on_failure(self):
        transport = FakeGitHub(fail_post_numbers={1})
        candidates = [
            Candidate(
                title=f"Chuyện lạ số {index}",
                summary="Một chuyện kỳ lạ.",
                url=f"https://en.wikipedia.org/wiki/Chuyen_{index}",
                publisher="Wikipedia",
            )
            for index in range(1, 3)
        ]
        out, err = io.StringIO(), io.StringIO()
        with patch("planner.__main__.load_candidates", return_value=(tuple(candidates), {})):
            code = main(
                ["--apply", "--candidates", "ignored.json"],
                env={
                    "PLANNER_REPO": "owner/marketing-code",
                    "PLANNER_GITHUB_TOKEN": TOKEN,
                    "PLANNER_TIMEZONE": "Asia/Saigon",
                    "PLANNER_SLOTS": "2",
                },
                clock=lambda: NOW,
                transport=transport,
                stdout=out,
                stderr=err,
            )
        self.assertEqual(code, 1)
        self.assertIn("Đã tạo: 1", out.getvalue())
        self.assertIn("Bỏ qua: 0", out.getvalue())
        self.assertIn("Lỗi: 1", out.getvalue())
        self.assertNotIn(TOKEN, out.getvalue() + err.getvalue())
        self.assertIn("<!-- planner:2026-W46:slot", err.getvalue())

    def test_cli_apply_uses_the_default_repo_when_variable_is_unset(self):
        transport = FakeGitHub()
        candidates = [
            Candidate(
                title="Chuyện lạ số 1",
                summary="Một chuyện kỳ lạ.",
                url="https://en.wikipedia.org/wiki/Chuyen_1",
                publisher="Wikipedia",
            )
        ]
        out, err = io.StringIO(), io.StringIO()
        with patch("planner.__main__.load_candidates", return_value=(tuple(candidates), {})):
            code = main(
                ["--apply", "--candidates", "ignored.json"],
                env={
                    "PLANNER_GITHUB_TOKEN": TOKEN,
                    "PLANNER_TIMEZONE": "Asia/Saigon",
                    "PLANNER_SLOTS": "1",
                },
                clock=lambda: NOW,
                transport=transport,
                stdout=out,
                stderr=err,
            )
        self.assertEqual(code, 0, err.getvalue())
        posts = [call[1] for call in transport.calls if call[0] == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertIn("/repos/" + DEFAULT_CONTENT_REPO + "/issues", posts[0])
        payload = json.loads(
            next(call[3] for call in transport.calls if call[0] == "POST").decode(
                "utf-8"
            )
        )
        self.assertIn(CONTENT_LABEL, payload["labels"])

    def test_marker_search_skips_pull_requests(self):
        transport = FakeGitHub()
        cards = cards_for(1)
        transport.issues.append(
            {
                "number": 9,
                "body": cards[0].marker,
                "labels": [{"name": CONTENT_LABEL}],
                "pull_request": {"url": "https://api.github.com/pulls/9"},
            }
        )
        report = apply_cards(
            transport, repo="owner/marketing-code", token=TOKEN, cards=cards
        )
        self.assertEqual(report.counts(), (1, 0, 0))

    def test_created_issues_carry_the_content_label(self):
        transport = FakeGitHub()
        report = apply_cards(
            transport, repo="owner/marketing-code", token=TOKEN, cards=cards_for(1)
        )
        self.assertEqual(report.counts(), (1, 0, 0))
        payload = json.loads(
            next(call[3] for call in transport.calls if call[0] == "POST").decode(
                "utf-8"
            )
        )
        self.assertIn(CONTENT_LABEL, payload["labels"])

    def test_marker_on_a_dev_issue_does_not_block_a_content_card(self):
        transport = FakeGitHub()
        cards = cards_for(1)
        transport.issues.append(
            {
                "number": 9,
                "body": cards[0].marker,
                "labels": [{"name": "tt:ready"}],
            }
        )
        report = apply_cards(
            transport, repo="owner/marketing-code", token=TOKEN, cards=cards
        )
        self.assertEqual(report.counts(), (1, 0, 0))


if __name__ == "__main__":
    unittest.main()
