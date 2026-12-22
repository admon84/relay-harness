import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import datetime
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_instructions as ri  # noqa: E402
import relay_options as ro  # noqa: E402
import relay_queue as rq  # noqa: E402
import relay_state as hs  # noqa: E402

AFTER_IMPL = hs.ItemState(completed=("plan", "impl"))
FINISHED = hs.ItemState(
    completed=hs.DONE_STAGES, review=hs.LoopState(("pass",)), quality=hs.LoopState(("pass",))
)


GOOD_REVIEW = """## Round 1

Proof command: python -m unittest -> exit 0

| Criterion | Result | Evidence |
|---|---|---|
| The button exports | pass | ran `python -m unittest`, 12 tests ok |
| The filter applies | pass | src/export.py line 40 |

Findings:
- note: none
"""


def review(state, result):
    return hs.record_loop_result(state, hs.REVIEW_LOOP, result)


def fix(state):
    return hs.record_loop_round(state, hs.REVIEW_LOOP)


def quality(state, result):
    return hs.record_loop_result(state, hs.QUALITY_LOOP, result)


def refactor(state):
    return hs.record_loop_round(state, hs.QUALITY_LOOP)


def stage_of(state, stop_after=None):
    return hs.next_step(state, stop_after).stage


class NextStepTests(unittest.TestCase):
    def test_fresh_item_starts_with_the_plan(self):
        self.assertEqual(stage_of(hs.ItemState()), "plan")

    def test_stages_run_in_order(self):
        state = hs.ItemState()
        for expected in ("plan", "impl"):
            self.assertEqual(stage_of(state), expected)
            state = hs.mark_done(state, expected)
        self.assertEqual(stage_of(state), "review")

    def test_passing_reviews_lead_to_test_guide_then_retro_then_finish(self):
        state = review(AFTER_IMPL, "pass")
        self.assertEqual(stage_of(state), "quality")
        state = quality(state, "pass")
        self.assertEqual(stage_of(state), "test_guide")
        state = hs.mark_done(state, "test_guide")
        self.assertEqual(stage_of(state), "retro")
        self.assertEqual(stage_of(hs.mark_done(state, "retro")), "finish")

    def test_failing_review_leads_to_fix_then_review_again(self):
        state = review(AFTER_IMPL, "fail")
        self.assertEqual(stage_of(state), "fix")
        state = fix(state)
        self.assertEqual(stage_of(state), "review")
        state = review(state, "pass")
        self.assertEqual(stage_of(state), "quality")

    def test_item_blocks_after_two_failed_fix_rounds(self):
        state = AFTER_IMPL
        for _ in range(hs.MAX_FIX_ROUNDS):
            state = fix(review(state, "fail"))
        state = review(state, "fail")
        step = hs.next_step(state)
        self.assertEqual(step.stage, "blocked")
        self.assertIn("2 fix rounds", step.reason)

    def test_review_must_pass_before_the_quality_review(self):
        self.assertEqual(stage_of(review(AFTER_IMPL, "fail")), "fix")
        with self.assertRaises(hs.StateError):
            quality(review(AFTER_IMPL, "fail"), "pass")

    def test_stop_after_stops_once_that_stage_is_complete(self):
        self.assertEqual(stage_of(hs.ItemState(), "plan"), "plan")
        self.assertEqual(stage_of(hs.ItemState(completed=("plan",)), "plan"), "stop")
        self.assertEqual(stage_of(hs.ItemState(completed=("plan",)), "impl"), "impl")
        self.assertEqual(stage_of(AFTER_IMPL, "impl"), "stop")

    def test_resume_skips_completed_stages(self):
        self.assertEqual(stage_of(hs.ItemState(completed=("plan",))), "impl")


AFTER_REVIEW = review(AFTER_IMPL, "pass")


def exhaust_quality(last_result):
    state = AFTER_REVIEW
    for _ in range(hs.MAX_FIX_ROUNDS):
        state = refactor(quality(state, "fail"))
    return quality(state, last_result)


class QualityLoopTests(unittest.TestCase):
    def test_failing_quality_review_leads_to_refactor_then_quality_again(self):
        state = quality(AFTER_REVIEW, "fail")
        self.assertEqual(stage_of(state), "refactor")
        state = refactor(state)
        self.assertEqual(stage_of(state), "quality")
        self.assertEqual(stage_of(quality(state, "pass")), "test_guide")

    def test_regressed_result_after_a_refactor_gets_another_round(self):
        state = refactor(quality(AFTER_REVIEW, "fail"))
        self.assertEqual(stage_of(quality(state, "regressed")), "refactor")

    def test_the_first_quality_round_cannot_regress(self):
        with self.assertRaisesRegex(hs.StateError, "needs a refactor round"):
            quality(AFTER_REVIEW, "regressed")

    def test_failing_quality_after_all_rounds_continues_as_debt(self):
        state = exhaust_quality("fail")
        self.assertEqual(stage_of(state), "test_guide")
        self.assertTrue(state.quality_debt)

    def test_regressed_quality_after_all_rounds_blocks(self):
        state = exhaust_quality("regressed")
        step = hs.next_step(state)
        self.assertEqual(step.stage, "blocked")
        self.assertIn("2 refactor rounds", step.reason)
        self.assertIn("regressed", step.reason)
        self.assertFalse(state.quality_debt)

    def test_debt_only_once_the_loop_is_over(self):
        self.assertFalse(AFTER_REVIEW.quality_debt)
        self.assertFalse(quality(AFTER_REVIEW, "fail").quality_debt)
        self.assertFalse(quality(AFTER_REVIEW, "pass").quality_debt)

    def test_quality_rejects_an_unknown_result(self):
        with self.assertRaisesRegex(hs.StateError, "regressed"):
            quality(AFTER_REVIEW, "maybe")

    def test_review_loop_has_no_debt(self):
        state = AFTER_IMPL
        for _ in range(hs.MAX_FIX_ROUNDS):
            state = fix(review(state, "fail"))
        self.assertFalse(hs.has_debt(review(state, "fail").review, hs.REVIEW_LOOP))


class TransitionGuardTests(unittest.TestCase):
    def test_done_must_match_the_next_stage(self):
        with self.assertRaises(hs.StateError):
            hs.mark_done(hs.ItemState(), "impl")

    def test_done_rejects_review_and_unknown_stages(self):
        with self.assertRaises(hs.StateError):
            hs.mark_done(AFTER_IMPL, "review")

    def test_review_needs_a_review_to_be_next(self):
        with self.assertRaises(hs.StateError):
            review(hs.ItemState(), "pass")
        with self.assertRaises(hs.StateError):
            review(AFTER_IMPL, "maybe")

    def test_fix_needs_a_failed_review(self):
        with self.assertRaises(hs.StateError):
            fix(AFTER_IMPL)

    def test_state_is_not_changed_in_place(self):
        hs.mark_done(hs.ItemState(), "plan")
        self.assertEqual(hs.ItemState().completed, ())


class RetryTests(unittest.TestCase):
    def exhausted_state(self):
        state = AFTER_IMPL
        for _ in range(hs.MAX_FIX_ROUNDS):
            state = fix(review(state, "fail"))
        return review(state, "fail")

    def test_item_that_used_up_its_fix_rounds_can_run_again(self):
        self.assertEqual(stage_of(self.exhausted_state()), "blocked")
        self.assertEqual(stage_of(hs.reset_for_retry(self.exhausted_state())), "impl")

    def test_retry_keeps_the_plan_and_drops_later_work(self):
        state = hs.ItemState(
            ("plan", "impl", "test_guide"),
            hs.LoopState(("pass",)),
            hs.LoopState(("fail",), 1),
            "abc",
        )
        self.assertEqual(hs.reset_for_retry(state), hs.ItemState(("plan",)))

    def test_item_blocked_at_the_plan_restarts_at_the_plan(self):
        self.assertEqual(stage_of(hs.reset_for_retry(hs.ItemState())), "plan")

    def test_archive_moves_blocked_note_and_appends_to_an_older_one(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "blocked.md").write_text("first", encoding="utf-8")
            hs.archive_blocked_note(folder)
            self.assertFalse((folder / "blocked.md").exists())
            self.assertEqual((folder / "blocked.previous.md").read_text(encoding="utf-8"), "first")
            (folder / "blocked.md").write_text("second", encoding="utf-8")
            hs.archive_blocked_note(folder)
            self.assertEqual(
                (folder / "blocked.previous.md").read_text(encoding="utf-8"),
                "first" + hs.RETRY_SEPARATOR + "second",
            )

    def test_archive_without_a_blocked_note_does_nothing(self):
        with tempfile.TemporaryDirectory() as name:
            hs.archive_blocked_note(Path(name))
            self.assertEqual(list(Path(name).iterdir()), [])


