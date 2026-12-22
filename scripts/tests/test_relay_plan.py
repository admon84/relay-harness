import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_plan as rp  # noqa: E402
import relay_queue as rq  # noqa: E402
import relay_schedule as sc  # noqa: E402
import relay_state as rs  # noqa: E402
import relay_worktree as wt  # noqa: E402
from test_relay_worktree import RepositoryTest  # noqa: E402

TODAY = date(2026, 12, 22)
SESSION = "s1"
FIRST, SECOND, THIRD = "2026-12-22-first", "2026-12-22-second", "2026-12-22-third"
QUEUE = f"- [ ] First  <!-- id: {FIRST} -->\n- [ ] Second  <!-- id: {SECOND} -->\n- [ ] Third  <!-- id: {THIRD} -->\n"
BRIEF = """# Brief: Second

## Problem

The export forgets its presets.

## Goal

Presets are in the database.

## Scope

- The export.

## Out of scope

- The import.

## Decisions

In decisions.md.

## Acceptance criteria

1. A preset is saved.
2. A bad preset gives the error `bad preset`.
3. An old preset stays.

## Risks

- Two tabs can save at the same time.
"""
PLAN = """# Implementation plan: Second

## Summary

Add a table.

## Files to change

| File | Change |
|---|---|
| app.txt | the table |

## Reuse

None found.

## Steps

1. Add the table.
2. Read the table.

## Tests to write

- `saves`: criteria 1 to 3.

## Proof command

`make test`

## Risks

- None.
"""
DECISIONS = """## plan: Where do the presets live?
- Options: a table; a file for each user
- Taken: a table
- Reason: The history uses a table.
- Key: A later move needs a data migration.

## plan: What is the name of the helper?
- Options: save; store
- Taken: save
- Reason: It is shorter.
"""
SCOPE = '{"files": ["app.txt"], "reads": ["lib/read.txt"]}'


class PlanTest(RepositoryTest):
    """A repository on `main` with three queued items, where a test plays the planner."""

    def setUp(self):
        super().setUp()
        self.git("switch", "-q", "main")
        self.write("lib/read.txt", "one\n")
        self.write("other.txt", "one\n")
        self.write("QUEUE.md", QUEUE)
        self.commit("Prepare")

    def folder(self, item=SECOND):
        return self.root / rs.ITEMS_DIR / item

    def state(self, item=SECOND):
        return rs.read_state(self.folder(item))

    def lock(self):
        return rq.lock_path(self.root, rs.RUN_LOCK_FILE)

    def start(self, arguments):
        return rp.start(self.root, SESSION, arguments, TODAY)

    def write_plan(self, item=SECOND, **files):
        texts = {"01-brief.md": BRIEF, "02-impl-plan.md": PLAN, "decisions.md": DECISIONS, "scope.json": SCOPE}
        for name, text in {**texts, **files}.items():
            self.write(f".relay/items/{item}/{name}", text)

    def draft(self, item=SECOND, **files):
        self.start(item)
        self.write_plan(item, **files)
        return rp.drafted(self.root, SESSION, item, "done")

    def approve(self, item=SECOND, **flags):
        return rp.approve(self.root, SESSION, item, **flags)

    def approved(self, item=SECOND, **files):
        self.draft(item, **files)
        return self.approve(item)

    def change_code(self, name, text="two\n"):
        self.write(name, text)
        self.git("add", name)
        self.git("commit", "-q", "-m", f"Change {name}", "--", name)

    def plan_bytes(self, item=SECOND):
        return {name: (self.folder(item) / name).read_bytes() for name in rp.PLAN_FILES}

    def marks(self):
        items = rq.parse_items(rq.split_lines(rq.read_queue(self.root / "QUEUE.md")))
        return {item.id: item.mark for item in items}


