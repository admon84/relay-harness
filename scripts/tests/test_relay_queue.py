import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_queue as rq  # noqa: E402
from test_relay_worktree import RepositoryTest  # noqa: E402

TODAY = date(2026, 12, 6)
NL = chr(10)

SAMPLE = (
    "# Queue\n"
    "\n"
    "Free text that the script must ignore.\n"
    "\n"
    "- [ ] Add a dark mode toggle to the settings page\n"
    "      Save the choice in local storage.\n"
    "      Follow the system theme by default.\n"
    "- [ ] Fix: the export button ignores the date filter\n"
    "      Repro: set a filter, click Export.\n"
    "- [~] Rename \"Workspace\" to \"Project\"  <!-- id: 2026-12-06-rename-workspace -->\n"
    "- [x] Add pagination  <!-- id: 2026-12-05-pagination -->\n"
    "- [!] Connect billing  <!-- id: 2026-12-05-stripe; see blocked.md -->\n"
    "\n"
    "## Done\n"
    "\n"
    "- [x] Old work  <!-- id: 2026-11-01-old-work -->\n"
)


def items_of(text):
    return rq.parse_items(rq.split_lines(text))


def every_branch_exists(name):
    return None


def add(text, body):
    return rq.add_item(text, body, every_branch_exists)[0]


class ParseTests(unittest.TestCase):
    def test_parses_status_title_id_and_details(self):
        items = items_of(SAMPLE)
        self.assertEqual(
            [item.status for item in items],
            ["queued", "queued", "in_progress", "done", "blocked", "done"],
        )
        first = items[0]
        self.assertEqual(first.title, "Add a dark mode toggle to the settings page")
        self.assertEqual(first.line, 5)
        self.assertIsNone(first.id)
        self.assertEqual(
            first.details,
            ("Save the choice in local storage.", "Follow the system theme by default."),
        )
        self.assertEqual(items[2].id, "2026-12-06-rename-workspace")
        self.assertEqual(items[4].id, "2026-12-05-stripe")

    def test_indented_checkbox_is_a_detail_not_an_item(self):
        text = "- [ ] Parent\n  - [ ] sub task\n"
        items = items_of(text)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].details, ("- [ ] sub task",))

    def test_blank_line_ends_the_details(self):
        text = "- [ ] One\n  detail\n\n  not a detail\n"
        self.assertEqual(items_of(text)[0].details, ("detail",))

    def test_empty_text_has_no_items(self):
        self.assertEqual(items_of(""), [])


class NextTests(unittest.TestCase):
    def test_in_progress_item_comes_before_queued_item(self):
        item = rq.next_item(items_of(SAMPLE))
        self.assertEqual(item.id, "2026-12-06-rename-workspace")

    def test_first_queued_item_when_nothing_is_in_progress(self):
        text = SAMPLE.replace("- [~]", "- [x]")
        self.assertEqual(rq.next_item(items_of(text)).line, 5)

    def test_skipped_ids_are_passed_over(self):
        skip = frozenset({"2026-12-06-rename-workspace"})
        self.assertEqual(rq.next_item(items_of(SAMPLE), skip).line, 5)

    def test_none_when_nothing_is_left(self):
        self.assertIsNone(rq.next_item(items_of("- [x] a\n- [!] b\n")))


class SlugTests(unittest.TestCase):
    def test_slug_keeps_first_words_in_ascii(self):
        self.assertEqual(rq.make_slug("Fix: the export button ignores the date filter"), "fix-the-export-button-ignores")

    def test_slug_drops_non_ascii_and_falls_back(self):
        self.assertEqual(rq.make_slug("Café menu"), "cafe-menu")
        self.assertEqual(rq.make_slug("✓✓"), "item")

    def test_duplicate_ids_get_a_counter(self):
        taken = {"2026-12-06-dark-mode", "2026-12-06-dark-mode-2"}
        self.assertEqual(rq.make_item_id("Dark mode", TODAY, taken), "2026-12-06-dark-mode-3")