class IntegrationFailureTests(unittest.TestCase):
    def test_the_first_failure_runs_the_item_again_from_the_plan(self):
        state = hs.record_integration_failure(FINISHED, "check-failed")
        self.assertEqual(state, hs.ItemState(integration_failures=("check-failed",)))
        self.assertEqual(stage_of(state), "plan")

    def test_the_second_failure_blocks_the_item(self):
        again = replace(FINISHED, integration_failures=("conflict",))
        step = hs.next_step(hs.record_integration_failure(again, "check-failed"))
        self.assertEqual(step.stage, "blocked")
        self.assertIn("conflict, check-failed", step.reason)

    def test_a_blocked_integration_keeps_the_stages_that_ran_in_the_timeline(self):
        state = replace(FINISHED, integration_failures=("conflict", "conflict"))
        self.assertEqual([entry["stage"] for entry in hs.stage_timeline(state)], list(ro.PROFILES["full"]))

    def test_only_a_finished_item_can_fail_integration(self):
        with self.assertRaises(hs.StateError):
            hs.record_integration_failure(AFTER_IMPL, "conflict")

    def test_retry_clears_the_failures(self):
        state = replace(FINISHED, integration_failures=("conflict", "conflict"))
        self.assertEqual(hs.reset_for_retry(state).integration_failures, ())


class ReviewEvidenceTests(unittest.TestCase):
    def problem(self, text):
        with tempfile.TemporaryDirectory() as folder:
            if text is not None:
                (Path(folder) / hs.REVIEW_FILE).write_text(text, encoding="utf-8")
            return hs.review_evidence_problem(Path(folder))

    def test_a_round_with_evidence_for_each_criterion_has_no_problem(self):
        self.assertIsNone(self.problem(GOOD_REVIEW))

    def test_a_missing_file_or_a_file_without_a_round_is_a_problem(self):
        self.assertIn("no round", self.problem(None))
        self.assertIn("no round", self.problem("Some notes"))

    def test_a_round_without_a_criterion_row_is_a_problem(self):
        text = "## Round 1" + chr(10) + chr(10) + "| Criterion | Result | Evidence |" + chr(10) + "|---|---|---|" + chr(10)
        self.assertIn("no criterion row", self.problem(text))

    def test_a_row_without_evidence_is_a_problem(self):
        for cell in ("", " ", "-", "--"):
            text = GOOD_REVIEW.replace("src/export.py line 40", cell)
            self.assertIn("no evidence", self.problem(text), repr(cell))

    def test_only_the_last_round_counts(self):
        bad = "## Round 1" + chr(10) + chr(10) + "| Criterion | Result | Evidence |" + chr(10) + "|---|---|---|" + chr(10)
        self.assertIsNone(self.problem(bad + chr(10) + GOOD_REVIEW.replace("Round 1", "Round 2")))
        self.assertIsNotNone(self.problem(GOOD_REVIEW + chr(10) + bad.replace("Round 1", "Round 2")))


class AnswerTests(unittest.TestCase):
    QUESTION = "# Blocked\n\nWhich date format?\n- ISO\n- US\n"

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.queue = self.root / "QUEUE.md"
        self.queue.write_text("- [!] A  <!-- id: a; see blocked.md -->\n- [ ] B\n", encoding="utf-8")
        self.note = self.root / ".relay" / "items" / "a" / "blocked.md"
        self.note.parent.mkdir(parents=True)
        self.note.write_text(self.QUESTION, encoding="utf-8")

    def files(self):
        return self.queue.read_text(encoding="utf-8"), self.note.read_text(encoding="utf-8")

    def test_an_answer_goes_under_the_question_and_queues_the_item(self):
        result = hs.answer_blocked(self.root, self.queue, "a", "  ISO, as in the API.\n")
        self.assertEqual(result, {"id": "a", "status": "queued"})
        queue, note = self.files()
        self.assertEqual(queue, "- [ ] A  <!-- id: a -->\n- [ ] B\n")
        self.assertEqual(note, self.QUESTION + "\n## Answer\n\nISO, as in the API.\n")

    def assert_refused(self, item_id, answer, message):
        before = self.files()
        with self.assertRaisesRegex((hs.StateError, rq.QueueError), message):
            hs.answer_blocked(self.root, self.queue, item_id, answer)
        self.assertEqual(self.files(), before)

    def test_an_empty_answer_is_refused(self):
        self.assert_refused("a", " \n", "the answer is empty")

    def test_an_answer_during_a_run_is_refused(self):
        hs.acquire_run_lock(rq.lock_path(self.root, hs.RUN_LOCK_FILE), "run", datetime(2026, 12, 9, 10, 0, 0))
        self.assert_refused("a", "ISO", "holds the run lock")

    def test_an_item_that_is_not_blocked_is_refused(self):
        self.queue.write_text("- [!] A  <!-- id: a; see blocked.md -->\n- [~] B  <!-- id: b -->\n", encoding="utf-8")
        self.assert_refused("b", "ISO", "is in_progress, so it cannot go back to the queue")

    def test_an_item_without_a_question_is_refused(self):
        self.note.unlink()
        with self.assertRaisesRegex(hs.StateError, "has no question to answer"):
            hs.answer_blocked(self.root, self.queue, "a", "ISO")
        self.assertIn("- [!] A", self.queue.read_text(encoding="utf-8"))

    def test_the_command_reads_the_answer_from_standard_input(self):
        out = StringIO()
        with patch("sys.stdin", StringIO("ISO\n")), redirect_stdout(out):
            self.assertEqual(hs.main(["answer", "--queue", str(self.queue), "a"]), 0)
        self.assertEqual(json.loads(out.getvalue())["status"], "queued")
        self.assertTrue(self.files()[1].endswith("## Answer\n\nISO\n"))


class HaltAndLockTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)

    def test_a_halt_request_is_listed_and_cleared_by_id(self):
        hs.request_halt(self.root, "a")
        hs.request_halt(self.root, "b")
        self.assertEqual(hs.halt_requests(self.root), frozenset({"a", "b"}))
        self.assertEqual(hs.clear_halt(self.root, "a"), ["a"])
        self.assertEqual(hs.halt_requests(self.root), frozenset({"b"}))

    def test_clear_without_an_id_removes_every_request(self):
        hs.request_halt(self.root, "a")
        hs.request_halt(self.root, "b")
        self.assertEqual(hs.clear_halt(self.root, None), ["a", "b"])
        self.assertEqual(hs.halt_requests(self.root), frozenset())
        self.assertEqual(hs.clear_halt(self.root, "a"), [])

    def test_the_halt_folder_stays_out_of_the_commit(self):
        hs.request_halt(self.root, "a")
        self.assertIn("halt/", (self.root / ".relay" / ".gitignore").read_text(encoding="utf-8").splitlines())

    def test_the_lock_records_the_last_action(self):
        lock = self.root / "RUN.lock"
        hs.acquire_run_lock(lock, "me", datetime(2026, 12, 9, 10, 0, 0))
        hs.touch_run_lock(lock, datetime(2026, 12, 9, 10, 5, 0))
        info = hs.lock_info(lock, datetime(2026, 12, 9, 10, 20, 30))
        self.assertEqual((info["held"], info["owner"], info["idle_seconds"]), (True, "me", 930))
        self.assertEqual(info["started"], "2026-12-09T10:00:00")

    def test_a_second_run_hears_when_the_first_acted_last(self):
        lock = self.root / "RUN.lock"
        hs.acquire_run_lock(lock, "me", datetime(2026, 12, 9, 10, 0, 0))
        hs.touch_run_lock(lock, datetime(2026, 12, 9, 10, 5, 0))
        with self.assertRaisesRegex(hs.StateError, "last action was at 2026-12-09T10:05:00"):
            hs.acquire_run_lock(lock, "other", datetime(2026, 12, 9, 11, 0, 0))

    def test_a_lock_from_an_older_version_has_no_heartbeat_and_uses_its_start(self):
        lock = self.root / "RUN.lock"
        lock.write_text('{"owner": "me", "started": "2026-12-09T10:00:00"}', encoding="utf-8")
        self.assertEqual(hs.lock_info(lock, datetime(2026, 12, 9, 10, 1, 0))["idle_seconds"], 60)

    def test_touching_a_missing_lock_changes_nothing(self):
        hs.touch_run_lock(self.root / "RUN.lock", datetime(2026, 12, 9, 10, 0, 0))
        self.assertFalse((self.root / "RUN.lock").exists())
        self.assertEqual(hs.lock_info(self.root / "RUN.lock", datetime.now()), {"held": False})