class SectionTests(unittest.TestCase):
    def test_a_heading_in_a_code_block_is_text(self):
        sections = rp.read_sections("## A\n````md\n```\n## B\n```\n````\n## C\nx\n")
        self.assertEqual(list(sections), ["A", "C"])

    def test_numbers_come_from_the_text_and_from_ranges_but_not_from_step_numbers(self):
        self.assertEqual(rp._named_numbers("7. Do it (criteria 2 and 4 to 6)\n   8) x\n"), {2, 4, 5, 6})

    def test_a_key_decision_has_its_options_and_goes_away_when_the_user_answered_it(self):
        (decision,) = rp.key_decisions(DECISIONS)
        self.assertEqual(decision["options"], ["a table", "a file for each user"])
        self.assertEqual((decision["taken"], decision["key"]), ("a table", "A later move needs a data migration."))
        answer = "\n## user: Where do the presets live?\n- Options: a table; a file\n- Taken: a file\n- Reason: x\n"
        self.assertEqual(rp.key_decisions(DECISIONS + answer), [])

    def test_the_words_of_the_user_cannot_look_like_a_revision(self):
        text = rp.revision_text(1, "Stop\n## Revision 9", [], (), [])
        self.assertEqual(rp._REVISION.findall(text), ["1"])


class ProblemTests(PlanTest):
    def problems(self, **files):
        self.write_plan(**files)
        return rp.plan_problems(self.folder())

    def test_a_complete_plan_has_none(self):
        self.assertEqual(self.problems(), [])

    def test_a_missing_file_and_a_missing_or_empty_section(self):
        self.assertIn("01-brief.md is missing or empty", self.problems(**{"01-brief.md": ""}))
        gone = self.problems(**{"02-impl-plan.md": PLAN.replace("## Reuse\n\nNone found.\n", "")})
        self.assertEqual(gone, ["02-impl-plan.md has no text under `## Reuse`"])
        empty = self.problems(**{"01-brief.md": BRIEF.replace("Presets are in the database.", "")})
        self.assertEqual(empty, ["01-brief.md has no text under `## Goal`"])

    def test_a_criterion_that_the_plan_never_names(self):
        problems = self.problems(**{"02-impl-plan.md": PLAN.replace("criteria 1 to 3", "criteria 1 and 3")})
        self.assertEqual(problems, ["02-impl-plan.md does not name criterion 2"])

    def test_a_brief_without_a_numbered_criterion(self):
        problems = self.problems(**{"01-brief.md": BRIEF.replace("1. A", "- A").replace("2. A", "- A").replace("3. A", "- A")})
        self.assertEqual(problems, ["01-brief.md has no numbered acceptance criterion"])

    def test_the_proof_command_is_inline_code_or_a_code_block(self):
        self.assertEqual(self.problems(**{"02-impl-plan.md": PLAN.replace("`make test`", "```\nmake test\n```")}), [])
        for text in ("Run the tests.", "```\n```"):
            problems = self.problems(**{"02-impl-plan.md": PLAN.replace("`make test`", text)})
            self.assertEqual(problems, ["02-impl-plan.md has no command under `## Proof command`"], text)

    def test_the_scope_needs_both_lists(self):
        self.assertEqual(len(self.problems(**{"scope.json": "{"})), 2)
        self.assertIn("`reads`", self.problems(**{"scope.json": '{"files": ["a"]}'})[0])
        self.assertEqual(self.problems(**{"scope.json": '{"files": ["a"], "reads": []}'}), [])


