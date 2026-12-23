import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from lite_repo import SESSION, RepositoryTest, lr

lq = lr.lq
# Relay must be able to read the lock that Relay Lite writes. Only this test reads the Relay scripts.
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "scripts"))

import relay_state as rs  # noqa: E402


class StageTests(RepositoryTest):
    def test_a_pass_makes_one_commit_on_the_current_branch(self):
        self.start()

        stages, done = self.play(self.step())

        self.assertEqual(stages, ["plan", "implement", "review", "finish"])
        self.assertEqual(self.commits("dev"), ["Add A"])
        self.assertIn("- [x] Add A", self.read("QUEUE.md"))
        self.assertNotIn("QUEUE.md", self.files_of())
        self.assertIn("| Add A | done |", done["report"])
        self.assertIn("## Test steps\n\n### Start\n\n```sh\n# build first\n```\n\n1. Open the app.", done["report"])
        self.assertNotIn("## Warnings", done["report"])
        self.assertFalse((self.root / ".relay-lite/run.json").exists())
        self.assertFalse((self.root / ".git/relay/RUN.lock").exists())
        self.assertEqual(self.git("status", "--porcelain"), "?? QUEUE.md")

    def test_a_quick_item_has_no_plan_and_one_review(self):
        self.write("QUEUE.md", "- [ ] Add A\n      relay: profile=quick\n")
        self.start()

        stages, _ = self.play(self.step())

        self.assertEqual(stages, ["implement", "review", "finish"])

    def test_one_failed_review_gives_one_fix_round_that_reads_the_repair(self):
        self.start()
        review = self.step(self.agent(self.step(self.agent(self.step()))))
        fix = self.step(self.agent(review, "fail"))
        item = self.item_folder(fix).name

        second = self.step(self.agent(fix, files={f"{item}.txt": "repaired\n"}))
        stages, _ = self.play(second)

        self.assertIn("Round: 1", fix["prompt"])
        self.assertIn("Round: 2", second["prompt"])
        repair = second["prompt"].split("Repair: git diff ")[1].split("\n")[0].split()
        self.assertEqual(self.git("diff", "--name-only", *repair), f"{item}.txt")
        self.assertEqual(stages, ["review", "finish"])
        self.assertEqual(self.commits(), ["Add A"])

    def test_three_failed_reviews_block_the_item_and_keep_its_code_on_a_branch(self):
        self.start()

        stages, done = self.play(self.step(), ["fail"] * 3)

        self.assertEqual(stages, ["plan", "implement", "review", "fix", "review", "fix", "review"])
        item = lq.parse_items(self.read("QUEUE.md"))[0]
        self.assertEqual(item.status, "blocked")
        branch = f"relay-lite/blocked/{item.id}"
        self.assertEqual(self.files_of(branch), [f"{item.id}.txt"])
        self.assertEqual(self.commits("dev"), [])
        self.assertFalse((self.root / f"{item.id}.txt").exists())
        self.assertIn(branch, self.read(f".relay-lite/items/{item.id}/blocked.md"))
        self.assertIn("still fails after 2 fix rounds", done["report"])

    def test_a_missing_or_unknown_status_line_blocks_the_item(self):
        for report in ("I am done.", "STATUS: pass", ""):
            with self.subTest(report=report):
                self.write("QUEUE.md", "- [ ] Add A\n")
                self.start()
                self.step()

                done = self.step(report)

                self.assertEqual(done["action"], "done")
                self.assertIn("| Add A | blocked |", done["report"])

    def test_a_pass_with_no_evidence_gives_one_more_review_then_a_block(self):
        self.start()
        review = self.step(self.agent(self.step(self.agent(self.step()))))

        again = self.step(self.agent(review, evidence=""))
        done = self.step(self.agent(again, evidence="-"))

        self.assertIn("Evidence: your last round did not count", again["prompt"])
        self.assertIn("| Add A | blocked |", done["report"])
        self.assertEqual(self.commits(), [])

    def test_a_second_review_with_evidence_commits_the_item(self):
        self.start()
        review = self.step(self.agent(self.step(self.agent(self.step()))))

        stages, _ = self.play(self.step(self.agent(review, evidence="")))

        self.assertEqual(stages, ["review", "finish"])
        self.assertEqual(self.commits(), ["Add A"])

    def test_a_blocked_status_line_keeps_its_reason(self):
        self.start()
        self.step()

        done = self.step("STATUS: blocked - no API key")

        self.assertIn("no API key", done["report"])

    def test_an_implementer_that_changes_no_file_blocks_the_item(self):
        self.start()

        done = self.step(self.agent(self.step(self.agent(self.step())), files={}))

        self.assertIn("changed no file", done["report"])

    def test_a_commit_that_a_hook_refuses_blocks_the_item(self):
        hook = self.root / ".git/hooks/pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho the lint failed >&2\nexit 1\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        self.start()

        _, done = self.play(self.step())

        self.assertIn("the lint failed", done["report"])
        self.assertEqual(self.commits(), [])
        self.assertEqual(self.git("status", "--porcelain"), "?? QUEUE.md")


