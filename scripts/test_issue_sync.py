"""Kiểm thử scripts/issue_sync.py: phân tích liên kết issue và kế hoạch đổi label tt:*.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import issue_sync  # noqa: E402


class ParseLinks(unittest.TestCase):
    def test_closes_and_refs_with_colon(self):
        body = "## Vấn đề\n\nRefs: #12\nCloses: #5\n"
        self.assertEqual(issue_sync.parse_links(body), ({5}, {12}))

    def test_github_native_keywords_without_colon(self):
        body = "Fixes #7\nResolves #8\nref #9"
        self.assertEqual(issue_sync.parse_links(body), ({7, 8}, {9}))

    def test_comma_separated_list(self):
        self.assertEqual(issue_sync.parse_links("Refs: #1, #2 ,#3"), (set(), {1, 2, 3}))

    def test_closes_wins_over_refs_for_same_issue(self):
        self.assertEqual(issue_sync.parse_links("Refs: #4\nCloses: #4"), ({4}, set()))

    def test_ignores_cross_repo_and_plain_mentions(self):
        body = "Refs: other/repo#5\nxem #6 và Refs-not: #10\nCloses: abc"
        self.assertEqual(issue_sync.parse_links(body), (set(), set()))

    def test_empty_or_none_body(self):
        self.assertEqual(issue_sync.parse_links(""), (set(), set()))
        self.assertEqual(issue_sync.parse_links(None), (set(), set()))

    def test_only_digits_are_extracted(self):
        # Thân PR là dữ liệu không tin cậy: chỉ được lấy số nguyên.
        closes, refs = issue_sync.parse_links("Closes: #12; rm -rf / #13")
        self.assertEqual((closes, refs), ({12}, set()))


class PlanLabels(unittest.TestCase):
    def test_opened_sets_in_progress_and_drops_other_status(self):
        add, remove = issue_sync.plan_labels("opened", False, True, ["tt:ready", "phase-1"])
        self.assertEqual((add, remove), ("tt:dang-lam", ["tt:ready"]))

    def test_opened_is_noop_when_already_in_progress(self):
        self.assertIsNone(issue_sync.plan_labels("opened", False, True, ["tt:dang-lam"]))

    def test_opened_does_not_reopen_done_issue(self):
        self.assertIsNone(issue_sync.plan_labels("opened", False, True, ["tt:xong"]))

    def test_merged_closing_issue_becomes_done(self):
        add, remove = issue_sync.plan_labels("closed", True, True, ["tt:dang-lam", "nguoi:B"])
        self.assertEqual((add, remove), ("tt:xong", ["tt:dang-lam"]))

    def test_merged_ref_only_issue_is_untouched(self):
        self.assertIsNone(issue_sync.plan_labels("closed", True, False, ["tt:dang-lam"]))

    def test_closed_without_merge_is_untouched(self):
        self.assertIsNone(issue_sync.plan_labels("closed", False, True, ["tt:dang-lam"]))

    def test_epic_is_never_changed(self):
        self.assertIsNone(issue_sync.plan_labels("opened", False, True, ["epic", "tt:ready"]))
        self.assertIsNone(issue_sync.plan_labels("closed", True, True, ["epic", "tt:dang-lam"]))

    def test_unknown_action_is_noop(self):
        self.assertIsNone(issue_sync.plan_labels("labeled", False, True, ["tt:ready"]))

    def test_issue_without_status_label_just_gets_new_one(self):
        add, remove = issue_sync.plan_labels("opened", False, True, ["phase-1"])
        self.assertEqual((add, remove), ("tt:dang-lam", []))


class Sync(unittest.TestCase):
    def make_gh(self, issues):
        calls = []

        def gh(args):
            calls.append(args)
            if args[:2] == ["issue", "view"]:
                number = int(args[2])
                if number not in issues:
                    raise issue_sync.GhError(f"issue {number} not found")
                return json.dumps({"labels": [{"name": n} for n in issues[number]]})
            return ""

        return gh, calls

    def edits(self, calls):
        return [c for c in calls if c[:2] == ["issue", "edit"]]

    def test_opened_pr_updates_linked_issue(self):
        gh, calls = self.make_gh({12: ["tt:ready"]})
        failures = issue_sync.sync("opened", False, "Refs: #12", gh)
        self.assertEqual(failures, 0)
        self.assertEqual(
            self.edits(calls),
            [["issue", "edit", "12", "--add-label", "tt:dang-lam", "--remove-label", "tt:ready"]],
        )

    def test_merged_pr_marks_closing_issue_done_but_not_refs(self):
        gh, calls = self.make_gh({5: ["tt:dang-lam"], 12: ["tt:dang-lam"]})
        failures = issue_sync.sync("closed", True, "Closes: #5\nRefs: #12", gh)
        self.assertEqual(failures, 0)
        self.assertEqual(
            self.edits(calls),
            [["issue", "edit", "5", "--add-label", "tt:xong", "--remove-label", "tt:dang-lam"]],
        )

    def test_missing_issue_counts_as_failure_but_continues(self):
        gh, calls = self.make_gh({2: ["tt:ready"]})
        failures = issue_sync.sync("opened", False, "Refs: #99\nRefs: #2", gh)
        self.assertEqual(failures, 1)
        self.assertEqual(len(self.edits(calls)), 1)

    def test_no_links_is_not_a_failure(self):
        gh, calls = self.make_gh({})
        self.assertEqual(issue_sync.sync("opened", False, "no links here", gh), 0)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