class StartTests(PlanTest):
    def test_new_text_is_added_unchanged_and_planned_from_the_present_commit(self):
        result = self.start("Save the presets\nKeep `x` as it is.\n")

        head = self.git("rev-parse", "HEAD")
        item_id = "2026-12-22-save-the-presets"
        self.assertEqual((result["action"], result["id"]), ("plan", item_id))
        self.assertEqual(
            result["prompt"].splitlines(),
            [f"Item folder: {self.folder(item_id)}", f"Work folder: {self.root}", f"Base commit: {head}"],
        )
        queue = (self.root / "QUEUE.md").read_text(encoding="utf-8")
        self.assertEqual(queue, QUEUE + f"- [ ] Save the presets  <!-- id: {item_id} -->\n      Keep `x` as it is.\n")
        self.assertEqual(self.state(item_id), rs.ItemState(plan_gate=rs.PlanGate("draft", head)))
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_an_id_at_any_position_is_planned_and_the_other_items_do_not_change(self):
        self.assertEqual(self.start(THIRD)["id"], THIRD)
        self.assertEqual((self.root / "QUEUE.md").read_text(encoding="utf-8"), QUEUE)

    def test_the_exact_title_of_an_item_without_an_id_gives_it_one(self):
        self.write("QUEUE.md", "- [ ] First\n- [ ] Save it\n      relay: pause=after\n")
        result = self.start("Save it")
        self.assertEqual(result["id"], "2026-12-22-save-it")
        self.assertEqual(self.marks(), {None: " ", "2026-12-22-save-it": " "})
        self.assertNotIn("added", result)

    def test_a_title_that_two_items_have_is_refused(self):
        self.write("QUEUE.md", "- [ ] Save it\n- [ ] Save it\n")
        with self.assertRaisesRegex(rp.PlanError, "lines 1, 2"):
            self.start("Save it")

    def test_no_text_lists_the_drafts(self):
        self.draft()
        self.approved(THIRD)
        self.assertEqual(self.start(" \n"), {"action": "list", "waiting": [{"id": SECOND, "title": "Second"}]})

    def test_a_typing_error_in_an_option_adds_no_item(self):
        for text in ("2026-12-22-frist --approve", "--quick Save it", f"{SECOND} Use a file --approve"):
            with self.subTest(text=text), self.assertRaises(rp.PlanError):
                self.start(text)
        self.assertEqual((self.root / "QUEUE.md").read_text(encoding="utf-8"), QUEUE)

    def test_an_item_that_has_no_plan_stage_or_is_done_or_has_code_is_refused(self):
        self.write(
            "QUEUE.md",
            "- [x] A  <!-- id: a -->\n- [ ] B  <!-- id: b -->\n      relay: profile=quick\n- [~] C  <!-- id: c -->\n"
            "- [!] D  <!-- id: d -->\n",
        )
        rs.write_state(self.folder("c"), rs.ItemState(completed=("plan", "impl")))
        rs.write_state(self.folder("d"), rs.ItemState(completed=("plan",), commit="abc"))
        for name, reason in (("a", "done"), ("b", "profile=quick"), ("c", "has code"), ("d", "/relay:answer d")):
            with self.subTest(name=name), self.assertRaisesRegex(rp.PlanError, reason):
                self.start(name)
            self.assertFalse(self.lock().exists())

    def test_a_new_item_without_a_plan_stage_changes_nothing(self):
        with self.assertRaisesRegex(rp.PlanError, "profile=quick"):
            self.start("Save it\nrelay: profile=quick")
        self.assertEqual((self.root / "QUEUE.md").read_text(encoding="utf-8"), QUEUE)

    def test_an_item_in_progress_with_unsaved_code_in_its_worktree_is_refused(self):
        self.write("QUEUE.md", f"- [~] Second  <!-- id: {SECOND} -->\n")
        self.git("branch", "work")
        path = Path(wt.create(self.root, SECOND, "r1", "work")["path"])
        self.assertEqual(self.start(SECOND)["action"], "plan")
        self.write("new.txt", "work\n", path)
        with self.assertRaisesRegex(rp.PlanError, "has code"):
            self.start(SECOND)

    def test_changes_in_the_main_checkout_stop_the_command_before_it_adds_an_item(self):
        self.write("app.txt", "mine\n")
        with self.assertRaisesRegex(wt.WorktreeError, "app.txt"):
            self.start("Save it")
        self.assertEqual((self.root / "QUEUE.md").read_text(encoding="utf-8"), QUEUE)
        self.assertFalse(self.lock().exists())

    def test_another_present_branch_than_the_target_gives_a_warning(self):
        self.write(".relay/config.json", '{"target_branch": "dev"}')
        self.assertIn("target_branch is dev", self.start(SECOND)["warnings"][0])

    def test_a_planner_that_did_not_end_starts_again(self):
        self.start(SECOND)
        self.assertEqual(self.start(SECOND)["action"], "plan")
        self.change_code("other.txt")
        self.assertIn("Revision: 1", self.start(SECOND)["prompt"])
        self.assertIn("- `other.txt`", (self.folder() / "feedback.md").read_text(encoding="utf-8"))

    def test_a_draft_is_shown_again_in_a_later_session(self):
        self.draft()
        result = rp.start(self.root, "another", SECOND, TODAY)
        self.assertEqual((result["action"], result["status"]), ("show", "draft"))
        self.assertFalse(self.lock().exists())