class StartTests(unittest.TestCase):
    def test_start_sets_marker_and_id_and_changes_only_that_line(self):
        new_text, item = rq.start_item(SAMPLE, 5, TODAY)
        self.assertEqual(item.status, "in_progress")
        self.assertEqual(item.id, "2026-12-06-add-a-dark-mode-toggle")
        old_lines, new_lines = rq.split_lines(SAMPLE), rq.split_lines(new_text)
        changed = [i for i, (a, b) in enumerate(zip(old_lines, new_lines)) if a != b]
        self.assertEqual(changed, [4])
        self.assertEqual(len(old_lines), len(new_lines))
        self.assertEqual(
            new_lines[4],
            "- [~] Add a dark mode toggle to the settings page  <!-- id: 2026-12-06-add-a-dark-mode-toggle -->\n",
        )

    def test_start_on_in_progress_item_is_a_no_op(self):
        new_text, item = rq.start_item(SAMPLE, 10, TODAY)
        self.assertEqual(new_text, SAMPLE)
        self.assertEqual(item.id, "2026-12-06-rename-workspace")

    def test_start_rejects_done_and_unknown_lines(self):
        with self.assertRaises(rq.QueueError):
            rq.start_item(SAMPLE, 11, TODAY)
        with self.assertRaises(rq.QueueError):
            rq.start_item(SAMPLE, 3, TODAY)

    def test_retried_blocked_item_keeps_its_id_and_drops_the_blocked_note(self):
        retried = SAMPLE.replace("- [!]", "- [ ]")
        new_text, item = rq.start_item(retried, 12, TODAY)
        self.assertEqual(item.id, "2026-12-05-stripe")
        self.assertIn("- [~] Connect billing  <!-- id: 2026-12-05-stripe -->\n", new_text)

    def test_start_keeps_crlf_endings(self):
        text = "- [ ] One\r\n- [ ] Two\r\n"
        new_text, _ = rq.start_item(text, 2, TODAY)
        self.assertEqual(new_text, "- [ ] One\r\n- [~] Two  <!-- id: 2026-12-06-two -->\r\n")


class AssignIdsTests(unittest.TestCase):
    def test_gives_ids_to_the_items_of_a_run_and_keeps_every_mark(self):
        new_text, items = rq.assign_ids(SAMPLE, TODAY)
        self.assertEqual(
            [(item.status, item.id) for item in items],
            [
                ("in_progress", "2026-12-06-rename-workspace"),
                ("queued", "2026-12-06-add-a-dark-mode-toggle"),
                ("queued", "2026-12-06-fix-the-export-button-ignores"),
            ],
        )
        self.assertEqual([item.status for item in items_of(new_text)], [item.status for item in items_of(SAMPLE)])

    def test_the_limit_takes_the_first_items_in_run_order(self):
        new_text, items = rq.assign_ids(SAMPLE, TODAY, limit=2)
        self.assertEqual([item.title for item in items][0], "Rename " + chr(34) + "Workspace" + chr(34) + " to " + chr(34) + "Project" + chr(34))
        self.assertEqual(len(items), 2)
        self.assertIsNone(items_of(new_text)[1].id)

    def test_start_keeps_an_id_that_assign_made(self):
        new_text, items = rq.assign_ids(SAMPLE, TODAY)
        queued = next(item for item in items if item.status == "queued")
        _, started = rq.start_item(new_text, queued.line, date(2026, 12, 7))
        self.assertEqual(started.id, queued.id)

    def test_same_titles_get_different_ids(self):
        text = "- [ ] Same" + NL + "- [ ] Same" + NL
        _, items = rq.assign_ids(text, TODAY)
        self.assertEqual([item.id for item in items], ["2026-12-06-same", "2026-12-06-same-2"])

    def test_a_line_gives_an_id_to_that_item_only(self):
        text = "- [~] A\n- [ ] B\n- [ ] C\n"
        new_text, (item,) = rq.assign_ids(text, TODAY, line=2)
        self.assertEqual((item.title, item.id), ("B", rq.make_item_id("B", TODAY, set())))
        self.assertEqual(new_text, f"- [~] A\n- [ ] B  <!-- id: {item.id} -->\n- [ ] C\n")
        with self.assertRaises(rq.QueueError):
            rq.assign_ids(text, TODAY, line=9)

    def test_a_second_call_changes_nothing(self):
        once, _ = rq.assign_ids(SAMPLE, TODAY)
        twice, _ = rq.assign_ids(once, date(2026, 12, 9))
        self.assertEqual(twice, once)


