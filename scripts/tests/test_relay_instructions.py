import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_instructions as ri  # noqa: E402


class ParseTests(unittest.TestCase):
    def test_each_heading_gives_the_text_under_it(self):
        text = "# Relay instructions\n\n## Before run\n\nMerge dev.\n\n## After run\n\nMerge back.\nStay there.\n"
        self.assertEqual(
            ri.parse_instructions(text),
            {ri.BEFORE_RUN: "Merge dev.", ri.AFTER_RUN: "Merge back.\nStay there."},
        )

    def test_letter_case_spacing_and_closing_hashes_do_not_matter(self):
        for heading in ("## before RUN", "##Before run", "  ## Before run ##", "## Before run   "):
            with self.subTest(heading=heading):
                self.assertEqual(ri.parse_instructions(f"{heading}\nGo.\n"), {ri.BEFORE_RUN: "Go."})

    def test_lower_headings_stay_part_of_the_text(self):
        text = "## After run\n### Merge\nDo it.\n"
        self.assertEqual(ri.parse_instructions(text), {ri.AFTER_RUN: "### Merge\nDo it."})

    def test_text_above_the_first_heading_is_ignored(self):
        self.assertEqual(ri.parse_instructions("# Title\n\nA note.\n### Before run\nNot a step.\n"), {})

    def test_heading_without_text_is_left_out(self):
        self.assertEqual(ri.parse_instructions("## Before run\n\n## After run\nGo.\n"), {ri.AFTER_RUN: "Go."})

    def test_unknown_heading_is_an_error_with_its_line(self):
        with self.assertRaisesRegex(ri.InstructionsError, "line 3: `## After rnu`"):
            ri.parse_instructions("## Before run\nGo.\n## After rnu\n")

    def test_repeated_heading_is_an_error_even_without_text(self):
        with self.assertRaisesRegex(ri.InstructionsError, "twice"):
            ri.parse_instructions("## Before run\n## before run\nGo.\n")

    def test_heading_inside_a_code_fence_is_part_of_the_text(self):
        for fence in ("```", "~~~", "````"):
            with self.subTest(fence=fence):
                block = f"{fence}md\n## Not a hook\n{fence}"
                self.assertEqual(
                    ri.parse_instructions(f"{block}\n## After run\n{block}\n"), {ri.AFTER_RUN: block}
                )

    def test_shorter_or_other_fence_does_not_close_a_fence(self):
        block = "````\n```\n~~~~\n## Not a hook\n````"
        self.assertEqual(ri.parse_instructions(f"## After run\n{block}\n"), {ri.AFTER_RUN: block})

    def test_open_fence_is_an_error_because_it_hides_later_headings(self):
        with self.assertRaisesRegex(ri.InstructionsError, "line 2: the code fence"):
            ri.parse_instructions("## Before run\n```\n## After run\nGo.\n")


class FileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "instructions.md"

    def call(self):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ri.main(["--file", str(self.path)])
        return code, out.getvalue(), err.getvalue()

    def test_missing_file_has_no_hook_points(self):
        self.assertEqual(self.call(), (0, "{}\n", ""))

    def test_byte_order_mark_and_windows_line_ends_are_accepted(self):
        self.path.write_bytes(b"\xef\xbb\xbf## Before run\r\nGo.\r\nThen stop.\r\n")
        code, out, _ = self.call()
        self.assertEqual((code, json.loads(out)), (0, {ri.BEFORE_RUN: "Go.\nThen stop."}))

    def test_bad_file_exits_1_and_names_the_file(self):
        for content in (b"## Later\n", "## Before run\n".encode("utf-16")):
            with self.subTest(content=content):
                self.path.write_bytes(content)
                code, out, err = self.call()
                self.assertEqual((code, out), (1, ""))
                self.assertIn(str(self.path), err)


if __name__ == "__main__":
    unittest.main()
