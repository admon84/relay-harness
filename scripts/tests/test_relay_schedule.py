import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_options as ro  # noqa: E402
import relay_queue as rq  # noqa: E402
import relay_schedule as sc  # noqa: E402
import relay_state as rs  # noqa: E402

FINISHED = rs.ItemState(
    completed=rs.DONE_STAGES, review=rs.LoopState(("pass",)), quality=rs.LoopState(("pass",))
)
PLANNED = ("plan",)
RETRO_NEXT = rs.ItemState(
    completed=("plan", "impl", "test_guide"),
    review=rs.LoopState(("pass",)),
    quality=rs.LoopState(("pass",)),
)


def entry(name, state=rs.ItemState(), mark="~", scope=None, halt=False):
    return sc.RunItem(name, line=1, title=name.upper(), mark=mark, state=state, scope=scope, halt=halt)


def make_run(names, begun=(), limit=3, **fields):
    return sc.RunState(tuple(names), limit, begun=tuple(begun), **fields)


def plan(items, run, rules=None, stop_after=None, paused=False, **brakes):
    return sc.plan_next(items, run, rules or {}, stop_after, paused, **brakes)


def kinds(result):
    return [(action["action"], action["id"]) for action in result.actions]


class LimitTests(unittest.TestCase):
    def test_a_limit_is_a_whole_number_from_1_to_5(self):
        for good in (1, 3, 5):
            self.assertEqual(sc.parse_limit(good, "x"), good)
        for bad in (0, 6, "3", 2.5, True, None):
            with self.assertRaises(sc.ScheduleError):
                sc.parse_limit(bad, "x")

    def test_the_default_is_three(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(sc.choose_limit(Path(folder), None), 3)

    def test_the_configuration_sets_the_limit_and_the_flag_replaces_it(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".relay").mkdir()
            (root / rs.CONFIG_FILE).write_text('{"max_parallel": 2}', encoding="utf-8")
            self.assertEqual(sc.choose_limit(root, None), 2)
            self.assertEqual(sc.choose_limit(root, 4), 4)

    def test_a_bad_configuration_stops_the_run_and_a_bad_flag_does_too(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".relay").mkdir()
            (root / rs.CONFIG_FILE).write_text('{"max_parallel": 9}', encoding="utf-8")
            with self.assertRaisesRegex(sc.ScheduleError, "max_parallel"):
                sc.choose_limit(root, None)
            with self.assertRaisesRegex(sc.ScheduleError, "--parallel"):
                sc.choose_limit(root, 0)

    def test_a_configuration_without_the_key_keeps_the_default(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".relay").mkdir()
            (root / rs.CONFIG_FILE).write_text('{"proof_command": "make test"}', encoding="utf-8")
            self.assertEqual(sc.choose_limit(root, None), 3)


class ScheduleParseTests(unittest.TestCase):
    IDS = ["a", "b", "c"]

    def parse(self, data):
        return sc.parse_schedule(json.dumps(data), self.IDS)

    def entries(self, **changes):
        base = {name: {"after": [], "exclusive": False, "reason": "No shared files."} for name in self.IDS}
        base.update(changes)
        return {"items": base}

    def test_a_valid_schedule_gives_a_rule_for_each_item(self):
        rules, problems = self.parse(self.entries(c={"after": ["a"], "exclusive": True, "reason": "Needs a."}))
        self.assertEqual(problems, [])
        self.assertEqual(rules["c"], sc.Rule(("a",), True, "Needs a."))

    def test_after_and_exclusive_are_optional(self):
        rules, problems = self.parse(self.entries(a={"reason": "Alone."}))
        self.assertEqual((problems, rules["a"]), ([], sc.Rule((), False, "Alone.")))

    def test_an_unknown_item_is_refused(self):
        _, problems = self.parse(self.entries(z={"reason": "x"}))
        self.assertIn("z is not an item of this run", problems)

    def test_a_missing_entry_is_refused(self):
        data = self.entries()
        del data["items"]["b"]
        self.assertIn("b has no entry", self.parse(data)[1])

    def test_an_after_that_names_a_later_item_is_refused(self):
        _, problems = self.parse(self.entries(a={"after": ["b"], "reason": "x"}))
        self.assertTrue(any("a: after" in problem for problem in problems))

    def test_an_after_that_names_itself_or_an_unknown_item_is_refused(self):
        for name in ("b", "nope"):
            _, problems = self.parse(self.entries(b={"after": [name], "reason": "x"}))
            self.assertTrue(problems, name)

    def test_a_missing_reason_or_a_wrong_type_is_refused(self):
        for entry_data in ({"after": []}, {"reason": " "}, {"reason": "x", "exclusive": "yes"}, {"reason": "x", "after": "a"}):
            self.assertTrue(self.parse(self.entries(b=entry_data))[1], entry_data)

    def test_a_schedule_that_is_not_usable_gives_no_rules(self):
        rules, problems = sc.parse_schedule("not json", self.IDS)
        self.assertEqual(rules, {})
        self.assertTrue(problems)
        self.assertTrue(sc.parse_schedule("[]", self.IDS)[1])


class ScopeTests(unittest.TestCase):
    def test_a_scope_lists_files_and_folders(self):
        self.assertEqual(sc.parse_scope('{"files": ["src/b.py", "./src/a.py", "docs/"]}'), ("docs", "src/a.py", "src/b.py"))

    def test_a_scope_that_is_not_usable_is_unknown(self):
        for text in (
            "x",
            "[]",
            '{"files": []}',
            '{"files": "a"}',
            '{"files": [1]}',
            '{"files": ["/etc/passwd"]}',
            '{"files": ["C:/a"]}',
            '{"files": ["../a"]}',
            '{"files": ["."]}',
            '{"files": [""]}',
        ):
            self.assertIsNone(sc.parse_scope(text), text)

    def test_the_same_file_overlaps(self):
        self.assertEqual(sc.overlap(("a/b.py",), ("a/b.py", "c.py")), "a/b.py")

    def test_a_folder_covers_the_files_under_it_in_both_directions(self):
        self.assertEqual(sc.overlap(("src",), ("src/a.py",)), "src/a.py")
        self.assertEqual(sc.overlap(("src/a.py",), ("src",)), "src/a.py")

    def test_a_name_that_only_starts_the_same_does_not_overlap(self):
        self.assertIsNone(sc.overlap(("src",), ("srcs/a.py",)))
        self.assertIsNone(sc.overlap(("a.py",), ("a.pyc",)))

    def test_case_and_slash_style_do_not_hide_an_overlap(self):
        self.assertTrue(sc.overlap(sc.parse_scope('{"files": ["Src\\\\A.py"]}'), sc.parse_scope('{"files": ["src/a.py"]}')))


class BeginTests(unittest.TestCase):
    def test_items_begin_in_run_order_up_to_the_limit(self):
        items = [entry(name, mark=" ") for name in "abcd"]
        result = plan(items, make_run("abcd", limit=2))
        self.assertEqual(kinds(result), [("begin", "a"), ("begin", "b")])

    def test_an_active_item_uses_a_place(self):
        items = [entry("a"), entry("b", mark=" "), entry("c", mark=" ")]
        result = plan(items, make_run("abc", begun="a", limit=2, busy={"a": sc.Busy("plan")}))
        self.assertEqual(kinds(result), [("begin", "b")])

    def test_a_serial_run_begins_one_item(self):
        items = [entry(name, mark=" ") for name in "ab"]
        result = plan(items, make_run("ab", serial="the schedule is not usable"))
        self.assertEqual(kinds(result), [("begin", "a")])

    def test_an_item_in_progress_from_an_earlier_run_begins_like_a_new_item(self):
        result = plan([entry("a", mark="~")], make_run("a"))
        self.assertEqual(result.actions[0]["status"], "in_progress")

    def test_a_pause_begins_no_item_but_active_items_continue(self):
        items = [entry("a", state=rs.ItemState(completed=PLANNED)), entry("b", mark=" ")]
        result = plan(items, make_run("ab", begun="a"), paused=True)
        self.assertEqual(kinds(result), [("stage", "a")])

    def test_an_exclusive_item_waits_until_no_item_is_active_and_holds_back_later_items(self):
        rules = {"b": sc.Rule(exclusive=True, reason="x")}
        items = [entry("a"), entry("b", mark=" "), entry("c", mark=" ")]
        result = plan(items, make_run("abc", begun="a", busy={"a": sc.Busy("plan")}), rules)
        self.assertEqual(result.actions, [])

    def test_an_exclusive_item_begins_alone_and_blocks_all_that_follow(self):
        rules = {"a": sc.Rule(exclusive=True, reason="x")}
        items = [entry("a", mark=" "), entry("b", mark=" ")]
        self.assertEqual(kinds(plan(items, make_run("ab"), rules)), [("begin", "a")])

    def test_nothing_begins_while_an_exclusive_item_is_active(self):
        rules = {"a": sc.Rule(exclusive=True, reason="x")}
        items = [entry("a"), entry("b", mark=" ")]
        result = plan(items, make_run("ab", begun="a", busy={"a": sc.Busy("plan")}), rules)
        self.assertEqual(result.actions, [])

    def test_an_item_waits_until_the_item_that_it_needs_is_on_the_run_branch(self):
        rules = {"b": sc.Rule(("a",), reason="x")}
        items = [entry("a"), entry("b", mark=" "), entry("c", mark=" ")]
        busy = {"a": sc.Busy("plan")}
        result = plan(items, make_run("abc", begun="a", busy=busy), rules)
        self.assertEqual(kinds(result), [("begin", "c")])
        items[0] = entry("a", mark="x")
        result = plan(items, make_run("abc", begun="a"), rules)
        self.assertEqual(kinds(result), [("begin", "b"), ("begin", "c")])

    def test_an_item_stays_queued_if_the_item_that_it_needs_is_blocked_and_so_does_a_third(self):
        rules = {"b": sc.Rule(("a",), reason="x"), "c": sc.Rule(("b",), reason="x")}
        items = [entry("a", mark="!"), entry("b", mark=" "), entry("c", mark=" ")]
        result = plan(items, make_run("abc", begun="a"), rules)
        self.assertEqual(result.actions, [])
        self.assertEqual([entry["id"] for entry in result.held], ["b", "c"])
        self.assertIn("blocked", result.held[0]["reason"])
        self.assertEqual(result.status, "done")

    def test_an_item_stays_queued_if_the_item_that_it_needs_stopped(self):
        rules = {"b": sc.Rule(("a",), reason="x")}
        items = [entry("a"), entry("b", mark=" ")]
        result = plan(items, make_run("ab", begun="a", stopped=("a",)), rules)
        self.assertEqual([entry["id"] for entry in result.held], ["b"])

    def test_a_needed_item_that_left_the_queue_holds_the_item(self):
        rules = {"b": sc.Rule(("a",), reason="x")}
        result = plan([entry("b", mark=" ")], make_run("ab"), rules)
        self.assertIn("left the queue", result.held[0]["reason"])


class StageTests(unittest.TestCase):
    def test_each_idle_active_item_gets_its_next_stage(self):
        items = [entry("a", state=rs.ItemState(completed=PLANNED)), entry("b")]
        result = plan(items, make_run("ab", begun="ab"))
        self.assertEqual(result.actions, [
            {"action": "stage", "id": "a", "stage": "impl"},
            {"action": "stage", "id": "b", "stage": "plan"},
        ])

    def test_an_item_with_an_agent_gets_no_new_stage(self):
        result = plan([entry("a")], make_run("a", begun="a", busy={"a": sc.Busy("plan", "x1")}))
        self.assertEqual((result.status, result.actions), ("waiting", []))

    def test_an_item_that_is_not_begun_gets_no_stage(self):
        self.assertEqual(plan([entry("a")], make_run("a")).actions[0]["action"], "begin")

    def test_a_stop_after_makes_a_stop_action(self):
        items = [entry("a", state=rs.ItemState(completed=PLANNED))]
        result = plan(items, make_run("a", begun="a"), stop_after="plan")
        self.assertEqual(kinds(result), [("stop", "a")])

    def test_a_stopped_item_is_not_active_and_its_place_is_free(self):
        items = [entry("a", state=rs.ItemState(completed=PLANNED)), entry("b", mark=" ")]
        result = plan(items, make_run("ab", begun="a", stopped=("a",), limit=1), stop_after="plan")
        self.assertEqual(kinds(result), [("begin", "b")])

    def test_a_blocked_step_makes_a_block_action_with_its_reason(self):
        state = rs.ItemState(completed=rs.DONE_STAGES, integration_failures=("conflict", "conflict"))
        result = plan([entry("a", state=state)], make_run("a", begun="a"))
        self.assertEqual(result.actions[0]["action"], "block")
        self.assertIn("did not fit", result.actions[0]["reason"])

    def test_only_one_retro_runs_at_a_time(self):
        items = [entry("a", state=RETRO_NEXT), entry("b", state=RETRO_NEXT)]
        result = plan(items, make_run("ab", begun="ab"))
        self.assertEqual(kinds(result), [("stage", "a")])
        self.assertEqual(result.waiting[0]["id"], "b")

    def test_a_retro_waits_while_another_retro_runs(self):
        items = [entry("a", state=RETRO_NEXT), entry("b", state=rs.ItemState())]
        busy = {"b": sc.Busy("retro", "x1")}
        result = plan(items, make_run("ab", begun="ab", busy=busy))
        self.assertEqual(result.actions, [])
        self.assertEqual(result.waiting[0]["id"], "a")

    def test_other_stages_run_at_the_same_time(self):
        items = [entry("a", state=rs.ItemState(completed=("plan", "impl"))), entry("b")]
        result = plan(items, make_run("ab", begun="ab"))
        self.assertEqual([action["stage"] for action in result.actions], ["review", "plan"])


class ImplementationGateTests(unittest.TestCase):
    def planned(self, name, files):
        return entry(name, state=rs.ItemState(completed=PLANNED), scope=files)

    def test_an_item_with_other_files_than_an_earlier_item_implements_at_once(self):
        items = [self.planned("a", ("src/a.py",)), self.planned("b", ("src/b.py",))]
        result = plan(items, make_run("ab", begun="ab"))
        self.assertEqual(kinds(result), [("stage", "a"), ("stage", "b")])

    def test_an_item_waits_for_an_earlier_item_with_the_same_file(self):
        items = [self.planned("a", ("src/a.py",)), self.planned("b", ("src/a.py", "src/b.py"))]
        result = plan(items, make_run("ab", begun="ab"))
        self.assertEqual(kinds(result), [("stage", "a")])
        self.assertIn("src/a.py", result.waiting[0]["reason"])

    def test_an_earlier_item_never_waits_for_a_later_item(self):
        items = [self.planned("a", ("src/a.py",)), self.planned("b", ("src/a.py",))]
        self.assertEqual(kinds(plan(items, make_run("ab", begun="ab")))[0], ("stage", "a"))

    def test_an_item_waits_while_the_scope_of_an_earlier_item_is_not_known(self):
        items = [entry("a"), self.planned("b", ("src/b.py",))]
        result = plan(items, make_run("ab", begun="ab"))
        self.assertEqual(kinds(result), [("stage", "a")])
        self.assertIn("not known", result.waiting[0]["reason"])

    def test_an_item_with_no_usable_scope_waits_for_every_earlier_active_item(self):
        items = [self.planned("a", ("src/a.py",)), self.planned("b", None)]
        result = plan(items, make_run("ab", begun="ab"))
        self.assertEqual(kinds(result), [("stage", "a")])

    def test_an_item_with_no_usable_scope_goes_on_if_no_earlier_item_is_active(self):
        result = plan([self.planned("a", None)], make_run("a", begun="a"))
        self.assertEqual(kinds(result), [("stage", "a")])

    def test_an_earlier_item_on_the_run_branch_no_longer_holds_the_item(self):
        items = [entry("a", mark="x", scope=("src/a.py",)), self.planned("b", ("src/a.py",))]
        result = plan(items, make_run("ab", begun="ab"))
        self.assertEqual(kinds(result), [("stage", "b")])

    def test_the_gate_covers_only_the_first_implementation(self):
        state = rs.ItemState(completed=("plan", "impl"))
        items = [self.planned("a", ("src/a.py",)), entry("b", state=state, scope=("src/a.py",))]
        self.assertEqual(kinds(plan(items, make_run("ab", begun="ab"))), [("stage", "a"), ("stage", "b")])

    def test_a_plan_that_an_integrated_item_made_old_is_written_again(self):
        items = [self.planned("a", ("src/a.py",))]
        result = plan(items, make_run("a", begun="a", stale=("a",)))
        self.assertEqual(kinds(result), [("replan", "a")])


class IntegrationTests(unittest.TestCase):
    def finished(self, name, mark="~"):
        return entry(name, state=FINISHED, mark=mark)

    def test_a_finished_item_integrates(self):
        self.assertEqual(kinds(plan([self.finished("a")], make_run("a", begun="a"))), [("integrate", "a")])

    def test_one_item_integrates_at_a_time(self):
        items = [self.finished("a"), self.finished("b")]
        result = plan(items, make_run("ab", begun="ab"))
        self.assertEqual(kinds(result), [("integrate", "a")])
        self.assertEqual(result.waiting[0]["id"], "b")

    def test_a_finished_item_waits_while_an_integration_runs(self):
        items = [self.finished("a"), entry("b", state=FINISHED)]
        result = plan(items, make_run("ab", begun="ab", busy={"a": sc.Busy("integrate", "x1")}))
        self.assertEqual(result.actions, [])

    def test_a_finished_item_waits_for_an_earlier_item_that_is_still_active(self):
        items = [entry("a"), self.finished("b")]
        result = plan(items, make_run("ab", begun="ab", busy={"a": sc.Busy("impl", "x1")}))
        self.assertEqual(result.actions, [])
        self.assertIn("a comes first", result.waiting[0]["reason"])

    def test_a_blocked_earlier_item_does_not_hold_a_finished_item(self):
        items = [entry("a", mark="!"), self.finished("b")]
        self.assertEqual(kinds(plan(items, make_run("ab", begun="ab"))), [("integrate", "b")])

    def test_an_earlier_item_that_has_not_begun_does_not_hold_a_finished_item(self):
        items = [entry("a", mark=" "), self.finished("b")]
        result = plan(items, make_run("ab", begun="b", limit=1))
        self.assertEqual(kinds(result), [("integrate", "b")])

    def test_the_record_commit_of_a_blocked_item_waits_for_an_integration(self):
        state = rs.ItemState(completed=rs.DONE_STAGES, integration_failures=("conflict", "conflict"))
        items = [self.finished("a"), entry("b", state=state)]
        result = plan(items, make_run("ab", begun="ab"))
        self.assertEqual(kinds(result), [("integrate", "a")])
        self.assertIn("integration", result.waiting[0]["reason"])

    def test_the_record_commit_of_a_blocked_item_waits_while_an_integration_runs(self):
        state = rs.ItemState(completed=rs.DONE_STAGES, integration_failures=("conflict", "conflict"))
        items = [self.finished("a"), entry("b", state=state)]
        result = plan(items, make_run("ab", begun="ab", busy={"a": sc.Busy("integrate")}))
        self.assertEqual(result.actions, [])


class StatusTests(unittest.TestCase):
    def test_the_run_is_done_if_nothing_is_left(self):
        items = [entry("a", mark="x")]
        self.assertEqual(plan(items, make_run("a", begun="a")).status, "done")

    def test_the_run_waits_while_an_agent_works(self):
        items = [entry("a")]
        result = plan(items, make_run("a", begun="a", busy={"a": sc.Busy("plan", "x1")}))
        self.assertEqual(result.status, "waiting")


class BrakeTests(unittest.TestCase):
    def test_a_lower_limit_begins_fewer_items(self):
        items = [entry(name, mark=" ") for name in "abc"]
        result = plan(items, make_run("abc", limit=3), limit=2)
        self.assertEqual(kinds(result), [("begin", "a"), ("begin", "b")])
        self.assertEqual(result.limit, 2)

    def test_a_lower_limit_does_not_stop_the_items_that_run(self):
        items = [entry("a"), entry("b"), entry("c", mark=" ")]
        result = plan(items, make_run("abc", begun="ab", limit=3), limit=1)
        self.assertEqual(kinds(result), [("stage", "a"), ("stage", "b")])

    def test_a_blocked_budget_begins_no_item_but_the_active_items_go_on(self):
        items = [entry("a"), entry("b", mark=" ")]
        result = plan(items, make_run("ab", begun="a"), begin_blocked="$1.00 remain")
        self.assertEqual(kinds(result), [("stage", "a")])
        self.assertEqual(result.begin_blocked, "$1.00 remain")

    def test_a_blocked_budget_with_nothing_active_ends_the_run(self):
        result = plan([entry("a", mark=" ")], make_run("a"), begin_blocked="no money")
        self.assertEqual((result.status, result.actions), ("done", []))


class HaltTests(unittest.TestCase):
    def test_a_stop_request_makes_a_halt_action_with_the_agent_to_stop(self):
        items = [entry("a", halt=True), entry("b")]
        run = make_run("ab", begun="ab", busy={"a": sc.Busy("impl", "x1")})
        result = plan(items, run)
        self.assertEqual(result.actions[0], {"action": "halt", "id": "a", "agent": "x1"})
        self.assertEqual(kinds(result), [("halt", "a"), ("stage", "b")])

    def test_an_item_without_an_agent_is_halted_without_one(self):
        result = plan([entry("a", halt=True)], make_run("a", begun="a"))
        self.assertEqual(result.actions, [{"action": "halt", "id": "a", "agent": None}])

    def test_an_item_that_integrates_waits_for_its_stop_request(self):
        run = make_run("a", begun="a", busy={"a": sc.Busy(sc.INTEGRATE_STAGE, "x1")})
        result = plan([entry("a", state=FINISHED, halt=True)], run)
        self.assertEqual(result.actions, [])
        self.assertIn("integrates now", result.waiting[0]["reason"])

    def test_a_halted_item_that_is_marked_stopped_frees_its_place_and_holds_its_dependants(self):
        rules = {"b": sc.Rule(("a",), reason="x")}
        items = [entry("a", halt=True), entry("b", mark=" ")]
        result = plan(items, make_run("ab", begun="a", stopped=("a",)), rules)
        self.assertEqual([entry["id"] for entry in result.held], ["b"])

    def test_the_stop_request_of_an_item_that_is_not_active_is_ignored(self):
        result = plan([entry("a", mark="x", halt=True)], make_run("a", begun="a"))
        self.assertEqual(result.status, "done")


class HistoryTests(unittest.TestCase):
    def test_a_finished_agent_adds_its_time_to_the_history(self):
        run = sc.mark_busy(make_run("a"), "a", "plan", "x1", now=1000.0)
        run, _, _ = sc.mark_finished(run, "x1", now=1042.5)
        self.assertEqual(run.history, ({"item": "a", "stage": "plan", "seconds": 42.5},))

    def test_a_stage_that_ends_without_an_agent_report_adds_its_time_too(self):
        run = sc.mark_idle(sc.mark_busy(make_run("a"), "a", sc.INTEGRATE_STAGE, None, now=10.0), "a", now=13.0)
        self.assertEqual(run.history[0]["seconds"], 3.0)

    def test_an_item_that_was_not_busy_adds_nothing(self):
        self.assertEqual(sc.mark_idle(make_run("a"), "a", now=5.0).history, ())

    def test_a_stage_with_no_start_time_adds_nothing(self):
        run = sc.mark_idle(sc.mark_busy(make_run("a"), "a", "plan", None), "a", now=5.0)
        self.assertEqual(run.history, ())

    def test_the_peak_is_the_most_stages_at_the_same_time(self):
        run = make_run("abc")
        for name in "abc":
            run = sc.mark_busy(run, name, "plan", None, now=1.0)
        run = sc.mark_idle(sc.mark_idle(run, "a", now=2.0), "b", now=2.0)
        self.assertEqual(sc.mark_busy(run, "a", "plan", None, now=3.0).peak, 3)


class OutcomeTests(unittest.TestCase):
    def test_the_outcome_gives_the_time_and_rounds_of_each_item(self):
        state = rs.ItemState(
            completed=rs.DONE_STAGES,
            review=rs.LoopState(("fail", "pass"), 1),
            quality=rs.LoopState(("pass",)),
            commit="abc",
            integration_failures=("conflict",),
        )
        items = [entry("a", state=state, mark="x"), entry("b", mark="!"), entry("c", mark=" ")]
        run = make_run("abc", begun="ab", limit=3, started=100.0, peak=2, history=(
            {"item": "a", "stage": "plan", "seconds": 10.0},
            {"item": "a", "stage": "impl", "seconds": 20.5},
        ))
        result = sc.build_outcome("r1", items, run, now=400.0, spent=3.456)
        self.assertEqual((result["seconds"], result["peak_agents"], result["cost_usd"]), (300.0, 2, 3.46))
        self.assertEqual(result["items"]["a"]["seconds"], 30.5)
        self.assertEqual(result["items"]["a"]["fix_rounds"], 1)
        self.assertEqual(result["items"]["a"]["integration_failures"], ["conflict"])
        self.assertEqual([each["outcome"] for each in result["items"].values()], ["done", "blocked", "queued"])

    def test_an_item_that_stopped_or_still_works_is_named_so(self):
        items = [entry("a"), entry("b")]
        run = make_run("ab", begun="ab", stopped=("a",))
        result = sc.build_outcome("r1", items, run, now=0.0, spent=None)
        self.assertEqual((result["items"]["a"]["outcome"], result["items"]["b"]["outcome"]), ("stopped", "active"))
        self.assertIsNone(result["cost_usd"])

    def test_the_lowest_limit_is_the_serial_limit_for_a_serial_run(self):
        result = sc.build_outcome("r1", [], make_run("a", serial="x", limit=3), now=0.0, spent=None)
        self.assertEqual((result["limit"], result["lowest_limit"]), (3, 1))

    def test_the_notes_say_what_limited_the_run(self):
        budget = sc.rb.Budget(10.0, 2.0, 0.0)
        run = make_run("ab", limit=3, peak=2, lowest_limit=2, budget=budget, begin_blocked="$1.00 remain")
        text = sc.render_notes(run, [{"id": "b", "reason": "it needs a, which is blocked"}], 9.0)
        self.assertIn("Limit: 3", text)
        self.assertIn("lowered the limit to 2", text)
        self.assertIn("At most 2 agents", text)
        self.assertIn("$9.00 in this run of the budget of $10.00", text)
        self.assertIn("stopped new items: $1.00 remain", text)
        self.assertIn("- b: it needs a, which is blocked", text)

    def test_a_serial_run_says_why(self):
        text = sc.render_notes(make_run("ab", serial="the schedule is not usable"), [], None)
        self.assertIn("one item at a time, because the schedule is not usable", text)
        self.assertNotIn("stayed queued", text)


class FactsTests(unittest.TestCase):
    def test_the_plan_names_the_begun_and_landed_items_and_the_busy_agents(self):
        items = [entry("a", mark="x"), entry("b", state=rs.ItemState(completed=PLANNED))]
        run = make_run("ab", begun="ab", landed=("a",), busy={"b": sc.Busy("plan", "x7")})
        result = plan(items, run).to_json()
        self.assertEqual(result["begun"], ["a", "b"])
        self.assertEqual(result["landed"], ["a"])
        self.assertEqual(result["busy"], [{"id": "b", "stage": "plan", "agent": "x7"}])


class RunStateTests(unittest.TestCase):
    def test_a_stage_that_starts_makes_the_item_busy_and_a_new_plan_clears_the_old_plan_mark(self):
        run = sc.mark_busy(make_run("a", stale=("a",)), "a", "plan", "x1")
        self.assertEqual(run.busy["a"], sc.Busy("plan", "x1"))
        self.assertEqual(run.stale, ())

    def test_another_stage_keeps_the_old_plan_mark(self):
        self.assertEqual(sc.mark_busy(make_run("a", stale=("a",)), "a", "impl", None).stale, ("a",))

    def test_an_item_cannot_start_two_stages(self):
        run = sc.mark_busy(make_run("a"), "a", "plan", None)
        with self.assertRaises(sc.ScheduleError):
            sc.mark_busy(run, "a", "impl", None)

    def test_two_items_cannot_integrate_at_the_same_time(self):
        run = sc.mark_busy(make_run("ab"), "a", sc.INTEGRATE_STAGE, None)
        with self.assertRaisesRegex(sc.ScheduleError, "another item is integrating"):
            sc.mark_busy(run, "b", sc.INTEGRATE_STAGE, None)

    def test_the_agent_of_a_stage_can_be_named_after_it_started(self):
        run = sc.mark_agent(sc.mark_busy(make_run("a"), "a", "plan", None), "a", "x1")
        self.assertEqual(run.busy["a"].agent, "x1")

    def test_a_finished_agent_names_its_item_and_stage_and_frees_the_item(self):
        run = sc.mark_busy(make_run("ab"), "b", "review", "x2")
        run, name, busy = sc.mark_finished(run, "x2")
        self.assertEqual((name, busy.stage, run.busy), ("b", "review", {}))

    def test_an_unknown_agent_is_an_error(self):
        with self.assertRaises(sc.ScheduleError):
            sc.mark_finished(make_run("a"), "nobody")

    def test_an_item_that_is_not_in_the_run_is_an_error(self):
        for change in (sc.mark_begun, sc.mark_stopped, sc.mark_idle):
            with self.assertRaises(sc.ScheduleError):
                change(make_run("a"), "z")

    def test_the_state_survives_a_round_trip_through_json(self):
        run = sc.mark_busy(sc.mark_begun(make_run("ab", serial="why", stale=("b",)), "a"), "a", "plan", "x1")
        self.assertEqual(sc.RunState.from_json(json.loads(json.dumps(run.to_json()))), run)


class LandedTests(unittest.TestCase):
    def test_an_item_that_planned_the_same_files_must_plan_again(self):
        landed = entry("a", mark="x", scope=("src/a.py",))
        waiting = entry("b", state=rs.ItemState(completed=PLANNED), scope=("src/a.py",))
        other = entry("c", state=rs.ItemState(completed=PLANNED), scope=("src/c.py",))
        run = sc.landed([landed, waiting, other], make_run("abc", begun="abc"), "a")
        self.assertEqual(run.stale, ("b",))

    def test_an_item_with_no_usable_scope_must_plan_again(self):
        landed = entry("a", mark="x", scope=("src/a.py",))
        waiting = entry("b", state=rs.ItemState(completed=PLANNED), scope=None)
        self.assertEqual(sc.landed([landed, waiting], make_run("ab", begun="ab"), "a").stale, ("b",))

    def test_an_item_with_code_or_without_a_plan_keeps_its_plan(self):
        landed = entry("a", mark="x", scope=("src/a.py",))
        coded = entry("b", state=rs.ItemState(completed=("plan", "impl")), scope=("src/a.py",))
        unplanned = entry("c", scope=None)
        self.assertEqual(sc.landed([landed, coded, unplanned], make_run("abc", begun="abc"), "a").stale, ())

    def test_the_landed_items_are_recorded_in_order(self):
        items = [entry("a", mark="x"), entry("b", mark="x")]
        run = sc.landed(items, make_run("ab", begun="ab"), "b")
        self.assertEqual(sc.landed(items, run, "a").landed, ("b", "a"))
        self.assertEqual(sc.landed(items, run, "b").landed, ("b",))

    def test_an_item_with_an_agent_at_work_is_left_alone(self):
        landed = entry("a", mark="x", scope=("src/a.py",))
        working = entry("b", state=rs.ItemState(completed=PLANNED), scope=("src/a.py",))
        run = make_run("ab", begun="ab", busy={"b": sc.Busy("impl", "x1")})
        self.assertEqual(sc.landed([landed, working], run, "a").stale, ())


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        (self.root / ".git").mkdir()
        (self.root / "QUEUE.md").write_text(
            "- [ ] A  <!-- id: a -->\n- [ ] B  <!-- id: b -->\n- [ ] C  <!-- id: c -->\n", encoding="utf-8"
        )

    def call(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = sc.main(["--root", str(self.root), "--run-id", "r1", *args])
        return code, out.getvalue(), err.getvalue()

    def json_of(self, *args):
        code, out, err = self.call(*args)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def write_schedule(self, data):
        folder = self.root / ".relay" / "runs" / "r1"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / sc.SCHEDULE_FILE).write_text(json.dumps(data), encoding="utf-8")

    def good_schedule(self):
        return {"items": {name: {"reason": "Independent."} for name in "abc"}}

    def test_init_chooses_the_limit_and_asks_for_a_schedule(self):
        result = self.json_of("init", "--items", "a,b,c")
        self.assertEqual((result["limit"], result["needs_schedule"]), (3, True))
        self.assertTrue((self.root / ".relay" / "runs" / "r1").is_dir())

    def test_the_state_file_is_in_the_git_folder_so_it_is_never_committed(self):
        self.json_of("init", "--items", "a,b")
        self.assertTrue((self.root / ".git" / "relay" / "runs" / "r1.json").exists())
        self.assertFalse((self.root / ".relay" / "runs" / "r1.json").exists())

    def test_a_run_with_one_item_or_a_limit_of_1_needs_no_schedule(self):
        self.assertFalse(self.json_of("init", "--items", "a")["needs_schedule"])
        result = self.json_of("init", "--items", "a,b", "--parallel", "1")
        self.assertEqual((result["needs_schedule"], result["serial"]), (False, "the limit is 1"))

    def test_a_bad_limit_stops_the_run(self):
        code, _, err = self.call("init", "--items", "a,b", "--parallel", "6")
        self.assertEqual(code, 1)
        self.assertIn("from 1 to 5", err)

    def test_a_usable_schedule_lets_three_items_begin(self):
        self.json_of("init", "--items", "a,b,c")
        self.write_schedule(self.good_schedule())
        self.assertTrue(self.json_of("check")["valid"])
        actions = self.json_of("next")["actions"]
        self.assertEqual([action["id"] for action in actions], ["a", "b", "c"])

    def test_a_missing_schedule_makes_the_run_serial(self):
        self.json_of("init", "--items", "a,b,c")
        result = self.json_of("check")
        self.assertFalse(result["valid"])
        self.assertEqual([action["id"] for action in self.json_of("next")["actions"]], ["a"])

    def test_a_schedule_that_is_not_usable_makes_the_run_serial(self):
        self.json_of("init", "--items", "a,b,c")
        self.write_schedule({"items": {"a": {"reason": "x", "after": ["c"]}}})
        self.assertFalse(self.json_of("check")["valid"])
        self.assertEqual(len(self.json_of("next")["actions"]), 1)

    def test_next_needs_a_schedule_check_first_in_a_parallel_run(self):
        self.json_of("init", "--items", "a,b,c")
        code, _, err = self.call("next")
        self.assertEqual(code, 1)
        self.assertIn("schedule", err)

    def test_the_run_goes_from_begin_to_a_stage_to_waiting(self):
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        first = self.json_of("next")["actions"][0]
        self.assertEqual((first["action"], first["id"], first["line"], first["status"]), ("begin", "a", 1, "queued"))
        rq.update_queue(self.root / "QUEUE.md", lambda text: rq.start_item(text, 1, rq.date(2026, 12, 9))[0])
        self.json_of("begin", "a")
        self.assertEqual(self.json_of("next")["actions"], [{"action": "stage", "id": "a", "stage": "plan"}])
        self.json_of("busy", "a", "plan", "--agent", "x1")
        self.assertEqual(self.json_of("next")["status"], "waiting")
        self.assertEqual(self.json_of("finished", "--agent", "x1"), {"id": "a", "stage": "plan"})
        self.assertEqual(self.json_of("next")["actions"][0]["stage"], "plan")

    def test_a_pause_request_stops_new_items(self):
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        (self.root / rs.PAUSE_FILE).parent.mkdir(parents=True, exist_ok=True)
        (self.root / rs.PAUSE_FILE).write_text("", encoding="utf-8")
        self.assertEqual(self.json_of("next")["status"], "done")

    def test_the_agent_of_a_busy_stage_can_be_named_later(self):
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        self.json_of("begin", "a")
        self.json_of("busy", "a", "plan")
        self.json_of("agent", "a", "x9")
        self.assertEqual(self.json_of("finished", "--agent", "x9")["id"], "a")

    def write_session(self, **fields):
        path = self.root / ".git" / "relay" / "session.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"cost_usd": 10.0, "at": sc.time.time() * 1000, **fields}), encoding="utf-8")

    def test_a_budget_needs_a_readable_session_before_the_run_starts(self):
        code, _, err = self.call("init", "--items", "a,b", "--budget", "5")
        self.assertEqual(code, 1)
        self.assertIn("not readable", err)

    def test_a_budget_counts_from_the_cost_at_the_start(self):
        self.write_session(cost_usd=10.0)
        result = self.json_of("init", "--items", "a,b", "--parallel", "1", "--budget", "3")
        self.assertEqual(result["budget_usd"], 3.0)
        self.write_session(cost_usd=11.0)
        self.assertEqual(self.json_of("next")["begin_blocked"], None)
        self.write_session(cost_usd=11.5)
        blocked = self.json_of("next")
        self.assertIn("$1.50 remain", blocked["begin_blocked"])
        self.assertEqual(blocked["actions"], [])

    def test_the_budget_comes_from_the_configuration_too(self):
        self.write_session(cost_usd=10.0)
        (self.root / ".relay").mkdir()
        (self.root / rs.CONFIG_FILE).write_text('{"max_cost_usd": 4, "item_cost_estimate_usd": 1}', encoding="utf-8")
        self.assertEqual(self.json_of("init", "--items", "a,b", "--parallel", "1")["budget_usd"], 4.0)

    def test_a_usage_window_that_is_nearly_full_lowers_the_limit(self):
        self.json_of("init", "--items", "a,b,c")
        self.write_schedule(self.good_schedule())
        self.json_of("check")
        self.write_session(five_hour=85)
        result = self.json_of("next")
        self.assertEqual((result["limit"], len(result["actions"])), (2, 2))
        self.assertIn("85%", result["brake"])
        self.write_session(five_hour=10)
        self.assertEqual(len(self.json_of("next")["actions"]), 3)

    def test_the_outcome_file_and_the_notes_are_written(self):
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        self.json_of("begin", "a")
        self.json_of("busy", "a", "plan", "--agent", "x1")
        self.json_of("finished", "--agent", "x1")
        written = Path(self.json_of("outcome")["written"])
        data = json.loads(written.read_text(encoding="utf-8"))
        self.assertEqual((data["run_id"], data["items"]["a"]["stages"][0]["stage"]), ("r1", "plan"))
        report = self.root / ".relay" / "runs" / "r1" / "RUN-REPORT.md"
        report.write_text("# Run report: r1\n", encoding="utf-8")
        self.json_of("notes", "--out", str(report))
        self.assertIn("## Parallel run", report.read_text(encoding="utf-8"))
        self.assertIn("one item at a time", report.read_text(encoding="utf-8"))

    def test_a_stop_request_makes_a_halt_action(self):
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        rq.update_queue(self.root / "QUEUE.md", lambda text: rq.start_item(text, 1, rq.date(2026, 12, 9))[0])
        self.json_of("begin", "a")
        rs.request_halt(self.root, "a")
        self.assertEqual(self.json_of("next")["actions"][0]["action"], "halt")

    def start_busy_item(self):
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        rq.update_queue(self.root / "QUEUE.md", lambda text: rq.start_item(text, 1, rq.date(2026, 12, 9))[0])
        self.json_of("begin", "a")
        self.json_of("busy", "a", "plan", "--agent", "x1")

    def test_a_run_that_waits_asks_for_a_watch_unless_one_runs(self):
        self.start_busy_item()
        self.assertTrue(self.json_of("next")["start_watch"])
        heartbeat = sc.watch_path(self.root, "r1")
        heartbeat.write_text(json.dumps({"at": sc.time.time()}), encoding="utf-8")
        self.assertFalse(self.json_of("next")["start_watch"])
        heartbeat.write_text(json.dumps({"at": sc.time.time() - sc.WATCH_STALE_SECONDS - 1}), encoding="utf-8")
        self.assertTrue(self.json_of("next")["start_watch"])

    def test_the_call_that_names_an_agent_asks_for_a_watch(self):
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        self.json_of("begin", "a")
        self.assertEqual(self.json_of("busy", "a", "integrate"), {})
        self.assertTrue(self.json_of("agent", "a", "x1")["start_watch"])
        self.json_of("idle", "a")
        self.assertTrue(self.json_of("busy", "a", "plan", "--agent", "x2")["start_watch"])

    def test_no_watch_without_a_time_limit_or_a_busy_agent(self):
        (self.root / ".relay").mkdir()
        (self.root / rs.CONFIG_FILE).write_text('{"stage_timeout_minutes": 0}', encoding="utf-8")
        self.start_busy_item()
        self.assertFalse(self.json_of("next")["start_watch"])
        (self.root / rs.CONFIG_FILE).unlink()
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        self.assertFalse(self.json_of("next")["start_watch"])

    def test_the_time_limit_comes_from_the_configuration_and_defaults_to_an_hour(self):
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        self.assertEqual(sc.read_run_state(self.root, "r1").stage_timeout, 3600)
        (self.root / ".relay" / "config.json").write_text('{"stage_timeout_minutes": 5}', encoding="utf-8")
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        self.assertEqual(sc.read_run_state(self.root, "r1").stage_timeout, 300)

    def test_a_bad_time_limit_stops_the_run(self):
        (self.root / ".relay").mkdir()
        for value in ("-1", "1441", "1.5", '"60"', "true", "null"):
            with self.subTest(value=value):
                (self.root / rs.CONFIG_FILE).write_text('{"stage_timeout_minutes": %s}' % value, encoding="utf-8")
                code, _, err = self.call("init", "--items", "a,b")
                self.assertEqual(code, 1)
                self.assertIn("stage_timeout_minutes", err)

    def test_a_watch_prints_nothing_without_a_run_lock(self):
        self.start_busy_item()
        self.assertEqual(self.call("watch")[:2], (0, ""))

    def test_every_call_records_the_last_action_in_the_run_lock(self):
        lock = rq.lock_path(self.root, rs.RUN_LOCK_FILE)
        rs.acquire_run_lock(lock, "me", sc.datetime(2020, 1, 1))
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        self.assertEqual(rs.lock_info(lock, sc.datetime(2020, 1, 1))["idle_seconds"], 0)
        self.json_of("next")
        self.assertGreater(rs.lock_info(lock, sc.datetime.now())["idle_seconds"], -1)
        self.assertTrue(json.loads(lock.read_text(encoding="utf-8"))["heartbeat"] > "2020-01-02")

    def test_an_item_that_left_the_queue_is_skipped(self):
        self.json_of("init", "--items", "a,b", "--parallel", "1")
        (self.root / "QUEUE.md").write_text("- [ ] B  <!-- id: b -->\n", encoding="utf-8")
        self.assertEqual(self.json_of("next")["actions"][0]["id"], "b")

    def test_a_state_error_exits_with_1(self):
        code, _, err = self.call("next")
        self.assertEqual(code, 1)
        self.assertIn("schedule init", err)


def working(name, stage="impl", started=1000.0, agent="x1"):
    return {name: sc.Busy(stage, agent, started)}


class TimeoutTests(unittest.TestCase):
    LIMIT = 600
    LATE = 1000.0 + LIMIT + 1

    def run_state(self, busy, names="ab"):
        return make_run(names, begun=names, busy=busy, stage_timeout=self.LIMIT)

    def test_a_stage_is_late_only_after_the_limit(self):
        run = self.run_state(working("a"))
        self.assertEqual(sc.overdue(run, 1000.0 + self.LIMIT), [])
        self.assertEqual(sc.overdue(run, self.LATE), [{"id": "a", "stage": "impl", "agent": "x1", "minutes": 10}])

    def test_no_stage_is_late_without_a_limit_or_a_start_time(self):
        self.assertEqual(sc.overdue(make_run("a", busy=working("a")), self.LATE), [])
        self.assertEqual(sc.overdue(self.run_state(working("a", started=0.0)), self.LATE), [])

    def test_while_an_item_integrates_only_the_integration_can_be_late(self):
        busy = {**working("a"), **working("b", stage=sc.INTEGRATE_STAGE, started=1500.0)}
        self.assertEqual(sc.overdue(self.run_state(busy), self.LATE), [])
        late = sc.overdue(self.run_state(busy), 1500.0 + self.LIMIT + 1)
        self.assertEqual([entry["id"] for entry in late], ["b"])

    def test_a_late_stage_gives_a_timeout_action(self):
        result = plan([entry("a")], self.run_state(working("a"), "a"), now=self.LATE)
        self.assertEqual(
            result.actions, [{"action": "timeout", "id": "a", "stage": "impl", "agent": "x1", "minutes": 10}]
        )

    def test_a_stop_request_wins_over_the_time_limit(self):
        result = plan([entry("a", halt=True)], self.run_state(working("a"), "a"), now=self.LATE)
        self.assertEqual(kinds(result), [("halt", "a")])

    def test_a_late_integration_times_out_also_with_a_stop_request(self):
        run = self.run_state(working("a", stage=sc.INTEGRATE_STAGE), "a")
        self.assertEqual(kinds(plan([entry("a", halt=True)], run, now=self.LATE)), [("timeout", "a")])

    def test_a_timeout_waits_for_an_integration_that_starts_now(self):
        items = [entry("a", state=FINISHED), entry("b")]
        result = plan(items, self.run_state(working("b")), now=self.LATE)
        self.assertEqual(kinds(result), [("integrate", "a")])
        self.assertIn({"id": "b", "reason": "an integration is about to start"}, result.waiting)


class WatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / ".git").mkdir()
        self.lock = rq.lock_path(self.root, rs.RUN_LOCK_FILE)
        rs.acquire_run_lock(self.lock, "me", sc.datetime(2026, 12, 9))
        self.now = 1000.0
        self.write(make_run("a", busy=working("a"), stage_timeout=60))
        self.heartbeats = []

    def write(self, run):
        sc.write_run_state(self.root, "r1", run)

    def watch(self, on_sleep=lambda: None):
        def sleep(seconds):
            self.heartbeats.append(sc.watch_alive(self.root, "r1", self.now))
            self.now += seconds
            on_sleep()

        return sc.watch(self.root, "r1", sleep, lambda: self.now)

    def test_returns_the_late_stage_after_the_limit(self):
        late = self.watch()
        self.assertEqual([entry["id"] for entry in late], ["a"])
        self.assertEqual(self.now, 1090.0)

    def test_writes_a_heartbeat_while_it_waits_and_removes_it_at_the_end(self):
        self.watch()
        self.assertEqual(self.heartbeats, [True, True, True])
        self.assertFalse(sc.watch_path(self.root, "r1").exists())

    def test_ends_with_no_stage_if_the_run_releases_its_lock(self):
        self.assertEqual(self.watch(lambda: rs.release_run_lock(self.lock, "me")), [])

    def test_ends_if_another_run_holds_the_lock(self):
        def another_run():
            rs.release_run_lock(self.lock, None)
            rs.acquire_run_lock(self.lock, "other", sc.datetime(2026, 12, 9, 1))

        self.assertEqual(self.watch(another_run), [])

    def test_does_nothing_without_a_lock(self):
        rs.release_run_lock(self.lock, None)
        self.assertEqual(self.watch(), [])
        self.assertEqual(self.heartbeats, [])