class FinishTests(unittest.TestCase):
    def test_finish_done(self):
        new_text = rq.finish_item(SAMPLE, "2026-12-06-rename-workspace", "done")
        self.assertIn('- [x] Rename "Workspace" to "Project"  <!-- id: 2026-12-06-rename-workspace -->\n', new_text)

    def test_finish_blocked_adds_the_note(self):
        new_text = rq.finish_item(SAMPLE, "2026-12-06-rename-workspace", "blocked")
        self.assertIn("<!-- id: 2026-12-06-rename-workspace; see blocked.md -->", new_text)
        self.assertIn("- [!] Rename", new_text)

    def test_finish_preserves_all_other_lines(self):
        new_text = rq.finish_item(SAMPLE, "2026-12-06-rename-workspace", "done")
        old_lines, new_lines = rq.split_lines(SAMPLE), rq.split_lines(new_text)
        changed = [i for i, (a, b) in enumerate(zip(old_lines, new_lines)) if a != b]
        self.assertEqual(changed, [9])

    def test_finish_rejects_unknown_id_and_item_not_in_progress(self):
        with self.assertRaises(rq.QueueError):
            rq.finish_item(SAMPLE, "missing", "done")
        with self.assertRaises(rq.QueueError):
            rq.finish_item(SAMPLE, "2026-12-05-pagination", "done")


class AddTests(unittest.TestCase):
    def test_add_goes_after_the_last_item_above_done(self):
        new_text = add(SAMPLE, "New thing\nwith a detail")
        lines = rq.split_lines(new_text)
        index = lines.index("- [ ] New thing\n")
        self.assertEqual(lines[index - 1], "- [!] Connect billing  <!-- id: 2026-12-05-stripe; see blocked.md -->\n")
        self.assertEqual(lines[index + 1], "      with a detail\n")
        self.assertEqual(lines[index + 2], "\n")
        self.assertEqual(lines[index + 3], "## Done\n")

    def test_add_to_a_file_without_a_trailing_newline(self):
        self.assertEqual(add("- [ ] One", "Two"), "- [ ] One\n- [ ] Two\n")

    def test_add_to_empty_text_creates_the_header(self):
        self.assertEqual(add("", "Two"), "# Queue\n\n- [ ] Two\n")

    def test_add_before_a_done_heading_when_no_items_are_above_it(self):
        text = "# Queue\n\n## Done\n\n- [x] Old  <!-- id: a -->\n"
        self.assertEqual(
            add(text, "New"),
            "# Queue\n\n- [ ] New\n\n## Done\n\n- [x] Old  <!-- id: a -->\n",
        )

    def test_add_follows_crlf_endings(self):
        self.assertEqual(add("- [ ] One\r\n", "Two"), "- [ ] One\r\n- [ ] Two\r\n")

    def test_add_rejects_empty_text(self):
        with self.assertRaises(rq.QueueError):
            add(SAMPLE, "  \n ")