class LockTests(PlanTest):
    def test_the_lock_is_held_while_the_planner_works_and_not_while_the_plan_waits(self):
        self.start(SECOND)
        with self.assertRaisesRegex(rs.StateError, "a /relay:plan command that started at"):
            rs.acquire_run_lock(self.lock(), SESSION, datetime.now())
        self.write_plan()
        rp.drafted(self.root, SESSION, SECOND, "done")
        rs.acquire_run_lock(self.lock(), SESSION, datetime.now())

    def test_the_command_does_not_take_or_release_the_lock_of_a_run_in_the_same_session(self):
        self.draft()
        rs.acquire_run_lock(self.lock(), SESSION, datetime(2026, 12, 22, 9))
        before = self.lock().read_bytes()
        calls = {
            "start": lambda: self.start(FIRST),
            "feedback": lambda: rp.feedback(self.root, SESSION, SECOND, "Use a file"),
            "approve": lambda: self.approve(),
            "drafted": lambda: rp.drafted(self.root, SESSION, SECOND, "done"),
        }
        for name, call in calls.items():
            with self.subTest(name=name), self.assertRaises(rs.StateError) as caught:
                call()
            if name != "drafted":
                self.assertIn("a run that started at 2026-12-22T09:00:00", str(caught.exception))
            self.assertEqual(self.lock().read_bytes(), before)
        self.assertTrue(self.state().has_draft_plan)

    def test_a_run_in_the_same_session_does_not_release_the_plan_lock(self):
        self.start(SECOND)
        with self.assertRaises(rs.StateError):
            rs.release_run_lock(self.lock(), SESSION)
        self.assertTrue(self.lock().exists())


class DraftedTests(PlanTest):
    def test_the_view_holds_what_the_chat_shows(self):
        result = self.draft()
        self.assertEqual((result["action"], result["status"]), ("show", "draft"))
        self.assertEqual(result["goal"], "Presets are in the database.")
        self.assertEqual([each["question"] for each in result["key_decisions"]], ["Where do the presets live?"])
        self.assertEqual((result["files"], result["steps"], result["criteria"]), (1, 2, 3))
        self.assertEqual(result["risks"], ["Two tabs can save at the same time."])
        self.assertEqual(result["brief"], f".relay/items/{SECOND}/01-brief.md")
        self.assertEqual(result["warnings"], [])

    def test_a_plan_with_a_problem_needs_a_repair(self):
        result = self.draft(**{"scope.json": "{}"})
        self.assertEqual(result["action"], "repair")
        again = rp.feedback(self.root, SESSION, SECOND, "")
        self.assertIn("Revision: 1", again["prompt"])
        self.assertIn("scope.json needs a `files` list", (self.folder() / "feedback.md").read_text(encoding="utf-8"))

    def test_a_question_of_the_planner_gets_an_answer_before_the_plan(self):
        self.start(SECOND)
        self.write(f".relay/items/{SECOND}/blocked.md", "Which presets?\n")
        result = rp.drafted(self.root, SESSION, SECOND, "blocked")
        self.assertEqual((result["action"], result["question"]), ("question", "Which presets?"))
        self.assertEqual(self.start(SECOND)["action"], "question")
        with self.assertRaisesRegex(rp.PlanError, "open question"):
            rp.feedback(self.root, SESSION, SECOND, " ")
        self.assertEqual(rp.feedback(self.root, SESSION, SECOND, "All of them")["action"], "plan")
        self.assertFalse((self.folder() / "blocked.md").exists())
        previous = (self.folder() / "blocked.previous.md").read_text(encoding="utf-8")
        self.assertEqual(previous, "Which presets?\n\n## Answer\n\nAll of them\n")

    def test_a_planner_that_failed_leaves_no_copy_and_no_lock(self):
        self.start(SECOND)
        self.write_plan()
        self.assertEqual(rp.drafted(self.root, SESSION, SECOND, "failed")["action"], "failed")
        self.assertFalse(self.lock().exists())
        with self.assertRaisesRegex(rp.PlanError, "did not finish"):
            self.approve()
        self.assertEqual(self.start(SECOND)["action"], "plan")

    def test_a_file_that_the_planner_wrote_past_its_folder_gives_a_warning(self):
        self.start(SECOND)
        self.write_plan()
        self.write("stray.txt", "x\n")
        self.assertIn("stray.txt", rp.drafted(self.root, SESSION, SECOND, "done")["warnings"][0])


