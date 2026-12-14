#!/usr/bin/env python3
"""Pick the repository lessons that apply to some files, and check the lessons file.

`.relay/lessons.md` holds one `##` section for each lesson. A line `Paths: <globs>`
under the heading says which files the lesson is about, or `Paths: all`. An agent
reads only the lessons that match the files of its item, so that a long file costs
no context for work that it does not touch.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

import relay_queue as rq

LESSONS_FILE = Path(".relay") / "lessons.md"
SCOPE_FILE = "scope.json"
# The file is read by about five agents for each item, so it must stay short. A lesson that
# does not fit is merged into another one or removed by the retro writer, not added.
LIMIT_LINES = 250
ALL = "all"
_PATHS_PREFIX = "paths:"
_SOURCE_PREFIX = "source:"


class LessonsError(Exception):
    """An input that the script cannot use. The message is for the agent that called it."""


@dataclass(frozen=True)
class Lesson:
    title: str
    lines: tuple[str, ...]  # the heading and everything under it

    @property
    def text(self) -> str:
        return "\n".join(self.lines).strip()

    def _tag_line(self, prefix: str) -> str | None:
        for line in self.lines[1:]:
            if line.strip().lower().startswith(prefix):
                return line.strip()[len(prefix):].strip()
        return None

    @property
    def paths(self) -> tuple[str, ...] | None:
        """The globs of the `Paths:` line, or None if the lesson has no such line."""
        value = self._tag_line(_PATHS_PREFIX)
        if value is None:
            return None
        return tuple(glob.strip() for glob in value.split(",") if glob.strip())

    @property
    def has_source(self) -> bool:
        return bool(self._tag_line(_SOURCE_PREFIX))

    def applies_to(self, files: list[str]) -> bool:
        """An untagged lesson applies to every item, so an old file works before it is tagged."""
        paths = self.paths
        if not paths or any(glob.lower() == ALL for glob in paths):
            return True
        return any(_matches(file, glob) for file in files for glob in paths)


def _normalize(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./")


def _matches(file: str, glob: str) -> bool:
    """`*` also matches `/`, so `**` needs no meaning of its own. A glob that ends with `/` names a whole folder."""
    glob = _normalize(glob).replace("**/", "").replace("**", "*")
    return fnmatchcase(_normalize(file), f"{glob}*" if glob.endswith("/") else glob)


def parse_lessons(text: str) -> list[Lesson]:
    """The lessons of a file. Text above the first `##` heading is not a lesson."""
    sections: list[list[str]] = []
    for line in text.splitlines():
        if line.startswith("## "):
            sections.append([line])
        elif sections:
            sections[-1].append(line)
    return [Lesson(title=section[0][3:].strip(), lines=tuple(section)) for section in sections]


def read_lessons(path: Path) -> tuple[list[Lesson], int]:
    """The lessons of the file and its line count. A missing file has no lessons."""
    try:
        text = rq.read_queue(path)
    except UnicodeDecodeError as error:
        raise LessonsError(f"cannot read {path}: {error}") from error
    return parse_lessons(text), len(text.splitlines())


def select(lessons: list[Lesson], files: list[str]) -> str:
    """The text of each lesson that applies to `files`. With no file, only the index of the rest."""
    if not files:
        everywhere = [lesson for lesson in lessons if lesson.applies_to([])]
        others = [lesson for lesson in lessons if lesson not in everywhere]
        parts = [lesson.text for lesson in everywhere]
        if others:
            index = [f"- {lesson.title} (Paths: {', '.join(lesson.paths or ())})" for lesson in others]
            parts.append("Other lessons. Run `select --files <files>` to read the ones that apply:\n" + "\n".join(index))
        return "\n\n".join(parts)
    chosen = [lesson for lesson in lessons if lesson.applies_to(files)]
    parts = [lesson.text for lesson in chosen]
    skipped = len(lessons) - len(chosen)
    if skipped:
        parts.append(f"{skipped} other lessons are about other paths, and are not shown.")
    return "\n\n".join(parts)


def check(lessons: list[Lesson], line_count: int) -> list[str]:
    """The problems that make a lessons file hard to use. An empty list means that it is fine."""
    problems = []
    seen: set[str] = set()
    for lesson in lessons:
        if lesson.paths is None:
            problems.append(f'"{lesson.title}": no `Paths:` line. Use `Paths: all` if it applies everywhere')
        elif not lesson.paths:
            problems.append(f'"{lesson.title}": the `Paths:` line is empty')
        if not lesson.has_source:
            problems.append(f'"{lesson.title}": no `Source:` line')
        if lesson.title.casefold() in seen:
            problems.append(f'"{lesson.title}": the title is in the file twice. Merge the two lessons')
        seen.add(lesson.title.casefold())
    if line_count > LIMIT_LINES:
        problems.append(
            f"the file has {line_count} lines, and the limit is {LIMIT_LINES}."
            " Merge lessons about the same topic, or remove one that is no longer true"
        )
    return problems


def scope_files(item_folder: Path) -> list[str]:
    path = item_folder / SCOPE_FILE
    try:
        files = json.loads(path.read_text(encoding="utf-8-sig"))["files"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise LessonsError(f"cannot read the files in {path}: {error}. Give the files with --files") from error
    if not isinstance(files, list) or not all(isinstance(file, str) for file in files):
        raise LessonsError(f"{path}: files must be a list of paths. Give the files with --files")
    return files


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", type=Path, default=LESSONS_FILE, help="lessons file path")
    commands = parser.add_subparsers(dest="command", required=True)
    pick = commands.add_parser("select", help="print the lessons that apply to the files")
    pick.add_argument("--files", nargs="*", default=[], help="paths from the repository root")
    pick.add_argument("--item", type=Path, help="an item folder; its scope.json names the files")
    commands.add_parser("check", help="find problems in the file, and fail if there is one")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        lessons, line_count = read_lessons(args.file)
        if args.command == "select":
            files = args.files + (scope_files(args.item) if args.item else [])
            print(select(lessons, files))
            return 0
        problems = check(lessons, line_count)
    except LessonsError as error:
        print(f"relay_lessons.py: {error}", file=sys.stderr)
        return 1
    if problems:
        print(f"relay_lessons.py: {args.file} has {len(problems)} problems:", file=sys.stderr)
        print("\n".join(f"- {problem}" for problem in problems), file=sys.stderr)
        return 1
    print(f"{len(lessons)} lessons, {line_count} lines, limit {LIMIT_LINES}")
    return 0


if __name__ == "__main__":
    rq.use_utf8_streams()
    sys.exit(main())