class CleanTests(unittest.TestCase):
    def test_removes_done_items_and_keeps_everything_else(self):
        new_text, blocks = rq.clean_done(SAMPLE)
        self.assertEqual([item.status for item in items_of(new_text)], ["queued", "queued", "in_progress", "blocked"])
        self.assertIn("## Done\n", new_text)
        self.assertIn("Free text that the script must ignore.", new_text)
        self.assertEqual(
            blocks,
            [
                "- [x] Add pagination  <!-- id: 2026-12-05-pagination -->\n",
                "- [x] Old work  <!-- id: 2026-11-01-old-work -->\n",
            ],
        )

    def test_removes_detail_lines_with_the_item(self):
        text = "- [x] Done one\n      detail a\n      detail b\n- [ ] Keep\n"
        new_text, blocks = rq.clean_done(text)
        self.assertEqual(new_text, "- [ ] Keep\n")
        self.assertEqual(blocks, ["- [x] Done one\n      detail a\n      detail b\n"])

    def test_does_not_leave_two_blank_lines_in_a_row(self):
        text = "- [ ] Keep\n\n- [x] Gone\n\n## Done\n"
        self.assertEqual(rq.clean_done(text)[0], "- [ ] Keep\n\n## Done\n")

    def test_nothing_done_changes_nothing(self):
        text = "- [ ] a\n- [!] b\n"
        self.assertEqual(rq.clean_done(text), (text, []))

    def test_crlf_text_is_kept_as_it_was(self):
        new_text, _ = rq.clean_done("- [x] a\r\n- [ ] b\r\n")
        self.assertEqual(new_text, "- [ ] b\r\n")

    def test_archive_entry_has_a_dated_heading_and_the_blocks(self):
        entry = rq.format_archive_entry(["- [x] a\n", "- [x] b"], TODAY)
        self.assertEqual(entry, "## Cleaned 2026-12-06\n\n- [x] a\n- [x] b\n\n")


