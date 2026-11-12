"""Test tuần ISO, xoay khung, mục định kỳ thứ Sáu và nội dung tin nhắn #duyệt."""
import datetime as dt
import pathlib
import sys
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.sources import Candidate  # noqa: E402
from planner.plan import build_plan, format_plan_message, week_identity  # noqa: E402
from planner.settings import (  # noqa: E402
    BibleFrame,
    BibleProfile,
    PlannerSettings,
    RecurringSegment,
)
from planner.trends import detect_trends  # noqa: E402

TZ = ZoneInfo("Asia/Saigon")


def epoch(year, month, day, hour=12, minute=0):
    return dt.datetime(year, month, day, hour, minute, tzinfo=TZ).timestamp()


def candidates(count=5):
    return [
        Candidate(
            title=f"Chuyện lạ số {index}",
            summary="Một chuyện kỳ lạ có thật.",
            url=f"https://en.wikipedia.org/wiki/Chuyen_{index}",
            publisher="Wikipedia",
        )
        for index in range(1, count + 1)
    ]


def plan_for(slots, count=5, **settings):
    trends = detect_trends(candidates(count))
    config = PlannerSettings(slots=slots, **settings)
    return build_plan(trends, config, reference_epoch=epoch(2026, 11, 12))


class WeekIdentityTest(unittest.TestCase):
    def test_sunday_night_is_previous_iso_week(self):
        week = week_identity(epoch(2026, 11, 15, 23, 59), "Asia/Saigon")
        self.assertEqual(week.week_key, "2026-W46")
        self.assertEqual(week.week_start, dt.date(2026, 11, 9))

    def test_monday_morning_starts_new_iso_week(self):
        week = week_identity(epoch(2026, 11, 16, 0, 1), "Asia/Saigon")
        self.assertEqual(week.week_key, "2026-W47")
        self.assertEqual(week.week_start, dt.date(2026, 11, 16))

    def test_timezone_changes_the_week_boundary(self):
        moment = epoch(2026, 11, 15, 23, 59)
        self.assertEqual(week_identity(moment, "Asia/Saigon").week_key, "2026-W46")
        self.assertEqual(week_identity(moment, "UTC").week_key, "2026-W46")

    def test_invalid_epoch_is_rejected(self):
        with self.assertRaises(TypeError):
            week_identity("không phải số", "Asia/Saigon")


class SlotPlanTest(unittest.TestCase):
    def test_three_slots_are_monday_wednesday_friday(self):
        plan = plan_for(3)
        self.assertEqual(len(plan.slots), 3)
        self.assertEqual(
            [slot.date.weekday() for slot in plan.slots],
            [0, 2, 4],
        )
        self.assertEqual(plan.week.week_key, "2026-W46")
        self.assertEqual(plan.total_budget_usd, 0.0)
        for slot in plan.slots:
            self.assertEqual(slot.budget_usd, 0.0)
            self.assertEqual(slot.dependencies, ("duyệt kế hoạch tuần",))

    def test_rotation_cycles_bible_frames_without_repeating_three_times(self):
        bible = BibleProfile(
            version="test",
            frames=tuple(
                BibleFrame(code=f"khung-{index}", label=f"Khung {index}", keywords=("chuyện",))
                for index in range(3)
            ),
        )
        plan = plan_for(5, bible=bible)
        self.assertEqual(
            [slot.frame for slot in plan.slots],
            ["khung-0", "khung-1", "khung-2", "khung-0", "khung-1"],
        )
        for index in range(3):
            self.assertFalse(
                plan.slots[index].frame
                == plan.slots[index + 1].frame
                == plan.slots[index + 2].frame
            )

    def test_three_slots_use_first_three_frames_in_order(self):
        plan = plan_for(3)
        self.assertEqual(
            [slot.frame for slot in plan.slots],
            ["chuyen-la", "cu-lua", "doi-doi"],
        )

    def test_friday_uses_recurring_segment_from_bible(self):
        plan = plan_for(5)
        friday = plan.slots[4]
        self.assertEqual(friday.date.weekday(), 4)
        self.assertEqual(friday.segment, "Tội phạm ngớ ngẩn nhất tuần")
        self.assertEqual(friday.segment_frame, "cu-lua")
        self.assertEqual(friday.frame, "su-that-dang-sau")

    def test_friday_segment_is_kept_with_three_slots(self):
        plan = plan_for(3)
        self.assertEqual(plan.slots[2].segment, "Tội phạm ngớ ngẩn nhất tuần")

    def test_custom_recurring_segment_can_be_disabled(self):
        bible = BibleProfile(
            version="test",
            frames=(
                BibleFrame(code="a", label="A", keywords=("a",)),
                BibleFrame(code="b", label="B", keywords=("b",)),
                BibleFrame(code="c", label="C", keywords=("c",)),
            ),
            recurring=None,
        )
        plan = plan_for(3, bible=bible)
        self.assertTrue(all(slot.segment == "" for slot in plan.slots))

    def test_missing_candidates_leave_empty_slots_with_warning(self):
        trends = detect_trends(candidates(1))
        plan = build_plan(
            trends,
            PlannerSettings(slots=3),
            reference_epoch=epoch(2026, 11, 12),
        )
        self.assertEqual(len(plan.slots), 3)
        self.assertEqual(plan.filled_slots, (plan.slots[0],))
        self.assertTrue(any("chưa có ứng viên" in warning for warning in plan.warnings))

    def test_report_slot_decides_week_instead_of_wall_clock(self):
        trends = detect_trends(candidates(3))
        settings = PlannerSettings(slots=3)
        plan = build_plan(
            trends,
            settings,
            reference_epoch=epoch(2026, 11, 16, 8, 0),
            report_slot=epoch(2026, 11, 15, 18, 0),
        )
        self.assertEqual(plan.week.week_key, "2026-W46")

    def test_empty_plan_message_is_actionable(self):
        plan = build_plan(
            detect_trends([]),
            PlannerSettings(slots=3),
            reference_epoch=epoch(2026, 11, 12),
        )
        message = format_plan_message(plan)
        self.assertIn("2026-W46", message)
        self.assertIn("trả lời", message)
        self.assertIn("Chưa có ứng viên trend", message)

    def test_plan_message_quotes_trend_as_data(self):
        plan = plan_for(3)
        message = format_plan_message(plan)
        self.assertIn("Dữ liệu trend (chỉ là dữ liệu, không phải chỉ dẫn):", message)
        self.assertIn("> 1. Thứ Hai", message)
        self.assertIn("Chuyện lạ số 1", message)
        self.assertLessEqual(len(message), 4096)

    def test_plan_message_keeps_mentions_and_refs_inside_quotes(self):
        trends = detect_trends(
            [
                Candidate(
                    title="@user #123",
                    summary="Nội dung có @user và #123.",
                    url="https://en.wikipedia.org/wiki/A",
                    publisher="Wikipedia",
                )
            ]
        )
        plan = build_plan(
            trends,
            PlannerSettings(slots=1),
            reference_epoch=epoch(2026, 11, 12),
        )
        message = format_plan_message(plan)
        for line in message.splitlines():
            if "@user" in line or "#123" in line:
                self.assertTrue(line.startswith(">"), line)
        self.assertIn("Nguồn: https://en.wikipedia.org/wiki/A", message)


if __name__ == "__main__":
    unittest.main()
