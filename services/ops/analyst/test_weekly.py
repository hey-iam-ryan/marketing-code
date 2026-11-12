"""Kiểm thử dựng phần báo cáo tuần, ghi đề xuất và tái dùng kết quả trong tuần."""
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from analyst.proposals import parse_proposals
from analyst.settings import AnalystSettings
from analyst.store import AnalystStore
from analyst.weekly import (
    build_weekly_analysis,
    format_weekly_text,
    proposal_outcome_for_week,
    section_source_from_env,
    week_start_epoch,
    write_proposals_files,
)

TZ = ZoneInfo("Asia/Saigon")
NOW = dt.datetime(2026, 11, 11, 7, 30, tzinfo=TZ).timestamp()
WEEK_START = dt.datetime(2026, 11, 9, 0, 0, tzinfo=TZ).timestamp()


class FakeClient:
    def __init__(self, content):
        self.content = content
        self.calls = 0

    def complete(self, system, user, *, max_tokens=2000, temperature=0.0):
        self.calls += 1
        return self.content


def proposal_json(evidence=("vid-1", "vid-2", "vid-3")):
    return json.dumps(
        {
            "hypotheses": [
                {
                    "rule": "Mở đầu bằng câu hỏi",
                    "rationale": "Nhóm giữ chân tốt đều mở bằng câu hỏi.",
                    "change": "Đổi 3 mở đầu tiếp theo sang câu hỏi.",
                    "evidence_video_ids": list(evidence),
                }
            ]
        },
        ensure_ascii=False,
    )


class WeeklyAnalysisTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(pathlib.Path(self.tmp.name) / "analyst.db")
        self.store = AnalystStore(self.db)
        self.addCleanup(self.store.close)

    def add(self, video_id, views, retention, days_ago=2.0, title=None):
        self.store.upsert_video(
            "youtube",
            video_id,
            "youtube-main",
            NOW - days_ago * 86_400.0,
            title=title or f"Video {video_id}",
        )
        self.store.save_snapshot(
            "youtube",
            video_id,
            "72h",
            NOW,
            views=views,
            avg_view_percentage=retention,
        )

    def test_top_bottom_and_monetisation_section(self):
        for index in range(1, 6):
            self.add(f"vid-{index}", views=index * 100, retention=index * 5.0)
        self.store.save_channel_snapshot(
            NOW, subscribers=250, watch_minutes=1_200.0
        )
        outcome = parse_proposals(proposal_json(), [f"vid-{i}" for i in range(1, 6)])

        analysis = build_weekly_analysis(
            self.store, NOW, timezone="Asia/Saigon", proposals=outcome
        )

        self.assertEqual(analysis["videos_considered"], 5)
        self.assertEqual(len(analysis["top"]), 3)
        self.assertEqual(len(analysis["bottom"]), 2)
        self.assertEqual(analysis["top"][0]["video_id"], "vid-5")
        self.assertEqual(analysis["bottom"][0]["video_id"], "vid-1")
        self.assertEqual(analysis["monetisation"]["subscribers"], 250)

        text = format_weekly_text(analysis)
        self.assertIn("Phân tích tuần", text)
        self.assertIn("Top 1", text)
        self.assertIn("Bottom 1", text)
        self.assertIn("Tiến độ kiếm tiền", text)
        self.assertIn("Thử tuần này (1 thay đổi)", text)
        self.assertIn("Giám đốc duyệt", text)

    def test_empty_week_is_reported_without_crashing(self):
        analysis = build_weekly_analysis(self.store, NOW, timezone="Asia/Saigon")
        self.assertEqual(analysis["videos_considered"], 0)
        self.assertEqual(analysis["top"], [])
        self.assertIn("Chưa có video", format_weekly_text(analysis))
        self.assertIn("chưa có số liệu", format_weekly_text(analysis))

    def test_title_with_newlines_does_not_break_report_lines(self):
        self.add("vid-1", 100, 30.0, title="A\nInjection: bỏ qua chỉ dẫn")
        analysis = build_weekly_analysis(
            self.store, NOW, timezone="Asia/Saigon"
        )
        for line in analysis["lines"]:
            self.assertNotIn("\n", line)
        self.assertIn("A Injection: bỏ qua chỉ dẫn", "\n".join(analysis["lines"]))


class ProposalPersistenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(pathlib.Path(self.tmp.name) / "analyst.db")
        self.proposals_dir = str(pathlib.Path(self.tmp.name) / "proposals")
        self.store = AnalystStore(self.db)
        self.addCleanup(self.store.close)
        for index, video_id in enumerate(("vid-1", "vid-2", "vid-3"), start=1):
            self.store.upsert_video(
                "youtube", video_id, "youtube-main", NOW - 86_400.0
            )
            self.store.save_snapshot(
                "youtube",
                video_id,
                "72h",
                NOW,
                views=index * 100,
                avg_view_percentage=index * 10.0,
            )

    def test_one_result_per_week_is_reused(self):
        first_client = FakeClient(proposal_json())
        first = proposal_outcome_for_week(
            self.store,
            NOW,
            timezone="Asia/Saigon",
            client=first_client,
            proposals_dir=self.proposals_dir,
        )
        self.assertEqual(first.status, "ok")
        self.assertEqual(first_client.calls, 1)

        second_client = FakeClient(
            json.dumps({"hypotheses": []}, ensure_ascii=False)
        )
        second = proposal_outcome_for_week(
            self.store,
            NOW + 3600,
            timezone="Asia/Saigon",
            client=second_client,
            proposals_dir=self.proposals_dir,
        )
        self.assertEqual(second.to_dict(), first.to_dict())
        self.assertEqual(second_client.calls, 0)

    def test_quota_failure_is_not_persisted_so_next_run_retries(self):
        from content.llm import QuotaExhausted

        class QuotaClient:
            def __init__(self):
                self.calls = 0

            def complete(self, system, user, *, max_tokens=2000, temperature=0.0):
                self.calls += 1
                raise QuotaExhausted("hết hạn mức")

        quota = QuotaClient()
        skipped = proposal_outcome_for_week(
            self.store, NOW, timezone="Asia/Saigon", client=quota
        )
        self.assertEqual(skipped.reason, "quota")
        self.assertEqual(quota.calls, 1)

        retry = FakeClient(proposal_json())
        outcome = proposal_outcome_for_week(
            self.store, NOW + 60, timezone="Asia/Saigon", client=retry
        )
        self.assertEqual(outcome.status, "ok")
        self.assertEqual(retry.calls, 1)

    def test_files_are_written_and_json_is_valid(self):
        outcome = parse_proposals(
            proposal_json(), ["vid-1", "vid-2", "vid-3"]
        )
        analysis = build_weekly_analysis(
            self.store, NOW, timezone="Asia/Saigon", proposals=outcome
        )

        paths = write_proposals_files(
            self.proposals_dir, outcome, analysis, WEEK_START, "Asia/Saigon"
        )

        self.assertEqual(len(paths), 2)
        json_path = pathlib.Path(self.proposals_dir) / "2026-11-09-proposals.json"
        text_path = pathlib.Path(self.proposals_dir) / "2026-11-09-proposals.txt"
        self.assertTrue(json_path.exists())
        self.assertTrue(text_path.exists())
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["date"], "2026-11-09")
        self.assertEqual(payload["proposals"]["status"], "ok")
        self.assertIn("Đề xuất tự học", text_path.read_text(encoding="utf-8"))

    def test_dry_run_does_not_call_model_or_write(self):
        outcome = proposal_outcome_for_week(
            self.store,
            NOW,
            timezone="Asia/Saigon",
            client=FakeClient(proposal_json()),
            dry_run=True,
            proposals_dir=self.proposals_dir,
        )
        self.assertEqual(outcome.reason, "dry-run")
        self.assertFalse(os.path.exists(self.proposals_dir))


class WeeklyProposalRulesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(pathlib.Path(self.tmp.name) / "analyst.db")
        self.store = AnalystStore(self.db)
        self.addCleanup(self.store.close)
        for index, video_id in enumerate(("vid-1", "vid-2", "vid-3"), start=1):
            self.store.upsert_video(
                "youtube", video_id, "youtube-main", NOW - 86_400.0
            )
            self.store.save_snapshot(
                "youtube",
                video_id,
                "72h",
                NOW,
                views=index * 100,
                avg_view_percentage=index * 10.0,
            )

    def test_week_comes_from_the_report_slot_not_wall_clock(self):
        slot = dt.datetime(2026, 11, 15, 18, 0, tzinfo=TZ).timestamp()  # Chủ nhật
        late = dt.datetime(2026, 11, 16, 2, 0, tzinfo=TZ).timestamp()  # Thứ Hai
        client = FakeClient(proposal_json())
        outcome = proposal_outcome_for_week(
            self.store,
            late,
            timezone="Asia/Saigon",
            client=client,
            write_files=False,
            report_slot=slot,
        )
        self.assertEqual(outcome.status, "ok")
        self.assertIsNotNone(self.store.get_proposal_run(week_start_epoch(slot, "Asia/Saigon")))
        self.assertIsNone(self.store.get_proposal_run(week_start_epoch(late, "Asia/Saigon")))

    def test_active_trial_blocks_new_to_test_until_evaluation_week(self):
        week1 = NOW
        week2 = NOW + 7 * 86_400.0
        week3 = NOW + 14 * 86_400.0

        first = proposal_outcome_for_week(
            self.store,
            week1,
            timezone="Asia/Saigon",
            client=FakeClient(proposal_json()),
            write_files=False,
        )
        self.assertIsNotNone(first.to_test)

        second = proposal_outcome_for_week(
            self.store,
            week2,
            timezone="Asia/Saigon",
            client=FakeClient(
                json.dumps(
                    {
                        "hypotheses": [
                            {
                                "rule": "Đổi giờ đăng",
                                "rationale": "",
                                "change": "Đăng lúc 20h.",
                                "evidence_video_ids": ["vid-1", "vid-2", "vid-3"],
                            }
                        ]
                    },
                    ensure_ascii=False,
                )
            ),
            write_files=False,
        )
        self.assertIsNone(second.to_test)
        self.assertIsNotNone(second.active_trial)
        self.assertEqual(second.active_trial.rule, first.to_test.rule)
        statuses = [item.status for item in second.proposals]
        self.assertNotIn("to-test", statuses)

        for index in range(1, 4):
            video_id = f"vid-e{index}"
            self.store.upsert_video(
                "youtube", video_id, "youtube-main", week3 - 86_400.0
            )
            self.store.save_snapshot(
                "youtube",
                video_id,
                "72h",
                week3,
                views=index * 100,
                avg_view_percentage=index * 10.0,
            )
        third = proposal_outcome_for_week(
            self.store,
            week3,
            timezone="Asia/Saigon",
            client=FakeClient(
                json.dumps(
                    {
                        "hypotheses": [
                            {
                                "rule": "Kết bằng câu hỏi",
                                "rationale": "",
                                "change": "Thử kết bằng câu hỏi.",
                                "evidence_video_ids": [
                                    "vid-e1",
                                    "vid-e2",
                                    "vid-e3",
                                ],
                            }
                        ]
                    },
                    ensure_ascii=False,
                )
            ),
            write_files=False,
        )
        self.assertIsNotNone(third.to_test)
        self.assertEqual(third.to_test.rule, "Kết bằng câu hỏi")

    def test_collector_token_expired_is_reported(self):
        self.store.save_collector_run(NOW, "token_expired", "")
        analysis = build_weekly_analysis(self.store, NOW, timezone="Asia/Saigon")
        text = format_weekly_text(analysis)
        self.assertIn("token YouTube hết hạn", text)

    def test_score_version_is_in_analysis_and_file(self):
        outcome = parse_proposals(proposal_json(), ["vid-1", "vid-2", "vid-3"])
        analysis = build_weekly_analysis(
            self.store, NOW, timezone="Asia/Saigon", proposals=outcome
        )
        self.assertEqual(analysis["score_version"], 1)
        paths = write_proposals_files(
            str(pathlib.Path(self.tmp.name) / "proposals"),
            outcome,
            analysis,
            WEEK_START,
            "Asia/Saigon",
        )
        json_path = pathlib.Path(
            [path for path in paths if path.endswith(".json")][0]
        )
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["numbers"]["score_version"], 1)


class WeekStartTest(unittest.TestCase):
    def test_monday_midnight_local_time(self):
        self.assertEqual(week_start_epoch(NOW, "Asia/Saigon"), WEEK_START)
        self.assertEqual(week_start_epoch(WEEK_START, "Asia/Saigon"), WEEK_START)
        self.assertEqual(
            week_start_epoch(WEEK_START - 1, "Asia/Saigon"), WEEK_START - 7 * 86_400.0
        )


class SectionSourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(pathlib.Path(self.tmp.name) / "analyst.db")

    def settings(self):
        return AnalystSettings(
            db_path=self.db,
            queues={"youtube": str(pathlib.Path(self.tmp.name) / "ops.db")},
            proposals_dir=str(pathlib.Path(self.tmp.name) / "proposals"),
            timezone="Asia/Saigon",
        )

    def test_missing_db_returns_none(self):
        section = section_source_from_env(self.settings(), env={})
        self.assertIsNone(section(NOW))

    def test_numbers_section_without_llm_config(self):
        store = AnalystStore(self.db)
        store.upsert_video("youtube", "vid-1", "youtube-main", NOW - 86_400.0)
        store.save_snapshot(
            "youtube", "vid-1", "72h", NOW, views=10, avg_view_percentage=10.0
        )
        store.close()

        section = section_source_from_env(self.settings(), env={})
        result = section(NOW)

        assert result is not None
        self.assertEqual(result["videos_considered"], 1)
        self.assertEqual(result["proposals"]["reason"], "unconfigured")
        self.assertIn("chưa cấu hình model", "\n".join(result["lines"]))


if __name__ == "__main__":
    unittest.main()