def with_options(name, mark="~", problem=None, **options):
    state = rs.ItemState(options=ro.Options(tuple(options.items())))
    return sc.RunItem(name, line=1, title=name.upper(), mark=mark, state=state, scope=None, problem=problem)


class PauseBarrierTests(unittest.TestCase):
    def test_no_item_after_a_pause_item_begins(self):
        items = [with_options("a", " "), with_options("b", " ", pause="after"), with_options("c", " ")]

        result = plan(items, make_run("abc"))

        self.assertEqual(kinds(result), [("begin", "a"), ("begin", "b")])
        self.assertEqual(result.paused_by, "b")

    def test_the_barrier_holds_while_the_pause_item_still_runs(self):
        items = [with_options("a", pause="after"), with_options("b", " ")]

        result = plan(items, make_run("ab", begun="a"))

        self.assertEqual(kinds(result), [("stage", "a")])
        self.assertEqual(result.paused_by, "a")

    def test_a_blocked_pause_item_still_ends_the_run(self):
        items = [with_options("a", "!", pause="after"), with_options("b", " ")]

        result = plan(items, make_run("ab", begun="a"))

        self.assertEqual((result.status, result.paused_by), ("done", "a"))

    def test_a_pause_on_the_last_item_holds_nothing_back(self):
        items = [with_options("a", " "), with_options("b", " ", pause="after")]

        self.assertIsNone(plan(items, make_run("ab")).paused_by)

    def test_an_item_with_a_bad_option_does_not_begin_nor_do_later_ones(self):
        items = [with_options("a", " "), with_options("b", " ", problem="bad"), with_options("c", " ")]

        result = plan(items, make_run("abc"))

        self.assertEqual(kinds(result), [("begin", "a")])
        self.assertEqual(result.options_error, {"id": "b", "reason": "bad"})
        self.assertIsNone(result.paused_by)

    def test_the_report_names_the_item_that_paused_the_run(self):
        notes = sc.render_notes(make_run("ab"), [], None, paused_by="a")

        self.assertIn("paused after item a", notes)


class QueueOptionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def items(self, *lines):
        (self.root / "QUEUE.md").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
        return sc.read_items(self.root, make_run(["a"]))

    def test_an_item_that_has_not_started_takes_the_options_of_the_queue(self):
        (item,) = self.items("- [ ] A  <!-- id: a -->", "      relay: pause=after")

        self.assertTrue(item.options.pauses)

    def test_stored_options_win_over_a_later_queue_edit(self):
        folder = self.root / rs.ITEMS_DIR / "a"
        rs.write_state(folder, rs.ItemState(options=ro.Options()))

        (item,) = self.items("- [~] A  <!-- id: a -->", "      relay: pause=never")

        self.assertEqual((item.options.pauses, item.problem), (False, None))


def profiled(name, profile, completed=(), mark="~", scope=None):
    options = {"profile": profile, "target": "other"} if profile == "review" else {"profile": profile}
    state = rs.ItemState(completed=completed, options=ro.Options(tuple(options.items())))
    return sc.RunItem(name, line=1, title=name.upper(), mark=mark, state=state, scope=scope)


class ProfileScheduleTests(unittest.TestCase):
    def test_a_stage_action_names_a_profile_that_is_not_full(self):
        result = plan([profiled("a", "quick")], make_run("a", begun="a"))

        self.assertEqual(result.actions, [{"action": "stage", "id": "a", "stage": "impl", "profile": "quick"}])

    def test_a_quick_item_waits_for_an_earlier_item_to_leave(self):
        items = [entry("a", rs.ItemState(completed=PLANNED), scope=("a.py",)), profiled("b", "quick")]

        result = plan(items, make_run("ab", begun="ab"))

        self.assertEqual(kinds(result), [("stage", "a")])
        self.assertEqual(result.waiting, [{"id": "b", "reason": "it is a quick item, so it waits for a"}])

    def test_a_later_item_waits_for_an_earlier_quick_item(self):
        items = [profiled("a", "quick"), entry("b", rs.ItemState(completed=PLANNED), scope=("b.py",))]

        result = plan(items, make_run("ab", begun="ab"))

        self.assertEqual(kinds(result), [("stage", "a")])
        self.assertEqual(result.waiting, [{"id": "b", "reason": "the scope of a is not known yet"}])

    def test_the_early_stages_of_other_items_run_beside_a_quick_item(self):
        items = [profiled("a", "quick"), entry("b")]

        result = plan(items, make_run("ab", begun="ab"))

        self.assertEqual(kinds(result), [("stage", "a"), ("stage", "b")])

    def test_no_item_waits_for_a_review_item(self):
        items = [
            profiled("a", "review", scope=()),
            entry("b", rs.ItemState(completed=PLANNED), scope=("b.py",)),
            profiled("c", "quick"),
        ]

        result = plan(items, make_run("abc", begun="ab"))

        self.assertEqual(kinds(result)[:2], [("stage", "a"), ("stage", "b")])

    def test_a_landed_review_item_makes_no_plan_old(self):
        items = [profiled("a", "review", mark="x", scope=()), entry("b", rs.ItemState(completed=PLANNED))]

        run = sc.landed(items, make_run("ab", begun="ab"), "a")

        self.assertEqual(run.stale, ())

    def test_a_landed_quick_item_makes_only_an_overlapping_plan_old(self):
        items = [
            profiled("a", "quick", completed=("impl",), mark="x", scope=("a.py",)),
            entry("b", rs.ItemState(completed=PLANNED), scope=("a.py",)),
            entry("c", rs.ItemState(completed=PLANNED), scope=("c.py",)),
        ]

        run = sc.landed(items, make_run("abc", begun="abc"), "a")

        self.assertEqual(run.stale, ("b",))


class ScopeByProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def scope_of(self, mark, *details, state=None, scope=None):
        lines = [f"- [{mark}] A  <!-- id: a -->", *(f"      {line}" for line in details)]
        (self.root / "QUEUE.md").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
        folder = self.root / rs.ITEMS_DIR / "a"
        if state:
            rs.write_state(folder, state)
        if scope:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / sc.SCOPE_FILE).write_text(json.dumps({"files": scope}), encoding="utf-8")
        return sc.read_items(self.root, make_run("a"))[0].scope

    def test_a_review_item_changes_no_files(self):
        self.assertEqual(self.scope_of(" ", "relay: profile=review", "relay: target=other"), ())

    def test_a_quick_item_has_a_scope_only_once_it_is_done(self):
        self.assertIsNone(self.scope_of("~", "relay: profile=quick", scope=["old.py"]))
        self.assertEqual(self.scope_of("x", "relay: profile=quick", scope=["a.py"]), ("a.py",))


def member(name, completed=(), mark="~", landed=False, waiting=True, group="ui", scope=("x.py",)):
    state = rs.ItemState(
        completed=completed,
        review=rs.LoopState(("pass",)) if completed else rs.LoopState(),
        quality=rs.LoopState(("pass",)) if completed else rs.LoopState(),
        options=ro.Options((("group", group),)),
        landed=landed,
    )
    return sc.RunItem(name, line=1, title=name, mark=mark, state=state, scope=scope, group_open=waiting)