class CheckoutTests(RepositoryTest):
    def test_start_on_main_makes_a_new_branch(self):
        self.git("switch", "-q", "main")

        started = self.start()
        self.play(self.step())

        self.assertEqual(started["branch"], f"relay-lite/{started['run']}")
        self.assertEqual(self.git("branch", "--show-current"), started["branch"])
        self.assertEqual(self.commits(), ["Add A"])
        self.assertEqual(self.git("log", "--format=%s", "main"), "Start")

    def test_a_file_with_changes_before_the_run_is_in_no_commit(self):
        self.write("app.txt", "my work\n")
        self.write("notes.txt", "my notes\n")

        started = self.start()
        plan = self.step()
        self.play(plan)

        self.assertEqual(started["protected"], ["app.txt", "notes.txt"])
        self.assertIn("Leave alone, changed before the run: app.txt, notes.txt", plan["prompt"])
        self.assertNotIn("app.txt", self.files_of())
        self.assertNotIn("notes.txt", self.files_of())
        self.assertEqual(self.read("app.txt"), "my work\n")

    def test_an_item_that_changes_such_a_file_stops_the_run(self):
        self.write("app.txt", "my work\n")
        self.start()
        implement = self.step(self.agent(self.step()))

        report = self.agent(implement, files={"app.txt": "my work\nand the item\n"})
        with self.assertRaisesRegex(lr.lq.LiteError, "app.txt"):
            self.step(report)

        self.assertEqual(self.read("app.txt"), "my work\nand the item\n")
        self.assertEqual(self.commits(), [])
        self.assertFalse((self.root / ".git/relay/RUN.lock").exists())
        with self.assertRaisesRegex(lr.lq.LiteError, "app.txt"):
            self.start()

    def test_the_run_continues_after_the_user_commits_that_file(self):
        self.write("app.txt", "my work\n")
        self.start()
        implement = self.step(self.agent(self.step()))
        with self.assertRaises(lr.lq.LiteError):
            self.step(self.agent(implement, files={"app.txt": "both\n", "new.txt": "new\n"}))
        self.git("commit", "-q", "-m", "Mine", "app.txt")

        self.assertEqual(self.start()["protected"], [])
        stages, _ = self.play(self.step())

        self.assertEqual(stages, ["implement", "review", "finish"])

    def test_a_file_that_appears_between_items_is_in_no_commit(self):
        self.write("QUEUE.md", "- [ ] Add A\n- [ ] Add B\n")
        hook = self.root / ".git/hooks/post-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho built > built.txt\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        self.start()

        self.play(self.step())

        self.assertEqual(len(self.commits()), 2)
        self.assertNotIn("built.txt", self.files_of() + self.files_of("HEAD~1"))

    def test_refuses_staged_files(self):
        self.write("app.txt", "staged\n")
        self.git("add", "app.txt")

        with self.assertRaisesRegex(lr.lq.LiteError, "staged"):
            self.start()

        self.assertFalse((self.root / ".git/relay/RUN.lock").exists())

    def test_refuses_an_unknown_option_line_and_names_it(self):
        self.write("QUEUE.md", "- [ ] Add A\n      relay: group=ui\n")
        self.git("switch", "-q", "main")

        with self.assertRaisesRegex(lr.lq.LiteError, r"line 2 \(`relay: group=ui`\)"):
            self.start()

        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_an_agent_commit_stops_the_run(self):
        self.start()
        implement = self.step(self.agent(self.step()))
        report = self.agent(implement)
        self.git("commit", "-q", "--allow-empty", "-m", "By an agent")

        with self.assertRaisesRegex(lr.lq.LiteError, "HEAD changed"):
            self.step(report)

    def test_commits_deleted_and_oddly_named_files(self):
        self.write("[id].txt", "route\n")
        self.write("i.txt", "other\n")
        self.git("add", "--", "i.txt")
        self.git("commit", "-q", "-m", "Add i")
        self.start()
        implement = self.step(self.agent(self.step()))

        files = {"app.txt": None, "a name é.txt": "new\n"}
        self.play(self.step(self.agent(implement, files=files)))

        self.assertEqual(sorted(self.files_of()), ["a name é.txt", "app.txt"])

    def test_an_agent_that_stages_a_protected_file_does_not_get_it_into_a_commit(self):
        self.write("app.txt", "my work\n")
        self.start()
        implement = self.step(self.agent(self.step()))
        report = self.agent(implement)
        self.git("add", "-A")

        self.play(self.step(report))

        self.assertNotIn("app.txt", self.files_of())


