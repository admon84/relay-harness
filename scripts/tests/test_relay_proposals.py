import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_proposals as rp  # noqa: E402

PLAN_LINE = "agents/plan-writer.md: Name the test fixture. Evidence: `04-review.md` round 1."


def source(text=PLAN_LINE, item="a", repo="/repo"):
    return rp.Source(repo, item, text)


def ledger_of(*sources):
    return rp.add_sources(rp.Ledger(), list(sources))


class SplitProposalTests(unittest.TestCase):
    def test_splits_the_file_from_the_change_and_drops_the_evidence(self):
        self.assertEqual(rp.split_proposal(PLAN_LINE), ("agents/plan-writer.md", "Name the test fixture."))

    def test_file_in_backticks(self):
        self.assertEqual(rp.split_proposal("`agents/reviewer.md`: Read it."), ("agents/reviewer.md", "Read it."))

    def test_change_may_hold_a_colon_and_the_word_evidence(self):
        line = "agents/retro-writer.md: Keep the form: `x. Evidence: y`. Evidence: round 1."
        self.assertEqual(rp.split_proposal(line)[1], "Keep the form: `x. Evidence: y`.")

    def test_line_without_a_file(self):
        self.assertEqual(rp.split_proposal("Say less"), ("", "Say less"))


class AddSourcesTests(unittest.TestCase):
    def test_new_proposal_becomes_an_open_entry(self):
        (entry,) = ledger_of(source()).entries
        self.assertEqual((entry.id, entry.file, entry.text, entry.state), (1, "agents/plan-writer.md", "Name the test fixture.", "open"))
        self.assertEqual(entry.sources, (source(),))

    def test_second_import_adds_nothing(self):
        ledger = ledger_of(source())
        self.assertEqual(rp.add_sources(ledger, [source()]), ledger)

    def test_equal_text_with_other_evidence_joins_the_entry(self):
        other = source("agents/plan-writer.md: Name the test fixture. Evidence: 05-quality.md.", item="b")
        (entry,) = ledger_of(source(), other).entries
        self.assertEqual(entry.sources, (source(), other))

    def test_same_change_for_another_file_is_a_new_entry(self):
        other = source("agents/reviewer.md: Name the test fixture.")
        self.assertEqual([entry.id for entry in ledger_of(source(), other).entries], [1, 2])

    def test_new_source_does_not_reopen_a_decided_entry(self):
        ledger = rp.set_state(ledger_of(source()), 1, "rejected")
        (entry,) = rp.add_sources(ledger, [source(item="b")]).entries
        self.assertEqual((entry.state, len(entry.sources)), ("rejected", 2))


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.first = source()
        self.second = source("agents/reviewer.md: Look for the fixture.", item="b")
        self.ledger = ledger_of(self.first, self.second)

    def test_moves_the_sources_and_removes_the_entry(self):
        (entry,) = rp.merge_entries(self.ledger, 2, 1).entries
        self.assertEqual((entry.id, entry.file), (1, "agents/plan-writer.md"))
        self.assertEqual(entry.sources, (self.first, self.second))

    def test_merged_wording_keeps_joining_the_target(self):
        merged = rp.merge_entries(self.ledger, 2, 1)
        self.assertEqual(rp.add_sources(merged, [self.first, self.second]), merged)
        (entry,) = rp.add_sources(merged, [rp.Source("/other", "c", self.second.text)]).entries
        self.assertEqual(len(entry.sources), 3)

    def test_id_of_a_removed_entry_is_not_used_again(self):
        merged = rp.merge_entries(self.ledger, 2, 1)
        added = rp.add_sources(merged, [source("agents/implementer.md: Other.")])
        self.assertEqual([entry.id for entry in added.entries], [1, 3])

    def test_keeps_both_notes(self):
        noted = rp.set_state(self.ledger, 1, "open", "first")
        noted = rp.set_state(noted, 2, "open", "second")
        self.assertEqual(rp.merge_entries(noted, 2, 1).entry(1).note, "first; second")

    def test_refuses_to_drop_a_decision(self):
        decided = rp.set_state(self.ledger, 2, "rejected")
        with self.assertRaises(rp.ProposalError):
            rp.merge_entries(decided, 2, 1)

    def test_open_entry_takes_the_decision_of_its_target(self):
        decided = rp.set_state(self.ledger, 1, "applied")
        self.assertEqual(rp.merge_entries(decided, 2, 1).entry(1).state, "applied")

    def test_rejects_itself_and_unknown_ids(self):
        for ids in ((1, 1), (9, 1), (1, 9)):
            with self.subTest(ids=ids), self.assertRaises(rp.ProposalError):
                rp.merge_entries(self.ledger, *ids)