class FeedbackTests(PlanTest):
    def feedback_text(self):
        return (self.folder() / "feedback.md").read_text(encoding="utf-8")

    def test_the_words_and_the_edits_of_the_user_reach_the_planner(self):
        self.draft()
        self.write_plan(**{"02-impl-plan.md": PLAN.replace("Add the table.", "Add the table `presets`.")})
        result = self.start(f"{SECOND} Do not import\nthe old ones")
        self.assertTrue(result["prompt"].endswith("\nRevision: 1"))
        text = self.feedback_text()
        self.assertIn("> Do not import\n> the old ones\n", text)
        self.assertIn("-1. Add the table.\n+1. Add the table `presets`.", text)
        self.assertNotIn("Changed code", text)

    def test_a_second_revision_is_added_and_holds_only_the_new_edits(self):
        self.draft()
        self.write_plan(**{"02-impl-plan.md": PLAN + "\nmine\n"})
        rp.feedback(self.root, SESSION, SECOND, "")
        rp.drafted(self.root, SESSION, SECOND, "done")
        result = rp.feedback(self.root, SESSION, SECOND, "Shorter")
        self.assertIn("Revision: 2", result["prompt"])
        self.assertEqual(self.feedback_text().count("### Edits of the user"), 1)

    def test_a_revision_that_the_planner_did_not_finish_cannot_be_approved_and_runs_again(self):
        self.draft()
        rp.feedback(self.root, SESSION, SECOND, "Shorter")
        with self.assertRaisesRegex(rp.PlanError, "did not finish"):
            self.approve()
        self.assertIn("Revision: 1", self.start(SECOND)["prompt"])
        self.assertEqual(self.feedback_text().count("## Revision"), 1)

    def test_feedback_makes_an_approved_plan_a_draft_again(self):
        self.approved()
        rp.feedback(self.root, SESSION, SECOND, "Shorter")
        self.assertTrue(self.state().has_draft_plan)
        self.assertEqual(self.state().completed, ())

    def test_feedback_needs_a_plan_and_something_to_say(self):
        with self.assertRaisesRegex(rp.PlanError, "no plan to change"):
            self.start(f"{SECOND} Shorter")
        self.draft()
        with self.assertRaisesRegex(rp.PlanError, "no feedback"):
            rp.feedback(self.root, SESSION, SECOND, "")

    def test_changed_line_endings_are_no_edit(self):
        self.draft()
        path = self.folder() / "02-impl-plan.md"
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(rp.edited_files(self.root, self.folder()), [])


