"""Kiểm thử bộ chọn khung giờ đăng YouTube (T075).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Mọi thứ chạy cục bộ: không đọc tệp, không gọi mạng, không dùng token thật.
"""
import pathlib
import sys
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import publish_slots  # noqa: E402
from publish_slots import (  # noqa: E402
    HORIZON_DAYS,
    MIN_LEAD_SECONDS,
    PublishSchedule,
    ScheduleError,
    describe_publish_time,
    format_rfc3339_utc,
    from_env,
    parse_schedule,
)

SAIGON = ZoneInfo("Asia/Saigon")


def epoch(year, month, day, hour, minute=0, tz=SAIGON):
    """Mốc epoch của giờ địa phương; test đọc lại bằng chính múi giờ đó."""
    return datetime(year, month, day, hour, minute, tzinfo=tz).timestamp()


def local(ts):
    return datetime.fromtimestamp(ts, SAIGON)


class ParseTest(unittest.TestCase):
    def test_full_week_two_slots(self):
        schedule = parse_schedule("mon-sun:11:30,19:30")
        for weekday in range(7):
            self.assertEqual(
                schedule.slots_for(weekday), ((11, 30), (19, 30))
            )

    def test_split_days_override(self):
        schedule = parse_schedule(
            "mon-wed:11:30,19:30;thu-sun:11:30,19:30,21:00"
        )
        self.assertEqual(schedule.slots_for(0), ((11, 30), (19, 30)))
        self.assertEqual(
            schedule.slots_for(3), ((11, 30), (19, 30), (21, 0))
        )
        self.assertEqual(
            schedule.slots_for(6), ((11, 30), (19, 30), (21, 0))
        )

    def test_wrapping_range(self):
        schedule = parse_schedule("fri-mon:11:30")
        for weekday in (4, 5, 6, 0):
            self.assertEqual(schedule.slots_for(weekday), ((11, 30),))
        for weekday in (1, 2, 3):
            self.assertEqual(schedule.slots_for(weekday), ())

    def test_single_day(self):
        schedule = parse_schedule("thu:19:30")
        self.assertEqual(schedule.slots_for(3), ((19, 30),))
        self.assertEqual(schedule.slots_for(4), ())

    def test_times_are_sorted(self):
        schedule = parse_schedule("mon-sun:19:30,11:30")
        self.assertEqual(schedule.slots_for(0), ((11, 30), (19, 30)))

    def test_rejects_bad_day(self):
        for value in ("monday:11:30", "mon-sun:11:30,", ":11:30", "mon-xx:11:30"):
            with self.subTest(value=value):
                with self.assertRaises(ScheduleError):
                    parse_schedule(value)

    def test_rejects_bad_time(self):
        for value in (
            "mon-sun:24:00",
            "mon-sun:11:3",
            "mon-sun:11",
            "mon-sun:11:30:00",
            "mon-sun:1x:30",
        ):
            with self.subTest(value=value):
                with self.assertRaises(ScheduleError):
                    parse_schedule(value)

    def test_rejects_duplicate_time(self):
        with self.assertRaises(ScheduleError):
            parse_schedule("mon-sun:11:30,11:30")

    def test_rejects_empty(self):
        for value in ("", "   ", ";", "mon-sun:"):
            with self.subTest(value=value):
                with self.assertRaises(ScheduleError):
                    parse_schedule(value)


class FromEnvTest(unittest.TestCase):
    def test_unset_means_immediate_publish(self):
        self.assertIsNone(from_env({}))
        self.assertIsNone(from_env({publish_slots.SLOTS_ENV: "  "}))

    def test_default_timezone_is_saigon(self):
        schedule = from_env({publish_slots.SLOTS_ENV: "mon-sun:11:30,19:30"})
        self.assertIsNotNone(schedule)
        self.assertEqual(schedule.timezone, "Asia/Saigon")
        self.assertEqual(schedule.slots_for(0), ((11, 30), (19, 30)))

    def test_explicit_timezone(self):
        schedule = from_env(
            {
                publish_slots.SLOTS_ENV: "mon-sun:11:30",
                publish_slots.TIMEZONE_ENV: "Asia/Tokyo",
            }
        )
        self.assertEqual(schedule.timezone, "Asia/Tokyo")

    def test_rejects_unknown_timezone(self):
        with self.assertRaises(ScheduleError):
            from_env(
                {
                    publish_slots.SLOTS_ENV: "mon-sun:11:30",
                    publish_slots.TIMEZONE_ENV: "Mars/Olympus",
                }
            )