class GroupScheduleTests(unittest.TestCase):
    BUILT = ("plan", "impl")

    def test_a_built_member_is_integrated_while_the_others_still_run(self):
        items = [member("a", self.BUILT), member("b", PLANNED)]

        result = plan(items, make_run("ab", begun="ab"))

        self.assertEqual(kinds(result)[0], ("integrate", "a"))

    def test_an_integrated_member_waits_and_holds_nothing_back(self):
        items = [member("a", self.BUILT, landed=True), member("b", PLANNED)]

        result = plan(items, make_run("ab", begun="ab"))

        self.assertEqual(kinds(result), [("stage", "b")])
        self.assertEqual(result.actions[0]["stage"], "impl")
        self.assertIn("group ui", result.waiting[0]["reason"])

    def test_a_waiting_member_takes_no_place_under_the_limit(self):
        items = [member("a", self.BUILT, landed=True), member("b", mark=" ")]

        result = plan(items, make_run("ab", begun="a", limit=1))

        self.assertEqual(kinds(result), [("begin", "b")])

    def test_a_run_that_ends_before_the_group_is_complete_is_done_and_not_stuck(self):
        items = [member("a", self.BUILT, landed=True)]

        self.assertEqual(plan(items, make_run("a", begun="a")).status, "done")

    def test_an_item_that_needs_an_integrated_member_can_begin(self):
        items = [member("a", self.BUILT, landed=True), member("b", mark=" ")]
        rules = {"b": sc.Rule(after=("a",))}

        result = plan(items, make_run("ab", begun="a"), rules)

        self.assertEqual(kinds(result), [("begin", "b")])

    def test_a_member_blocked_in_a_late_stage_holds_no_item_that_needs_it(self):
        items = [member("a", self.BUILT, mark="!", landed=True), member("b", mark=" ")]
        rules = {"b": sc.Rule(after=("a",))}

        self.assertEqual(plan(items, make_run("ab", begun="a"), rules).held, [])

    def test_the_late_stages_of_a_complete_group_keep_to_the_limit(self):
        items = [member(name, self.BUILT, landed=True, waiting=False) for name in "abc"]

        result = plan(items, make_run("abc", begun="abc", limit=2))

        self.assertEqual(kinds(result), [("stage", "a"), ("stage", "b")])

    def test_retros_run_in_queue_order_and_read_the_earlier_members(self):
        guided = self.BUILT + ("test_guide",)
        first = member("a", self.BUILT, landed=True, waiting=False)
        second = member("b", guided, landed=True, waiting=False)

        result = plan([first, second], make_run("ab", begun="ab"))

        self.assertEqual(kinds(result), [("stage", "a")])
        self.assertIn("waits for a", result.waiting[0]["reason"])

        done = member("a", guided + ("retro",), mark="x", landed=True, waiting=False)
        result = plan([done, second], make_run("ab", begun="ab"))
        self.assertEqual(result.actions, [{"action": "stage", "id": "b", "stage": "retro", "group": ["a"]}])

    def test_a_member_closes_after_its_late_stages(self):
        items = [member("a", self.BUILT + ("test_guide", "retro"), landed=True, waiting=False)]

        self.assertEqual(kinds(plan(items, make_run("a", begun="a"))), [("close", "a")])

    def test_a_close_waits_while_an_integration_runs(self):
        items = [
            member("a", self.BUILT + ("test_guide", "retro"), landed=True, waiting=False),
            member("b", self.BUILT, group="other"),
        ]
        run = make_run("ab", begun="ab", busy={"b": sc.Busy("integrate")})

        self.assertEqual(plan(items, run).actions, [])


class OpenGroupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.land("a")

    def land(self, name):
        rs.write_state(self.root / rs.ITEMS_DIR / name, rs.ItemState(options=ro.Options((("group", "ui"),)), landed=True))

    def parked(self, second_mark):
        lines = [
            "- [~] A  <!-- id: a -->",
            "      relay: group=ui",
            f"- [{second_mark}] B",
            "      relay: group=ui",
        ]
        (self.root / "QUEUE.md").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
        return sc.read_items(self.root, make_run(["a"]))[0].parked

    def test_a_queued_member_outside_the_run_keeps_the_group_open(self):
        self.assertTrue(self.parked(" "))

    def test_a_blocked_member_does_not_hold_the_group(self):
        self.assertFalse(self.parked("!"))


class GroupResumeTests(unittest.TestCase):
    def paused_member(self):
        state = rs.ItemState(
            completed=("plan", "impl"),
            review=rs.LoopState(("pass",)),
            quality=rs.LoopState(("pass",)),
            options=ro.Options((("group", "ui"), ("pause", "after"))),
            landed=True,
        )
        return sc.RunItem("a", line=1, title="A", mark="~", state=state, scope=None, group_open=True)

    def test_the_run_that_integrated_a_pause_item_starts_nothing_after_it(self):
        run = make_run("ab", begun="a", landed=("a",))

        result = plan([self.paused_member(), entry("b", mark=" ")], run)

        self.assertEqual((result.status, result.paused_by), ("done", "a"))

    def test_the_next_run_does_not_pause_again(self):
        items = [self.paused_member(), entry("b", mark=" ")]

        result = plan(items, make_run("ab", limit=1))

        self.assertEqual(kinds(result), [("begin", "a"), ("begin", "b")])
        self.assertIsNone(result.paused_by)

    def test_a_landed_item_begins_although_an_item_that_it_needs_is_blocked(self):
        items = [entry("x", mark="!"), self.paused_member()]
        rules = {"a": sc.Rule(after=("x",), exclusive=True)}

        result = plan(items, make_run("xa", begun="x"), rules)

        self.assertEqual((kinds(result), result.held), ([("begin", "a")], []))


