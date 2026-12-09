import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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
        state = wt.rs.ItemState(completed=("brief", "plan", "impl"))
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
        self.assertEqual(self.land(), {"commit": None})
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


class CheckTests(RepositoryTest):
    def test_passes_with_changed_records_and_a_worktree(self):
        self.start_item()
        self.write(".relay/lessons.md", "- lesson\n")
        self.assertEqual(wt.check(self.root, RUN_BRANCH), {"outcome": "clean"})

    def test_names_a_file_that_an_agent_wrote_in_the_main_checkout(self):
        self.write("stray.txt", "x\n")
        with self.assertRaisesRegex(wt.WorktreeError, "stray.txt"):
            wt.check(self.root, RUN_BRANCH)


class CommandLineTests(RepositoryTest):
    def run_main(self, *args):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = wt.main(["--root", str(self.root), *args])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_reports_an_error_with_exit_code_1(self):
        code, _, stderr = self.run_main("remove", ITEM)
        self.assertEqual(code, 1)
        self.assertIn("has no worktree", stderr)

    def test_rejects_an_id_that_is_a_path(self):
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            wt.main(["remove", "../x"])


if __name__ == "__main__":
    unittest.main()
