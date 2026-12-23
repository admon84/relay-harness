"""A run of three items through the launcher, as the run skill drives it, with fake agents."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from lite_repo import SESSION, RepositoryTest

LAUNCHER = Path(__file__).resolve().parents[2] / "bin" / "relay-lite"
SH = shutil.which("sh")


@unittest.skipUnless(SH, "needs a POSIX shell")
class WalkTest(RepositoryTest):
    QUEUE = "# Queue\n\n"

    def relay_lite(self, *args, stdin=""):
        result = subprocess.run(
            [SH, LAUNCHER.as_posix(), *args],
            cwd=self.root,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def start(self):
        return self.relay_lite("start", "--owner", SESSION)

    def step(self, report=None):
        args = ["step", "--owner", SESSION] + ([] if report is None else ["--result"])
        return self.relay_lite(*args, stdin=report or "")

    def outcomes(self):
        """The marker and title of each item in the queue."""
        return [line[2:].split("  <!--")[0] for line in self.read("QUEUE.md").splitlines() if line.startswith("- [")]

    def test_three_items_one_of_them_blocked(self):
        self.git("switch", "-q", "main")
        for body in ("Add a greeting\n", "Add a retry\n", "Add a farewell\nrelay: profile=quick\n"):
            self.relay_lite("add", stdin=body)

        started = self.start()
        stages, done = self.play(self.step(), ["pass", "fail", "fail", "fail", "fail", "pass"])

        greeting, retry, farewell = started["items"]
        self.assertEqual(
            stages,
            ["plan", "implement", "review"]
            + ["plan", "implement", "review", "fix", "review", "fix", "review"]
            + ["implement", "review", "fix", "review", "finish"],
        )
        branch = started["branch"]
        self.assertEqual(branch, f"relay-lite/{started['run']}")
        self.assertEqual(self.commits(), ["Add a greeting", "Add a farewell"])
        self.assertEqual(self.files_of("HEAD~1"), [f"{greeting}.txt"])
        self.assertEqual(self.files_of("HEAD"), [f"{farewell}.txt"])
        self.assertEqual(self.files_of(f"relay-lite/blocked/{retry}"), [f"{retry}.txt"])
        self.assertEqual(self.git("log", "--format=%s", "main"), "Start")
        self.assertEqual(self.outcomes(), ["[x] Add a greeting", "[!] Add a retry", "[x] Add a farewell"])
        self.assertIn("| Add a retry | blocked |  |", done["report"])
        self.assertIn("### Add a retry", done["report"])
        self.assertEqual(self.git("status", "--porcelain"), "?? QUEUE.md")

        self.relay_lite("answer", retry, stdin="Use the client's \"retry\" helper.\n")
        self.start()
        stages, _ = self.play(self.step())

        self.assertEqual(stages, ["implement", "review", "finish"])
        self.assertEqual(self.commits(branch), ["Add a greeting", "Add a farewell", "Add a retry"])
        self.assertEqual(self.outcomes(), ["[x] Add a retry"])


if __name__ == "__main__":
    unittest.main()
