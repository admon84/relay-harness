import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_budget as rb  # noqa: E402

NOW = 1_800_000_000.0


def session(cost=10.0, five=0.0, seven=0.0, age=0.0):
    return rb.Session(cost, five, seven, NOW - age)


class SessionTests(unittest.TestCase):
    def test_a_fresh_file_gives_the_session(self):
        text = json.dumps({"cost_usd": 1.5, "five_hour": 40, "seven_day": 7, "at": (NOW - 5) * 1000})
        self.assertEqual(rb.parse_session(text, NOW), rb.Session(1.5, 40.0, 7.0, NOW - 5))

    def test_an_old_file_means_the_hooks_module_stopped_and_gives_nothing(self):
        text = json.dumps({"cost_usd": 1.5, "at": (NOW - rb.SESSION_STALE_SECONDS - 1) * 1000})
        self.assertIsNone(rb.parse_session(text, NOW))

    def test_a_file_that_is_not_usable_gives_nothing(self):
        for text in ("", "[]", "{}", '{"cost_usd": "x", "at": 1}', '{"cost_usd": 1}'):
            self.assertIsNone(rb.parse_session(text, NOW), text)

    def test_the_windows_are_optional(self):
        text = json.dumps({"cost_usd": 1.5, "at": NOW * 1000})
        self.assertEqual(rb.parse_session(text, NOW).five_hour, 0.0)

    def test_the_file_is_in_the_git_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".git").mkdir()
            self.assertIsNone(rb.read_session(root, NOW))
            rb.session_path(root).parent.mkdir()
            rb.session_path(root).write_text(json.dumps({"cost_usd": 2, "at": NOW * 1000}), encoding="utf-8")
            self.assertEqual(rb.read_session(root, NOW).cost_usd, 2.0)
            self.assertEqual(rb.session_path(root), root / ".git" / "relay" / "session.json")


class SettingsTests(unittest.TestCase):
    def test_no_budget_is_the_default(self):
        self.assertEqual(rb.budget_settings({}, None), (None, rb.DEFAULT_ITEM_COST_USD))

    def test_the_configuration_sets_the_budget_and_the_estimate(self):
        config = {"max_cost_usd": 10, "item_cost_estimate_usd": 1.5}
        self.assertEqual(rb.budget_settings(config, None), (10.0, 1.5))

    def test_the_flag_replaces_the_configuration(self):
        self.assertEqual(rb.budget_settings({"max_cost_usd": 10}, 4.0)[0], 4.0)

    def test_a_bad_value_is_refused_and_names_its_source(self):
        for config, flag, source in (
            ({"max_cost_usd": 0}, None, "max_cost_usd"),
            ({"max_cost_usd": "5"}, None, "max_cost_usd"),
            ({"max_cost_usd": True}, None, "max_cost_usd"),
            ({}, -1.0, "--budget"),
            ({"item_cost_estimate_usd": 0}, None, "item_cost_estimate_usd"),
        ):
            with self.assertRaisesRegex(rb.BudgetError, source):
                rb.budget_settings(config, flag)


class BudgetTests(unittest.TestCase):
    BUDGET = rb.Budget(limit_usd=10.0, estimate_usd=2.0, base_usd=100.0)

    def test_spending_counts_from_the_start_of_the_run(self):
        self.assertEqual(rb.spent_usd(self.BUDGET, session(cost=103.5)), 3.5)
        self.assertEqual(rb.spent_usd(self.BUDGET, session(cost=99.0)), 0.0)

    def test_no_budget_never_blocks(self):
        self.assertIsNone(rb.begin_blocker(None, None, 0))

    def test_an_unreadable_session_blocks_new_items(self):
        self.assertIn("not readable", rb.begin_blocker(self.BUDGET, None, 0))

    def test_the_setting_is_the_estimate_until_an_item_ended(self):
        self.assertIsNone(rb.begin_blocker(self.BUDGET, session(cost=108.0), 0))
        self.assertIn("$1.00 remain", rb.begin_blocker(self.BUDGET, session(cost=109.0), 0))

    def test_after_items_ended_the_estimate_is_their_average(self):
        self.assertEqual(rb.item_estimate(self.BUDGET, 6.0, 3), 2.0)
        self.assertIsNone(rb.begin_blocker(self.BUDGET, session(cost=106.0), 3))
        self.assertIn("about $4.00", rb.begin_blocker(self.BUDGET, session(cost=108.0), 2))


class BrakeTests(unittest.TestCase):
    def test_no_data_or_a_low_share_keeps_the_limit(self):
        self.assertEqual(rb.brake_limit(3, None), (3, None))
        self.assertEqual(rb.brake_limit(3, session(five=79, seven=10)), (3, None))

    def test_from_80_percent_one_item_less_runs(self):
        limit, reason = rb.brake_limit(3, session(five=80))
        self.assertEqual(limit, 2)
        self.assertIn("80%", reason)

    def test_the_worse_window_counts(self):
        self.assertEqual(rb.brake_limit(3, session(five=10, seven=85))[0], 2)

    def test_from_95_percent_one_item_runs(self):
        self.assertEqual(rb.brake_limit(5, session(seven=95))[0], 1)

    def test_a_limit_of_one_is_never_lowered_below_one(self):
        self.assertEqual(rb.brake_limit(1, session(five=85))[0], 1)


if __name__ == "__main__":
    unittest.main()
