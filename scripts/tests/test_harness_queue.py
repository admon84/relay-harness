import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import harness_queue as hq  # noqa: E402

TODAY = date(2026, 12, 6)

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
    return hq.parse_items(hq.split_lines(text))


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
        item = hq.next_item(items_of(SAMPLE))
        self.assertEqual(item.id, "2026-12-06-rename-workspace")

    def test_first_queued_item_when_nothing_is_in_progress(self):
        text = SAMPLE.replace("- [~]", "- [x]")
        self.assertEqual(hq.next_item(items_of(text)).line, 5)

    def test_skipped_ids_are_passed_over(self):
        skip = frozenset({"2026-12-06-rename-workspace"})
        self.assertEqual(hq.next_item(items_of(SAMPLE), skip).line, 5)

    def test_none_when_nothing_is_left(self):
        self.assertIsNone(hq.next_item(items_of("- [x] a\n- [!] b\n")))


class SlugTests(unittest.TestCase):
    def test_slug_keeps_first_words_in_ascii(self):
        self.assertEqual(hq.make_slug("Fix: the export button ignores the date filter"), "fix-the-export-button-ignores")

    def test_slug_drops_non_ascii_and_falls_back(self):
        self.assertEqual(hq.make_slug("Café menu"), "cafe-menu")
        self.assertEqual(hq.make_slug("✓✓"), "item")

    def test_duplicate_ids_get_a_counter(self):
        taken = {"2026-12-06-dark-mode", "2026-12-06-dark-mode-2"}
        self.assertEqual(hq.make_item_id("Dark mode", TODAY, taken), "2026-12-06-dark-mode-3")


class StartTests(unittest.TestCase):
    def test_start_sets_marker_and_id_and_changes_only_that_line(self):
        new_text, item = hq.start_item(SAMPLE, 5, TODAY)
        self.assertEqual(item.status, "in_progress")
        self.assertEqual(item.id, "2026-12-06-add-a-dark-mode-toggle")
        old_lines, new_lines = hq.split_lines(SAMPLE), hq.split_lines(new_text)
        changed = [i for i, (a, b) in enumerate(zip(old_lines, new_lines)) if a != b]
        self.assertEqual(changed, [4])
        self.assertEqual(len(old_lines), len(new_lines))
        self.assertEqual(
            new_lines[4],
            "- [~] Add a dark mode toggle to the settings page  <!-- id: 2026-12-06-add-a-dark-mode-toggle -->\n",
        )

    def test_start_on_in_progress_item_is_a_no_op(self):
        new_text, item = hq.start_item(SAMPLE, 10, TODAY)
        self.assertEqual(new_text, SAMPLE)
        self.assertEqual(item.id, "2026-12-06-rename-workspace")

    def test_start_rejects_done_and_unknown_lines(self):
        with self.assertRaises(hq.QueueError):
            hq.start_item(SAMPLE, 11, TODAY)
        with self.assertRaises(hq.QueueError):
            hq.start_item(SAMPLE, 3, TODAY)

    def test_retried_blocked_item_keeps_its_id_and_drops_the_blocked_note(self):
        retried = SAMPLE.replace("- [!]", "- [ ]")
        new_text, item = hq.start_item(retried, 12, TODAY)
        self.assertEqual(item.id, "2026-12-05-stripe")
        self.assertIn("- [~] Connect billing  <!-- id: 2026-12-05-stripe -->\n", new_text)

    def test_start_keeps_crlf_endings(self):
        text = "- [ ] One\r\n- [ ] Two\r\n"
        new_text, _ = hq.start_item(text, 2, TODAY)
        self.assertEqual(new_text, "- [ ] One\r\n- [~] Two  <!-- id: 2026-12-06-two -->\r\n")


class FinishTests(unittest.TestCase):
    def test_finish_done(self):
        new_text = hq.finish_item(SAMPLE, "2026-12-06-rename-workspace", "done")
        self.assertIn('- [x] Rename "Workspace" to "Project"  <!-- id: 2026-12-06-rename-workspace -->\n', new_text)

    def test_finish_blocked_adds_the_note(self):
        new_text = hq.finish_item(SAMPLE, "2026-12-06-rename-workspace", "blocked")
        self.assertIn("<!-- id: 2026-12-06-rename-workspace; see blocked.md -->", new_text)
        self.assertIn("- [!] Rename", new_text)

    def test_finish_preserves_all_other_lines(self):
        new_text = hq.finish_item(SAMPLE, "2026-12-06-rename-workspace", "done")
        old_lines, new_lines = hq.split_lines(SAMPLE), hq.split_lines(new_text)
        changed = [i for i, (a, b) in enumerate(zip(old_lines, new_lines)) if a != b]
        self.assertEqual(changed, [9])

    def test_finish_rejects_unknown_id_and_item_not_in_progress(self):
        with self.assertRaises(hq.QueueError):
            hq.finish_item(SAMPLE, "missing", "done")
        with self.assertRaises(hq.QueueError):
            hq.finish_item(SAMPLE, "2026-12-05-pagination", "done")


class AddTests(unittest.TestCase):
    def test_add_goes_after_the_last_item_above_done(self):
        new_text = hq.add_item(SAMPLE, "New thing\nwith a detail")
        lines = hq.split_lines(new_text)
        index = lines.index("- [ ] New thing\n")
        self.assertEqual(lines[index - 1], "- [!] Connect billing  <!-- id: 2026-12-05-stripe; see blocked.md -->\n")
        self.assertEqual(lines[index + 1], "      with a detail\n")
        self.assertEqual(lines[index + 2], "\n")
        self.assertEqual(lines[index + 3], "## Done\n")

    def test_add_to_a_file_without_a_trailing_newline(self):
        self.assertEqual(hq.add_item("- [ ] One", "Two"), "- [ ] One\n- [ ] Two\n")

    def test_add_to_empty_text_creates_the_header(self):
        self.assertEqual(hq.add_item("", "Two"), "# Queue\n\n- [ ] Two\n")

    def test_add_before_a_done_heading_when_no_items_are_above_it(self):
        text = "# Queue\n\n## Done\n\n- [x] Old  <!-- id: a -->\n"
        self.assertEqual(
            hq.add_item(text, "New"),
            "# Queue\n\n- [ ] New\n\n## Done\n\n- [x] Old  <!-- id: a -->\n",
        )

    def test_add_follows_crlf_endings(self):
        self.assertEqual(hq.add_item("- [ ] One\r\n", "Two"), "- [ ] One\r\n- [ ] Two\r\n")

    def test_add_rejects_empty_text(self):
        with self.assertRaises(hq.QueueError):
            hq.add_item(SAMPLE, "  \n ")


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "QUEUE.md"
        self.path.write_bytes(SAMPLE.encode("utf-8"))

    def call(self, *args):
        out = StringIO()
        with redirect_stdout(out):
            code = hq.main(["--file", str(self.path), *args])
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

    def test_add_creates_a_missing_file(self):
        self.path.unlink()
        self.assertEqual(self.call("add", "First item")[0], 0)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "# Queue\n\n- [ ] First item\n")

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


if __name__ == "__main__":
    unittest.main()
