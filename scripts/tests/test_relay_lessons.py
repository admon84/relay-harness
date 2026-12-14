import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_lessons as rl  # noqa: E402

MAP = "## Map zoom\n\nPaths: console_ui/src/map.rs, map_art/\n\nUse the constant.\n\nSource: item-1\n"
LUA = "## Retry in Lua\n\nPaths: scripts/**/*.lua\n\nUse util.retry.\n\nSource: item-2\n"
EVERYWHERE = "## Run clippy with a flag\n\nPaths: all\n\nAdd the flag.\n\nSource: item-3\n"
UNTAGGED = "## Old lesson\n\nNo tag here.\n\nSource: item-4\n"
FILE = f"# Lessons\n\n{MAP}\n{LUA}\n{EVERYWHERE}\n{UNTAGGED}"


def titles(text):
    return [lesson.title for lesson in rl.parse_lessons(text)]


class ParseTests(unittest.TestCase):
    def test_reads_each_section_and_skips_the_text_above_the_first_one(self):
        lessons = rl.parse_lessons(FILE)
        self.assertEqual([lesson.title for lesson in lessons], ["Map zoom", "Retry in Lua", "Run clippy with a flag", "Old lesson"])
        self.assertTrue(lessons[0].text.startswith("## Map zoom"))
        self.assertTrue(lessons[0].text.endswith("Source: item-1"))

    def test_reads_the_globs_of_the_paths_line(self):
        lessons = rl.parse_lessons(FILE)
        self.assertEqual(lessons[0].paths, ("console_ui/src/map.rs", "map_art/"))
        self.assertIsNone(lessons[3].paths)

    def test_a_missing_file_has_no_lessons(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(rl.read_lessons(Path(folder) / "none.md"), ([], 0))


class SelectTests(unittest.TestCase):
    def selected(self, files):
        text = rl.select(rl.parse_lessons(FILE), files)
        return [line[3:] for line in text.splitlines() if line.startswith("## ")]

    def test_a_file_picks_its_lessons_and_the_ones_for_all_paths(self):
        self.assertEqual(self.selected(["console_ui/src/map.rs"]), ["Map zoom", "Run clippy with a flag", "Old lesson"])

    def test_a_folder_glob_with_a_slash_matches_every_file_below_it(self):
        self.assertIn("Map zoom", self.selected(["map_art/src/sprite/key.rs"]))

    def test_a_star_matches_across_folders(self):
        self.assertIn("Retry in Lua", self.selected(["scripts/base/util.lua"]))
        self.assertNotIn("Retry in Lua", self.selected(["scripts/base/util.py"]))

    def test_a_double_star_folder_matches_no_folder_and_many(self):
        self.assertIn("Retry in Lua", self.selected(["scripts/util.lua"]))
        self.assertIn("Retry in Lua", self.selected(["scripts/base/deep/util.lua"]))

    def test_a_backslash_path_and_a_dot_slash_path_match(self):
        self.assertIn("Map zoom", self.selected([".\\console_ui\\src\\map.rs"]))

    def test_an_untagged_lesson_is_shown_for_every_item(self):
        self.assertIn("Old lesson", self.selected(["docs/x.md"]))

    def test_the_text_says_how_many_lessons_it_left_out(self):
        text = rl.select(rl.parse_lessons(FILE), ["docs/x.md"])
        self.assertIn("2 other lessons", text)
        self.assertNotIn("Map zoom", text)

    def test_no_file_gives_the_lessons_for_all_paths_and_an_index_of_the_rest(self):
        text = rl.select(rl.parse_lessons(FILE), [])
        self.assertIn("Add the flag.", text)
        self.assertNotIn("Use the constant.", text)
        self.assertIn("- Map zoom (Paths: console_ui/src/map.rs, map_art/)", text)


class CheckTests(unittest.TestCase):
    def problems(self, text, lines=None):
        lessons = rl.parse_lessons(text)
        return rl.check(lessons, len(text.splitlines()) if lines is None else lines)

    def test_a_clean_file_has_no_problem(self):
        self.assertEqual(self.problems(MAP + "\n" + LUA), [])

    def test_a_lesson_with_no_paths_line_is_a_problem(self):
        self.assertIn('"Old lesson": no `Paths:` line', " ".join(self.problems(UNTAGGED)))

    def test_an_empty_paths_line_is_a_problem(self):
        text = "## Empty\n\nPaths:\n\nText.\n\nSource: item-5\n"
        self.assertIn("the `Paths:` line is empty", " ".join(self.problems(text)))

    def test_a_lesson_with_no_source_is_a_problem(self):
        text = "## No source\n\nPaths: all\n\nText.\n"
        self.assertIn("no `Source:` line", " ".join(self.problems(text)))

    def test_a_title_twice_is_a_problem_and_case_does_not_matter(self):
        text = MAP + "\n" + MAP.replace("Map zoom", "MAP ZOOM")
        self.assertIn("in the file twice", " ".join(self.problems(text)))

    def test_the_limit_is_a_problem_only_above_it(self):
        self.assertEqual(self.problems(MAP, lines=rl.LIMIT_LINES), [])
        self.assertIn("the limit is", " ".join(self.problems(MAP, lines=rl.LIMIT_LINES + 1)))


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.lessons = self.root / "lessons.md"
        self.lessons.write_text(FILE, encoding="utf-8")

    def run_main(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rl.main(["--file", str(self.lessons), *args])
        return code, out.getvalue(), err.getvalue()

    def test_select_reads_the_files_of_an_item_folder(self):
        item = self.root / "item"
        item.mkdir()
        (item / "scope.json").write_text(json.dumps({"files": ["scripts/a.lua"]}), encoding="utf-8")
        code, out, _ = self.run_main("select", "--item", str(item))
        self.assertEqual(code, 0)
        self.assertIn("Use util.retry.", out)
        self.assertNotIn("Use the constant.", out)

    def test_select_without_a_scope_file_says_to_give_the_files(self):
        code, _, err = self.run_main("select", "--item", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("--files", err)

    def test_select_accepts_files_on_the_command_line(self):
        code, out, _ = self.run_main("select", "--files", "map_art/a.rs")
        self.assertEqual(code, 0)
        self.assertIn("Use the constant.", out)

    def test_check_lists_the_problems_and_fails(self):
        code, _, err = self.run_main("check")
        self.assertEqual(code, 1)
        self.assertIn('"Old lesson": no `Paths:` line', err)

    def test_check_passes_a_good_file(self):
        self.lessons.write_text(MAP, encoding="utf-8")
        code, out, _ = self.run_main("check")
        self.assertEqual(code, 0)
        self.assertIn("1 lessons", out)


if __name__ == "__main__":
    unittest.main()