class ReplanTests(unittest.TestCase):
    def test_an_item_with_a_plan_and_no_code_plans_again(self):
        state = hs.reset_for_replan(hs.ItemState(completed=("plan",)))
        self.assertEqual(stage_of(state), "plan")
        self.assertEqual(state.completed, ())

    def test_an_item_with_code_cannot_plan_again(self):
        with self.assertRaises(hs.StateError):
            hs.reset_for_replan(AFTER_IMPL)

    def test_an_item_without_a_plan_cannot_plan_again(self):
        with self.assertRaises(hs.StateError):
            hs.reset_for_replan(hs.ItemState())


class RemainingStagesTests(unittest.TestCase):
    def test_fresh_item_has_every_stage(self):
        self.assertEqual(hs.remaining_stages(hs.ItemState()), list(ro.PROFILES["full"]))

    def test_passed_reviews_are_not_remaining(self):
        self.assertEqual(hs.remaining_stages(AFTER_REVIEW), ["quality", "test_guide", "retro"])
        self.assertEqual(hs.remaining_stages(quality(AFTER_REVIEW, "pass")), ["test_guide", "retro"])

    def test_quality_debt_is_not_remaining(self):
        self.assertEqual(hs.remaining_stages(exhaust_quality("fail")), ["test_guide", "retro"])


class StateFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = Path(self.dir.name) / ".relay" / "items" / "a"

    def test_missing_file_is_a_fresh_state(self):
        self.assertEqual(hs.read_state(self.folder), hs.ItemState())

    def test_state_round_trips_and_creates_the_folder(self):
        state = hs.ItemState(("plan",), hs.LoopState(("fail",), 1), hs.LoopState(("pass",)), "abc123")
        hs.write_state(self.folder, state)
        self.assertEqual(hs.read_state(self.folder), state)

    def test_state_file_from_before_the_quality_loop_loads(self):
        self.folder.mkdir(parents=True)
        old = {"completed": ["brief", "plan", "impl"], "reviews": ["fail", "pass"], "fix_rounds": 1, "commit": None}
        (self.folder / hs.STATE_FILE).write_text(json.dumps(old), encoding="utf-8")
        state = hs.read_state(self.folder)
        self.assertEqual(state.review, hs.LoopState(("fail", "pass"), 1))
        self.assertEqual(state.quality, hs.LoopState())
        self.assertEqual(stage_of(state), "quality")
        self.assertEqual(state.integration_failures, ())

    def test_a_stored_brief_stage_is_dropped(self):
        cases = [(["brief"], (), "plan"), (["brief", "plan"], ("plan",), "impl")]
        for stored, completed, stage in cases:
            with self.subTest(stored=stored):
                state = hs.ItemState.from_json({"completed": stored})
                self.assertEqual((state.completed, stage_of(state)), (completed, stage))

    def test_integration_failures_round_trip(self):
        state = hs.ItemState(integration_failures=("conflict",))
        hs.write_state(self.folder, state)
        self.assertEqual(hs.read_state(self.folder), state)

    def test_corrupt_file_raises_with_the_path(self):
        self.folder.mkdir(parents=True)
        (self.folder / hs.STATE_FILE).write_text("{not json", encoding="utf-8")
        with self.assertRaisesRegex(hs.StateError, "state.json"):
            hs.read_state(self.folder)


class CommitMessageTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = Path(self.dir.name)

    def write(self, name, text):
        (self.folder / name).write_text(text, encoding="utf-8")

    def test_title_loses_its_final_period_and_the_body_stays(self):
        self.assertEqual(
            hs.format_commit_message("Fix the crash.\n\nThe input was empty.\nNow it is checked.\n"),
            "Fix the crash\n\nThe input was empty.\nNow it is checked.\n",
        )

    def test_body_is_separated_from_the_title_by_one_blank_line(self):
        for text in ("Title\nBody", "Title\n\n\nBody"):
            self.assertEqual(hs.format_commit_message(text), "Title\n\nBody\n")

    def test_long_title_is_cut_after_a_whole_word(self):
        title = "word " * 20
        self.assertEqual(hs.format_commit_message(title), " ".join(["word"] * 14) + "\n")

    def test_title_at_the_limit_is_not_cut(self):
        title = "a" * 70 + " b"
        self.assertEqual(hs.format_commit_message(title), title + "\n")

    def test_long_word_is_cut_at_the_limit(self):
        message = hs.format_commit_message("a" * 100)
        self.assertEqual(message, "a" * hs.COMMIT_TITLE_MAX_LENGTH + "\n")

    def test_wip_suffix_counts_toward_the_limit(self):
        title = hs.format_commit_message("word " * 20, wip=True).rstrip("\n")
        self.assertTrue(title.endswith("word" + hs.WIP_TITLE_SUFFIX))
        self.assertLessEqual(len(title), hs.COMMIT_TITLE_MAX_LENGTH)

    def test_written_message_wins_over_the_item_title(self):
        self.write(hs.REQUEST_FILE, "# The request\n")
        self.write(hs.COMMIT_MESSAGE_FILE, "The change\n")
        self.assertEqual(hs.commit_message(self.folder), ("The change\n", None))

    def test_missing_or_empty_file_falls_back_to_the_item_title_with_a_warning(self):
        self.write(hs.REQUEST_FILE, "# Add a thing.\n\nDetails that stay out.\n")
        for text in (None, " \n"):
            if text is not None:
                self.write(hs.COMMIT_MESSAGE_FILE, text)
            message, warning = hs.commit_message(self.folder, wip=True)
            self.assertEqual(message, "Add a thing (work in progress)\n")
            self.assertIn(hs.COMMIT_MESSAGE_FILE, warning)

    def test_no_message_and_no_request_is_an_error(self):
        with self.assertRaisesRegex(hs.StateError, hs.REQUEST_FILE):
            hs.commit_message(self.folder)


class AgentSettingsTests(unittest.TestCase):
    def test_reads_model_and_effort_from_frontmatter(self):
        text = "---\nname: x\nmodel: opus\neffort: high\n---\nBody mentions model: nope\n"
        self.assertEqual(hs.parse_agent_settings(text), ("opus", "high"))

    def test_missing_values_are_default(self):
        self.assertEqual(hs.parse_agent_settings("---\nname: x\n---\n"), ("default", "default"))
        self.assertEqual(hs.parse_agent_settings("no frontmatter"), ("default", "default"))


def make_item(mark=" ", item_id=None, title="Do a thing"):
    text = f"- [{mark}] {title}" + (f"  <!-- id: {item_id} -->" if item_id else "") + "\n"
    return rq.parse_items(rq.split_lines(text))[0]


