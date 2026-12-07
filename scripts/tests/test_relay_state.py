import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_queue as rq  # noqa: E402
import relay_state as hs  # noqa: E402

AFTER_IMPL = hs.ItemState(completed=("brief", "plan", "impl"))


def stage_of(state, stop_after=None):
    return hs.next_step(state, stop_after).stage


class NextStepTests(unittest.TestCase):
    def test_fresh_item_starts_with_the_brief(self):
        self.assertEqual(stage_of(hs.ItemState()), "brief")

    def test_stages_run_in_order(self):
        state = hs.ItemState()
        for expected in ("brief", "plan", "impl"):
            self.assertEqual(stage_of(state), expected)
            state = hs.mark_done(state, expected)
        self.assertEqual(stage_of(state), "review")

    def test_passing_review_leads_to_test_guide_then_finish(self):
        state = hs.record_review(AFTER_IMPL, "pass")
        self.assertEqual(stage_of(state), "test_guide")
        self.assertEqual(stage_of(hs.mark_done(state, "test_guide")), "finish")

    def test_failing_review_leads_to_fix_then_review_again(self):
        state = hs.record_review(AFTER_IMPL, "fail")
        self.assertEqual(stage_of(state), "fix")
        state = hs.record_fix(state)
        self.assertEqual(stage_of(state), "review")
        state = hs.record_review(state, "pass")
        self.assertEqual(stage_of(state), "test_guide")

    def test_item_blocks_after_two_failed_fix_rounds(self):
        state = AFTER_IMPL
        for _ in range(hs.MAX_FIX_ROUNDS):
            state = hs.record_fix(hs.record_review(state, "fail"))
        state = hs.record_review(state, "fail")
        step = hs.next_step(state)
        self.assertEqual(step.stage, "blocked")
        self.assertIn("2 fix rounds", step.reason)

    def test_stop_after_stops_once_that_stage_is_complete(self):
        self.assertEqual(stage_of(hs.ItemState(), "brief"), "brief")
        self.assertEqual(stage_of(hs.ItemState(completed=("brief",)), "brief"), "stop")
        self.assertEqual(stage_of(hs.ItemState(completed=("brief",)), "plan"), "plan")
        self.assertEqual(stage_of(AFTER_IMPL, "impl"), "stop")

    def test_resume_skips_completed_stages(self):
        self.assertEqual(stage_of(hs.ItemState(completed=("brief", "plan"))), "impl")


class TransitionGuardTests(unittest.TestCase):
    def test_done_must_match_the_next_stage(self):
        with self.assertRaises(hs.StateError):
            hs.mark_done(hs.ItemState(), "plan")

    def test_done_rejects_review_and_unknown_stages(self):
        with self.assertRaises(hs.StateError):
            hs.mark_done(AFTER_IMPL, "review")

    def test_review_needs_a_review_to_be_next(self):
        with self.assertRaises(hs.StateError):
            hs.record_review(hs.ItemState(), "pass")
        with self.assertRaises(hs.StateError):
            hs.record_review(AFTER_IMPL, "maybe")

    def test_fix_needs_a_failed_review(self):
        with self.assertRaises(hs.StateError):
            hs.record_fix(AFTER_IMPL)

    def test_state_is_not_changed_in_place(self):
        hs.mark_done(hs.ItemState(), "brief")
        self.assertEqual(hs.ItemState().completed, ())


class RetryTests(unittest.TestCase):
    def exhausted_state(self):
        state = AFTER_IMPL
        for _ in range(hs.MAX_FIX_ROUNDS):
            state = hs.record_fix(hs.record_review(state, "fail"))
        return hs.record_review(state, "fail")

    def test_item_that_used_up_its_fix_rounds_can_run_again(self):
        self.assertEqual(stage_of(self.exhausted_state()), "blocked")
        self.assertEqual(stage_of(hs.reset_for_retry(self.exhausted_state())), "impl")

    def test_retry_keeps_brief_and_plan_and_drops_later_work(self):
        state = hs.ItemState(("brief", "plan", "impl", "test_guide"), ("pass",), 0, "abc")
        self.assertEqual(hs.reset_for_retry(state), hs.ItemState(("brief", "plan")))

    def test_item_blocked_at_the_brief_restarts_at_the_brief(self):
        self.assertEqual(stage_of(hs.reset_for_retry(hs.ItemState())), "brief")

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


class RemainingStagesTests(unittest.TestCase):
    def test_fresh_item_has_every_stage(self):
        self.assertEqual(hs.remaining_stages(hs.ItemState()), list(hs.STAGES))

    def test_passed_review_is_not_remaining(self):
        state = hs.record_review(AFTER_IMPL, "pass")
        self.assertEqual(hs.remaining_stages(state), ["test_guide"])


class StateFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = Path(self.dir.name) / ".relay" / "items" / "a"

    def test_missing_file_is_a_fresh_state(self):
        self.assertEqual(hs.read_state(self.folder), hs.ItemState())

    def test_state_round_trips_and_creates_the_folder(self):
        state = hs.ItemState(("brief",), ("fail",), 1, "abc123")
        hs.write_state(self.folder, state)
        self.assertEqual(hs.read_state(self.folder), state)

    def test_corrupt_file_raises_with_the_path(self):
        self.folder.mkdir(parents=True)
        (self.folder / hs.STATE_FILE).write_text("{not json", encoding="utf-8")
        with self.assertRaisesRegex(hs.StateError, "state.json"):
            hs.read_state(self.folder)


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
    SETTINGS = {name: ("sonnet", "high") for name in hs.AGENT_BY_STAGE.values()}

    def test_lists_remaining_stages_with_models(self):
        text = hs.render_dry_run([(make_item(), hs.ItemState())], self.SETTINGS)
        self.assertIn("(new) [queued] Do a thing", text)
        self.assertIn("brief       brief-writer       sonnet/high", text)
        self.assertIn("test_guide  test-guide-writer", text)

    def test_resumed_item_lists_only_remaining_stages(self):
        item = make_item("~", "x")
        text = hs.render_dry_run([(item, hs.ItemState(completed=("brief", "plan")))], self.SETTINGS)
        self.assertNotIn("brief-writer", text)
        self.assertIn("implementer", text)

    def test_empty_queue_message(self):
        self.assertIn("Nothing to run", hs.render_dry_run([], self.SETTINGS))


class ReportTests(unittest.TestCase):
    def test_report_has_a_table_row_and_a_blocked_section(self):
        rows = [
            hs.ReportRow("a", "Add a", "done", "abc1234", 2, 1, 3, True),
            hs.ReportRow("b", "Add b", "blocked", None, 3, 2, 1, False, ["Which scope?", "Option A"]),
            hs.ReportRow("c", "Add c", "stopped", None, 0, 0, 0, False),
        ]
        text = hs.render_report("2026-12-06-1", "relay/run-2026-12-06-1", rows)
        self.assertIn("| a: Add a | done | `abc1234` | 2 | 1 | 3 | `.relay/items/a/05-manual-test.md` |", text)
        self.assertIn("## Blocked: b", text)
        self.assertIn("> Which scope?", text)
        self.assertIn("- c: run `/relay:run` again to continue.", text)

    def test_report_without_problems_has_no_extra_sections(self):
        text = hs.render_report("r", "b", [hs.ReportRow("a", "A", "done", "x", 1, 0, 0, True)])
        self.assertNotIn("## Blocked", text)
        self.assertNotIn("## Stopped", text)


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
        for stage in ("brief", "plan", "impl"):
            self.assertEqual(json.loads(self.call("next", folder)[1])["stage"], stage)
            self.assertEqual(self.call("done", folder, stage)[0], 0)
        self.assertEqual(self.call("review", folder, "fail")[0], 0)
        self.assertEqual(json.loads(self.call("next", folder)[1])["stage"], "fix")
        self.assertEqual(self.call("fix", folder)[0], 0)
        self.assertEqual(self.call("review", folder, "pass")[0], 0)
        self.assertEqual(self.call("done", folder, "test_guide")[0], 0)
        self.assertEqual(json.loads(self.call("next", folder)[1])["stage"], "finish")
        self.assertEqual(self.call("commit", folder, "abc123")[0], 0)
        self.assertEqual(json.loads(self.call("show", folder)[1])["commit"], "abc123")

    def test_next_with_stop_after(self):
        folder = str(self.folder)
        self.call("done", folder, "brief")
        step = json.loads(self.call("next", folder, "--stop-after", "brief")[1])
        self.assertEqual(step["stage"], "stop")

    def test_guard_error_exits_1_and_leaves_state_unwritten(self):
        code, _, err = self.call("done", str(self.folder), "plan")
        self.assertEqual(code, 1)
        self.assertIn("next stage is brief", err)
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

    def test_report_writes_the_file(self):
        out_path = self.root / ".relay" / "runs" / "r" / "RUN-REPORT.md"
        code, _, _ = self.call(
            "report", "--queue", str(self.queue), "--run-id", "r", "--branch", "relay/run-r",
            "--items", "2026-12-06-a", "--out", str(out_path),
        )
        self.assertEqual(code, 0)
        self.assertIn("2026-12-06-a: A | stopped", out_path.read_text(encoding="utf-8"))

    def test_report_rejects_an_unknown_id(self):
        code, _, err = self.call(
            "report", "--queue", str(self.queue), "--run-id", "r", "--branch", "b",
            "--items", "nope", "--out", str(self.root / "x.md"),
        )
        self.assertEqual(code, 1)
        self.assertIn("nope", err)


if __name__ == "__main__":
    unittest.main()
