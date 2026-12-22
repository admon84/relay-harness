import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lite_queue as lq  # noqa: E402

TODAY = date(2026, 12, 21)

SAMPLE = (
    "# Queue\n"
    "\n"
    "- [ ] Add a retry to the fetch client\n"
    "      Retry two times.\n"
    "      relay: profile=quick\n"
    "- [~] Rename the workspace  <!-- id: 2026-12-20-rename -->\n"
    "- [x] Add pagination  <!-- id: 2026-12-19-pages -->\n"
    "      With a page size.\n"
    "- [!] Connect billing  <!-- id: 2026-12-18-billing; see blocked.md -->\n"
    "\n"
    "## Done\n"
    "\n"
    "- [x] Old work  <!-- id: 2026-11-01-old -->\n"
)


class ParseTests(unittest.TestCase):
    def test_reads_status_title_id_and_details(self):
        items = lq.parse_items(SAMPLE)

        self.assertEqual([item.status for item in items], ["queued", "in_progress", "done", "blocked", "done"])
        self.assertEqual(items[0].title, "Add a retry to the fetch client")
        self.assertEqual(items[0].text, "Retry two times.")
        self.assertTrue(items[0].quick)
        self.assertEqual(items[3].id, "2026-12-18-billing")

    def test_an_item_in_progress_runs_first(self):
        pending = lq.pending_items(lq.parse_items(SAMPLE))

        self.assertEqual([item.title for item in pending], ["Rename the workspace", "Add a retry to the fetch client"])


class ProblemTests(unittest.TestCase):
    def test_the_sample_has_no_problem(self):
        self.assertEqual(lq.queue_problems(SAMPLE), [])

    def test_names_the_line_of_an_unknown_option(self):
        problems = lq.queue_problems("- [ ] One\n      relay: group=ui\n")

        self.assertEqual(len(problems), 1)
        self.assertIn("line 2 (`relay: group=ui`)", problems[0])

    def test_refuses_other_profiles_and_a_second_option_line(self):
        self.assertTrue(lq.queue_problems("- [ ] One\n      relay: profile=full\n"))
        self.assertTrue(lq.queue_problems("- [ ] One\n      relay: profile=quick\n      relay: profile=quick\n"))

    def test_refuses_an_option_that_no_item_owns(self):
        problems = lq.queue_problems("- [ ] One\n\n      relay: profile=quick\n")

        self.assertIn("belongs to no item", problems[0])

    def test_ignores_done_items_and_notes(self):
        self.assertEqual(lq.queue_problems("Relay: a note.\n- [x] One\n      relay: group=ui\n"), [])


class ChangeTests(unittest.TestCase):
    def test_add_puts_the_item_above_the_done_section(self):
        text, title = lq.add_item(SAMPLE, "Fix the date filter\nrelay: profile=quick\nIt ignores the end date.\n")

        self.assertEqual(title, "Fix the date filter")
        self.assertIn(
            "see blocked.md -->\n- [ ] Fix the date filter\n      relay: profile=quick\n"
            "      It ignores the end date.\n\n## Done\n",
            text,
        )

    def test_add_creates_a_queue_and_keeps_crlf(self):
        self.assertEqual(lq.add_item("", "One")[0], "# Queue\n\n- [ ] One\n")
        self.assertEqual(lq.add_item("- [ ] One\r\n", "Two")[0], "- [ ] One\r\n- [ ] Two\r\n")
        self.assertEqual(lq.add_item("- [ ] One", "Two")[0], "- [ ] One\n- [ ] Two\n")

    def test_add_refuses_an_empty_item_and_a_bad_option(self):
        for body in ("", "  \n", "relay: profile=quick", "One\nrelay: pause=after"):
            with self.subTest(body=body), self.assertRaises(lq.LiteError):
                lq.add_item(SAMPLE, body)

    def test_assign_ids_keeps_marks_and_avoids_old_ids(self):
        taken = {"2026-12-21-add-a-retry-to-the"}

        text, ids = lq.assign_ids(SAMPLE, TODAY, taken)

        self.assertEqual(ids, ["2026-12-20-rename", "2026-12-21-add-a-retry-to-the-2"])
        self.assertIn("- [ ] Add a retry to the fetch client  <!-- id: 2026-12-21-add-a-retry-to-the-2 -->\n", text)

    def test_assign_ids_takes_at_most_the_limit(self):
        self.assertEqual(lq.assign_ids(SAMPLE, TODAY, set(), 1), (SAMPLE, ["2026-12-20-rename"]))

    def test_start_and_finish_change_only_the_item_line(self):
        text = lq.finish_item(SAMPLE, "2026-12-20-rename", "done")

        self.assertEqual(text, SAMPLE.replace("- [~] Rename", "- [x] Rename"))
        self.assertEqual(lq.start_item(SAMPLE, "2026-12-20-rename"), SAMPLE)

    def test_a_blocked_item_points_to_its_question(self):
        text = lq.finish_item(SAMPLE, "2026-12-20-rename", "blocked")

        self.assertIn("- [!] Rename the workspace  <!-- id: 2026-12-20-rename; see blocked.md -->\n", text)

    def test_an_answer_queues_the_blocked_item_again(self):
        text = lq.requeue_item(SAMPLE, "2026-12-18-billing")

        self.assertIn("- [ ] Connect billing  <!-- id: 2026-12-18-billing -->\n", text)

    def test_refuses_a_move_that_the_status_does_not_allow(self):
        for change in (
            lambda: lq.requeue_item(SAMPLE, "2026-12-20-rename"),
            lambda: lq.finish_item(SAMPLE, "2026-12-19-pages", "done"),
            lambda: lq.start_item(SAMPLE, "missing"),
        ):
            with self.assertRaises(lq.LiteError):
                change()

    def test_archive_moves_every_done_item(self):
        text, entry = lq.archive_done(SAMPLE, TODAY)

        self.assertNotIn("- [x]", text)
        self.assertIn("## Done", text)
        self.assertTrue(entry.startswith("## Cleaned 2026-12-21\n\n- [x] Add pagination"))
        self.assertIn("      With a page size.\n- [x] Old work", entry)

    def test_archive_of_no_done_item_changes_nothing(self):
        self.assertEqual(lq.archive_done("- [ ] One\n", TODAY), ("- [ ] One\n", ""))


class FileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / ".git").mkdir()

    def test_update_queue_writes_the_change_and_keeps_bytes(self):
        (self.root / lq.QUEUE_FILE).write_bytes("- [ ] One é\r\n".encode("utf-8"))

        lq.update_queue(self.root, lambda text: lq.add_item(text, "Two")[0])

        self.assertEqual((self.root / lq.QUEUE_FILE).read_bytes(), "- [ ] One é\r\n- [ ] Two\r\n".encode("utf-8"))

    def test_the_lock_is_in_the_git_folder_of_a_linked_worktree(self):
        linked = self.root / "linked"
        linked.mkdir()
        (linked / ".git").write_text("gitdir: ../.git/worktrees/linked\n", encoding="utf-8")

        self.assertEqual(lq.lock_path(linked, "RUN.lock").resolve(), (self.root / ".git/worktrees/linked/relay/RUN.lock").resolve())


if __name__ == "__main__":
    unittest.main()