class DryRunTests(unittest.TestCase):
    SETTINGS = {name: ("sonnet", "high") for name in (*hs.AGENT_BY_STAGE.values(), hs.HOOK_AGENT)}
    BOTH_HOOKS = {ri.AFTER_RUN: "Merge.", ri.BEFORE_RUN: "Fetch."}

    def render(self, entries, instructions=None):
        return hs.render_dry_run(entries, self.SETTINGS, instructions or {})

    def test_lists_remaining_stages_with_models(self):
        text = self.render([(make_item(), hs.ItemState())])
        self.assertIn("(new) [queued] Do a thing", text)
        self.assertIn("plan        planner            sonnet/high", text)
        self.assertIn("test_guide  test-guide-writer", text)
        self.assertIn("quality     quality-reviewer", text)
        self.assertIn("retro       retro-writer", text)
        self.assertIn("2 refactor rounds (implementer, then quality-reviewer)", text)

    def test_resumed_item_lists_only_remaining_stages(self):
        item = make_item("~", "x")
        text = self.render([(item, hs.ItemState(completed=("plan",)))])
        self.assertNotIn("planner", text)
        self.assertIn("implementer", text)

    def test_empty_queue_message(self):
        self.assertIn("Nothing to run", self.render([]))

    def test_hook_points_stand_before_and_after_the_items(self):
        lines = self.render([(make_item(), hs.ItemState())], self.BOTH_HOOKS).splitlines()
        self.assertEqual(lines[0], "Before run    hook-runner        sonnet/high")
        self.assertEqual(lines[1], "(new) [queued] Do a thing")
        self.assertLess(lines.index("After run     hook-runner        sonnet/high"), lines.index(""))

    def test_hook_point_without_text_is_not_listed(self):
        text = self.render([(make_item(), hs.ItemState())], {ri.AFTER_RUN: "Merge."})
        self.assertNotIn(ri.BEFORE_RUN, text)
        self.assertIn(ri.AFTER_RUN, text)

    def test_empty_queue_lists_only_the_before_run_step(self):
        text = self.render([], self.BOTH_HOOKS)
        self.assertIn(ri.BEFORE_RUN, text)
        self.assertNotIn(ri.AFTER_RUN, text)


class ReportTests(unittest.TestCase):
    def test_report_has_a_table_row_and_a_blocked_section(self):
        rows = [
            hs.ReportRow(
                "a", "Add a", "done", "abc1234", reviews=2, fix_rounds=1,
                quality_reviews=2, refactor_rounds=1, decisions=3, has_manual_test=True,
            ),
            hs.ReportRow("b", "Add b", "blocked", reviews=3, fix_rounds=2, blocked_note=["Which scope?", "Option A"]),
            hs.ReportRow("c", "Add c", "stopped"),
        ]
        text = hs.render_report("2026-12-06-1", "relay/run-2026-12-06-1", rows)
        self.assertIn("| a: Add a | done | `abc1234` | 2 | 1 | 2 | 1 | 3 | `.relay/items/a/06-manual-test.md` |", text)
        self.assertIn("## Blocked: b", text)
        self.assertIn("> Which scope?", text)
        self.assertIn("- c: run `/relay:run` again to continue.", text)

    def test_report_without_problems_has_no_extra_sections(self):
        text = hs.render_report("r", "b", [hs.ReportRow("a", "A", "done", "x", reviews=1, has_manual_test=True)])
        for heading in ("## Blocked", "## Stopped", "## Quality debt", "## Process proposals"):
            self.assertNotIn(heading, text)
        self.assertNotIn("paused", text)

    def test_report_lists_quality_debt_and_process_proposals(self):
        rows = [
            hs.ReportRow("a", "A", "done", "x", quality_debt=True, proposals=["agents/reviewer.md: run lint"]),
            hs.ReportRow("b", "B", "done", "y", proposals=["skills/quality-rubric/SKILL.md: add a rule"]),
        ]
        text = hs.render_report("r", "b", rows)
        self.assertIn("## Quality debt", text)
        self.assertIn("- a: `.relay/items/a/05-quality.md`", text)
        self.assertNotIn("- b: `.relay/items/b/05-quality.md`", text)
        self.assertIn("## Process proposals", text)
        self.assertIn("### a\n\n- agents/reviewer.md: run lint", text)
        self.assertIn("### b\n\n- skills/quality-rubric/SKILL.md: add a rule", text)


class CollectReportRowTests(unittest.TestCase):
    def test_done_item_reads_debt_and_proposals_from_its_folder(self):
        with tempfile.TemporaryDirectory() as name:
            items_dir = Path(name)
            folder = items_dir / "a"
            hs.write_state(folder, hs.mark_done(hs.mark_done(exhaust_quality("fail"), "test_guide"), "retro"))
            (folder / hs.MANUAL_TEST_FILE).write_text("# Test\n", encoding="utf-8")
            (folder / hs.RETRO_FILE).write_text("## Prompt proposals\n\n- agents/x.md: y\n", encoding="utf-8")
            row = hs.collect_report_row(make_item("x", "a"), items_dir)
            self.assertEqual((row.outcome, row.quality_reviews, row.refactor_rounds), ("done", 3, 2))
            self.assertTrue(row.quality_debt)
            self.assertTrue(row.has_manual_test)
            self.assertEqual(row.proposals, ["agents/x.md: y"])

    def test_unfinished_item_has_no_debt(self):
        with tempfile.TemporaryDirectory() as name:
            hs.write_state(Path(name) / "a", exhaust_quality("fail"))
            self.assertFalse(hs.collect_report_row(make_item("~", "a"), Path(name)).quality_debt)


