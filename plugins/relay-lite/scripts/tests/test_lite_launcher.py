import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from lite_repo import RepositoryTest

LAUNCHER = Path(__file__).resolve().parents[2] / "bin" / "relay-lite"
SH = shutil.which("sh")


@unittest.skipUnless(SH, "needs a POSIX shell")
class LauncherTest(RepositoryTest):
    def run_launcher(self, *args, stdin="", path=None):
        env = {**os.environ, "PATH": path} if path else None
        return subprocess.run(
            [SH, LAUNCHER.as_posix(), *args],
            cwd=self.root,
            env=env,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def fake_command(self, name, body):
        folder = self.root.parent / "bin"
        folder.mkdir(exist_ok=True)
        command = folder / name
        command.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8", newline="\n")
        command.chmod(0o755)
        return os.pathsep.join([str(folder), os.environ["PATH"]])

    def test_takes_an_item_with_quotes_on_standard_input(self):
        result = self.run_launcher("add", stdin="Say \"hello\" to the user's café\n")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"added": "Say \"hello\" to the user's café"})

    def test_takes_a_result_with_quotes_on_standard_input(self):
        self.run_launcher("start", "--owner", "s1")
        self.run_launcher("step", "--owner", "s1")

        report = "STATUS: blocked - the key 'api' isn't \"set\""
        result = self.run_launcher("step", "--owner", "s1", "--result", stdin=report)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("isn't \"set\"", json.loads(result.stdout)["report"])

    def test_prints_the_error_of_the_script(self):
        result = self.run_launcher("stop")

        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), "relay-lite: no run is active")

    def test_refuses_a_folder_inside_the_checkout(self):
        (self.root / "inner").mkdir()
        self.root = self.root / "inner"

        result = self.run_launcher("status")

        self.assertEqual(result.returncode, 1)
        self.assertIn("not the top folder", result.stderr)

    def test_falls_back_to_python_when_python3_does_not_work(self):
        self.fake_command("python3", "exit 49")
        path = self.fake_command("python", f'exec "{Path(sys.executable).as_posix()}" "$@"')

        result = self.run_launcher("status", path=path)

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_reports_that_no_python_works(self):
        self.fake_command("python3", "exit 49")
        path = self.fake_command("python", "exit 49")

        result = self.run_launcher("status", path=path)

        self.assertEqual(result.returncode, 127)
        self.assertIn("no working Python 3", result.stderr)


if __name__ == "__main__":
    unittest.main()
