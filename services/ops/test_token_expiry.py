"""Kiểm thử cảnh báo hạn token (việc định kỳ bằng code, không dùng LLM).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Mọi thứ chạy cục bộ với thời gian và hàm gửi giả; không có mạng, không có token thật.
"""
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from token_expiry import (  # noqa: E402
    AlertLevel,
    AlertSendError,
    AlertState,
    TokenInfo,
    check_tokens,
    format_message,
    run_check,
)

DAY = 86_400
NOW = 1_800_000_000.0


def sender():
    """Hàm gửi giả: ghi lại nội dung, không gọi mạng."""
    messages = []

    def send(text):
        messages.append(text)

    return messages, send


class CheckTokensTest(unittest.TestCase):
    def test_warns_inside_seven_day_threshold(self):
        alerts = check_tokens([TokenInfo("google", NOW + 6 * DAY)], NOW)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].name, "google")
        self.assertEqual(alerts[0].level, AlertLevel.WARN)
        self.assertEqual(alerts[0].threshold_seconds, 7 * DAY)
        self.assertEqual(alerts[0].seconds_remaining, 6 * DAY)

    def test_picks_tightest_crossed_threshold(self):
        alerts = check_tokens([TokenInfo("meta", NOW + 20 * 3600)], NOW)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].level, AlertLevel.WARN)
        self.assertEqual(alerts[0].threshold_seconds, DAY)

    def test_exact_seven_day_boundary_counts_as_warn(self):
        alerts = check_tokens([TokenInfo("google", NOW + 7 * DAY)], NOW)
        self.assertEqual([a.threshold_seconds for a in alerts], [7 * DAY])

    def test_exact_one_day_boundary_counts_as_warn(self):
        alerts = check_tokens([TokenInfo("meta", NOW + DAY)], NOW)
        self.assertEqual([a.threshold_seconds for a in alerts], [DAY])

    def test_just_outside_seven_days_is_quiet(self):
        self.assertEqual(check_tokens([TokenInfo("x", NOW + 7 * DAY + 1)], NOW), [])

    def test_expired_and_exact_now_are_expired(self):
        alerts = check_tokens(
            [TokenInfo("past", NOW - 1), TokenInfo("now", NOW)], NOW
        )
        self.assertEqual({a.name: a.level for a in alerts},
                         {"past": AlertLevel.EXPIRED, "now": AlertLevel.EXPIRED})
        for alert in alerts:
            self.assertIsNone(alert.threshold_seconds)
            self.assertLessEqual(alert.seconds_remaining, 0)

    def test_unknown_expiry(self):
        alerts = check_tokens([TokenInfo("x", None)], NOW)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].level, AlertLevel.UNKNOWN)
        self.assertIsNone(alerts[0].expires_at)
        self.assertIsNone(alerts[0].seconds_remaining)

    def test_custom_thresholds(self):
        tokens = [TokenInfo("a", NOW + 1800), TokenInfo("b", NOW + 7200)]
        alerts = check_tokens(tokens, NOW, warn_before_seconds=(3600,))
        self.assertEqual([(a.name, a.threshold_seconds) for a in alerts], [("a", 3600)])

    def test_sorted_by_urgency(self):
        tokens = [
            TokenInfo("unknown", None),
            TokenInfo("warn7", NOW + 6 * DAY),
            TokenInfo("warn1", NOW + 2 * 3600),
            TokenInfo("expired", NOW - 60),
        ]
        alerts = check_tokens(tokens, NOW)
        self.assertEqual([a.name for a in alerts], ["expired", "warn1", "warn7", "unknown"])

    def test_rejects_bad_thresholds(self):
        token = [TokenInfo("x", NOW + 60)]
        with self.assertRaises(ValueError):
            check_tokens(token, NOW, warn_before_seconds=())
        with self.assertRaises(ValueError):
            check_tokens(token, NOW, warn_before_seconds=(0,))
        with self.assertRaises(ValueError):
            check_tokens(token, NOW, warn_before_seconds=(-5,))
        with self.assertRaises(TypeError):
            check_tokens(token, NOW, warn_before_seconds="86400")

    def test_rejects_bad_now(self):
        token = [TokenInfo("x", NOW + 60)]
        with self.assertRaises(TypeError):
            check_tokens(token, "now")
        with self.assertRaises(ValueError):
            check_tokens(token, float("nan"))


