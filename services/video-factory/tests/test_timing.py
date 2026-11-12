"""Test timeline và phụ đề: câu, SRT, lệch cảnh/câu ≤ 0,2 giây."""
import unittest

from tests import support

import timing


def scenes():
    return support.script_doc()["scenes"]


class SplitSentencesTest(unittest.TestCase):
    def test_splits_vietnamese_sentences(self):
        text = "Câu một. Câu hai! Câu ba? Còn đây…"
        self.assertEqual(
            timing.split_sentences(text),
            ["Câu một.", "Câu hai!", "Câu ba?", "Còn đây…"],
        )

    def test_collapses_whitespace_and_empty(self):
        self.assertEqual(timing.split_sentences("  Một   câu.\n\nHai câu. "), ["Một câu.", "Hai câu."])
        self.assertEqual(timing.split_sentences("   "), [])


class TimelineTest(unittest.TestCase):
    def test_scene_and_sentence_times_match_tts(self):
        durations = {"s1": [1.5, 2.5], "s2": [5.0], "s3": [4.0]}
        doc = scenes()
        doc[0] = dict(doc[0], narration="Câu một. Câu hai.", duration_s=4)
        result = timing.build_timeline(doc, durations)
        self.assertAlmostEqual(result.total_s, 13.0, places=3)
        self.assertEqual(result.scenes[0].start_s, 0.0)
        self.assertAlmostEqual(result.scenes[0].end_s, 4.0)
        self.assertAlmostEqual(result.scenes[1].start_s, 4.0)
        self.assertAlmostEqual(result.scenes[2].end_s, 13.0)
        self.assertEqual(result.drifts(), [])

    def test_drift_over_tolerance_is_reported(self):
        durations = {"s1": [4.3], "s2": [5.0], "s3": [4.0]}
        result = timing.build_timeline(scenes(), durations)
        drifts = result.drifts()
        self.assertEqual([drift.scene_id for drift in drifts], ["s1"])
        self.assertAlmostEqual(drifts[0].delta_s, 0.3, places=3)

    def test_drift_at_tolerance_is_accepted(self):
        durations = {"s1": [4.2], "s2": [5.0], "s3": [4.0]}
        self.assertEqual(timing.build_timeline(scenes(), durations).drifts(), [])

    def test_wrong_sentence_count_is_error(self):
        with self.assertRaises(timing.TimelineError):
            timing.build_timeline(scenes(), {"s1": [1.0, 1.0], "s2": [5.0], "s3": [4.0]})

    def test_missing_scene_duration_is_error(self):
        with self.assertRaises(timing.TimelineError):
            timing.build_timeline(scenes(), {"s1": [4.0]})

    def test_non_positive_duration_is_error(self):
        with self.assertRaises(timing.TimelineError):
            timing.build_timeline(scenes(), {"s1": [0], "s2": [5], "s3": [4]})

    def test_non_finite_durations_are_error(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value):
                with self.assertRaises(timing.TimelineError):
                    timing.build_timeline(
                        scenes(), {"s1": [value], "s2": [5], "s3": [4]}
                    )

    def test_non_finite_planned_duration_is_error(self):
        doc = scenes()
        doc[0]["duration_s"] = float("nan")
        with self.assertRaises(timing.TimelineError):
            timing.build_timeline(doc, {"s1": [4], "s2": [5], "s3": [4]})


class CaptionsTest(unittest.TestCase):
    def test_srt_contains_vietnamese_sentences_in_order(self):
        doc = scenes()
        doc[0] = dict(doc[0], narration="Câu một. Câu hai.", duration_s=4)
        timeline = timing.build_timeline(doc, {"s1": [1.5, 2.5], "s2": [5.0], "s3": [4.0]})
        srt = timing.captions_srt(timeline)
        self.assertTrue(srt.startswith("1\n00:00:00,000 --> 00:00:01,500\nCâu một.\n\n"))
        self.assertIn("2\n00:00:01,500 --> 00:00:04,000\nCâu hai.\n\n", srt)
        self.assertIn("4\n00:00:09,000 --> 00:00:13,000\nBản đồ cho thấy vị trí.\n", srt)
        self.assertNotIn("https://", srt)

    def test_report_rounds_seconds(self):
        timeline = timing.build_timeline(scenes(), {"s1": [4.0], "s2": [5.0], "s3": [4.0]})
        report = timing.timeline_report(timeline)
        self.assertEqual(report["total_s"], 13.0)
        self.assertEqual(report["drifts"], [])
        self.assertEqual(report["scenes"][1]["start_s"], 4.0)


if __name__ == "__main__":
    unittest.main()