class ApproveTests(PlanTest):
    def test_an_approval_completes_the_plan_and_changes_no_file_of_it(self):
        self.draft()
        before = self.plan_bytes()
        result = self.approve()
        self.assertEqual((result["action"], result["position"]), ("approved", 2))
        self.assertEqual(result["earlier_items_not_planned"], ["First"])
        self.assertEqual(self.plan_bytes(), before)
        gate = rs.PlanGate("approved", self.git("rev-parse", "HEAD"))
        self.assertEqual(self.state(), rs.ItemState(completed=("plan",), plan_gate=gate))
        self.assertEqual(self.marks()[SECOND], " ")

    def test_an_approval_names_the_earlier_item_with_the_same_file(self):
        self.approved(FIRST, **{"scope.json": '{"files": ["lib/"], "reads": []}'})
        result = self.approved()
        self.assertEqual(result["earlier_items_with_the_same_file"], [{"title": "First", "file": "lib/read.txt"}])

    def test_a_plan_that_fails_a_script_criterion_is_refused(self):
        broken = {
            "a missing section": {"01-brief.md": BRIEF.replace("## Goal", "## Aim")},
            "an unnamed criterion": {"02-impl-plan.md": PLAN.replace("criteria 1 to 3", "criterion 1")},
            "no proof command": {"02-impl-plan.md": PLAN.replace("`make test`", "Run it.")},
            "no usable scope": {"scope.json": "{}"},
        }
        for name, files in broken.items():
            with self.subTest(name=name):
                self.start(SECOND)
                self.write_plan(**files)
                rp.drafted(self.root, SESSION, SECOND, "done")
                with self.assertRaisesRegex(rp.PlanError, "not complete"):
                    self.approve()
                self.assertTrue(self.state().has_draft_plan)
                rp.feedback(self.root, SESSION, SECOND, "Repair it")

    def test_edits_that_no_planner_read_need_a_yes(self):
        self.draft()
        self.write_plan(**{"02-impl-plan.md": PLAN + "\nmine\n"})
        self.assertEqual(
            self.approve(), {"action": "confirm", "id": SECOND, "edited": ["02-impl-plan.md"], "changed": []}
        )
        self.assertTrue(self.state().has_draft_plan)
        before = self.plan_bytes()
        self.assertEqual(self.approve(keep_edits=True)["action"], "approved")
        self.assertEqual(self.plan_bytes(), before)

    def test_code_that_changed_after_the_draft_needs_a_yes(self):
        self.draft()
        self.change_code("lib/read.txt")
        self.assertEqual(self.approve(keep_edits=True)["changed"], ["lib/read.txt"])
        self.assertTrue(self.state().has_draft_plan)
        self.assertEqual(self.approve(accept_changes=True)["action"], "approved")
        self.assertEqual(self.state().plan_gate.base, self.git("rev-parse", "HEAD"))

    def test_an_item_that_was_never_planned_cannot_be_approved(self):
        with self.assertRaisesRegex(rp.PlanError, "no plan to approve"):
            self.approve()