class RunTests(RepositoryTest):
    QUEUE = "- [ ] Add A\n- [ ] Add B\n"

    def test_a_crash_in_the_middle_of_a_stage_continues_at_that_stage(self):
        self.start()
        implement = self.step(self.agent(self.step()))
        self.write("half.txt", "half\n")

        continued = self.start()
        again = self.step()

        self.assertTrue(continued["continued"])
        self.assertEqual(continued["uncommitted"], ["half.txt"])
        self.assertEqual(again, implement)
        self.play(again)
        self.assertEqual(len(self.commits()), 2)

    def test_another_session_needs_unlock_before_it_continues(self):
        self.start()
        plan = self.step()

        with self.assertRaisesRegex(lr.lq.LiteError, "holds"):
            self.start("session-2")
        self.assertEqual(lr.unlock(self.root), {"released": True})
        self.start("session-2")

        self.assertEqual(self.step(session="session-2"), plan)
        with self.assertRaisesRegex(lr.lq.LiteError, "holds"):
            self.step("STATUS: done")

    def test_start_refuses_while_relay_holds_the_lock(self):
        lock = self.root / ".git/relay/RUN.lock"
        rs.acquire_run_lock(lock, SESSION, datetime.now())

        with self.assertRaisesRegex(lr.lq.LiteError, "holds"):
            self.start()
        with self.assertRaisesRegex(lr.lq.LiteError, "belongs to Relay"):
            lr.unlock(self.root)
        self.assertTrue(lock.exists())

    def test_relay_reads_the_lock_and_refuses_it_in_the_same_session(self):
        self.start()
        lock = lq.lock_path(self.root, "RUN.lock")

        info = rs.lock_info(lock, datetime.now())

        self.assertTrue(info["held"])
        self.assertEqual(info["owner"], f"relay-lite:{SESSION}")
        with self.assertRaises(rs.StateError):
            rs.acquire_run_lock(lock, SESSION, datetime.now())

    def test_max_takes_the_first_items_only(self):
        self.start(limit=1)

        _, done = self.play(self.step())

        self.assertEqual(self.commits(), ["Add A"])
        self.assertIn("- [ ] Add B", self.read("QUEUE.md"))
        self.assertNotIn("Add B", done["report"])

    def test_stop_ends_the_run_after_the_current_item(self):
        self.start()
        plan = self.step()
        lr.stop(self.root)

        stages, done = self.play(plan)

        self.assertEqual(stages, ["plan", "implement", "review", "finish"])
        self.assertIn("| Add B | not run |", done["report"])

    def test_an_answer_queues_a_blocked_item_and_it_continues_at_implement(self):
        self.start(limit=1)
        implement = self.step(self.agent(self.step()))
        self.step("STATUS: blocked - which color?")
        item = self.item_folder(implement).name

        question = lr.status(self.root)["items"][0]["question"]
        lr.answer(self.root, item, "Blue.\n")
        self.start(limit=1)
        again = self.step()

        self.assertIn("which color?", question)
        self.assertIn("## Answer\n\nBlue.", self.read(f".relay-lite/items/{item}/blocked.md"))
        self.assertEqual(self.stage_of(again), "implement")

    def test_answer_refuses_while_a_run_holds_the_lock(self):
        self.start()

        with self.assertRaisesRegex(lr.lq.LiteError, "lock"):
            lr.answer(self.root, "2026-12-21-add-a", "Blue.")

    def test_the_next_run_archives_the_done_items(self):
        self.start(limit=1)
        self.play(self.step())

        self.start()

        self.assertNotIn("Add A", self.read("QUEUE.md"))
        self.assertIn("- [x] Add A", self.read(".relay-lite/queue-archive.md"))

    def test_an_empty_queue_starts_no_run(self):
        self.write("QUEUE.md", "# Queue\n")

        self.assertEqual(self.start(), {"run": None, "items": []})
        self.assertFalse((self.root / ".git/relay/RUN.lock").exists())

    def test_runs_before_run_on_the_new_branch_and_protects_what_it_leaves(self):
        self.git("switch", "-q", "main")
        self.write(".relay-lite/config.json", '{"before_run": "git branch --show-current > built.txt"}')

        started = self.start()

        self.assertEqual(self.read("built.txt").strip(), started["branch"])
        self.assertEqual(started["protected"], ["built.txt"])

    def test_a_failed_before_run_starts_no_item(self):
        self.git("switch", "-q", "main")
        self.write(".relay-lite/config.json", '{"before_run": "echo no network && exit 3"}')

        with self.assertRaisesRegex(lr.lq.LiteError, "exit code 3"):
            self.start()

        self.assertEqual(self.git("branch", "--format=%(refname:short)").splitlines(), ["dev", "main"])
        self.assertIn("- [ ] Add A\n", self.read("QUEUE.md"))
        self.assertFalse((self.root / ".git/relay/RUN.lock").exists())

    def test_keeps_the_error_of_a_before_run_that_leaves_a_merge_conflict(self):
        self.git("switch", "-q", "-c", "other", "main")
        self.write("app.txt", "other\n")
        self.git("commit", "-q", "-m", "Other", "app.txt")
        self.git("switch", "-q", "main")
        self.write("app.txt", "main\n")
        self.git("commit", "-q", "-m", "Main", "app.txt")
        self.write(".relay-lite/config.json", '{"before_run": "git merge other"}')

        with self.assertRaisesRegex(lr.lq.LiteError, "before_run failed"):
            self.start()

    def test_a_crash_right_after_a_commit_keeps_the_item_done(self):
        self.start(limit=1)
        review = self.step(self.agent(self.step(self.agent(self.step()))))
        report = self.agent(review)
        with patch.object(lr, "close_item", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.step(report)

        self.start(limit=1)
        stages, done = self.play(self.step())

        self.assertEqual(stages, ["finish"])
        self.assertEqual(self.commits(), ["Add A"])
        self.assertIn("| Add A | done |", done["report"])

    def test_refuses_a_max_below_one(self):
        with self.assertRaisesRegex(lr.lq.LiteError, "at least 1"):
            self.start(limit=-1)

    def test_the_finisher_gets_the_folders_of_committed_and_blocked_items(self):
        self.start()
        self.step()
        plan = self.step("STATUS: blocked - no API key")
        action = self.step(self.agent(self.step(self.agent(self.step(self.agent(plan))))))

        self.assertEqual(self.stage_of(action), "finish")
        self.assertRegex(action["prompt"], r"(?m)^Item folder: .+-add-b$")
        self.assertRegex(action["prompt"], r"(?m)^Blocked item folder: .+-add-a$")

    def test_refuses_an_unknown_configuration_key(self):
        self.write(".relay-lite/config.json", '{"proof_comand": "make"}')

        with self.assertRaisesRegex(lr.lq.LiteError, "proof_comand"):
            self.start()

    def test_names_the_proof_command_in_the_prompt(self):
        self.write(".relay-lite/config.json", '{"proof_command": "make test"}')
        self.start()

        self.assertIn("Proof command: make test", self.step()["prompt"])


if __name__ == "__main__":
    unittest.main()