class WriteTextTests(unittest.TestCase):
    def test_write_retries_while_a_reader_holds_the_file(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "state.json"
            real_replace, attempts = rq.os.replace, []

            def busy_once(source, target):
                attempts.append(target)
                if len(attempts) == 1:
                    raise PermissionError("in use")
                real_replace(source, target)

            with patch.object(rq.os, "replace", busy_once), patch.object(rq.time, "sleep"):
                rq.write_text(path, "new")
            self.assertEqual(path.read_text(encoding="utf-8"), "new")

    def test_write_gives_up_and_leaves_no_temporary_file(self):
        with tempfile.TemporaryDirectory() as name:
            with patch.object(rq.os, "replace", side_effect=PermissionError), patch.object(rq.time, "sleep"):
                with self.assertRaises(PermissionError):
                    rq.write_text(Path(name) / "state.json", "new")
            self.assertEqual(list(Path(name).iterdir()), [])


class StreamEncodingTests(unittest.TestCase):
    """Windows gives piped streams a code page, so these run the scripts as real processes under one."""

    TITLE = "Map a \u2192 b for Zo\u00eb"

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.queue = Path(self.dir.name) / "QUEUE.md"

    def script(self, name, *args, stdin=""):
        completed = subprocess.run(
            [sys.executable, "-B", str(Path(rq.__file__).with_name(name)), *args],
            input=stdin.encode("utf-8"),
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr.decode("utf-8", "replace"))
        return completed.stdout.decode("utf-8")

    def test_add_reads_standard_input_as_utf8(self):
        self.script("relay_queue.py", "--file", str(self.queue), "add", "-", stdin=self.TITLE)
        self.assertIn(self.TITLE, self.queue.read_text(encoding="utf-8"))

    def test_both_scripts_print_utf8(self):
        self.queue.write_text(f"- [ ] {self.TITLE}\n", encoding="utf-8")
        listed = json.loads(self.script("relay_queue.py", "--file", str(self.queue), "next"))
        self.assertEqual(listed["title"], self.TITLE)
        agents = str(Path(self.dir.name) / "agents")
        dry_run = self.script("relay_state.py", "dry-run", "--queue", str(self.queue), "--agents", agents)
        self.assertIn(self.TITLE, dry_run)


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "QUEUE.md"
        self.path.write_bytes(SAMPLE.encode("utf-8"))

    def call(self, *args):
        out = StringIO()
        with redirect_stdout(out):
            code = rq.main(["--file", str(self.path), *args])
        return code, out.getvalue()

    def test_list_prints_json(self):
        code, out = self.call("list")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)), 6)

    def test_next_prints_null_for_an_empty_queue(self):
        self.path.write_bytes(b"# Queue\n")
        self.assertEqual(json.loads(self.call("next")[1]), None)

    def test_start_then_finish_round_trip(self):
        code, out = self.call("start", "5")
        self.assertEqual(code, 0)
        item_id = json.loads(out)["id"]
        self.assertEqual(self.call("finish", item_id, "--status", "done")[0], 0)
        self.assertIn("- [x] Add a dark mode toggle", self.path.read_text(encoding="utf-8"))

    def test_assign_prints_the_items_of_the_run_with_their_ids(self):
        code, out = self.call("assign", "--max", "2")
        self.assertEqual(code, 0)
        items = json.loads(out)
        self.assertEqual([item["status"] for item in items], ["in_progress", "queued"])
        self.assertRegex(items[1]["id"], r"^\d{4}-\d{2}-\d{2}-add-a-dark-mode-toggle$")
        self.assertIn(f"<!-- id: {items[1]['id']} -->", self.path.read_text(encoding="utf-8"))

    def test_add_creates_a_missing_file(self):
        self.path.unlink()
        self.assertEqual(self.call("add", "First item")[0], 0)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "# Queue\n\n- [ ] First item\n")

    def test_clean_archives_done_items_and_shrinks_the_queue(self):
        code, out = self.call("clean")
        self.assertEqual(code, 0)
        result = json.loads(out)
        self.assertEqual(result["removed"], 2)
        archive = Path(self.dir.name) / ".relay" / "queue-archive.md"
        self.assertEqual(Path(result["archive"]), archive.resolve())
        archived = archive.read_text(encoding="utf-8")
        self.assertIn("- [x] Add pagination", archived)
        self.assertIn("- [x] Old work", archived)
        self.assertNotIn("[x]", self.path.read_text(encoding="utf-8"))

    def test_clean_appends_to_an_existing_archive(self):
        self.call("clean")
        self.path.write_text("- [x] Later  <!-- id: later -->\n", encoding="utf-8")
        self.call("clean")
        archived = (Path(self.dir.name) / ".relay" / "queue-archive.md").read_text(encoding="utf-8")
        self.assertEqual(archived.count("## Cleaned"), 2)
        self.assertIn("- [x] Old work", archived)
        self.assertIn("- [x] Later", archived)

    def test_clean_with_nothing_done_writes_nothing(self):
        self.path.write_text("- [ ] a\n", encoding="utf-8")
        code, out = self.call("clean")
        self.assertEqual(json.loads(out), {"removed": 0, "archive": None})
        self.assertFalse((Path(self.dir.name) / ".relay").exists())

    def test_clean_accepts_an_archive_path(self):
        target = Path(self.dir.name) / "old.md"
        self.call("clean", "--archive", str(target))
        self.assertIn("- [x] Old work", target.read_text(encoding="utf-8"))

    def test_add_reads_standard_input_when_text_is_a_dash(self):
        stdin = StringIO("Title line\nDetail line\n")
        with patch("sys.stdin", stdin):
            self.assertEqual(self.call("add", "-")[0], 0)
        self.assertIn("- [ ] Title line\n      Detail line\n", self.path.read_text(encoding="utf-8"))

    def test_error_exits_with_code_1_and_leaves_the_file_alone(self):
        err = StringIO()
        from contextlib import redirect_stderr

        with redirect_stderr(err):
            code, _ = self.call("start", "3")
        self.assertEqual(code, 1)
        self.assertIn("line 3", err.getvalue())
        self.assertEqual(self.path.read_bytes(), SAMPLE.encode("utf-8"))

    def test_non_ascii_text_round_trips_as_utf8(self):
        self.path.write_bytes("- [ ] Café menu\n".encode("utf-8"))
        self.call("start", "1")
        self.assertIn("Café menu", self.path.read_bytes().decode("utf-8"))


