"""The review agents find the work-in-progress commit of an item by the message that the run skill gives it."""
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
AGENTS_THAT_READ_CHANGES = ("reviewer", "quality-reviewer", "test-guide-writer")
ITEM_ID = "2026-12-06-add"
# No user configuration, so that signing, hooks, and the like cannot change the result.
GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


def find_one(pattern: str, path: Path) -> str:
    matches = re.findall(pattern, path.read_text(encoding="utf-8"))
    if len(matches) != 1:
        raise AssertionError(f"expected one match of {pattern} in {path}, found {len(matches)}")
    return matches[0]


def wip_message() -> str:
    return find_one(r"message `(relay: wip <id> [^`]*)`", PLUGIN / "skills" / "run" / "SKILL.md")


def search_command(agent: str) -> str:
    return find_one(r"`(git log [^`]*--grep=[^`]*)`", PLUGIN / "agents" / f"{agent}.md")


@unittest.skipUnless(shutil.which("git"), "needs git")
class WipCommitSearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = temp.name
        self.git("init", "--quiet")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.repo, env=GIT_ENV, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, message: str) -> str:
        self.git("commit", "--quiet", "--allow-empty", "-m", message)
        return self.git("rev-parse", "--short", "HEAD")

    def search(self, agent: str) -> list[str]:
        args = shlex.split(search_command(agent).replace("<item id>", ITEM_ID))
        return self.git(*args[1:]).split()

    def commit_history(self) -> str:
        """Commits that a run can make around one item. Return the hash of its work-in-progress commit."""
        wip = self.commit(wip_message().replace("<id>", ITEM_ID))
        self.commit(wip_message().replace("<id>", f"{ITEM_ID}-2"))  # an item whose id starts the same
        self.commit(f"relay: stop {ITEM_ID}")
        self.commit(f"relay: {ITEM_ID}\n\nAdd a thing")
        return wip

    def test_each_agent_finds_only_the_wip_commit_of_the_item(self):
        wip = self.commit_history()
        for agent in AGENTS_THAT_READ_CHANGES:
            with self.subTest(agent=agent):
                self.assertEqual(self.search(agent), [wip])

    def test_search_ignores_the_configured_pattern_type(self):
        wip = self.commit_history()
        self.git("config", "grep.patternType", "extended")
        for agent in AGENTS_THAT_READ_CHANGES:
            with self.subTest(agent=agent):
                self.assertEqual(self.search(agent), [wip])


if __name__ == "__main__":
    unittest.main()