class ValidationTest(unittest.TestCase):
    def test_rejects_empty_name(self):
        with self.assertRaises(ValueError):
            TokenInfo("", NOW)
        with self.assertRaises(ValueError):
            TokenInfo("   ", NOW)

    def test_rejects_non_numeric_expiry(self):
        with self.assertRaises(TypeError):
            TokenInfo("x", "1800000000")
        with self.assertRaises(TypeError):
            TokenInfo("x", True)

    def test_rejects_non_finite_expiry(self):
        with self.assertRaises(ValueError):
            TokenInfo("x", float("nan"))
        with self.assertRaises(ValueError):
            TokenInfo("x", float("inf"))

    def test_rejects_non_token_items_and_duplicate_names(self):
        with self.assertRaises(TypeError):
            check_tokens(["not-a-token"], NOW)
        with self.assertRaises(ValueError):
            check_tokens([TokenInfo("x", NOW), TokenInfo("x", NOW + 60)], NOW)


class RunCheckDedupTest(unittest.TestCase):
    def test_sends_once_for_the_same_warning(self):
        messages, send = sender()
        state = AlertState()
        tokens = [TokenInfo("google", NOW + 6 * DAY)]

        first = run_check(tokens, NOW, state, send)
        second = run_check(tokens, NOW + 600, state, send)

        self.assertTrue(first.sent)
        self.assertFalse(second.sent)
        self.assertEqual(second.new_alerts, [])
        self.assertIsNone(second.message)
        self.assertEqual(len(messages), 1)

    def test_no_send_when_nothing_to_warn(self):
        messages, send = sender()
        outcome = run_check([TokenInfo("x", NOW + 30 * DAY)], NOW, AlertState(), send)
        self.assertFalse(outcome.sent)
        self.assertEqual(outcome.alerts, [])
        self.assertEqual(messages, [])

    def test_expired_is_reminded_after_24_hours(self):
        messages, send = sender()
        state = AlertState()
        tokens = [TokenInfo("x", NOW - 60)]

        self.assertTrue(run_check(tokens, NOW, state, send).sent)
        self.assertFalse(run_check(tokens, NOW + 86_399, state, send).sent)
        self.assertTrue(run_check(tokens, NOW + DAY, state, send).sent)
        self.assertEqual(len(messages), 2)

    def test_unknown_is_reported_once(self):
        messages, send = sender()
        state = AlertState()
        tokens = [TokenInfo("x", None)]

        self.assertTrue(run_check(tokens, NOW, state, send).sent)
        self.assertFalse(run_check(tokens, NOW + 100 * DAY, state, send).sent)
        self.assertEqual(len(messages), 1)

    def test_renewal_clears_old_state(self):
        messages, send = sender()
        state = AlertState()
        name = "google"

        self.assertTrue(run_check([TokenInfo(name, NOW + 6 * DAY)], NOW, state, send).sent)
        self.assertTrue(any(key.startswith(name + "\x00") for key in state.sent))

        renewed = [TokenInfo(name, NOW + 30 * DAY)]
        quiet = run_check(renewed, NOW, state, send)
        self.assertFalse(quiet.sent)
        self.assertFalse(any(key.startswith(name + "\x00") for key in state.sent))

        # Sáu ngày trước hạn MỚI phải cảnh báo lại (trạng thái cũ đã bị xóa).
        again = run_check([TokenInfo(name, NOW + 30 * DAY)], NOW + 24 * DAY, state, send)
        self.assertTrue(again.sent)
        self.assertEqual(len(messages), 2)

    def test_send_failure_keeps_alert_for_next_time(self):
        calls = []

        def failing_send(text):
            calls.append(text)
            raise RuntimeError("mất mạng")

        state = AlertState()
        tokens = [TokenInfo("google", NOW + 6 * DAY)]

        with self.assertRaises(AlertSendError):
            run_check(tokens, NOW, state, failing_send)
        self.assertEqual(calls, ["Token expiry warning:"
                                 "\n- google: about 6 days left (threshold 7 days)."
                                 " Renew or re-authorize."])
        self.assertEqual(state.sent, {})

        messages, good_send = sender()
        outcome = run_check(tokens, NOW + 60, state, good_send)
        self.assertTrue(outcome.sent)
        self.assertEqual(len(messages), 1)

    def test_dedup_survives_state_json_roundtrip(self):
        messages, send = sender()
        state = AlertState()
        tokens = [TokenInfo("x", NOW - 60)]
        run_check(tokens, NOW, state, send)

        restored = AlertState.from_json(state.to_json())
        outcome = run_check(tokens, NOW + 3600, restored, send)

        self.assertFalse(outcome.sent)
        self.assertEqual(len(messages), 1)

    def test_outcome_exposes_all_and_new_alerts(self):
        messages, send = sender()
        state = AlertState()
        tokens = [TokenInfo("google", NOW + 6 * DAY), TokenInfo("meta", None)]

        first = run_check(tokens, NOW, state, send)
        self.assertEqual([a.name for a in first.alerts], ["google", "meta"])
        self.assertEqual(len(first.new_alerts), 2)

        second = run_check(tokens, NOW + 60, state, send)
        self.assertEqual(len(second.alerts), 2)
        self.assertEqual(second.new_alerts, [])

    def test_rejects_bad_state_send_and_repeat_window(self):
        with self.assertRaises(TypeError):
            run_check([], NOW, {}, lambda text: None)
        with self.assertRaises(TypeError):
            run_check([], NOW, AlertState(), "not-callable")
        with self.assertRaises(ValueError):
            run_check([], NOW, AlertState(), lambda text: None, repeat_after_seconds=-1)