class ReopenTests(unittest.TestCase):
    def test_reopen_takes_back_a_done_mark(self):
        text = "- [~] A  <!-- id: a -->\n"
        self.assertEqual(rq.reopen_item(rq.finish_item(text, "a", "done"), "a"), text)

    def test_reopen_refuses_an_item_that_is_not_done(self):
        with self.assertRaisesRegex(rq.QueueError, "cannot reopen"):
            rq.reopen_item("- [~] A  <!-- id: a -->\n", "a")


class RequeueTests(unittest.TestCase):
    def test_requeue_queues_a_blocked_item_and_drops_the_note(self):
        blocked = rq.finish_item("- [~] A  <!-- id: a -->\n  details\n", "a", "blocked")
        self.assertEqual(rq.requeue_item(blocked, "a"), "- [ ] A  <!-- id: a -->\n  details\n")

    def test_requeue_refuses_each_mark_other_than_blocked(self):
        for mark in (" ", "~", "x"):
            with self.subTest(mark=mark), self.assertRaisesRegex(rq.QueueError, "cannot go back to the queue"):
                rq.requeue_item(f"- [{mark}] A  <!-- id: a -->\n", "a")


class FileLockTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.lock = rq.lock_path(self.root, rq.QUEUE_LOCK_FILE)

    def test_a_held_lock_stops_a_second_holder_and_is_free_after(self):
        with rq.file_lock(self.lock):
            with self.assertRaisesRegex(rq.QueueError, "another process"):
                with rq.file_lock(self.lock, timeout=0):
                    pass
        with rq.file_lock(self.lock, timeout=0):
            pass

    def test_the_lock_is_in_the_git_folder(self):
        (self.root / ".git").mkdir()
        self.assertEqual(rq.lock_path(self.root, "x.lock"), self.root / ".git" / "relay" / "x.lock")

    def test_the_lock_of_a_linked_worktree_is_in_its_own_git_folder(self):
        (self.root / "real").mkdir()
        (self.root / ".git").write_text("gitdir: real\n", encoding="utf-8")
        self.assertEqual(rq.lock_path(self.root, "x.lock"), self.root / "real" / "relay" / "x.lock")

    def test_without_git_the_lock_is_in_the_relay_folder(self):
        self.assertEqual(rq.lock_path(self.root, "x.lock"), self.root / ".relay" / "x.lock")

    def test_concurrent_adds_keep_every_item(self):
        queue = self.root / "QUEUE.md"
        script = Path(rq.__file__)
        processes = [
            subprocess.Popen([sys.executable, "-B", str(script), "--file", str(queue), "add", f"item {number}"], stdout=subprocess.DEVNULL)
            for number in range(8)
        ]
        self.assertEqual([process.wait(timeout=60) for process in processes], [0] * 8)
        titles = {item.title for item in rq.parse_items(rq.split_lines(rq.read_queue(queue)))}
        self.assertEqual(titles, {f"item {number}" for number in range(8)})


OPTIONS = (
    "- [ ] Add logging\n"
    "      relay: profile=quick\n"
    "      Log the row count.\n"
    "- [x] Old item  <!-- id: 2026-11-01-old -->\n"
    "      relay: removed=key\n"
)


