#!/usr/bin/env python3
"""Read the steps that a project adds to a Relay run, from `.relay/instructions.md`.

Each `##` heading names a hook point, a fixed moment in a run, and the Markdown
under it is the step. A bad heading is an error, because a typing error must not
silently skip a step.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import relay_queue as rq

INSTRUCTIONS_FILE = Path(".relay") / "instructions.md"
BEFORE_RUN = "Before run"
AFTER_RUN = "After run"
HOOK_POINTS = (BEFORE_RUN, AFTER_RUN)

_HOOK_BY_LOWER_NAME = {name.lower(): name for name in HOOK_POINTS}
# The space after `##` is optional here, so that `##After run` is not read as plain text.
_HEADING = re.compile(r" {0,3}##(?!#)(?P<name>.*)")
_CLOSING_HASHES = re.compile(r"\s#+\s*$")
_FENCE = re.compile(r" {0,3}(?P<fence>`{3,}|~{3,})(?P<rest>.*)")


class InstructionsError(Exception):
    """A file that Relay cannot follow. The message is for the user."""


def _next_fence(line: str, fence: str | None) -> str | None:
    """The code fence that is open after `line`, given the one that was open before it."""
    match = _FENCE.match(line)
    if not match:
        return fence
    if fence is None:
        return match["fence"]
    closes = match["fence"].startswith(fence) and not match["rest"].strip()
    return None if closes else fence


def _hook_point(heading_name: str, number: int) -> str:
    name = _CLOSING_HASHES.sub("", heading_name).strip()
    hook = _HOOK_BY_LOWER_NAME.get(name.lower())
    if hook is None:
        raise InstructionsError(
            f"line {number}: `## {name}` is not a hook point. Use {' or '.join(HOOK_POINTS)}"
        )
    return hook


def parse_instructions(text: str) -> dict[str, str]:
    """Return {hook point: step text} for each hook point that has text.

    Text above the first `##` heading is a note for people. A `##` line inside a
    code fence is part of the text.
    """
    sections: dict[str, list[str]] = {}
    body: list[str] | None = None
    fence, fence_line = None, 0
    for number, line in enumerate(text.splitlines(), start=1):
        heading = _HEADING.match(line) if fence is None else None
        if heading:
            hook = _hook_point(heading["name"], number)
            if hook in sections:
                raise InstructionsError(f"line {number}: `## {hook}` is in the file twice")
            body = sections[hook] = []
            continue
        was_open = fence is not None
        fence = _next_fence(line, fence)
        if fence is not None and not was_open:
            fence_line = number
        if body is not None:
            body.append(line)
    if fence is not None:
        # An open fence hides every later heading, so their steps would not run.
        raise InstructionsError(f"line {fence_line}: the code fence is not closed")
    texts = {hook: "\n".join(lines).strip() for hook, lines in sections.items()}
    return {hook: step for hook, step in texts.items() if step}


def read_instructions(path: Path) -> dict[str, str]:
    """The hook points of a project. The file is optional, so a missing one has none."""
    if not path.exists():
        return {}
    try:
        return parse_instructions(path.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, InstructionsError) as error:
        raise InstructionsError(f"cannot use {path}: {error}") from error


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", type=Path, default=INSTRUCTIONS_FILE, help="instructions file path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        rq.print_json(read_instructions(args.file))
    except InstructionsError as error:
        print(f"relay_instructions.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    rq.use_utf8_streams()
    sys.exit(main())