class MessageTest(unittest.TestCase):
    def test_message_names_tokens_and_actions(self):
        alerts = check_tokens(
            [
                TokenInfo("google-oauth", NOW - 60),
                TokenInfo("meta-token", NOW + 5 * DAY),
                TokenInfo("x-token", None),
            ],
            NOW,
        )
        message = format_message(alerts)

        self.assertIn("Token expiry warning", message)
        self.assertIn("google-oauth", message)
        self.assertIn("meta-token", message)
        self.assertIn("x-token", message)
        self.assertIn("expired", message.lower())
        self.assertIn("about 5 days left", message)
        self.assertIn("expiry unknown", message)
        self.assertIn("re-authorize", message)

    def test_message_does_not_leak_expiry_value_or_none(self):
        expires_at = NOW + 6 * DAY
        message = format_message(check_tokens([TokenInfo("google-oauth", expires_at)], NOW))
        self.assertNotIn(str(int(expires_at)), message)
        self.assertNotIn(str(expires_at), message)
        self.assertNotIn("None", message)

        unknown_message = format_message(check_tokens([TokenInfo("x-token", None)], NOW))
        self.assertNotIn("None", unknown_message)

    def test_message_uses_hours_when_under_a_day(self):
        message = format_message(check_tokens([TokenInfo("meta", NOW + 3 * 3600)], NOW))
        self.assertIn("about 3 hours left", message)

    def test_empty_alerts_give_empty_message(self):
        self.assertEqual(format_message([]), "")


class AlertStateTest(unittest.TestCase):
    def test_json_roundtrip(self):
        state = AlertState(sent={"a\x00warn:86400": NOW}, expiry={"a": NOW + DAY})
        restored = AlertState.from_json(state.to_json())
        self.assertEqual(restored.sent, state.sent)
        self.assertEqual(restored.expiry, state.expiry)

    def test_from_json_rejects_bad_payloads(self):
        with self.assertRaises(TypeError):
            AlertState.from_json("[]")
        with self.assertRaises(ValueError):
            AlertState.from_json('{"version": 99, "sent": {}, "expiry": {}}')
        with self.assertRaises(TypeError):
            AlertState.from_json('{"version": 1, "sent": [], "expiry": {}}')

    def test_save_and_load_roundtrip(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "token_state.json"

        state = AlertState(sent={"a\x00expired": NOW}, expiry={"a": NOW - 1})
        state.save(path)
        restored = AlertState.load(path)

        self.assertEqual(restored.sent, state.sent)
        self.assertEqual(restored.expiry, state.expiry)

    def test_save_is_atomic_when_write_fails(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "token_state.json"
        AlertState(sent={"a\x00expired": NOW}, expiry={"a": NOW - 1}).save(path)
        before = path.read_text(encoding="utf-8")

        # Mô phỏng tiến trình chết đúng lúc thay tệp: tệp cũ phải còn nguyên, không để rác.
        with mock.patch("token_expiry.os.replace", side_effect=OSError("chết giữa chừng")):
            with self.assertRaises(OSError):
                AlertState(sent={"b\x00expired": NOW}, expiry={"b": 1.0}).save(path)

        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(AlertState.load(path).sent, {"a\x00expired": NOW})
        self.assertEqual(sorted(os.listdir(tmp.name)), ["token_state.json"])

    def test_save_replaces_existing_file(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "token_state.json"
        AlertState(sent={"a": 1.0}).save(path)
        AlertState(sent={"a": 2.0}).save(path)
        self.assertEqual(AlertState.load(path).sent, {"a": 2.0})
        self.assertEqual(sorted(os.listdir(tmp.name)), ["token_state.json"])


if __name__ == "__main__":
    unittest.main()