class OptionTests(unittest.TestCase):
    def test_the_item_json_separates_the_options_from_the_details(self):
        data = items_of(OPTIONS)[0].to_json()

        self.assertEqual(data["details"], "Log the row count.")
        self.assertEqual(data["options"], {"profile": "quick"})
        self.assertNotIn("option_problems", data)

    def test_done_items_are_not_tested(self):
        self.assertEqual(rq.queue_problems(OPTIONS), [])

    def test_a_bad_option_names_its_line_and_item(self):
        problems = rq.queue_problems("- [ ] Add logging\n      relay: profile=quik\n")

        self.assertEqual(len(problems), 1)
        self.assertIn("line 1 (Add logging): profile is one of", problems[0])

    def test_an_option_line_cut_off_from_its_item_is_a_problem(self):
        for text in ("- [ ] A\n\n      relay: pause=after\n", "- [ ] A\n\nrelay: pause=after\n"):
            with self.subTest(text=text):
                self.assertIn("line 3: this `relay:` line belongs to no item", rq.queue_problems(text)[0])

    def test_a_note_that_starts_with_relay_stays_a_note(self):
        self.assertEqual(rq.queue_problems("Relay: items run from top to bottom.\n- [ ] A\n"), [])

    def test_add_keeps_option_lines_as_details(self):
        text = add("", "Add logging\nrelay: profile=quick\nLog the row count.")

        self.assertEqual(items_of(text)[0].parsed.options.profile, "quick")

    def test_add_rejects_a_bad_option(self):
        with self.assertRaisesRegex(rq.QueueError, "queue did not change"):
            add("", "Add logging\nrelay: profile=quik")

    def test_add_rejects_an_option_line_as_the_title(self):
        with self.assertRaisesRegex(rq.QueueError, "title"):
            add("", "relay: profile=quick\nAdd logging")


class OptionCommandTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "QUEUE.md"

    def call(self, text, *args):
        self.path.write_text(text, encoding="utf-8")
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rq.main(["--file", str(self.path), *args])
        return code, out.getvalue(), err.getvalue()

    def test_validate_accepts_a_good_queue(self):
        code, out, _ = self.call(OPTIONS, "validate")

        self.assertEqual((code, json.loads(out)), (0, {"valid": True}))

    def test_validate_names_every_bad_item(self):
        code, _, err = self.call("- [ ] A\n      relay: x=1\n- [ ] B\n      relay: pause=no\n", "validate")

        self.assertEqual(code, 1)
        self.assertIn("(A)", err)
        self.assertIn("(B)", err)

    def test_next_rejects_a_bad_option(self):
        code, out, err = self.call("- [ ] A\n      relay: profile=quik\n", "next")

        self.assertEqual((code, out), (1, ""))
        self.assertIn("profile is one of", err)


def grouped(*items):
    """A queue from (mark, title, group) triples."""
    return "".join(
        f"- [{mark}] {title}\n" + (f"      relay: group={group}\n" if group else "") for mark, title, group in items
    )


class GroupLayoutTests(unittest.TestCase):
    def test_items_of_a_group_next_to_each_other_are_fine(self):
        text = grouped((" ", "A", "ui"), (" ", "B", "ui"), (" ", "C", None))

        self.assertEqual(rq.queue_problems(text), [])

    def test_a_gap_in_a_group_is_a_problem(self):
        problems = rq.queue_problems(grouped((" ", "A", "ui"), (" ", "B", None), (" ", "C", "ui")))

        self.assertEqual(len(problems), 1)
        self.assertIn("(C): the items of group `ui` must be next to each other", problems[0])

    def test_a_done_or_blocked_item_between_them_is_no_gap(self):
        for mark in ("x", "!"):
            with self.subTest(mark=mark):
                text = grouped(("~", "A", "ui"), (mark, "B", None), (" ", "C", "ui"))
                self.assertEqual(rq.queue_problems(text), [])

    def test_add_joins_a_group_at_the_end_of_the_queue(self):
        text = add(grouped((" ", "A", None), (" ", "B", "ui")), "C\nrelay: group=ui")

        self.assertEqual(rq.queue_problems(text), [])


def titles(text):
    return [item.title for item in items_of(text)]