class ListSectionTests(unittest.TestCase):
    def test_reads_only_the_items_under_the_heading(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "07-retro.md"
            path.write_text(
                "# Retro\n\n## Rounds\n\n- not this\n\n## Prompt proposals\n\n- first\nprose\n- second\n\n## Lessons\n\n- not this\n",
                encoding="utf-8",
            )
            self.assertEqual(hs.read_list_section(path, "Prompt proposals"), ["first", "second"])

    def test_automation_proposals_are_not_prompt_proposals(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "07-retro.md"
            path.write_text(
                "# Retro\n\n## Automation proposals\n\n- add a clippy script\n\n## Prompt proposals\n\n- first\n"
                "\n## Automation proposals\n\n- add a test\n",
                encoding="utf-8",
            )
            self.assertEqual(hs.read_list_section(path, "Prompt proposals"), ["first"])

    def test_missing_file_or_heading_gives_no_items(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "07-retro.md"
            self.assertEqual(hs.read_list_section(path, "Prompt proposals"), [])
            path.write_text("# Retro\n\n- loose\n", encoding="utf-8")
            self.assertEqual(hs.read_list_section(path, "Prompt proposals"), [])


def timeline(state, stop_after=None):
    """Compact form: `stage`, `stage:result`, or `stage#round`, then a mark for the entry state."""
    marks = {"done": "", "next": " >", "planned": " ?", "skipped": " -"}
    return [
        entry["stage"]
        + (f":{entry['result']}" if "result" in entry else "")
        + (f"#{entry['round']}" if "round" in entry else "")
        + marks[entry["state"]]
        for entry in hs.stage_timeline(state, stop_after)
    ]


class StageTimelineTests(unittest.TestCase):
    def test_fresh_item_plans_every_stage(self):
        self.assertEqual(
            timeline(hs.ItemState()),
            ["plan >", "impl ?", "review ?", "quality ?", "test_guide ?", "retro ?"],
        )

    def test_resumed_item_keeps_its_history(self):
        self.assertEqual(
            timeline(hs.ItemState(completed=("plan",))),
            ["plan", "impl >", "review ?", "quality ?", "test_guide ?", "retro ?"],
        )

    def test_retried_item_runs_the_implementation_again(self):
        retried = hs.reset_for_retry(quality(AFTER_REVIEW, "fail"))
        self.assertEqual(timeline(retried)[:2], ["plan", "impl >"])

    def test_stop_after_ends_the_timeline(self):
        self.assertEqual(timeline(hs.ItemState(), "plan"), ["plan >"])
        self.assertEqual(timeline(hs.ItemState(), "impl"), ["plan >", "impl ?"])
        self.assertEqual(timeline(AFTER_IMPL, "impl"), ["plan", "impl"])

    def test_review_fail_adds_a_fix_round_and_a_review(self):
        self.assertEqual(
            timeline(review(AFTER_IMPL, "fail")),
            ["plan", "impl", "review:fail", "fix#1 >", "review ?", "quality ?", "test_guide ?", "retro ?"],
        )

    def test_quality_debt_goes_on_to_the_test_guide(self):
        self.assertEqual(
            timeline(exhaust_quality("fail"))[2:],
            [
                "review:pass", "quality:fail", "refactor#1", "quality:fail", "refactor#2", "quality:fail",
                "test_guide >", "retro ?",
            ],
        )

    def test_regressed_block_skips_the_stages_after_quality(self):
        self.assertEqual(timeline(exhaust_quality("regressed"))[-3:], ["quality:regressed", "test_guide -", "retro -"])

    def test_review_block_skips_quality_and_later_stages(self):
        state = AFTER_IMPL
        for _ in range(hs.MAX_FIX_ROUNDS):
            state = fix(review(state, "fail"))
        self.assertEqual(
            timeline(review(state, "fail"))[-4:], ["review:fail", "quality -", "test_guide -", "retro -"]
        )

    def test_fix_rounds_are_run_by_the_implementer(self):
        entry = hs.stage_timeline(review(AFTER_IMPL, "fail"))[3]
        self.assertEqual((entry["stage"], entry["agent"]), ("fix", "implementer"))

    def test_length_grows_by_two_only_after_a_failure_that_leaves_a_round(self):
        def outcomes(state):
            stage = stage_of(state)
            if stage in hs.LOOP_BY_STAGE:
                spec = hs.LOOP_BY_STAGE[stage]
                results = [r for r in spec.results if state.loop(spec).rounds or r not in spec.after_fix_results]
                return [(result, hs.record_loop_result(state, spec, result)) for result in results]
            if stage in hs.LOOP_BY_FIX_STAGE:
                return [("round", hs.record_loop_round(state, hs.LOOP_BY_FIX_STAGE[stage]))]
            return [("done", hs.mark_done(state, stage))]

        def walk(state):
            if stage_of(state) in ("finish", "blocked"):
                return
            stage, length = stage_of(state), len(hs.stage_timeline(state))
            for result, after in outcomes(state):
                spec = hs.LOOP_BY_STAGE.get(stage)
                adds_round = result in ("fail", "regressed") and after.loop(spec).rounds < hs.MAX_FIX_ROUNDS
                with self.subTest(stage=stage, result=result, state=state):
                    self.assertEqual(len(hs.stage_timeline(after)), length + (2 if adds_round else 0))
                walk(after)

        walk(hs.ItemState())


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.queue = self.root / "QUEUE.md"
        self.queue.write_text(
            "- [x] Old  <!-- id: old -->\n- [!] Stuck  <!-- id: stuck -->\n"
            "- [~] A  <!-- id: a -->\n- [ ] B\n- [ ] C  <!-- id: c -->\n",
            encoding="utf-8",
        )

    def status(self, *ids, stop_after=None):
        return hs.queue_status(self.queue, list(ids), stop_after)

    def test_left_counts_the_pending_items_that_the_run_has_not_picked_up(self):
        self.assertEqual(self.status()["left"], 3)
        self.assertEqual(self.status("a", "c")["left"], 1)

    def test_item_has_its_title_next_step_and_stages(self):
        hs.write_state(self.root / hs.ITEMS_DIR / "a", AFTER_IMPL)
        item = self.status("a")["items"][0]
        self.assertEqual((item["id"], item["title"], item["status"]), ("a", "A", "in_progress"))
        self.assertEqual(item["next"], {"stage": "review", "reason": None})
        self.assertEqual(item["stages"], hs.stage_timeline(AFTER_IMPL))

    def test_stop_after_applies_to_the_items(self):
        item = self.status("a", stop_after="plan")["items"][0]
        self.assertEqual([entry["stage"] for entry in item["stages"]], ["plan"])

    def test_item_blocked_by_a_failed_agent_skips_what_did_not_run(self):
        stages = self.status("stuck")["items"][0]["stages"]
        self.assertEqual({entry["state"] for entry in stages}, {"skipped"})

    def test_id_that_left_the_queue_is_missing_not_an_error(self):
        self.assertEqual(self.status("gone")["items"][0]["status"], "missing")

    def test_pause_flag(self):
        self.assertFalse(self.status()["pause_requested"])
        hs.request_pause(self.root / hs.PAUSE_FILE)
        self.assertTrue(self.status()["pause_requested"])

    def test_command_writes_nothing(self):
        hs.write_state(self.root / hs.ITEMS_DIR / "a", AFTER_IMPL)
        hs.request_pause(self.root / hs.PAUSE_FILE)

        def snapshot():
            return {path: path.stat().st_mtime_ns for path in self.root.rglob("*")}

        before = snapshot()
        out = StringIO()
        with redirect_stdout(out):
            code = hs.main(["status", "--queue", str(self.queue), "--items", "a,gone", "--stop-after", "impl"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["max_rounds"], hs.MAX_FIX_ROUNDS)
        self.assertEqual(snapshot(), before)

    def test_broken_state_file_exits_1(self):
        folder = self.root / hs.ITEMS_DIR / "a"
        folder.mkdir(parents=True)
        (folder / hs.STATE_FILE).write_text("{not json", encoding="utf-8")
        err = StringIO()
        with redirect_stderr(err):
            code = hs.main(["status", "--queue", str(self.queue), "--items", "a"])
        self.assertEqual(code, 1)
        self.assertIn("relay_state.py:", err.getvalue())


class RunSkillContractTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[2]

    def skill_text(self):
        return (self.ROOT / "skills" / "run" / "SKILL.md").read_text(encoding="utf-8")

    def test_agent_prompt_starts_with_the_item_folder(self):
        # The status panel reads the current item id from this prompt.
        self.assertIn(
            "The prompt for every stage agent is `Item folder: <absolute path of the item folder>`",
            self.skill_text(),
        )

    def test_integration_check_agent_has_the_name_that_the_skill_and_the_dry_run_use(self):
        self.assertTrue((self.ROOT / "agents" / f"{hs.INTEGRATION_CHECK_AGENT}.md").is_file())
        self.assertIn(f"relay:{hs.INTEGRATION_CHECK_AGENT}", self.skill_text())

    def test_every_stage_agent_loads_the_work_folder_rules(self):
        for name in (*hs.AGENT_BY_STAGE.values(), hs.INTEGRATION_CHECK_AGENT):
            with self.subTest(agent=name):
                agent = (self.ROOT / "agents" / f"{name}.md").read_text(encoding="utf-8")
                self.assertIn("  - work-folder", agent.splitlines())

    def test_hook_agent_has_the_name_that_the_skill_and_the_dry_run_use(self):
        self.assertTrue((self.ROOT / "agents" / f"{hs.HOOK_AGENT}.md").is_file())
        self.assertIn(f"relay:{hs.HOOK_AGENT}", self.skill_text())
        for hook in ri.HOOK_POINTS:
            self.assertIn(f"`{hook}`", self.skill_text())


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.folder = self.root / ".relay" / "items" / "2026-12-06-a"
        self.queue = self.root / "QUEUE.md"
        self.queue.write_text(
            "- [~] A  <!-- id: 2026-12-06-a -->\n- [ ] B\n", encoding="utf-8"
        )

    def call(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = hs.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_full_item_flow_through_the_command_line(self):
        folder = str(self.folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / hs.REVIEW_FILE).write_text(GOOD_REVIEW, encoding="utf-8")
        for stage in ("plan", "impl"):
            self.assertEqual(json.loads(self.call("next", folder)[1])["stage"], stage)
            self.assertEqual(self.call("done", folder, stage)[0], 0)
        self.assertEqual(self.call("review", folder, "fail")[0], 0)
        self.assertEqual(json.loads(self.call("next", folder)[1])["stage"], "fix")
        self.assertEqual(self.call("fix", folder)[0], 0)
        self.assertEqual(self.call("review", folder, "pass")[0], 0)
        self.assertEqual(self.call("quality", folder, "regressed")[0], 1)
        self.assertEqual(self.call("quality", folder, "fail")[0], 0)
        self.assertEqual(json.loads(self.call("next", folder)[1])["stage"], "refactor")
        self.assertEqual(self.call("refactor", folder)[0], 0)
        self.assertEqual(self.call("quality", folder, "pass")[0], 0)
        self.assertEqual(self.call("done", folder, "test_guide")[0], 0)
        self.assertEqual(self.call("done", folder, "retro")[0], 0)
        self.assertEqual(json.loads(self.call("next", folder)[1])["stage"], "finish")
        self.assertEqual(self.call("commit", folder, "abc123")[0], 0)
        shown = json.loads(self.call("show", folder)[1])
        self.assertEqual(shown["commit"], "abc123")
        self.assertEqual((shown["quality_reviews"], shown["refactor_rounds"]), (["fail", "pass"], 1))

    def test_integration_command_sends_the_item_back_to_the_plan(self):
        hs.write_state(self.folder, FINISHED)
        self.assertEqual(self.call("integration", str(self.folder), "conflict")[0], 0)
        self.assertEqual(json.loads(self.call("next", str(self.folder))[1])["stage"], "plan")

    def test_a_pass_without_evidence_is_refused_and_a_fail_is_not(self):
        folder = str(self.folder)
        for stage in ("plan", "impl"):
            self.call("done", folder, stage)
        code, _, err = self.call("review", folder, "pass")
        self.assertEqual(code, 1)
        self.assertIn("the review has no evidence", err)
        self.assertEqual(self.call("review", folder, "fail")[0], 0)

    def test_stop_item_asks_for_a_stop_and_clear_withdraws_it(self):
        self.assertEqual(json.loads(self.call("stop-item", "a", "--queue", str(self.queue))[1]), {"stop_requested": "a"})
        self.assertEqual(json.loads(self.call("stop-item", "--clear", "--queue", str(self.queue))[1]), {"cleared": ["a"]})
        self.assertEqual(self.call("stop-item", "--queue", str(self.queue))[0], 1)

    def test_lock_info_says_whether_a_run_holds_the_lock(self):
        self.assertEqual(json.loads(self.call("lock-info", "--queue", str(self.queue))[1]), {"held": False})

    def test_replan_command_resets_the_plan_and_tells_the_planner_why(self):
        hs.write_state(self.folder, hs.ItemState(completed=("plan",)))
        self.assertEqual(self.call("replan", str(self.folder))[0], 0)
        self.assertEqual(json.loads(self.call("next", str(self.folder))[1])["stage"], "plan")
        self.assertIn("## Replan", (self.folder / hs.INTEGRATION_FILE).read_text(encoding="utf-8"))

    def test_replan_command_changes_nothing_for_an_item_with_code(self):
        hs.write_state(self.folder, AFTER_IMPL)
        self.assertEqual(self.call("replan", str(self.folder))[0], 1)
        self.assertFalse((self.folder / hs.INTEGRATION_FILE).exists())

    def test_message_prints_only_the_message_on_stdout(self):
        self.folder.mkdir(parents=True)
        (self.folder / hs.REQUEST_FILE).write_text("# A\n", encoding="utf-8")
        code, out, err = self.call("message", str(self.folder))
        self.assertEqual((code, out), (0, "A\n"))
        self.assertIn("warning", err)
        self.assertFalse((self.folder / hs.STATE_FILE).exists())

    def test_next_with_stop_after(self):
        folder = str(self.folder)
        self.call("done", folder, "plan")
        step = json.loads(self.call("next", folder, "--stop-after", "plan")[1])
        self.assertEqual(step["stage"], "stop")

    def test_stop_after_brief_is_an_error(self):
        for command in (("next", str(self.folder)), ("status",)):
            with self.subTest(command=command[0]), self.assertRaises(SystemExit):
                self.call(*command, "--stop-after", "brief")

    def test_guard_error_exits_1_and_leaves_state_unwritten(self):
        code, _, err = self.call("done", str(self.folder), "impl")
        self.assertEqual(code, 1)
        self.assertIn("next stage is plan", err)
        self.assertFalse((self.folder / hs.STATE_FILE).exists())

    def test_dry_run_changes_nothing(self):
        agents = self.root / "agents"
        agents.mkdir()
        for name in hs.AGENT_BY_STAGE.values():
            (agents / f"{name}.md").write_text("---\nmodel: opus\neffort: high\n---\n", encoding="utf-8")
        before = self.queue.read_bytes()
        code, out, _ = self.call("dry-run", "--queue", str(self.queue), "--agents", str(agents))
        self.assertEqual(code, 0)
        self.assertLess(out.index("2026-12-06-a"), out.index("(new)"))  # in-progress first
        self.assertEqual(self.queue.read_bytes(), before)
        self.assertFalse((self.root / ".relay" / "items" / "2026-12-06-a" / hs.STATE_FILE).exists())

    def test_dry_run_reads_the_instructions_next_to_the_queue(self):
        path = self.root / ri.INSTRUCTIONS_FILE
        path.parent.mkdir(parents=True)
        path.write_text("## After run\nMerge.\n", encoding="utf-8")
        args = ("dry-run", "--queue", str(self.queue), "--agents", str(self.root / "agents"))
        code, out, _ = self.call(*args)
        self.assertEqual(code, 0)
        self.assertIn("After run     hook-runner", out)

        path.write_text("## Later\n", encoding="utf-8")
        code, _, err = self.call(*args)
        self.assertEqual(code, 1)
        self.assertIn("not a hook point", err)

    def test_report_writes_the_file(self):
        out_path = self.root / ".relay" / "runs" / "r" / "RUN-REPORT.md"
        code, _, _ = self.call(
            "report", "--queue", str(self.queue), "--run-id", "r", "--branch", "relay/run-r",
            "--items", "2026-12-06-a", "--out", str(out_path),
        )
        self.assertEqual(code, 0)
        self.assertIn("2026-12-06-a: A | stopped", out_path.read_text(encoding="utf-8"))

    def test_pause_is_taken_once_by_clear(self):
        flag = self.root / hs.PAUSE_FILE
        self.assertEqual(json.loads(self.call("pause", "--queue", str(self.queue))[1]), {"pause_requested": True})
        self.assertTrue(flag.exists())
        clear = ("pause", "--queue", str(self.queue), "--clear")
        self.assertEqual(json.loads(self.call(*clear)[1]), {"was_requested": True})
        self.assertFalse(flag.exists())
        self.assertEqual(json.loads(self.call(*clear)[1]), {"was_requested": False})

    def test_pause_twice_is_one_request(self):
        self.call("pause", "--queue", str(self.queue))
        self.call("pause", "--queue", str(self.queue))
        self.assertTrue(hs.clear_pause(self.root / hs.PAUSE_FILE))
        self.assertFalse(hs.clear_pause(self.root / hs.PAUSE_FILE))

    def test_pause_flag_is_ignored_by_git_once(self):
        gitignore = self.root / ".relay" / ".gitignore"
        gitignore.parent.mkdir(parents=True)
        gitignore.write_text("state.tmp", encoding="utf-8")
        self.call("pause", "--queue", str(self.queue))
        self.call("pause", "--queue", str(self.queue))
        self.assertEqual(gitignore.read_text(encoding="utf-8"), "state.tmp\nPAUSE\n")

    def test_paused_report_says_so(self):
        out_path = self.root / "RUN-REPORT.md"
        self.call(
            "report", "--queue", str(self.queue), "--run-id", "r", "--branch", "b",
            "--items", "2026-12-06-a", "--out", str(out_path), "--paused",
        )
        self.assertIn("The run paused on request.", out_path.read_text(encoding="utf-8"))

    def test_report_rejects_an_unknown_id(self):
        code, _, err = self.call(
            "report", "--queue", str(self.queue), "--run-id", "r", "--branch", "b",
            "--items", "nope", "--out", str(self.root / "x.md"),
        )
        self.assertEqual(code, 1)
        self.assertIn("nope", err)


class RunLockTests(unittest.TestCase):
    NOW = datetime(2026, 12, 8, 9, 30)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.lock = rq.lock_path(self.root, hs.RUN_LOCK_FILE)

    def test_a_second_owner_is_refused_and_the_same_owner_is_not(self):
        hs.acquire_run_lock(self.lock, "first", self.NOW)
        hs.acquire_run_lock(self.lock, "first", self.NOW)
        with self.assertRaisesRegex(hs.StateError, "2026-12-08T09:30:00"):
            hs.acquire_run_lock(self.lock, "second", self.NOW)

    def test_release_needs_the_owner_unless_forced(self):
        hs.acquire_run_lock(self.lock, "first", self.NOW)
        with self.assertRaisesRegex(hs.StateError, "another run"):
            hs.release_run_lock(self.lock, "second")
        self.assertTrue(hs.release_run_lock(self.lock, None))
        self.assertFalse(hs.release_run_lock(self.lock, "first"))

    def test_a_damaged_lock_stays_until_a_forced_release(self):
        self.lock.parent.mkdir(parents=True)
        self.lock.write_text("not json", encoding="utf-8")
        with self.assertRaisesRegex(hs.StateError, "unlock --force"):
            hs.acquire_run_lock(self.lock, "first", self.NOW)
        self.assertTrue(hs.release_run_lock(self.lock, None))

    def test_commands_take_and_release_the_lock(self):
        queue = str(self.root / "QUEUE.md")
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(hs.main(["lock", "--queue", queue, "--owner", "first"]), 0)
            self.assertTrue(self.lock.exists())
            self.assertEqual(hs.main(["unlock", "--queue", queue, "--owner", "first"]), 0)
        self.assertEqual(json.loads(out.getvalue()), {"released": True})
        self.assertFalse(self.lock.exists())


class InitTests(unittest.TestCase):
    ID = "2026-12-06-a"

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = Path(self.dir.name) / ".relay" / "items" / self.ID

    def item(self, *details):
        lines = [f"- [~] Add logging  <!-- id: {self.ID} -->\n", *(f"      {line}\n" for line in details)]
        return rq.parse_items(lines)[0]

    def request(self):
        return (self.folder / hs.REQUEST_FILE).read_text(encoding="utf-8")

    def test_stores_the_options_and_writes_the_request_without_them(self):
        result = hs.init_item(self.folder, self.item("relay: pause=after", "Log the row count."))

        self.assertEqual(result, {"options": {"pause": "after"}, "warning": None})
        self.assertTrue(hs.read_state(self.folder).settings.pauses)
        self.assertEqual(self.request(), "# Add logging\n\nLog the row count.\n")

    def test_a_resumed_item_keeps_its_options_and_takes_the_new_text(self):
        hs.init_item(self.folder, self.item("relay: pause=after", "Old text."))

        result = hs.init_item(self.folder, self.item("New text."))

        self.assertIn("differ", result["warning"])
        self.assertEqual(result["options"], {"pause": "after"})
        self.assertEqual(self.request(), "# Add logging\n\nNew text.\n")

    def test_a_retry_reads_the_queue_again(self):
        hs.init_item(self.folder, self.item("relay: pause=after"))
        hs.write_state(self.folder, hs.reset_for_retry(hs.read_state(self.folder)))

        result = hs.init_item(self.folder, self.item())

        self.assertEqual(result, {"options": {}, "warning": None})

    def test_a_bad_option_stores_nothing(self):
        with self.assertRaisesRegex(hs.StateError, "bad option"):
            hs.init_item(self.folder, self.item("relay: pause=soon"))
        self.assertFalse(self.folder.exists())

    def test_the_command_reads_the_queue(self):
        queue = Path(self.dir.name) / "QUEUE.md"
        queue.write_text(f"- [~] Add logging  <!-- id: {self.ID} -->\n", encoding="utf-8")

        with redirect_stdout(StringIO()):
            code = hs.main(["init", str(self.folder), "--queue", str(queue)])

        self.assertEqual(code, 0)
        self.assertEqual(self.request(), "# Add logging\n")

    def test_the_stored_options_stay_through_a_run_of_the_item_again(self):
        stored = ro.Options((("pause", "after"),))
        state = replace(FINISHED, options=stored)

        again = hs.record_integration_failure(state, "conflict")

        self.assertEqual(again.options, stored)
        self.assertEqual(hs.ItemState.from_json(again.to_json()), again)


class DryRunOptionTests(unittest.TestCase):
    def test_a_bad_option_shows_in_place_of_the_stages(self):
        item = rq.parse_items(["- [ ] A\n", "      relay: profile=quik\n"])[0]

        text = hs.render_dry_run([(item, hs.ItemState())], {}, {})

        self.assertIn("error: profile is one of", text)
        self.assertNotIn("planner", text)


QUICK = ro.Options((("profile", "quick"),))
REVIEW_ITEM = ro.Options((("profile", "review"), ("target", "feature/x")))


def stages_of(state):
    return [entry["stage"] for entry in hs.stage_timeline(state)]


class ProfileTests(unittest.TestCase):
    def test_a_quick_item_goes_from_the_code_to_the_test_guide(self):
        state = hs.ItemState(options=QUICK)
        for expected in ("impl", "test_guide"):
            self.assertEqual(stage_of(state), expected)
            state = hs.mark_done(state, expected)
        self.assertEqual(stage_of(state), "finish")

    def test_a_review_item_has_one_stage(self):
        state = hs.ItemState(options=REVIEW_ITEM)

        self.assertEqual(stage_of(state), "branch_review")
        self.assertEqual(stage_of(hs.mark_done(state, "branch_review")), "finish")

    def test_the_timeline_and_the_dry_run_follow_the_profile(self):
        self.assertEqual(stages_of(hs.ItemState(options=QUICK)), ["impl", "test_guide"])
        self.assertEqual(stages_of(hs.ItemState(options=REVIEW_ITEM)), ["branch_review"])
        self.assertEqual(hs.remaining_stages(hs.ItemState(options=QUICK)), ["impl", "test_guide"])

    def test_stop_after_plan_stops_a_quick_item_before_its_code(self):
        step = hs.next_step(hs.ItemState(options=QUICK), "plan")

        self.assertEqual((step.stage, step.reason), ("stop", "stopped before impl"))

    def test_stop_after_impl_stops_a_quick_item_after_its_code(self):
        state = hs.ItemState(completed=("impl",), options=QUICK)

        self.assertEqual(stage_of(hs.ItemState(options=QUICK), "impl"), "impl")
        self.assertEqual(hs.next_step(state, "impl").reason, "stopped after impl")

    def test_stop_after_does_not_stop_a_branch_review(self):
        self.assertEqual(stage_of(hs.ItemState(options=REVIEW_ITEM), "plan"), "branch_review")

    def test_a_finished_item_still_stops_for_stop_after(self):
        self.assertEqual(stage_of(FINISHED, "impl"), "stop")

    def test_a_quick_item_that_did_not_fit_starts_over_at_its_code(self):
        state = hs.ItemState(completed=("impl", "test_guide"), options=QUICK)

        again = hs.record_integration_failure(state, "conflict")

        self.assertEqual((again.completed, stage_of(again)), ((), "impl"))

    def test_status_shows_the_profile_of_an_item_that_has_not_started(self):
        with tempfile.TemporaryDirectory() as temp:
            queue = Path(temp) / "QUEUE.md"
            queue.write_text("- [ ] A  <!-- id: a -->\n      relay: profile=quick\n", encoding="utf-8")

            (item,) = hs.queue_status(queue, ["a"], None)["items"]

        self.assertEqual([entry["stage"] for entry in item["stages"]], ["impl", "test_guide"])

    def test_a_review_item_commits_under_its_title_without_a_warning(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / hs.REQUEST_FILE).write_text("# Review the export fix\n", encoding="utf-8")
            hs.write_state(folder, hs.ItemState(options=REVIEW_ITEM))

            self.assertEqual(hs.commit_message(folder), ("Review the export fix\n", None))


class ProfileReportTests(unittest.TestCase):
    def test_the_report_names_unreviewed_items_and_branch_findings(self):
        rows = [
            hs.ReportRow("a", "Add logging", "done", commit="abc", profile="quick"),
            hs.ReportRow("b", "Review a branch", "done", profile="review", has_branch_review=True),
        ]

        report = hs.render_report("r1", "relay/run-r1", rows)

        self.assertIn("## Not reviewed", report)
        self.assertIn("- a: Add logging", report)
        self.assertIn("- b: `.relay/items/b/08-branch-review.md`", report)

    def test_a_report_of_full_items_has_neither_section(self):
        report = hs.render_report("r1", "relay/run-r1", [hs.ReportRow("a", "A", "done", commit="abc")])

        self.assertNotIn("## Not reviewed", report)
        self.assertNotIn("## Branch reviews", report)


GROUPED = ro.Options((("group", "ui"),))
BUILT = hs.ItemState(
    completed=("plan", "impl"),
    review=hs.LoopState(("pass",)),
    quality=hs.LoopState(("pass",)),
    options=GROUPED,
)


class GroupStateTests(unittest.TestCase):
    def test_a_grouped_item_is_integrated_before_its_late_stages(self):
        self.assertEqual(stage_of(BUILT), "finish")

        landed = replace(BUILT, landed=True)
        for expected in ("test_guide", "retro"):
            self.assertEqual(stage_of(landed), expected)
            landed = hs.mark_done(landed, expected)
        self.assertEqual(stage_of(landed), "close")

    def test_a_quick_grouped_item_has_one_late_stage(self):
        state = hs.ItemState(completed=("impl",), options=ro.Options((("profile", "quick"), ("group", "ui"))))

        self.assertEqual(stage_of(state), "finish")
        self.assertEqual(stage_of(replace(state, landed=True)), "test_guide")

    def test_stop_after_does_not_stop_the_late_stages_of_an_integrated_item(self):
        self.assertEqual(stage_of(replace(BUILT, landed=True), "impl"), "test_guide")
        self.assertEqual(stage_of(BUILT, "impl"), "stop")

    def test_the_timeline_shows_the_late_stages_before_the_integration(self):
        self.assertEqual(stages_of(BUILT), ["plan", "impl", "review", "quality", "test_guide", "retro"])

    def test_a_retry_of_an_integrated_item_runs_only_its_late_stages(self):
        done = replace(BUILT, landed=True, completed=BUILT.completed + ("test_guide",), commit="abc")

        again = hs.reset_for_retry(done)

        self.assertEqual((stage_of(again), again.commit, again.options), ("test_guide", "abc", GROUPED))

    def test_landed_survives_the_state_file(self):
        state = replace(BUILT, landed=True)

        self.assertEqual(hs.ItemState.from_json(state.to_json()), state)

    def test_the_report_lists_the_group_and_what_waits_for_it(self):
        rows = [
            hs.ReportRow("a", "A", "landed", commit="abc", group="ui", landed=True),
            hs.ReportRow("b", "B", "stopped", group="ui"),
        ]

        report = hs.render_report("r1", "relay/run-r1", rows)

        self.assertIn("- `ui`: a, b", report)
        self.assertIn("## Waiting for their group", report)
        self.assertNotIn("is on its `relay/item-` branch", report)


class OverviewTests(unittest.TestCase):
    NOW = datetime(2026, 12, 9, 12, 0)
    GROUP = ro.Options((("group", "ui"),))

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.queue = self.root / "QUEUE.md"

    def write(self, *lines):
        self.queue.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")

    def state(self, item_id, **fields):
        hs.write_state(self.root / hs.ITEMS_DIR / item_id, hs.ItemState(**fields))

    def overview(self):
        return hs.queue_overview(self.queue, self.NOW)

    def pending(self):
        return {entry["title"]: entry for entry in self.overview()["pending"]}

    def test_counts_blocked_items_and_a_queue_without_problems(self):
        self.write("- [x] Old  <!-- id: old -->", "- [!] Stuck  <!-- id: stuck -->", "- [ ] B")

        overview = self.overview()

        self.assertEqual(overview["counts"], {"queued": 1, "in_progress": 0, "done": 1, "blocked": 1})
        self.assertEqual(overview["blocked"], [{"id": "stuck", "title": "Stuck"}])
        self.assertEqual((overview["problems"], overview["pause_requested"]), ([], False))
        self.assertEqual(overview["lock"], {"held": False})

    def test_a_queued_item_shows_the_options_of_the_queue(self):
        self.write("- [ ] B  <!-- id: b -->", "      relay: profile=quick")
        self.state("b", options=ro.Options((("pause", "after"),)))

        entry = self.pending()["B"]

        self.assertEqual((entry["options"], entry["options_changed"], entry["next"]), ({"profile": "quick"}, False, None))

    def test_a_started_item_shows_the_options_that_it_keeps(self):
        self.write("- [~] A  <!-- id: a -->", "      relay: pause=after")
        self.state("a", completed=(), options=ro.Options())

        entry = self.pending()["A"]

        self.assertEqual((entry["options"], entry["options_changed"], entry["next"]), ({}, True, "plan"))

    def test_an_item_waits_while_its_group_has_an_item_off_the_run_branch(self):
        self.write("- [~] A  <!-- id: a -->", "      relay: group=ui", "- [ ] B", "      relay: group=ui")
        self.state("a", completed=("impl",), options=self.GROUP, landed=True)

        entry = self.pending()["A"]

        self.assertEqual((entry["waiting_for_group"], entry["next"]), (True, None))

    def test_a_landed_group_goes_on_to_its_late_stages(self):
        self.write("- [~] A  <!-- id: a -->", "      relay: group=ui", "- [!] B", "      relay: group=ui")
        passed = hs.LoopState(("pass",))
        self.state(
            "a", completed=("plan", "impl"), review=passed, quality=passed, options=self.GROUP, landed=True
        )

        entry = self.pending()["A"]

        self.assertEqual((entry["waiting_for_group"], entry["next"]), (False, "test_guide"))

    def test_it_lists_the_problems_that_stop_a_run(self):
        self.write("- [ ] A", "      relay: profile=quik")

        problems = self.overview()["problems"]

        self.assertEqual(len(problems), 1)
        self.assertIn("(A): profile is one of", problems[0])

    def test_a_missing_queue_is_empty(self):
        overview = self.overview()

        self.assertEqual((overview["pending"], overview["counts"]["queued"]), ([], 0))


class PlanGateTests(unittest.TestCase):
    APPROVED = hs.ItemState(completed=("plan",), plan_gate=hs.PlanGate("approved", "abc"))

    def test_the_gate_survives_a_round_trip_and_an_item_without_one_has_no_key(self):
        self.assertEqual(hs.ItemState.from_json(self.APPROVED.to_json()), self.APPROVED)
        self.assertEqual(self.APPROVED.to_json()["plan_gate"], {"status": "approved", "base": "abc"})
        self.assertNotIn("plan_gate", hs.ItemState().to_json())
        self.assertIsNone(hs.ItemState.from_json({}).plan_gate)

    def test_a_gate_with_an_unknown_status_is_an_error_and_no_approval(self):
        with tempfile.TemporaryDirectory() as name:
            for gate in ({"status": "aproved", "base": "abc"}, {"status": "draft"}, "draft"):
                (Path(name) / "state.json").write_text(json.dumps({"plan_gate": gate}), encoding="utf-8")
                with self.subTest(gate=gate), self.assertRaisesRegex(hs.StateError, "cannot read"):
                    hs.read_state(Path(name))

    def test_a_new_draft_drops_the_results_of_an_earlier_try(self):
        options = ro.Options((("pause", "after"),))
        old = hs.ItemState(("plan",), options=options, commit="c", integration_failures=("conflict",))
        self.assertEqual(hs.draft_plan(old, "abc"), hs.ItemState(options=options, plan_gate=hs.PlanGate("draft", "abc")))

    def test_an_approval_needs_a_draft_and_completes_the_plan(self):
        with self.assertRaises(hs.StateError):
            hs.approve_plan(hs.ItemState(), "abc")
        self.assertEqual(hs.approve_plan(hs.draft_plan(hs.ItemState(), "old"), "abc"), self.APPROVED)
        self.assertEqual(hs.next_step(self.APPROVED).stage, "impl")

    def test_a_retry_keeps_the_approval_and_the_plan(self):
        built = hs.ItemState(("plan", "impl"), hs.LoopState(("fail",)), plan_gate=self.APPROVED.plan_gate, commit="c")
        self.assertEqual(hs.reset_for_retry(built), self.APPROVED)

    def test_an_approved_plan_is_never_written_again(self):
        with self.assertRaisesRegex(hs.StateError, "approved"):
            hs.reset_for_replan(self.APPROVED)

    def test_the_first_failed_integration_blocks_an_approved_item_and_keeps_its_plan(self):
        done = hs.ItemState(
            hs.DONE_STAGES, hs.LoopState(("pass",)), hs.LoopState(("pass",)), plan_gate=self.APPROVED.plan_gate
        )
        for failure in hs.INTEGRATION_FAILURES:
            failed = hs.record_integration_failure(done, failure)
            step = hs.next_step(failed)
            self.assertEqual(step.stage, "blocked")
            self.assertIn(failure, step.reason)
            self.assertIn("plan", failed.completed)
            self.assertEqual(hs.next_step(hs.reset_for_retry(failed)).stage, "impl")

    def test_the_dry_run_shows_a_draft_as_held(self):
        item = rq.parse_items(["- [ ] A  <!-- id: a -->\n"])[0]
        draft = hs.render_dry_run([(item, hs.draft_plan(hs.ItemState(), "abc"))], {}, {})
        self.assertIn("  held: its plan waits for your approval\n", draft)
        self.assertNotIn("planner", draft)
        approved = hs.render_dry_run([(item, self.APPROVED)], {}, {})
        self.assertNotIn("planner", approved)
        self.assertIn("implementer", approved)


if __name__ == "__main__":
    unittest.main()
