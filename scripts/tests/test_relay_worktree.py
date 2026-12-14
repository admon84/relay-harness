import os
import subprocess
import sys
import tempfile
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import date, datetime
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_options as ro  # noqa: E402
import relay_queue as rq  # noqa: E402
import relay_state as rs  # noqa: E402
import relay_worktree as wt  # noqa: E402

RUN_BRANCH = "relay/run-2026-12-08-1"
RUN_ID = "2026-12-08-1"
ITEM = "2026-12-08-add-a"
OTHER = "2026-12-08-add-b"
BRANCH = f"relay/item-{RUN_ID}/{ITEM}"


class RepositoryTest(unittest.TestCase):
    """A real repository on a run branch, isolated from the git settings of the user."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "repo"
        self.root.mkdir()
        environment = patch.dict(
            os.environ,
            {
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            },
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.git("init", "-q", "-b", "main")
        self.write("app.txt", "one\n")
        self.write("QUEUE.md", f"- [~] A  <!-- id: {ITEM} -->\n- [~] B  <!-- id: {OTHER} -->\n")
        self.write(".gitignore", ".env\nnode_modules/\n")
        self.commit("Start")
        self.git("switch", "-q", "-c", RUN_BRANCH)

    def git(self, *args, cwd=None):
        result = subprocess.run(
            ["git", *args], cwd=cwd or self.root, check=True, capture_output=True, text=True, encoding="utf-8"
        )
        return result.stdout.strip()

    def write(self, name, text, root=None):
        path = (root or self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def commit(self, message, cwd=None):
        self.git("add", "-A", cwd=cwd)
        self.git("commit", "-q", "-m", message, cwd=cwd)

    def start_item(self, item=ITEM):
        self.write(f".relay/items/{item}/00-request.md", f"# Item {item}\n")
        self.write(f".relay/items/{item}/commit-message.txt", f"Item {item}\n")
        return Path(wt.create(self.root, item, RUN_ID, RUN_BRANCH)["path"])

    def land(self, item=ITEM):
        wt.prepare(self.root, item, RUN_BRANCH)
        return wt.land(self.root, item, RUN_BRANCH)

    def changed_in_head(self):
        return set(self.git("show", "--name-only", "--format=", "HEAD").splitlines())


class CreateTests(RepositoryTest):
    def test_makes_a_branch_from_the_run_branch_and_hides_the_folder_from_git(self):
        path = self.start_item()
        self.assertEqual(self.git("branch", "--show-current", cwd=path), BRANCH)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=path), self.git("rev-parse", RUN_BRANCH))
        self.assertEqual(self.git("status", "--porcelain", "--", ".claude"), "")

    def test_a_second_call_returns_the_same_worktree_with_its_work(self):
        path = self.start_item()
        self.write("new.txt", "work\n", path)
        self.assertEqual(self.start_item(), path)
        self.assertTrue((path / "new.txt").exists())

    def test_copies_only_files_that_are_named_and_ignored(self):
        self.write(".env", "KEY=1\n")
        self.write("node_modules/x.js", "x\n")
        self.write("notes.txt", "not ignored\n")
        self.write(".worktreeinclude", ".env\nnotes.txt\n")
        path = self.start_item()
        self.assertEqual((path / ".env").read_text(encoding="utf-8"), "KEY=1\n")
        self.assertFalse((path / "node_modules").exists())
        self.assertFalse((path / "notes.txt").exists())

    def test_a_failed_setup_command_runs_again_on_the_next_call(self):
        self.write(".relay/config.json", '{"setup_command": "echo broken >&2; exit 3"}')
        with self.assertRaisesRegex(wt.WorktreeError, "broken"):
            self.start_item()
        self.write(".relay/config.json", '{"setup_command": "echo ok >> setup.log"}')
        path = self.start_item()
        self.start_item()
        self.assertEqual((path / "setup.log").read_text(encoding="utf-8"), "ok\n")

    def test_an_untouched_worktree_follows_the_run_branch(self):
        path = self.start_item()
        self.write("app.txt", "later\n")
        self.commit("Land another item")
        self.start_item()
        self.assertEqual((path / "app.txt").read_text(encoding="utf-8"), "later\n")

    def test_a_worktree_with_work_stays_on_its_base(self):
        path = self.start_item()
        self.write("new.txt", "work\n", path)
        base = self.git("rev-parse", "HEAD")
        self.write("app.txt", "later\n")
        self.commit("Land another item")
        self.assertEqual(wt.create(self.root, ITEM, RUN_ID, RUN_BRANCH)["base"], base)
        self.assertEqual((path / "app.txt").read_text(encoding="utf-8"), "one\n")

    def test_a_built_item_without_its_worktree_is_lost(self):
        state = wt.rs.ItemState(completed=("plan", "impl"))
        wt.rs.write_state(self.root / wt.rs.ITEMS_DIR / ITEM, state)
        self.assertEqual(wt.create(self.root, ITEM, RUN_ID, RUN_BRANCH), {"outcome": "lost"})
        self.assertFalse(wt.worktree_path(self.root, ITEM).exists())

    def test_refuses_main_as_the_run_branch(self):
        with self.assertRaisesRegex(wt.WorktreeError, "never commits to main"):
            wt.create(self.root, ITEM, RUN_ID, "main")


class IntegrationTests(RepositoryTest):
    def test_an_item_arrives_as_one_commit_with_its_records(self):
        path = self.start_item()
        self.write("new.txt", "work\n", path)
        self.write(f".relay/items/{ITEM}/commit-message.txt", "Add the new file\n")
        self.write(".relay/lessons.md", "- lesson\n")
        self.write(f".relay/items/{OTHER}/00-request.md", "# Another active item\n")

        self.assertEqual(wt.prepare(self.root, ITEM, RUN_BRANCH), {"outcome": "ready", "needs_check": False})
        commit = wt.land(self.root, ITEM, RUN_BRANCH)["commit"]

        self.assertEqual(commit, self.git("rev-parse", "--short", "HEAD"))
        self.assertEqual(self.git("log", "-1", "--format=%s"), "Add the new file")
        self.assertEqual(
            self.changed_in_head(),
            {
                "new.txt",
                "QUEUE.md",
                ".relay/lessons.md",
                f".relay/items/{ITEM}/00-request.md",
                f".relay/items/{ITEM}/commit-message.txt",
            },
        )
        self.assertEqual(self.git("rev-list", "--count", f"main..{RUN_BRANCH}"), "1")
        self.assertIn(f"- [x] A  <!-- id: {ITEM} -->", self.git("show", "HEAD:QUEUE.md"))

    def test_a_later_item_needs_a_check_and_keeps_that_need_when_prepared_twice(self):
        first, second = self.start_item(), self.start_item(OTHER)
        self.write("a.txt", "a\n", first)
        self.write("b.txt", "b\n", second)
        self.land()
        for _ in range(2):
            self.assertEqual(wt.prepare(self.root, OTHER, RUN_BRANCH), {"outcome": "ready", "needs_check": True})
        wt.land(self.root, OTHER, RUN_BRANCH)
        self.assertTrue((self.root / "a.txt").exists())
        self.assertTrue((self.root / "b.txt").exists())

    def test_a_conflict_is_undone_and_nothing_reaches_the_run_branch(self):
        first, second = self.start_item(), self.start_item(OTHER)
        self.write("app.txt", "first\n", first)
        self.write("app.txt", "second\n", second)
        self.land()
        tip = self.git("rev-parse", "HEAD")

        result = wt.prepare(self.root, OTHER, RUN_BRANCH)

        self.assertEqual(result, {"outcome": "conflict", "files": ["app.txt"]})
        self.assertEqual(self.git("rev-parse", "HEAD"), tip)
        self.assertEqual(self.git("status", "--porcelain", cwd=second), "")
        self.assertEqual((second / "app.txt").read_text(encoding="utf-8"), "second\n")
        note = (self.root / ".relay" / "items" / OTHER / "integration.md").read_text(encoding="utf-8")
        self.assertIn("- `app.txt`", note)

    def test_refuses_an_item_that_committed_a_change_to_the_queue(self):
        path = self.start_item()
        queue = (path / "QUEUE.md").read_text(encoding="utf-8")
        self.write("QUEUE.md", "# Changed\n", path)
        self.commit("Edit the queue", cwd=path)
        self.write("QUEUE.md", queue, path)
        self.assertEqual(wt.prepare(self.root, ITEM, RUN_BRANCH), {"outcome": "refused", "files": ["QUEUE.md"]})

    def test_land_refuses_if_the_run_branch_moved_after_prepare(self):
        first, second = self.start_item(), self.start_item(OTHER)
        self.write("a.txt", "a\n", first)
        self.write("b.txt", "b\n", second)
        wt.prepare(self.root, ITEM, RUN_BRANCH)
        self.land(OTHER)
        with self.assertRaisesRegex(wt.WorktreeError, "Prepare it again"):
            wt.land(self.root, ITEM, RUN_BRANCH)

    def test_land_refuses_an_item_that_was_not_prepared(self):
        path = self.start_item()
        self.write("app.txt", "two\n", path)
        with self.assertRaisesRegex(wt.WorktreeError, "not prepared"):
            wt.land(self.root, ITEM, RUN_BRANCH)
        self.assertIn(f"- [~] A  <!-- id: {ITEM} -->", (self.root / "QUEUE.md").read_text(encoding="utf-8"))

    def test_land_refuses_an_item_that_changed_after_prepare(self):
        path = self.start_item()
        self.write("app.txt", "two\n", path)
        wt.prepare(self.root, ITEM, RUN_BRANCH)
        self.write("app.txt", "three\n", path)
        self.git("commit", "-qam", "late change", cwd=path)
        with self.assertRaisesRegex(wt.WorktreeError, "Prepare it again"):
            wt.land(self.root, ITEM, RUN_BRANCH)

    def test_stops_if_the_main_checkout_has_code_changes(self):
        self.start_item()
        self.write("app.txt", "stray\n")
        with self.assertRaisesRegex(wt.WorktreeError, "app.txt"):
            wt.prepare(self.root, ITEM, RUN_BRANCH)
        self.assertEqual((self.root / "app.txt").read_text(encoding="utf-8"), "stray\n")

    def test_stops_if_the_main_checkout_is_on_another_branch(self):
        self.start_item()
        self.git("switch", "-q", "main")
        with self.assertRaisesRegex(wt.WorktreeError, "is on `main`"):
            wt.prepare(self.root, ITEM, RUN_BRANCH)

    def test_stops_if_the_main_checkout_has_staged_changes(self):
        self.start_item()
        self.write(".relay/other.md", "staged\n")
        self.git("add", ".relay/other.md")
        with self.assertRaisesRegex(wt.WorktreeError, "staged"):
            wt.prepare(self.root, ITEM, RUN_BRANCH)

    def test_a_refused_commit_leaves_the_main_checkout_as_it_was(self):
        path = self.start_item()
        self.write("app.txt", "two\n", path)
        self.write("new.txt", "work\n", path)
        self.write("QUEUE.md", (self.root / "QUEUE.md").read_text(encoding="utf-8") + "- [ ] Added by the user\n")
        queue = (self.root / "QUEUE.md").read_text(encoding="utf-8")
        wt.prepare(self.root, ITEM, RUN_BRANCH)
        hook = self.root / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho refused-by-hook >&2\nexit 1\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        status = self.git("status", "--porcelain", "--untracked-files=all", "--", ".", ":(exclude).relay")

        with self.assertRaisesRegex(wt.WorktreeError, "refused-by-hook"):
            wt.land(self.root, ITEM, RUN_BRANCH)

        self.assertEqual(
            self.git("status", "--porcelain", "--untracked-files=all", "--", ".", ":(exclude).relay"), status
        )
        self.assertEqual((self.root / "app.txt").read_text(encoding="utf-8"), "one\n")
        self.assertEqual((self.root / "QUEUE.md").read_text(encoding="utf-8"), queue)

    def test_a_move_of_records_alone_needs_no_check(self):
        self.write("b.txt", "b\n", self.start_item())
        self.write(".relay/runs/r/RUN-REPORT.md", "report\n")
        self.commit("Add run report")
        self.assertEqual(wt.prepare(self.root, ITEM, RUN_BRANCH), {"outcome": "ready", "needs_check": False})

    def test_an_item_without_changes_makes_no_commit(self):
        self.start_item()
        self.write(".gitignore", ".env\nnode_modules/\n.relay/\nQUEUE.md\n")
        self.git("rm", "-q", "--cached", "QUEUE.md")
        self.commit("Ignore Relay records")
        tip = self.git("rev-parse", "HEAD")
        self.assertEqual(self.land(), {"commit": None, "open": False})
        self.assertEqual(self.git("rev-parse", "HEAD"), tip)


class SaveAndRemoveTests(RepositoryTest):
    def test_save_commits_on_the_item_branch_only(self):
        path = self.start_item()
        self.write("new.txt", "partial\n", path)
        self.assertIsNotNone(wt.save(self.root, ITEM, wip=True)["commit"])
        self.assertEqual(self.git("log", "-1", "--format=%s", BRANCH), f"Item {ITEM} (work in progress)")
        self.assertEqual(self.git("rev-list", "--count", f"main..{RUN_BRANCH}"), "0")

    def test_remove_keeps_the_branch_and_a_new_try_gets_a_new_one(self):
        path = self.start_item()
        self.write("new.txt", "work\n", path)
        wt.save(self.root, ITEM)
        wt.remove(self.root, ITEM)
        self.assertFalse(path.exists())
        self.assertEqual(self.git("branch", "--show-current", cwd=self.start_item()), f"{BRANCH}-2")
        self.assertIn(BRANCH, self.git("branch", "--list", BRANCH))

    def test_remove_keeps_a_worktree_with_uncommitted_work(self):
        path = self.start_item()
        self.write("new.txt", "work\n", path)
        with self.assertRaises(wt.WorktreeError):
            wt.remove(self.root, ITEM)
        self.assertTrue((path / "new.txt").exists())


    @unittest.skipUnless(os.name == "nt", "only Windows refuses to delete an open file")
    def test_remove_names_the_folder_that_an_open_file_keeps(self):
        path = self.start_item()
        with open(path / "app.txt", encoding="utf-8"):
            with self.assertRaisesRegex(wt.WorktreeError, "files remain in"):
                wt.remove(self.root, ITEM)
        self.assertTrue(path.exists())


TODAY = date(2026, 12, 9)


class BranchTests(RepositoryTest):
    def current(self):
        return self.git("branch", "--show-current")

    def make_target(self, name="admon/dev"):
        self.git("branch", name, "main")

    def test_on_a_run_branch_without_a_target_it_stays_there(self):
        result = wt.start_branch(self.root, None, TODAY)
        self.assertEqual(result, {"branch": RUN_BRANCH, "run_id": RUN_ID, "target": False, "created": False})
        self.assertEqual(self.current(), RUN_BRANCH)

    def make_run_folder(self, run_id):
        (self.root / ".relay" / "runs" / run_id).mkdir(parents=True)

    def test_a_later_run_on_a_run_branch_gets_its_own_id(self):
        for expected in (RUN_ID, f"{RUN_ID}-2", f"{RUN_ID}-3"):
            result = wt.start_branch(self.root, None, TODAY)
            self.assertEqual((result["branch"], result["run_id"]), (RUN_BRANCH, expected))
            self.make_run_folder(expected)

    def test_a_new_run_branch_does_not_take_the_id_of_an_earlier_run(self):
        # The earlier run branch was merged and deleted, so only its run folder is left.
        self.git("switch", "-q", "main")
        self.make_run_folder("2026-12-09-1")

        result = wt.start_branch(self.root, None, TODAY)

        self.assertEqual((result["branch"], result["run_id"]), ("relay/run-2026-12-09-1", "2026-12-09-1-2"))

    def test_a_run_on_a_target_branch_does_not_take_the_id_of_an_earlier_run(self):
        self.make_target()
        self.make_run_folder("2026-12-09-2")

        self.assertEqual(wt.start_branch(self.root, "admon/dev", TODAY)["run_id"], "2026-12-09-2-2")

    def test_on_another_branch_without_a_target_it_makes_a_run_branch_and_counts_the_old_ones(self):
        self.git("switch", "-q", "main")
        first = wt.start_branch(self.root, None, TODAY)
        self.assertEqual((first["branch"], first["created"]), ("relay/run-2026-12-09-1", True))
        self.git("switch", "-q", "main")
        self.assertEqual(wt.start_branch(self.root, None, TODAY)["run_id"], "2026-12-09-2")

    def test_a_target_branch_takes_the_place_of_the_run_branch(self):
        self.make_target()
        result = wt.start_branch(self.root, "admon/dev", TODAY)
        self.assertEqual(result, {"branch": "admon/dev", "run_id": "2026-12-09-1", "target": True, "created": False})
        self.assertEqual(self.current(), "admon/dev")
        self.assertNotIn("relay/run-2026-12-09-1", self.git("branch", "--list"))

    def test_the_run_id_counts_the_runs_of_the_day_and_not_the_branches(self):
        self.make_target()
        (self.root / ".relay" / "runs" / "2026-12-09-1").mkdir(parents=True)
        (self.root / ".relay" / "runs" / "2026-12-08-4").mkdir(parents=True)
        self.assertEqual(wt.start_branch(self.root, "admon/dev", TODAY)["run_id"], "2026-12-09-2")

    def test_the_configuration_names_the_target_and_the_flag_replaces_it(self):
        self.make_target("admon/dev")
        self.make_target("admon/ui")
        self.write(".relay/config.json", '{"target_branch": "admon/dev"}')
        self.commit("Configure")
        self.assertEqual(wt.start_branch(self.root, None, TODAY)["branch"], "admon/dev")
        self.assertEqual(wt.start_branch(self.root, "admon/ui", TODAY)["branch"], "admon/ui")

    def test_a_protected_target_stops_the_run(self):
        for name in ("main", "master"):
            with self.assertRaisesRegex(wt.WorktreeError, "never commits"):
                wt.start_branch(self.root, name, TODAY)
        self.assertEqual(self.current(), RUN_BRANCH)

    def test_a_target_that_does_not_exist_is_not_created(self):
        with self.assertRaisesRegex(wt.WorktreeError, "does not exist"):
            wt.start_branch(self.root, "admon/typo", TODAY)
        self.assertNotIn("admon/typo", self.git("branch", "--list"))

    def test_a_target_that_another_worktree_holds_stops_the_run(self):
        self.make_target()
        other = self.root.parent / "other"
        self.git("worktree", "add", "-q", str(other), "admon/dev")
        with self.assertRaisesRegex(wt.WorktreeError, "is checked out in"):
            wt.start_branch(self.root, "admon/dev", TODAY)
        self.assertEqual(self.current(), RUN_BRANCH)

    def test_uncommitted_changes_stop_the_switch(self):
        self.make_target()
        self.write("app.txt", "changed" + chr(10))
        with self.assertRaisesRegex(wt.WorktreeError, "uncommitted changes"):
            wt.start_branch(self.root, "admon/dev", TODAY)
        self.assertEqual(self.current(), RUN_BRANCH)

    def test_a_checkout_that_is_on_the_target_already_needs_no_clean_tree(self):
        self.make_target()
        self.git("switch", "-q", "admon/dev")
        self.write("QUEUE.md", "- [ ] New item" + chr(10))
        self.assertEqual(wt.start_branch(self.root, "admon/dev", TODAY)["branch"], "admon/dev")

    def test_a_target_that_is_not_a_name_is_refused(self):
        for value in ("5", "[]", '""'):
            self.write(".relay/config.json", '{"target_branch": %s}' % value)
            with self.assertRaisesRegex(wt.WorktreeError, "target_branch must be"):
                wt.start_branch(self.root, None, TODAY)

    def test_the_items_arrive_on_the_target_branch(self):
        self.make_target()
        self.git("switch", "-q", "admon/dev")
        self.write(".relay/items/%s/00-request.md" % ITEM, "# A" + chr(10))
        self.write(".relay/items/%s/commit-message.txt" % ITEM, "Add a" + chr(10))
        path = Path(wt.create(self.root, ITEM, RUN_ID, "admon/dev")["path"])
        self.write("a.txt", "a" + chr(10), path)
        wt.prepare(self.root, ITEM, "admon/dev")
        wt.land(self.root, ITEM, "admon/dev")
        self.assertEqual(self.git("log", "-1", "--format=%s", "admon/dev"), "Add a")
        self.assertNotIn("relay/run-2026-12-09", self.git("branch", "--list"))


class CheckTests(RepositoryTest):
    def test_passes_with_changed_records_and_a_worktree(self):
        self.start_item()
        self.write(".relay/lessons.md", "- lesson\n")
        self.assertEqual(wt.check(self.root, RUN_BRANCH), {"outcome": "clean"})

    def test_names_a_file_that_an_agent_wrote_in_the_main_checkout(self):
        self.write("stray.txt", "x\n")
        with self.assertRaisesRegex(wt.WorktreeError, "stray.txt"):
            wt.check(self.root, RUN_BRANCH)


class AllowUncommittedTests(RepositoryTest):
    def setUp(self):
        super().setUp()
        self.write("docs/guide.txt", "guide\n")
        self.write("README.md", "readme\n")
        self.write(".relay/config.json", '{"allow_uncommitted": ["*.md", "docs/"]}')
        self.commit("Add the documents")

    def read(self, name):
        return (self.root / name).read_text(encoding="utf-8")

    def test_accepts_changed_and_new_files_that_match_a_pattern(self):
        for name in ("README.md", "docs/guide.txt", "docs/new/image.png", "notes/deep/plan.md"):
            self.write(name, "mine\n")
        self.assertEqual(wt.check(self.root), {"outcome": "clean"})
        self.assertEqual(wt.check(self.root, RUN_BRANCH), {"outcome": "clean"})

    def test_names_only_the_files_that_no_pattern_matches(self):
        self.write("README.md", "mine\n")
        self.write("new/stray.txt", "x\n")
        with self.assertRaisesRegex(wt.WorktreeError, "new/stray.txt") as raised:
            wt.check(self.root)
        self.assertNotIn("README.md", str(raised.exception))

    def test_a_staged_file_stops_the_run_also_if_a_pattern_matches(self):
        self.write("README.md", "mine\n")
        self.git("add", "README.md")
        with self.assertRaisesRegex(wt.WorktreeError, "staged"):
            wt.check(self.root)

    def test_without_a_pattern_a_document_stops_the_run(self):
        self.write(".relay/config.json", "{}")
        self.write("README.md", "mine\n")
        with self.assertRaisesRegex(wt.WorktreeError, "README.md"):
            wt.check(self.root)

    def test_a_value_that_is_not_a_list_of_patterns_is_refused(self):
        for value in ('"*.md"', "[5]", '[""]'):
            self.write(".relay/config.json", '{"allow_uncommitted": %s}' % value)
            with self.assertRaisesRegex(wt.WorktreeError, "must be a list of patterns"):
                wt.check(self.root)

    def test_an_item_arrives_beside_an_uncommitted_file(self):
        self.write("README.md", "mine\n")
        self.write("new.txt", "work\n", self.start_item())

        self.land()

        self.assertEqual(self.read("README.md"), "mine\n")
        self.assertNotIn("README.md", self.changed_in_head())

    def test_an_item_that_changes_an_uncommitted_file_does_not_land(self):
        path = self.start_item()
        self.write("README.md", "item\n", path)
        self.write("docs/new.txt", "item\n", path)
        wt.prepare(self.root, ITEM, RUN_BRANCH)
        for name in ("README.md", "docs/new.txt"):
            with self.subTest(name=name):
                self.write(name, "mine\n")

                with self.assertRaisesRegex(wt.WorktreeError, f"have not committed(.|\\n)*{name}"):
                    wt.land(self.root, ITEM, RUN_BRANCH)

                self.assertEqual(self.read(name), "mine\n")
                self.assertIn(f"- [~] A  <!-- id: {ITEM} -->", self.read("QUEUE.md"))

    def test_a_refused_commit_keeps_an_uncommitted_file(self):
        self.write("new.txt", "work\n", self.start_item())
        self.write("README.md", "mine\n")
        wt.prepare(self.root, ITEM, RUN_BRANCH)
        hook = self.root / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)

        with self.assertRaises(wt.WorktreeError):
            wt.land(self.root, ITEM, RUN_BRANCH)

        self.assertEqual(self.read("README.md"), "mine\n")

    def test_the_switch_to_a_target_branch_takes_an_uncommitted_file_along(self):
        self.git("branch", "admon/dev")
        self.write("README.md", "mine\n")

        wt.start_branch(self.root, "admon/dev", TODAY)

        self.assertEqual(self.git("branch", "--show-current"), "admon/dev")
        self.assertEqual(self.read("README.md"), "mine\n")


class CommandLineTests(RepositoryTest):
    def test_branch_prints_the_branch_and_the_run_id(self):
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(wt.main(["--root", str(self.root), "branch"]), 0)
        self.assertEqual(json.loads(out.getvalue())["branch"], RUN_BRANCH)

    def run_main(self, *args):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = wt.main(["--root", str(self.root), *args])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_check_needs_no_run_branch(self):
        self.assertEqual(self.run_main("check")[0], 0)

    def test_reports_an_error_with_exit_code_1(self):
        code, _, stderr = self.run_main("remove", ITEM)
        self.assertEqual(code, 1)
        self.assertIn("has no worktree", stderr)

    def test_rejects_an_id_that_is_a_path(self):
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            wt.main(["remove", "../x"])


class ItemBranchTests(RepositoryTest):
    DONE, RETRIED, BLOCKED, ACTIVE = "done", "retried", "blocked", "active"
    ARCHIVED, GONE = "archived", "gone"

    def setUp(self):
        super().setUp()
        marks = {self.DONE: "x", self.RETRIED: "x", self.BLOCKED: "!", self.ACTIVE: "~", self.GONE: "x"}
        self.write("QUEUE.md", "".join(f"- [{mark}] T  <!-- id: {item} -->\n" for item, mark in marks.items()))
        self.write(".relay/queue-archive.md", f"- [x] T  <!-- id: {self.ARCHIVED} -->\n")
        self.commit("Land the items")
        landed = self.git("rev-parse", "--short", "HEAD")
        for item in marks | {self.ARCHIVED: "x"}:
            self.finish(item, landed)
        self.finish(self.GONE, self.lost_commit())
        for item in (self.DONE, self.BLOCKED, self.ACTIVE, self.ARCHIVED, self.GONE):
            self.git("branch", self.item_branch(item))
        self.git("branch", self.item_branch(self.RETRIED, run="r0"))
        self.git("branch", self.item_branch(self.RETRIED) + "-2")
        self.git("branch", self.item_branch(self.RETRIED))

    def lost_commit(self):
        """A commit on a run branch that the user deleted."""
        self.git("switch", "-q", "-c", "relay/run-gone")
        self.write("gone.txt", "x\n")
        self.git("add", "gone.txt")
        self.git("commit", "-q", "-m", "Gone")
        commit = self.git("rev-parse", "--short", "HEAD")
        self.git("switch", "-q", RUN_BRANCH)
        self.git("branch", "-q", "-D", "relay/run-gone")
        return commit

    def finish(self, item, commit):
        folder = self.root / rs.ITEMS_DIR / item
        folder.mkdir(parents=True, exist_ok=True)
        rs.write_state(folder, rs.ItemState(commit=commit))

    def item_branch(self, item, run="r1"):
        return f"relay/item-{run}/{item}"

    def branches(self):
        return set(self.git("branch", "--format=%(refname:short)").splitlines())

    def reasons(self, result, key):
        return {entry["branch"]: entry["reason"] for entry in result[key]}

    def deletable(self):
        return {
            self.item_branch(self.DONE),
            self.item_branch(self.ARCHIVED),
            self.item_branch(self.RETRIED),
            self.item_branch(self.RETRIED) + "-2",
            self.item_branch(self.RETRIED, run="r0"),
        }

    def test_sorts_the_branches_and_changes_nothing(self):
        before = self.branches()
        result = wt.item_branches(self.root)

        self.assertEqual(set(self.reasons(result, "delete")), self.deletable())
        keep = self.reasons(result, "keep")
        self.assertEqual(keep[self.item_branch(self.BLOCKED)], "item blocked is blocked")
        self.assertEqual(keep[self.item_branch(self.ACTIVE)], "item active is in_progress")
        self.assertIn("is on no branch outside relay/item-", keep[self.item_branch(self.GONE)])
        self.assertEqual(self.branches(), before)

    def test_delete_removes_only_the_branches_to_delete(self):
        before = self.branches()
        result = wt.item_branches(self.root, delete=True)

        self.assertTrue(result["deleted"])
        self.assertEqual(self.branches(), before - self.deletable())

    def test_keeps_each_branch_during_a_run(self):
        rs.acquire_run_lock(rq.lock_path(self.root, rs.RUN_LOCK_FILE), "run", datetime(2026, 12, 9))
        result = wt.item_branches(self.root, delete=True)

        self.assertEqual(result["delete"], [])
        self.assertEqual(set(self.reasons(result, "keep").values()), {"a run holds the run lock"})

    def test_keeps_a_branch_that_a_worktree_holds(self):
        branch = self.item_branch(self.DONE)
        self.git("worktree", "add", "-q", str(self.root.parent / "held"), branch)

        self.assertIn("checked out", self.reasons(wt.item_branches(self.root), "keep")[branch])

    def test_a_name_that_ends_in_a_number_can_be_an_item_of_its_own(self):
        # `done-2` is blocked. Its branch also reads as a retry of `done`.
        self.write("QUEUE.md", f"- [x] A  <!-- id: {self.DONE} -->\n- [!] B  <!-- id: {self.DONE}-2 -->\n")
        self.git("branch", self.item_branch(self.DONE) + "-2")

        keep = self.reasons(wt.item_branches(self.root), "keep")

        self.assertEqual(keep[self.item_branch(self.DONE) + "-2"], "item done-2 is blocked")

    def test_keeps_a_branch_of_a_name_that_no_item_has(self):
        self.git("branch", "relay/item-r1/unknown")
        self.git("branch", "relay/item-stray")

        keep = self.reasons(wt.item_branches(self.root), "keep")

        for branch in ("relay/item-r1/unknown", "relay/item-stray"):
            self.assertEqual(keep[branch], "no item has the name of this branch")


class ProfileTests(RepositoryTest):
    def set_options(self, **options):
        folder = self.root / rs.ITEMS_DIR / ITEM
        rs.write_state(folder, rs.ItemState(options=ro.Options(tuple(options.items()))))

    def create(self):
        return wt.create(self.root, ITEM, RUN_ID, RUN_BRANCH)

    def test_a_review_item_gets_the_full_name_of_its_target_and_the_merge_base(self):
        base = self.git("rev-parse", "main")
        self.git("branch", "other", "main")
        self.set_options(profile="review", target="other")

        result = self.create()

        self.assertEqual((result["target"], result["review_base"]), ("refs/heads/other", base))

    def test_a_review_item_can_read_a_remote_branch(self):
        self.git("update-ref", "refs/remotes/origin/theirs", "main")
        self.set_options(profile="review", target="origin/theirs")

        self.assertEqual(self.create()["target"], "refs/remotes/origin/theirs")

    def test_a_target_that_is_not_a_branch_is_reported_and_makes_no_worktree(self):
        for target in ("missing", "main~0"):
            with self.subTest(target=target):
                self.set_options(profile="review", target=target)

                result = self.create()

                self.assertEqual(result["outcome"], "no-target")
                self.assertIn(target, result["reason"])
                self.assertFalse(wt.worktree_path(self.root, ITEM).exists())

    def test_an_item_without_code_needs_no_check_after_the_run_branch_moved(self):
        self.start_item()
        self.write("app.txt", "two\n")
        self.git("commit", "-q", "-m", "Another change", "--", "app.txt")

        self.assertEqual(wt.prepare(self.root, ITEM, RUN_BRANCH), {"outcome": "ready", "needs_check": False})

    def test_a_quick_item_records_the_files_that_it_changed(self):
        self.set_options(profile="quick")
        path = self.start_item()
        self.write("new.txt", "work\n", path)

        self.land()

        scope = self.root / rs.ITEMS_DIR / ITEM / rs.SCOPE_FILE
        self.assertEqual(json.loads(scope.read_text(encoding="utf-8")), {"files": ["new.txt"]})
        self.assertIn(f".relay/items/{ITEM}/{rs.SCOPE_FILE}", self.changed_in_head())

    def test_a_full_item_keeps_the_scope_of_its_plan(self):
        path = self.start_item()
        self.write("new.txt", "work\n", path)

        self.land()

        self.assertFalse((self.root / rs.ITEMS_DIR / ITEM / rs.SCOPE_FILE).exists())


class GroupTests(RepositoryTest):
    def setUp(self):
        super().setUp()
        self.folder = self.root / rs.ITEMS_DIR / ITEM
        rs.write_state(self.folder, rs.ItemState(options=ro.Options((("group", "ui"),))))

    def land_member(self):
        path = self.start_item()
        self.write("new.txt", "work\n", path)
        return path, self.land()

    def queue_line(self):
        return (self.root / "QUEUE.md").read_text(encoding="utf-8").splitlines()[0]

    def finish_late_stages(self, commit):
        state = rs.read_state(self.folder)
        rs.write_state(self.folder, replace(state, completed=("impl",), commit=commit))

    def test_a_grouped_item_lands_and_stays_in_progress(self):
        _, result = self.land_member()

        self.assertTrue(result["open"])
        self.assertTrue(self.queue_line().startswith("- [~] A"))
        self.assertTrue(rs.read_state(self.folder).landed)
        self.assertIn("new.txt", self.changed_in_head())

    def test_close_marks_it_done_and_commits_its_records(self):
        self.land_member()
        self.write(f".relay/items/{ITEM}/06-manual-test.md", "# Test\n")

        result = wt.close(self.root, ITEM, RUN_BRANCH)

        self.assertIsNotNone(result["commit"])
        self.assertTrue(self.queue_line().startswith("- [x] A"))
        self.assertIn(f".relay/items/{ITEM}/06-manual-test.md", self.changed_in_head())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_close_refuses_an_item_that_is_not_on_the_run_branch(self):
        self.start_item()

        with self.assertRaisesRegex(wt.WorktreeError, "cannot close"):
            wt.close(self.root, ITEM, RUN_BRANCH)

    def test_save_commits_nothing_for_an_integrated_item(self):
        path, _ = self.land_member()
        self.write("stray.txt", "x\n", path)

        self.assertEqual(wt.save(self.root, ITEM, wip=True), {"commit": None})

    def test_a_removed_worktree_comes_back_with_the_changes_of_the_item(self):
        _, result = self.land_member()
        self.finish_late_stages(result["commit"])
        wt.remove(self.root, ITEM)

        again = wt.create(self.root, ITEM, RUN_ID, RUN_BRANCH)

        self.assertEqual(again["outcome"], "ready")
        changed = self.git("diff", "--name-only", again["base"], cwd=again["path"])
        self.assertIn("new.txt", changed.splitlines())

    def test_a_refused_commit_leaves_the_item_unlanded(self):
        path = self.start_item()
        self.write("new.txt", "work\n", path)
        wt.prepare(self.root, ITEM, RUN_BRANCH)
        hook = self.root / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)

        with self.assertRaises(wt.WorktreeError):
            wt.land(self.root, ITEM, RUN_BRANCH)

        self.assertFalse(rs.read_state(self.folder).landed)
        self.assertEqual(self.git("status", "--porcelain", "--", ".", ":(exclude).relay", ":(exclude)QUEUE.md"), "")


class SubmoduleTests(RepositoryTest):
    """A repository with one submodule that the main checkout has initialized."""

    def setUp(self):
        super().setUp()
        self.library = self.root.parent / "library"
        self.library.mkdir()
        self.git("init", "-q", "-b", "main", cwd=self.library)
        self.write("lib.txt", "library\n", self.library)
        self.commit("Library", cwd=self.library)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(self.library), "vendor/lib")
        self.commit("Add the submodule")

    def hide_library(self):
        """Move the original away, so that only the submodule of the main checkout can serve a clone."""
        self.library.rename(self.library.with_name("library-away"))

    def test_a_new_worktree_holds_the_files_of_the_submodule_without_the_original(self):
        self.hide_library()
        path = self.start_item()
        self.assertEqual((path / "vendor" / "lib" / "lib.txt").read_text(encoding="utf-8"), "library\n")

    def test_a_failed_submodule_init_runs_again_on_the_next_call(self):
        self.hide_library()
        main_copy = self.root / "vendor" / "lib" / ".git"
        main_copy.rename(main_copy.with_name(".git-away"))
        with self.assertRaises(wt.WorktreeError):
            self.start_item()
        main_copy.with_name(".git-away").rename(main_copy)
        path = self.start_item()
        self.assertTrue((path / "vendor" / "lib" / "lib.txt").exists())

    def test_a_repository_without_submodules_runs_no_submodule_command(self):
        with patch.object(wt, "_git") as git:
            wt._init_submodules(self.root, self.root / "empty")
        git.assert_not_called()

    def test_remove_takes_a_clean_worktree_with_a_submodule(self):
        path = self.start_item()
        self.write("build.out", "output\n", path / "vendor" / "lib")
        wt.remove(self.root, ITEM)
        self.assertFalse(path.exists())

    def test_remove_keeps_a_worktree_with_a_changed_file(self):
        path = self.start_item()
        self.write("new.txt", "work\n", path)
        with self.assertRaises(wt.WorktreeError):
            wt.remove(self.root, ITEM)
        self.assertTrue((path / "new.txt").exists())

    def test_remove_keeps_a_worktree_with_a_submodule_on_another_commit(self):
        path = self.start_item()
        inside = path / "vendor" / "lib"
        self.write("more.txt", "more\n", inside)
        self.commit("Change the library", cwd=inside)
        with self.assertRaises(wt.WorktreeError):
            wt.remove(self.root, ITEM)
        self.assertTrue(path.exists())

    def test_an_item_with_a_submodule_lands_with_its_own_files_only(self):
        path = self.start_item()
        self.write("build.out", "output\n", path / "vendor" / "lib")
        self.write("new.txt", "work\n", path)
        self.land()
        changed = self.changed_in_head()
        self.assertIn("new.txt", changed)
        self.assertFalse([name for name in changed if name.startswith("vendor")])


if __name__ == "__main__":
    unittest.main()
