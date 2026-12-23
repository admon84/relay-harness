import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lite_run as lr  # noqa: E402


def run_stages(verdicts, quick=False):
    """The stages of an item whose reviews give `verdicts`, and whose other stages succeed."""
    state, stages, reviews = lr.ItemState(quick=quick), [], iter(verdicts)
    while (stage := lr.next_stage(state)) not in ("commit", "block"):
        stages.append(stage)
        state = lr.apply_result(state, stage, next(reviews) if stage == "review" else "done")
    return stages + [stage]


class StageOrderTests(unittest.TestCase):
    def test_a_pass_goes_to_the_commit(self):
        self.assertEqual(run_stages(["pass"]), ["plan", "implement", "review", "commit"])

    def test_a_quick_item_has_no_plan_and_one_review(self):
        self.assertEqual(run_stages(["pass"], quick=True), ["implement", "review", "commit"])

    def test_one_failed_review_gives_one_fix_round(self):
        self.assertEqual(run_stages(["fail", "pass"]), ["plan", "implement", "review", "fix", "review", "commit"])

    def test_three_failed_reviews_block_the_item(self):
        self.assertEqual(
            run_stages(["fail"] * 3),
            ["plan", "implement", "review", "fix", "review", "fix", "review", "block"],
        )

    def test_a_retry_keeps_only_the_plan(self):
        state = lr.ItemState(planned=True, built=True, reviews=("fail",) * 3, fixes=2, outcome="blocked")

        self.assertEqual(lr.retry_state(state, quick=False), lr.ItemState(planned=True))
        self.assertEqual(lr.next_stage(lr.retry_state(state, quick=False)), "implement")
        self.assertEqual(lr.next_stage(lr.retry_state(lr.ItemState(), quick=False)), "plan")

    def test_the_state_survives_json(self):
        state = lr.ItemState(planned=True, built=True, reviews=("fail",), reviewed_tree="abc")

        self.assertEqual(lr.ItemState.from_json(dict(state.__dict__, reviews=["fail"])), state)


class ResultTests(unittest.TestCase):
    def test_reads_the_last_line(self):
        cases = {
            "Done.\nSTATUS: done\n\n": ("done", ""),
            "`STATUS: pass`": ("pass", ""),
            "STATUS: fail - 2 must-fix findings": ("fail", "2 must-fix findings"),
            "STATUS: blocked - no API key": ("blocked", "no API key"),
        }
        for report, expected in cases.items():
            with self.subTest(report=report):
                self.assertEqual(lr.parse_result(report), expected)

    def test_gives_no_verdict_for_any_other_line(self):
        for report in ("", "I finished.", "STATUS: regressed", "STATUS: done, mostly", "STATUS: done\nBye."):
            with self.subTest(report=report):
                self.assertEqual(lr.parse_result(report)[0], "")


def review(evidence, heading="## Round 1"):
    return f"{heading}\n\n| Criterion | Result | Evidence |\n|---|---|---|\n| It works | pass | {evidence} |\n"


class ReviewProblemTests(unittest.TestCase):
    def test_accepts_a_pass_with_evidence(self):
        self.assertEqual(lr.review_problem(review("app.py:3"), 0, "pass"), "")

    def test_refuses_a_pass_without_evidence(self):
        for text in (review(""), review("-"), "## Round 1\n\nLooks good.\n"):
            with self.subTest(text=text):
                self.assertNotEqual(lr.review_problem(text, 0, "pass"), "")

    def test_a_fail_needs_a_round_but_no_evidence(self):
        self.assertEqual(lr.review_problem(review(""), 0, "fail"), "")
        self.assertEqual(lr.review_problem(review("app.py:3"), 1, "fail"), "review.md has no new round")

    def test_reads_only_the_last_round(self):
        text = review("app.py:3") + review("", "## Round 2")

        self.assertNotEqual(lr.review_problem(text, 1, "pass"), "")


class CommitMessageTests(unittest.TestCase):
    def test_uses_the_written_title_and_body(self):
        self.assertEqual(lr.commit_message("Add a retry.\n\nTwo times.\n", "Item"), "Add a retry\n\nTwo times.\n")

    def test_falls_back_to_a_shortened_item_title(self):
        message = lr.commit_message("", "word " * 30)

        self.assertEqual(message, ("word " * 14).strip() + "\n")


if __name__ == "__main__":
    unittest.main()
