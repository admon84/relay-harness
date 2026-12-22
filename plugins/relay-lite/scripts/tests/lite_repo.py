"""A temporary repository and fake agents, so that a test can run a queue with no model call."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lite_run as lr  # noqa: E402

SESSION = "session-1"


class RepositoryTest(unittest.TestCase):
    """A real repository on the branch `dev`, isolated from the git settings of the user."""

    QUEUE = "- [ ] Add A\n"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "repo"
        self.root.mkdir()
        environment = patch.dict(
            os.environ,
            {
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            },
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.git("init", "-q", "-b", "main")
        self.write("app.txt", "one\n")
        self.write(".gitignore", "*.log\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "Start")
        self.git("switch", "-q", "-c", "dev")
        self.write("QUEUE.md", self.QUEUE)

    def git(self, *args):
        result = subprocess.run(
            ["git", "-c", "core.quotepath=off", *args], cwd=self.root, check=True, capture_output=True, text=True, encoding="utf-8"
        )
        return result.stdout.strip()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def read(self, name):
        return (self.root / name).read_text(encoding="utf-8")

    def commits(self, ref="HEAD"):
        """The subjects of the commits of the run, oldest first."""
        return self.git("log", "--reverse", "--format=%s", f"main..{ref}").splitlines()

    def files_of(self, ref="HEAD"):
        return self.git("show", "--name-only", "--format=", "--no-renames", ref).splitlines()

    def start(self, session=SESSION, limit=None):
        return lr.start(self.root, session, limit)

    def step(self, report=None, session=SESSION):
        return lr.step(self.root, session, report)

    def item_folder(self, action):
        return Path(re.search(r"(?m)^Item folder: (.+)$", action["prompt"]).group(1))

    def item_state(self, item_id):
        return json.loads(self.read(f".relay-lite/items/{item_id}/state.json"))

    def stage_of(self, action):
        return action["description"].split()[1].rstrip(":") if "/" in action["description"] else "finish"

    def agent(self, action, verdict=None, files=None, evidence="app.txt:1"):
        """Do the file work of the agent that `action` names, and return the last line of its report.

        `files` maps a path to the text that the implementer writes there, or to None to delete it.
        """
        name = action["agent"].removeprefix("relay-lite:")
        if name == "finisher":
            folder = Path(re.search(r"(?m)^Run folder: (.+)$", action["prompt"]).group(1))
            steps = "# Test steps\n\n## Start\n\n```sh\n# build first\n```\n\n1. Open the app.\n"
            (folder / "test-steps.md").write_text(steps, encoding="utf-8")
            return f"STATUS: {verdict or 'done'}"
        folder = self.item_folder(action)
        if name == "planner":
            (folder / "plan.md").write_text("# Plan\n", encoding="utf-8")
        elif name == "implementer":
            default = {f"{folder.name}.txt": f"{action['prompt']}\n"}
            for path, text in (default if files is None else files).items():
                if text is None:
                    (self.root / path).unlink()
                else:
                    self.write(path, text)
        elif name == "reviewer":
            number = re.search(r"(?m)^Round: (\d+)$", action["prompt"]).group(1)
            with (folder / "review.md").open("a", encoding="utf-8") as review:
                review.write(
                    f"## Round {number}\n\n| Criterion | Result | Evidence |\n|---|---|---|\n"
                    f"| It works | {verdict or 'pass'} | {evidence} |\n\n"
                )
            return f"STATUS: {verdict or 'pass'}"
        return f"STATUS: {verdict or 'done'}"

    def play(self, action, verdicts=()):
        """Run the loop to its end, with `verdicts` for the reviews in order. Return the stages and the end."""
        stages, reviews = [], iter(verdicts)
        while action["action"] == "agent":
            stages.append(self.stage_of(action))
            verdict = next(reviews, None) if action["agent"].endswith("reviewer") else None
            action = self.step(self.agent(action, verdict))
        return stages, action