def gated(status, completed=(), base="abc", **options):
    values = ro.Options(tuple(options.items()))
    return rs.ItemState(completed=completed, options=values, plan_gate=rs.PlanGate(status, base))


class PlanGateTests(unittest.TestCase):
    NAMES = ["a", "b", "c"]

    def approved(self, **fields):
        return sc.RunItem("b", 1, "B", "~", gated("approved", PLANNED), ("b.py",), **fields)

    def test_a_draft_is_held_and_so_is_an_item_that_needs_it_and_the_others_start(self):
        items = [entry("a", gated("draft"), " "), entry("b", mark=" "), entry("c", mark=" ")]
        result = plan(items, make_run(self.NAMES), {"b": sc.Rule(("a",))})
        self.assertEqual(kinds(result), [("begin", "c")])
        self.assertEqual(
            result.held,
            [{"id": "a", "reason": "its plan waits for your approval"}, {"id": "b", "reason": "it needs a, which is held"}],
        )

    def test_a_draft_in_progress_is_held_too(self):
        result = plan([entry("a", gated("draft"))], make_run(["a"]))
        self.assertEqual((result.status, result.actions, len(result.held)), ("done", [], 1))

    def test_a_draft_with_a_pause_does_not_stop_the_items_after_it(self):
        items = [entry("a", gated("draft", pause="after"), " "), entry("b", mark=" ")]
        result = plan(items, make_run(["a", "b"]))
        self.assertEqual(kinds(result), [("begin", "b")])
        self.assertIsNone(result.paused_by)

    def test_an_item_with_a_pause_that_needs_a_draft_does_not_stop_the_items_after_it(self):
        pausing = rs.ItemState(options=ro.Options((("pause", "after"),)))
        items = [entry("a", gated("draft"), " "), entry("b", pausing, " "), entry("c", mark=" ")]
        self.assertEqual(kinds(plan(items, make_run(self.NAMES), {"b": sc.Rule(("a",))})), [("begin", "c")])

    def test_an_approved_item_with_a_pause_still_pauses_the_run(self):
        items = [entry("a", gated("approved", PLANNED, pause="after"), " "), entry("b", mark=" ")]
        result = plan(items, make_run(["a", "b"]))
        self.assertEqual((kinds(result), result.paused_by), ([("begin", "a")], "a"))

    def test_an_approved_item_begins_and_goes_to_the_implementation(self):
        items = [entry("b", gated("approved", PLANNED), " ")]
        self.assertEqual(kinds(plan(items, make_run(["b"]))), [("begin", "b")])
        result = plan([self.approved()], make_run(["b"], ["b"]))
        self.assertEqual(result.actions, [{"action": "stage", "id": "b", "stage": "impl"}])

    def test_changed_code_blocks_an_approved_item_and_names_the_files(self):
        changed = tuple(f"f{number}.py" for number in range(7))
        (action,) = plan([self.approved(changed=changed)], make_run(["b"], ["b"])).actions
        self.assertEqual(action["action"], "block")
        self.assertIn("f4.py, and 2 more. Run `/relay:plan <id>`", action["reason"])

    def test_a_scope_that_is_not_usable_blocks_an_approved_item(self):
        (action,) = plan([self.approved(changed=None)], make_run(["b"], ["b"])).actions
        self.assertEqual(action["action"], "block")

    def test_an_approved_item_never_plans_again(self):
        run = make_run(["a", "b"], ["a", "b"])
        done = entry("a", FINISHED, scope=("b.py",))
        run = sc.landed([done, self.approved()], run, "a")
        self.assertEqual(run.stale, ())
        result = plan([self.approved()], make_run(["b"], ["b"], stale=("b",)))
        self.assertEqual(kinds(result), [("stage", "b")])

    def test_an_approved_item_waits_for_an_earlier_item_that_changes_a_file_it_reads(self):
        earlier = entry("a", rs.ItemState(completed=("plan",)), scope=("read.py",))
        result = plan([earlier, self.approved(reads=("read.py",))], make_run(["a", "b"], ["a", "b"]))
        self.assertEqual(kinds(result), [("stage", "a")])
        self.assertIn("relies on it", result.waiting[0]["reason"])

    def test_an_approved_item_does_not_start_in_the_same_step_as_an_integration(self):
        earlier = entry("a", FINISHED, scope=("other.py",))
        run = make_run(["a", "b"], ["a", "b"])
        self.assertEqual(kinds(plan([earlier, self.approved()], run)), [("integrate", "a")])
        busy = sc.mark_busy(run, "a", "integrate", None)
        self.assertEqual(plan([earlier, self.approved()], busy).actions, [])

    def test_the_reads_list_can_be_empty_but_not_missing(self):
        self.assertEqual(sc.parse_reads('{"reads": ["./B.py", "a/"]}'), ("a", "b.py"))
        self.assertEqual(sc.parse_reads('{"reads": []}'), ())
        for text in ("x", "{}", '{"reads": "a"}', '{"reads": ["../a"]}'):
            self.assertIsNone(sc.parse_reads(text), text)

    def test_an_item_without_a_gate_ignores_the_reads_list(self):
        self.assertEqual(sc.parse_scope('{"files": ["a.py"], "reads": ["b.py"]}'), ("a.py",))
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "QUEUE.md").write_text("- [~] A  <!-- id: a -->\n", encoding="utf-8")
            folder = root / rs.ITEMS_DIR / "a"
            rs.write_state(folder, rs.ItemState(completed=PLANNED))
            (folder / rs.SCOPE_FILE).write_text('{"files": ["a.py"], "reads": ["b.py"]}', encoding="utf-8")
            (item,) = sc.read_items(root, make_run(["a"], ["a"]))
        self.assertEqual((item.scope, item.reads, item.changed), (("a.py",), (), ()))

    def test_a_draft_keeps_its_group_open(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            text = "- [ ] A  <!-- id: a -->\n      relay: group=g\n"
            (root / "QUEUE.md").write_text(text, encoding="utf-8")
            rs.write_state(root / rs.ITEMS_DIR / "a", rs.ItemState(plan_gate=rs.PlanGate("draft", "abc")))
            self.assertEqual(sc._open_groups(root, rq.parse_items(rq.split_lines(text))), {"g"})


if __name__ == "__main__":
    unittest.main()