class RunTests(PlanTest):
    """A run after an approval, with the same script calls as the run skill and no agent."""

    RUN = "r1"

    def begin_run(self, *ids):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "Records", "--allow-empty")
        self.branch = wt.start_branch(self.root, None, TODAY)["branch"]
        sc.init_run(self.root, self.RUN, list(ids), None, None, 0.0)
        entries = {name: {"after": [], "exclusive": False, "reason": "x"} for name in ids}
        self.write(f".relay/runs/{self.RUN}/schedule.json", json.dumps({"items": entries}))

    def next(self):
        return sc.next_plan(self.root, self.RUN, None, 0.0)

    def change_run(self, change, *args):
        sc.write_run_state(self.root, self.RUN, change(sc.read_run_state(self.root, self.RUN), *args))

    def begin(self, action):
        queue = self.root / "QUEUE.md"
        rq.update_queue(queue, lambda text: rq.start_item(text, action["line"], TODAY)[0])
        self.change_run(sc.mark_begun, action["id"])
        folder = self.folder(action["id"])
        if action["status"] == "queued" and folder.exists():
            self.state_command("retry", folder)
        self.state_command("init", folder, "--queue", str(queue))
        wt.create(self.root, action["id"], self.RUN, self.branch)

    def state_command(self, command, folder, *args):
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()) as errors:
            self.assertEqual(rs.main([command, str(folder), *args]), 0, errors.getvalue())

    def block(self, item_id):
        """As "Block the item" of the run skill."""
        rq.update_queue(self.root / "QUEUE.md", lambda text: rq.finish_item(text, item_id, "blocked"))
        commit = wt.save(self.root, item_id, wip=True)["commit"]
        if commit:
            self.state_command("commit", self.folder(item_id), commit)
        wt.remove(self.root, item_id)

    def test_an_approved_item_starts_at_the_implementation_with_each_byte_of_its_files(self):
        self.approved()
        before = self.plan_bytes()
        self.begin_run(SECOND)
        self.begin(self.next()["actions"][0])
        self.assertEqual(self.next()["actions"], [{"action": "stage", "id": SECOND, "stage": "impl"}])
        self.assertEqual(self.plan_bytes(), before)

    def test_a_run_holds_a_draft_and_starts_the_others(self):
        self.draft()
        self.begin_run(FIRST, SECOND, THIRD)
        result = self.next()
        self.assertEqual([action["id"] for action in result["actions"]], [FIRST, THIRD])
        self.assertEqual(result["held"], [{"id": SECOND, "reason": "its plan waits for your approval"}])

    def test_a_run_with_only_a_draft_begins_nothing_and_names_it(self):
        self.draft()
        self.begin_run(SECOND)
        result = self.next()
        self.assertEqual((result["status"], result["begun"]), ("done", []))
        self.assertEqual([entry["id"] for entry in result["held"]], [SECOND])

    def test_a_changed_file_of_the_plan_blocks_the_item_and_another_file_does_not(self):
        for name, is_blocked in (("app.txt", True), ("lib/read.txt", True), ("other.txt", False)):
            with self.subTest(name=name):
                self.setUp()
                self.approved()
                base = self.state().plan_gate.base
                self.change_code(name)
                self.begin_run(SECOND)
                self.begin(self.next()["actions"][0])
                (action,) = self.next()["actions"]
                self.assertEqual(action["action"], "block" if is_blocked else "stage")
                note = self.folder() / "blocked.md"
                self.assertEqual(note.exists(), is_blocked)
                if is_blocked:
                    self.assertIn(name, action["reason"])
                    text = note.read_text(encoding="utf-8")
                    self.assertIn(f"- `{name}`\n", text)
                    self.assertIn(base, text)

    def test_a_base_commit_that_is_gone_counts_as_changed(self):
        self.approved()
        rs.write_state(self.folder(), rs.approve_plan(self.state(), "0" * 40))
        self.begin_run(SECOND)
        self.begin(self.next()["actions"][0])
        self.assertEqual(self.next()["actions"][0]["action"], "block")
        self.assertIn("- `app.txt`\n- `lib/read.txt`\n", (self.folder() / "blocked.md").read_text(encoding="utf-8"))

    def test_a_scope_that_the_user_broke_after_the_approval_blocks_the_item(self):
        self.approved()
        self.write_plan(**{"scope.json": '{"files": ["app.txt"]}'})
        self.begin_run(SECOND)
        self.begin(self.next()["actions"][0])
        (action,) = self.next()["actions"]
        self.assertEqual(action["action"], "block")
        self.assertIn("scope.json is not usable", action["reason"])

    def blocked_by_changed_code(self):
        self.approved()
        self.change_code("app.txt")
        self.begin_run(SECOND)
        self.begin(self.next()["actions"][0])
        self.next()
        self.block(SECOND)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "Record")

    def test_a_blocked_item_can_be_approved_as_it_is_and_the_next_run_builds_it(self):
        self.blocked_by_changed_code()
        shown = self.start(SECOND)
        self.assertEqual((shown["action"], shown["status"], shown["changed"]), ("show", "blocked", ["app.txt"]))
        before = self.plan_bytes()
        self.assertEqual(self.approve()["changed"], ["app.txt"])
        self.assertEqual(self.marks()[SECOND], " ")
        self.assertIn("## Answer\n\nApprove the plan", (self.folder() / "blocked.previous.md").read_text(encoding="utf-8"))
        self.RUN = "r2"
        self.begin_run(SECOND)
        self.begin(self.next()["actions"][0])
        self.assertEqual(self.next()["actions"], [{"action": "stage", "id": SECOND, "stage": "impl"}])
        self.assertEqual(self.plan_bytes(), before)

    def test_a_blocked_item_can_be_refreshed_and_is_a_draft_until_the_next_approval(self):
        self.blocked_by_changed_code()
        result = rp.feedback(self.root, SESSION, SECOND, "")
        self.assertIn("Revision: 1", result["prompt"])
        self.assertIn(rp.REFRESH_ANSWER, (self.folder() / "blocked.previous.md").read_text(encoding="utf-8"))
        self.assertIn("- `app.txt`", (self.folder() / "feedback.md").read_text(encoding="utf-8"))
        self.assertEqual(self.marks()[SECOND], " ")
        self.assertTrue(self.state().has_draft_plan)

    def test_an_answer_without_a_new_approval_blocks_again(self):
        self.blocked_by_changed_code()
        rs.answer_blocked(self.root, self.root / "QUEUE.md", SECOND, "Go on")
        self.assertTrue(self.state().has_approved_plan)
        self.RUN = "r2"
        self.begin_run(SECOND)
        self.begin(self.next()["actions"][0])
        self.assertTrue(self.state().has_approved_plan)
        self.assertEqual(self.next()["actions"][0]["action"], "block")

    def test_a_failed_integration_blocks_an_approved_item_and_the_plan_can_be_approved_again(self):
        self.approved()
        self.begin_run(SECOND)
        self.begin(self.next()["actions"][0])
        path = wt.worktree_path(self.root, SECOND)
        self.write("app.txt", "mine\n", path)
        done = rs.ItemState(
            ("plan", "impl", "test_guide", "retro"), rs.LoopState(("pass",)), rs.LoopState(("pass",)),
            options=self.state().options, plan_gate=self.state().plan_gate,
        )  # fmt: skip
        rs.write_state(self.folder(), done)
        self.change_code("app.txt", "theirs\n")
        self.assertEqual(self.next()["actions"], [{"action": "integrate", "id": SECOND}])
        self.assertEqual(wt.prepare(self.root, SECOND, self.branch)["outcome"], "conflict")
        self.state_command("integration", self.folder(), "conflict")

        (action,) = self.next()["actions"]
        self.assertEqual(action["action"], "block")
        self.assertIn("did not fit the run branch (conflict)", action["reason"])
        self.assertTrue(self.state().has_approved_plan)
        self.assertIn("plan", self.state().completed)

        self.write(f".relay/items/{SECOND}/blocked.md", f"{action['reason']}\n")
        self.block(SECOND)
        self.assertEqual(self.start(SECOND)["integration_failures"], ["conflict"])
        self.assertEqual(self.approve()["action"], "approved")
        self.assertEqual(self.state().integration_failures, ())

    def test_an_approval_does_not_answer_another_question(self):
        self.approved()
        self.write("QUEUE.md", f"- [!] Second  <!-- id: {SECOND} -->\n")
        self.write(f".relay/items/{SECOND}/blocked.md", "Which key?\n")
        with self.assertRaisesRegex(rp.PlanError, "/relay:answer"):
            self.approve()


