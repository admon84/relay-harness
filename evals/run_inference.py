#!/usr/bin/env python3
"""Run the inference cases of `/relay:add`. Each case is a paid model call.

A unit test cannot cover a prompt, so each case runs the skill of this checkout in
`claude -p` on a new scratch repository, and then reads the queue that it left.
`claude plugin eval` does this too, but it cannot run shell commands on native Windows.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

import relay_queue as rq  # noqa: E402

CASES_FILE = Path(__file__).with_name("cases.json")
# The installed copy has the same name. It is switched off so that it cannot answer.
INSTALLED_PLUGIN = "relay@relay-harness"
CALL_TIMEOUT_SECONDS = 300
MAX_CALL_COST_USD = 0.60
LOCAL_BRANCH = "feature/export-fix"
REMOTE_BRANCH = "origin/sam/date-filter"
QUEUE = """# Queue

- [ ] Rename the export button label
      relay: group=export-polish
- [ ] Add pagination to the users table
"""


@dataclass(frozen=True)
class Outcome:
    """What one call did, as the session reported it."""

    reply: str
    cost_usd: float
    plugin_paths: tuple[str, ...]  # of the plugins named `relay`
    asked: bool  # it called AskUserQuestion
    denials: int
    own_add: bool  # `queue add` of this checkout printed where an item went


def git(root: Path, *args: str) -> None:
    identity = ("-c", "user.name=Eval", "-c", "user.email=eval@example.com")
    subprocess.run(["git", *identity, *args], cwd=root, check=True, capture_output=True)


def make_repository(root: Path) -> None:
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "QUEUE.md").write_text(QUEUE, encoding="utf-8", newline="\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "Start")
    git(root, "branch", LOCAL_BRANCH)
    git(root, "update-ref", f"refs/remotes/{REMOTE_BRANCH}", "HEAD")


def environment() -> dict[str, str]:
    """The environment of a test session, without other copies of `relay-script` on PATH.

    A session that Claude Code started has the installed Relay on PATH. A test session
    inherits it, and that script then answers in place of the one of this checkout.
    """
    own = PLUGIN_ROOT / "bin"
    entries = os.environ.get("PATH", "").split(os.pathsep)
    kept = [
        entry for entry in entries
        if not (entry and (Path(entry) / "relay-script").is_file() and Path(entry).resolve() != own)
    ]
    return {**os.environ, "PATH": os.pathsep.join(kept)}


def read_outcome(output: str) -> Outcome:
    """Read the `stream-json` output of one `claude -p` call."""
    messages = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    init = next(m for m in messages if m.get("type") == "system" and m.get("subtype") == "init")
    result = next(m for m in messages if m.get("type") == "result")
    blocks = [
        block
        for m in messages
        if m.get("type") in ("assistant", "user") and isinstance(m["message"]["content"], list)
        for block in m["message"]["content"]
    ]
    return Outcome(
        reply=result.get("result", ""),
        cost_usd=result.get("total_cost_usd", 0.0),
        plugin_paths=tuple(p["path"] for p in init.get("plugins", []) if p["name"] == "relay"),
        asked=any(b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion" for b in blocks),
        denials=len(result.get("permission_denials", [])),
        # The skill text names the field too, so only the results of tool calls count.
        own_add=any(b.get("type") == "tool_result" and "after_pauses" in json.dumps(b) for b in blocks),
    )


def words(text: str) -> list[str]:
    return [word.strip(".,") for word in text.split()]


def problems(case: dict, queue_text: str, outcome: Outcome) -> list[str]:
    """Why the case failed. An empty list means that it passed."""
    found = []
    if [Path(path).resolve() for path in outcome.plugin_paths] != [PLUGIN_ROOT]:
        found.append(f"the session loaded relay from {outcome.plugin_paths}, not from {PLUGIN_ROOT}")
    old = {item.title for item in rq.parse_items(rq.split_lines(QUEUE))}
    items = rq.parse_items(rq.split_lines(queue_text))
    new = [item for item in items if item.title not in old]
    options = [item.parsed.options.to_json() for item in new]
    if options != case["options"]:
        found.append(f"new items have options {options}, expected {case['options']}")
    if new and not outcome.own_add:
        found.append("an item was added, but not by the `relay-script` of this checkout")
    if len(new) == 1:
        added = " ".join((new[0].title, *new[0].parsed.text))
        if words(added) != words(case["text"]):
            found.append(f"the words changed: {added!r}")
        if "above" in case:
            titles = [item.title for item in items]
            if titles.index(new[0].title) > titles.index(case["above"]):
                found.append(f"the new item is not above {case['above']!r}")
    if "reply_has" in case and not re.search(case["reply_has"], outcome.reply, re.IGNORECASE):
        found.append(f"the reply does not match {case['reply_has']!r}")
    if "reply_lacks" in case and re.search(case["reply_lacks"], outcome.reply, re.IGNORECASE):
        found.append(f"the reply matches {case['reply_lacks']!r}")
    return found


def call_skill(claude: list[str], root: Path, settings: Path, prompt: str, plain: bool, model: str | None) -> str:
    command = [
        *claude, "-p",
        "--plugin-dir", str(PLUGIN_ROOT),
        "--settings", str(settings),
        "--allowedTools", "Bash(relay-script *)",
        "--output-format", "stream-json", "--verbose",
        "--max-budget-usd", str(MAX_CALL_COST_USD),
    ]
    if not plain:
        command += ["--permission-prompts", "none"]  # nobody can answer, and the question tool is removed
    if model:
        command += ["--model", model]
    # The prompt goes on standard input, so that no shell reads its quotes.
    result = subprocess.run(
        command, cwd=root, input=prompt, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=CALL_TIMEOUT_SECONDS, env=environment(),
    )
    if '"type":"result"' not in result.stdout:
        raise RuntimeError(f"claude failed with code {result.returncode}: {result.stderr.strip()}")
    return result.stdout


def run_case(case: dict, folder: Path, args: argparse.Namespace) -> tuple[list[str], str, Outcome]:
    root = folder / case["name"]
    make_repository(root)
    settings = folder / "settings.json"
    settings.write_text(json.dumps({"enabledPlugins": {INSTALLED_PLUGIN: False}}), encoding="utf-8")
    prompt = " ".join(part for part in ("/relay:add", case.get("flags"), case["text"]) if part)
    output = call_skill(args.claude, root, settings, prompt, args.plain, args.model)
    queue_text = (root / "QUEUE.md").read_text(encoding="utf-8")
    outcome = read_outcome(output)
    return problems(case, queue_text, outcome), queue_text, outcome


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--case", type=int, nargs="+", help="the case numbers to run; without it, all")
    parser.add_argument("--max-cost-usd", type=float, default=3.0, help="start no case after this cost")
    parser.add_argument("--model", help="the model of the test session")
    parser.add_argument("--plain", action="store_true", help="leave out --permission-prompts none")
    parser.add_argument("--show", action="store_true", help="print each reply and queue")
    parser.add_argument(
        "--claude", nargs="+", default=[shutil.which("claude") or "claude"], help="the command that starts Claude Code"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    cases = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    chosen = [case for case in cases if args.case is None or case["number"] in args.case]
    spent, failed = 0.0, 0
    with tempfile.TemporaryDirectory(prefix="relay-eval-", ignore_cleanup_errors=True) as temp:
        for case in chosen:
            if spent >= args.max_cost_usd:
                print(f"stopped before case {case['number']}: the cost limit is reached")
                failed += 1
                break
            found, queue_text, outcome = run_case(case, Path(temp), args)
            spent += outcome.cost_usd
            failed += bool(found)
            print(
                f"{'FAIL' if found else 'pass'} {case['number']:>2} {case['name']}"
                f" (${outcome.cost_usd:.2f}, asked: {outcome.asked}, denied: {outcome.denials})"
            )
            for problem in found:
                print(f"       {problem}")
            if args.show:
                print(f"--- reply\n{outcome.reply}\n--- queue\n{queue_text}")
    print(f"{len(chosen)} cases, {failed} failed, ${spent:.2f}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