class NextSlotTest(unittest.TestCase):
    def setUp(self):
        self.schedule = parse_schedule("mon-sun:11:30,19:30")

    def test_picks_same_day_morning(self):
        now = epoch(2026, 11, 19, 10, 0)
        picked = self.schedule.next_slot(now)
        self.assertIsNotNone(picked)
        self.assertEqual(
            (local(picked).month, local(picked).day, local(picked).hour, local(picked).minute),
            (11, 19, 11, 30),
        )

    def test_afternoon_goes_to_evening(self):
        picked = self.schedule.next_slot(epoch(2026, 11, 19, 12, 0))
        self.assertEqual((local(picked).hour, local(picked).minute), (19, 30))

    def test_after_last_slot_goes_to_next_day(self):
        picked = self.schedule.next_slot(epoch(2026, 11, 19, 20, 0))
        self.assertEqual(
            (local(picked).day, local(picked).hour, local(picked).minute),
            (20, 11, 30),
        )

    def test_slot_inside_lead_time_is_skipped(self):
        now = epoch(2026, 11, 19, 11, 30) - MIN_LEAD_SECONDS + 1
        picked = self.schedule.next_slot(now)
        self.assertEqual((local(picked).hour, local(picked).minute), (19, 30))

    def test_occupied_morning_goes_to_evening(self):
        now = epoch(2026, 11, 19, 10, 0)
        picked = self.schedule.next_slot(now, [epoch(2026, 11, 19, 11, 30)])
        self.assertEqual((local(picked).hour, local(picked).minute), (19, 30))

    def test_per_day_cap_goes_to_next_day(self):
        now = epoch(2026, 11, 19, 10, 0)
        picked = self.schedule.next_slot(
            now,
            [epoch(2026, 11, 19, 11, 30), epoch(2026, 11, 19, 19, 30)],
        )
        self.assertEqual(
            (local(picked).day, local(picked).hour, local(picked).minute),
            (20, 11, 30),
        )

    def test_min_gap_skips_close_slot(self):
        schedule = parse_schedule("mon-sun:11:30,12:00")
        picked = schedule.next_slot(
            epoch(2026, 11, 19, 9, 0), [epoch(2026, 11, 19, 11, 30)]
        )
        # 12:00 chỉ cách 11:30 nửa giờ, dưới khoảng cách tối thiểu 3 giờ.
        self.assertEqual(
            (local(picked).day, local(picked).hour, local(picked).minute),
            (20, 11, 30),
        )

    def test_occupied_in_the_past_does_not_block(self):
        now = epoch(2026, 11, 19, 10, 0)
        picked = self.schedule.next_slot(now, [epoch(2026, 11, 18, 19, 30)])
        self.assertEqual((local(picked).day, local(picked).hour), (19, 11))

    def test_horizon_exhausted_returns_none(self):
        taken = [
            epoch(2026, 11, 19 + day, hour, minute)
            for day in range(HORIZON_DAYS)
            for hour, minute in ((11, 30), (19, 30))
        ]
        self.assertIsNone(
            self.schedule.next_slot(epoch(2026, 11, 19, 0, 1), taken)
        )

    def test_timezone_is_applied(self):
        schedule = from_env(
            {
                publish_slots.SLOTS_ENV: "mon-sun:11:30",
                publish_slots.TIMEZONE_ENV: "Asia/Tokyo",
            }
        )
        picked = schedule.next_slot(epoch(2026, 11, 19, 9, 0))
        tokyo = datetime.fromtimestamp(picked, ZoneInfo("Asia/Tokyo"))
        self.assertEqual((tokyo.hour, tokyo.minute), (11, 30))


class FormatTest(unittest.TestCase):
    def test_rfc3339_utc(self):
        self.assertEqual(
            format_rfc3339_utc(epoch(2026, 11, 19, 19, 30)),
            "2026-11-19T12:30:00Z",
        )

    def test_rfc3339_utc_is_always_utc(self):
        self.assertEqual(
            format_rfc3339_utc(epoch(2026, 1, 1, 0, 0)),
            "2025-12-31T17:00:00Z",
        )

    def test_describe_vietnamese(self):
        self.assertEqual(
            describe_publish_time(epoch(2026, 11, 19, 19, 30)),
            "19:30 thứ Năm 19/11 (giờ VN)",
        )

    def test_describe_uses_schedule_timezone(self):
        schedule = from_env(
            {
                publish_slots.SLOTS_ENV: "mon-sun:11:30",
                publish_slots.TIMEZONE_ENV: "Asia/Tokyo",
            }
        )
        # 11:30 giờ VN là 13:30 giờ Tokyo; nhãn phải nói đúng múi giờ của lịch.
        self.assertEqual(
            schedule.describe(epoch(2026, 11, 19, 11, 30)),
            "13:30 thứ Năm 19/11 (giờ Asia/Tokyo)",
        )


class ImmutabilityTest(unittest.TestCase):
    def test_schedule_rejects_wrong_number_of_weekdays(self):
        with self.assertRaises(ScheduleError):
            PublishSchedule(timezone="Asia/Saigon", slots=(((11, 30),),))

    def test_schedule_is_hashable(self):
        first = parse_schedule("mon-sun:11:30,19:30")
        second = parse_schedule("mon-sun:11:30,19:30")
        self.assertEqual(first, second)
        self.assertEqual(hash(first), hash(second))
        self.assertEqual(len({first, second}), 1)

    def test_slots_for_rejects_unknown_weekday(self):
        with self.assertRaises(ScheduleError):
            parse_schedule("mon-sun:11:30").slots_for(7)


if __name__ == "__main__":
    unittest.main()