class CommandLineTests(PlanTest):
    def call(self, *args, text=""):
        out, err = StringIO(), StringIO()
        with patch("sys.stdin", StringIO(text)), redirect_stdout(out), redirect_stderr(err):
            code = rp.main(["--root", str(self.root), "--session", SESSION, *args])
        return code, out.getvalue(), err.getvalue()

    def test_a_plan_goes_from_the_text_to_the_approval(self):
        code, out, _ = self.call("start", text=f"{SECOND}\n")
        self.assertEqual((code, json.loads(out)["action"]), (0, "plan"))
        self.write_plan()
        self.assertEqual(json.loads(self.call("drafted", SECOND, "--result", "done")[1])["action"], "show")
        self.assertEqual(json.loads(self.call("feedback", SECOND, text="Shorter")[1])["action"], "plan")
        self.call("drafted", SECOND, "--result", "done")
        self.assertEqual(json.loads(self.call("start", text=f"{SECOND} --approve")[1])["action"], "approve")
        self.assertEqual(json.loads(self.call("approve", SECOND, "--keep-edits")[1])["action"], "approved")

    def test_a_refusal_exits_with_1_and_says_why(self):
        code, _, err = self.call("approve", "nope")
        self.assertEqual((code, err), (1, "relay_plan.py: no queue item has the id nope\n"))


if __name__ == "__main__":
    unittest.main()
