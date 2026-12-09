import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_options as ro  # noqa: E402


def split(*lines):
    return ro.split_details(lines)


class SplitDetailsTests(unittest.TestCase):
    def test_details_without_options_have_the_defaults(self):
        details = split("Log the filter values.")

        self.assertEqual(details.text, ("Log the filter values.",))
        self.assertEqual(details.problems, ())
        self.assertEqual(details.options.profile, "full")
        self.assertIsNone(details.options.group)
        self.assertIsNone(details.options.target)
        self.assertFalse(details.options.pauses)

    def test_option_lines_leave_the_text(self):
        details = split("First line.", "relay: profile=quick", "Last line.", "RELAY: pause=after")

        self.assertEqual(details.text, ("First line.", "Last line."))
        self.assertEqual(details.options.to_json(), {"profile": "quick", "pause": "after"})
        self.assertTrue(details.options.pauses)

    def test_the_value_is_the_rest_of_the_line_after_the_first_equals_sign(self):
        details = split("relay: profile=review", "relay: target=feature/a=b")

        self.assertEqual(details.options.target, "feature/a=b")

    def test_a_word_that_starts_a_sentence_is_not_an_option(self):
        details = split("The relay: option is described elsewhere.")

        self.assertEqual(details.text, ("The relay: option is described elsewhere.",))
        self.assertEqual(details.problems, ())

    def test_each_bad_line_is_a_problem(self):
        cases = {
            "relay: speed=fast": "not an option",
            "relay: profile=quik": "profile is one of",
            "relay: profile=": "no value",
            "relay: profile quick": "key=value",
            "relay: pause=before": "only `after`",
            "relay: group=two words": "group is a name",
        }
        for line, message in cases.items():
            with self.subTest(line=line):
                problems = split(line).problems
                self.assertEqual(len(problems), 1)
                self.assertIn(message, problems[0])

    def test_a_repeated_key_is_a_problem(self):
        problems = split("relay: profile=quick", "relay: profile=full").problems

        self.assertEqual(problems, ("profile is set twice",))

    def test_a_review_needs_a_target(self):
        self.assertIn("needs `relay: target=", split("relay: profile=review").problems[0])

    def test_a_target_needs_a_review(self):
        self.assertIn("only to `profile=review`", split("relay: target=main").problems[0])

    def test_a_review_takes_no_group(self):
        details = split("relay: profile=review", "relay: target=other", "relay: group=ui")

        self.assertIn("no late stage", details.problems[0])

    def test_a_bad_target_is_a_problem(self):
        problems = split("relay: profile=review", "relay: target=--force").problems

        self.assertIn("name of a branch", problems[0])

    def test_one_mistake_is_reported_once(self):
        problems = split("relay: profile=revew", "relay: target=other").problems

        self.assertEqual(len(problems), 1)


class OptionsTests(unittest.TestCase):
    def test_each_profile_names_its_stages(self):
        self.assertEqual(ro.Options().stages[0], "brief")
        self.assertEqual(ro.Options((("profile", "quick"),)).stages, ("impl", "test_guide"))
        self.assertEqual(ro.Options((("profile", "review"),)).stages, ("branch_review",))

    def test_stored_options_survive_a_round_trip(self):
        options = split("relay: group=ui", "relay: pause=after").options

        self.assertEqual(ro.Options.from_json(options.to_json()), options)

    def test_a_stored_key_that_no_longer_exists_is_ignored(self):
        self.assertEqual(ro.Options.from_json({"old": "value"}), ro.Options())


if __name__ == "__main__":
    unittest.main()