class PlacementTests(unittest.TestCase):
    def add_grouped(self, *queue, group="ui"):
        return rq.add_item(grouped(*queue), f"New\nrelay: group={group}", every_branch_exists)

    def test_a_group_item_goes_after_the_last_item_of_its_group(self):
        text, added = self.add_grouped((" ", "A", "ui"), (" ", "B", "ui"), (" ", "C", None))

        self.assertEqual(titles(text), ["A", "B", "New", "C"])
        self.assertEqual(added, rq.Added(title="New", after="B", after_pauses=False, later=("C",), line=5))
        self.assertEqual(rq.queue_problems(text), [])

    def test_a_blocked_item_holds_the_place_of_its_group(self):
        text, added = self.add_grouped((" ", "A", None), ("!", "B", "ui"), (" ", "C", None))

        self.assertEqual(titles(text), ["A", "B", "New", "C"])
        self.assertEqual(added.after, "A")
        self.assertEqual(rq.queue_problems(text.replace("- [!]", "- [ ]")), [])

    def test_a_done_item_does_not_hold_the_place_of_its_group(self):
        text, _ = self.add_grouped(("x", "A", "ui"), (" ", "B", None))

        self.assertEqual(titles(text), ["A", "B", "New"])

    def test_a_new_group_goes_to_the_end(self):
        text, _ = self.add_grouped((" ", "A", "ui"), (" ", "B", None), group="api")

        self.assertEqual(titles(text), ["A", "B", "New"])

    def test_a_pause_above_the_new_item_is_reported(self):
        queue = "- [ ] A\n      relay: pause=after\n"

        _, added = rq.add_item(queue, "New", every_branch_exists)

        self.assertTrue(added.after_pauses)

    def test_the_first_pending_item_has_nothing_above_it(self):
        _, added = rq.add_item("- [x] Old\n", "New", every_branch_exists)

        self.assertEqual((added.after, added.after_pauses, added.later), (None, False, ()))

    def test_add_refuses_to_split_another_group(self):
        with self.assertRaisesRegex(rq.QueueError, "split another group"):
            self.add_grouped((" ", "A", "api"), ("!", "B", "ui"), (" ", "C", "api"))


REVIEW = "Review it\nrelay: profile=review\nrelay: target=theirs"


class TargetTests(unittest.TestCase):
    def test_a_review_of_a_missing_branch_is_refused(self):
        with self.assertRaisesRegex(rq.QueueError, "did not change: no theirs"):
            rq.add_item("", REVIEW, lambda name: f"no {name}")

    def test_only_a_review_item_asks_for_a_branch(self):
        asked = []

        rq.add_item("", "Add logging", asked.append)

        self.assertEqual(asked, [])


class TargetCommandTests(RepositoryTest):
    def call(self, root, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rq.main(["--file", str(root / "QUEUE.md"), *args])
        return code, out.getvalue(), err.getvalue()

    def test_add_takes_a_review_of_a_branch_that_exists(self):
        self.git("branch", "theirs", "main")

        code, out, _ = self.call(self.root, "add", REVIEW)

        self.assertEqual((code, json.loads(out)["title"]), (0, "Review it"))
        self.assertIn("relay: target=theirs", (self.root / "QUEUE.md").read_text(encoding="utf-8"))

    def test_add_refuses_a_review_of_a_branch_that_does_not_exist(self):
        before = (self.root / "QUEUE.md").read_bytes()

        code, out, err = self.call(self.root, "add", REVIEW)

        self.assertEqual((code, out), (1, ""))
        self.assertIn("the branch theirs does not exist", err)
        self.assertEqual((self.root / "QUEUE.md").read_bytes(), before)

    def test_add_reports_a_folder_without_git(self):
        folder = self.root.parent / "plain"
        folder.mkdir()

        code, _, err = self.call(folder, "add", REVIEW)

        self.assertEqual(code, 1)
        self.assertIn("cannot list the remote branches", err)


class ExampleQueueTests(unittest.TestCase):
    def test_the_example_queue_has_no_problem(self):
        example = Path(__file__).resolve().parents[2] / "examples" / "QUEUE.md"

        self.assertEqual(rq.queue_problems(example.read_text(encoding="utf-8")), [])


if __name__ == "__main__":
    unittest.main()