class SetStateTests(unittest.TestCase):
    def test_note_stays_when_not_given(self):
        ledger = rp.set_state(ledger_of(source()), 1, "applied", "in 0.8.0")
        entry = rp.set_state(ledger, 1, "open").entry(1)
        self.assertEqual((entry.state, entry.note), ("open", "in 0.8.0"))


class ProposalsPathTests(unittest.TestCase):
    def test_default_is_in_the_home_folder(self):
        self.assertEqual(rp.proposals_path({}), Path.home() / ".claude" / "relay" / "proposals.json")

    def test_environment_variable_changes_it(self):
        self.assertEqual(rp.proposals_path({rp.PROPOSALS_ENV: "x.json"}), Path("x.json"))


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.list_file = self.root / "home" / "proposals.json"
        self.repo = self.root / "repo"
        self.write_retro("2026-12-06-a", "- " + PLAN_LINE + "\n- agents/reviewer.md: Read the count.")
        self.write_retro("2026-12-06-b", "None.")

    def write_retro(self, item, proposals):
        folder = self.repo / ".relay" / "items" / item
        folder.mkdir(parents=True)
        (folder / "07-retro.md").write_text(
            f"# Retro: x\n\n## Lessons added\n\n- not a proposal\n\n## Prompt proposals\n\n{proposals}\n",
            encoding="utf-8",
        )

    def call(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rp.main(list(args), env={rp.PROPOSALS_ENV: str(self.list_file)})
        return code, out.getvalue(), err.getvalue()

    def listed(self, *args):
        return json.loads(self.call("list", *args)[1])

    def test_import_list_merge_and_set(self):
        code, out, _ = self.call("import", "--root", str(self.repo))
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(out), {"file": str(self.list_file), "new_proposals": 2, "new_sources": 2}
        )
        first = self.listed()[0]["sources"][0]
        self.assertEqual((first["repo"], first["item"]), (self.repo.resolve().as_posix(), "2026-12-06-a"))

        self.assertEqual(json.loads(self.call("import", "--root", str(self.repo))[1])["new_sources"], 0)
        self.assertEqual(self.call("merge", "2", "1")[0], 0)
        self.assertEqual(self.call("set", "1", "applied", "--note", "done")[0], 0)
        self.assertEqual(self.listed(), [])
        (entry,) = self.listed("--all")
        self.assertEqual((entry["state"], entry["note"], len(entry["sources"])), ("applied", "done", 2))

    def test_list_without_a_file_is_empty_and_writes_nothing(self):
        self.assertEqual(self.listed(), [])
        self.assertFalse(self.list_file.exists())

    def test_import_needs_a_repository_with_items(self):
        code, _, err = self.call("import", "--root", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("has no Relay items", err)
        self.assertFalse(self.list_file.exists())

    def test_broken_list_file_is_not_overwritten(self):
        self.list_file.parent.mkdir(parents=True)
        for text in ("{not json", '{"entries": [{}], "next_id": 1}'):
            with self.subTest(text=text):
                self.list_file.write_text(text, encoding="utf-8")
                code, _, err = self.call("import", "--root", str(self.repo))
                self.assertEqual(code, 1)
                self.assertIn("cannot read", err)
                self.assertEqual(self.list_file.read_text(encoding="utf-8"), text)


if __name__ == "__main__":
    unittest.main()
