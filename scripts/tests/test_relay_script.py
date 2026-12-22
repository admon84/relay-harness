import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

WRAPPER = Path(__file__).resolve().parents[2] / "bin" / "relay-script"
SH = shutil.which("sh")


@unittest.skipUnless(SH, "needs a POSIX shell")
class RelayScriptTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_wrapper(self, *args, path=None):
        env = {**os.environ, "PATH": path} if path else None
        return subprocess.run(
            [SH, WRAPPER.as_posix(), *args],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def fake_command(self, name, body):
        command = self.root / name
        command.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8", newline="\n")
        command.chmod(0o755)

    def path_with_fakes(self):
        return os.pathsep.join([str(self.root), os.environ["PATH"]])

    def test_runs_the_named_script(self):
        (self.root / "QUEUE.md").write_text("- [ ] One item\n", encoding="utf-8")

        result = self.run_wrapper("queue", "list")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([item["title"] for item in json.loads(result.stdout)], ["One item"])

    def test_runs_the_proposals_script(self):
        with patch.dict(os.environ, {"RELAY_PROPOSALS_FILE": str(self.root / "proposals.json")}):
            result = self.run_wrapper("proposals", "list")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [])

    def test_runs_the_instructions_script(self):
        result = self.run_wrapper("instructions")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {})

    def test_runs_the_lessons_script(self):
        result = self.run_wrapper("lessons", "check")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("0 lessons", result.stdout)

    def test_runs_the_plan_script(self):
        result = self.run_wrapper("plan", "--session", "s1", "approve", "missing")

        self.assertEqual(result.returncode, 1)
        self.assertIn("no queue item has the id missing", result.stderr)

    def test_rejects_an_unknown_script(self):
        result = self.run_wrapper("other")

        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)

    def test_falls_back_to_python_when_python3_does_not_work(self):
        self.fake_command("python3", "exit 49")
        self.fake_command("python", f'exec "{Path(sys.executable).as_posix()}" "$@"')

        result = self.run_wrapper("queue", "list", path=self.path_with_fakes())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [])

    def test_reports_that_no_python_works(self):
        self.fake_command("python3", "exit 49")
        self.fake_command("python", "exit 49")

        result = self.run_wrapper("queue", "list", path=self.path_with_fakes())

        self.assertEqual(result.returncode, 127)
        self.assertIn("no working Python 3", result.stderr)


if __name__ == "__main__":
    unittest.main()
