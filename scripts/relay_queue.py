#!/usr/bin/env python3
"""Read and update the Relay queue file (QUEUE.md).

Only this script writes the queue, one process at a time. A change touches the marker and the id
comment of one item and leaves every other byte of the file as it was, so a
person can keep editing the file by hand between runs.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import asdict, dataclass
from datetime import date
from functools import partial
from pathlib import Path

import relay_git as rg
import relay_options as ro

if os.name == "nt":
    import msvcrt
else:
    import fcntl

DEFAULT_QUEUE_FILE = "QUEUE.md"
DEFAULT_ARCHIVE_FILE = Path(".relay") / "queue-archive.md"
NEW_FILE_HEADER = "# Queue\n\n"
DETAIL_INDENT = " " * 6
SLUG_WORDS = 5
SLUG_MAX_CHARS = 40
REPLACE_ATTEMPTS = 10
REPLACE_RETRY_SECONDS = 0.05
QUEUE_LOCK_FILE = "queue.lock"
LOCK_TIMEOUT_SECONDS = 10.0
LOCK_RETRY_SECONDS = 0.05

STATUS_BY_MARK = {" ": "queued", "~": "in_progress", "x": "done", "!": "blocked"}
PENDING_MARKS = ("~", " ")  # in run order: an item in progress comes first
MARK_BY_FINISH_STATUS = {"done": "x", "blocked": "!"}

_ITEM_LINE = re.compile(r"- \[([ ~x!])\] ")
_ID_COMMENT = re.compile(
    r"\s*<!--\s*id:\s*(?P<id>[A-Za-z0-9][A-Za-z0-9_-]*)\s*(?:;[^>]*?)?-->\s*$"
)
_DONE_HEADING = re.compile(r"#{1,6}\s+Done\s*$", re.IGNORECASE)
_LINE_WITH_ENDING = re.compile(r"[^\n]*\n|[^\n]+")

TargetProblem = Callable[[str], str | None]  # why a review cannot read this branch, or None


class QueueError(Exception):
    """A request that the queue cannot satisfy. The message is for the user."""


@dataclass(frozen=True)
class Item:
    line: int  # 1-based line number of the checkbox line
    first: int  # 0-based index of the checkbox line in the line list
    end: int  # 0-based index after the last detail line
    mark: str
    title: str
    id: str | None
    details: tuple[str, ...]

    @property
    def status(self) -> str:
        return STATUS_BY_MARK[self.mark]

    @property
    def parsed(self) -> ro.Details:
        return ro.split_details(self.details)

    def to_json(self) -> dict:
        parsed = self.parsed
        data = {
            "line": self.line,
            "status": self.status,
            "id": self.id,
            "title": self.title,
            "details": "\n".join(parsed.text),
            "options": parsed.options.to_json(),
        }
        if parsed.problems:
            data["option_problems"] = list(parsed.problems)
        return data


def split_lines(text: str) -> list[str]:
    """Split on newline only, keeping endings, so that joining restores the text."""
    return _LINE_WITH_ENDING.findall(text)


def _strip_eol(line: str) -> tuple[str, str]:
    body = line.rstrip("\r\n")
    return body, line[len(body):]


def _is_detail(line: str) -> bool:
    body, _ = _strip_eol(line)
    return body[:1] in (" ", "\t") and body.strip() != ""


def parse_items(lines: list[str]) -> list[Item]:
    items = []
    index = 0
    while index < len(lines):
        body, _ = _strip_eol(lines[index])
        match = _ITEM_LINE.match(body)
        if not match:
            index += 1
            continue
        rest = body[match.end():]
        id_match = _ID_COMMENT.search(rest)
        title = rest[: id_match.start()] if id_match else rest
        end = index + 1
        while end < len(lines) and _is_detail(lines[end]):
            end += 1
        details = tuple(_strip_eol(line)[0].strip() for line in lines[index + 1 : end])
        items.append(
            Item(
                line=index + 1,
                first=index,
                end=end,
                mark=match.group(1),
                title=title.strip(),
                id=id_match.group("id") if id_match else None,
                details=details,
            )
        )
        index = end
    return items


def pending_items(items: list[Item], skip: frozenset[str] = frozenset()) -> list[Item]:
    """The items still to run, in run order. An in-progress item comes first so that a new run resumes it.

    Items whose id is in `skip` are passed over. A run uses this to leave an
    item in progress (for example with --stop-after) without picking it again.
    """
    return [item for wanted in PENDING_MARKS for item in items if item.mark == wanted and item.id not in skip]


def next_item(items: list[Item], skip: frozenset[str] = frozenset()) -> Item | None:
    return next(iter(pending_items(items, skip)), None)


def _item_problems(item: Item) -> list[str]:
    return [f"line {item.line} ({item.title}): {problem}" for problem in item.parsed.problems]


def _orphan_option_lines(lines: list[str], items: list[Item]) -> list[str]:
    """Option lines that no item owns, for example after a blank line that cuts them off."""
    owned = {index for item in items for index in range(item.first, item.end)}
    return [
        f"line {index + 1}: this `relay:` line belongs to no item. Keep it indented, directly under its item"
        for index, line in enumerate(lines)
        if index not in owned and ro.is_meant_as_option(line)
    ]


def _split_groups(items: list[Item]) -> list[str]:
    """Groups whose items are not next to each other. A gap would change the order of the work."""
    problems = []
    last: dict[str, int] = {}
    in_file_order = [item for item in items if item.mark in PENDING_MARKS]
    for position, item in enumerate(in_file_order):
        group = item.parsed.options.group
        if group is None:
            continue
        if group in last and last[group] != position - 1:
            problems.append(
                f"line {item.line} ({item.title}): the items of group `{group}` must be next to each other in the queue"
            )
        last[group] = position
    return problems


def layout_problems(text: str) -> list[str]:
    """The option problems that no single item holds."""
    lines = split_lines(text)
    items = parse_items(lines)
    return _orphan_option_lines(lines, items) + _split_groups(items)


def queue_problems(text: str) -> list[str]:
    """Everything that stops a run before its first item. Done and blocked items are not tested."""
    items = parse_items(split_lines(text))
    problems = [problem for item in pending_items(items) for problem in _item_problems(item)]
    return problems + layout_problems(text)


def make_slug(title: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", ascii_title.lower())[:SLUG_WORDS]
    return "-".join(words)[:SLUG_MAX_CHARS].strip("-") or "item"


def make_item_id(title: str, today: date, taken: set[str]) -> str:
    base = f"{today.isoformat()}-{make_slug(title)}"
    candidate, count = base, 1
    while candidate in taken:
        count += 1
        candidate = f"{base}-{count}"
    return candidate


def _id_comment(item_id: str, blocked: bool) -> str:
    note = "; see blocked.md" if blocked else ""
    return f"  <!-- id: {item_id}{note} -->"


def _rewrite_item_line(line: str, mark: str, item_id: str, blocked: bool) -> str:
    body, eol = _strip_eol(line)
    rest = body[len("- [x] ") :]
    id_match = _ID_COMMENT.search(rest)
    title = rest[: id_match.start()] if id_match else rest.rstrip()
    return f"- [{mark}] {title}{_id_comment(item_id, blocked)}{eol}"


def _find_by_line(items: list[Item], line: int) -> Item:
    for item in items:
        if item.line == line:
            return item
    raise QueueError(f"line {line} is not the start of a queue item")


def start_item(text: str, line: int, today: date) -> tuple[str, Item]:
    lines = split_lines(text)
    items = parse_items(lines)
    item = _find_by_line(items, line)
    if item.mark == "~":
        return text, item
    if item.mark != " ":
        raise QueueError(f"line {line} is {item.status}, so it cannot start")
    taken = {other.id for other in items if other.id}
    item_id = item.id or make_item_id(item.title, today, taken)
    lines[item.first] = _rewrite_item_line(lines[item.first], "~", item_id, blocked=False)
    new_text = "".join(lines)
    return new_text, _find_by_line(parse_items(split_lines(new_text)), line)


def assign_ids(
    text: str, today: date, limit: int | None = None, line: int | None = None
) -> tuple[str, list[Item]]:
    """Give an id to each of the first `limit` items to run, and keep every mark as it was.

    A run needs the ids of all its items before the first one starts, so that a
    schedule can name them. `start_item` keeps an id that an item already has.
    With `line`, only the item at that line gets an id, wherever it is in the run order.
    """
    lines = split_lines(text)
    items = parse_items(lines)
    chosen = pending_items(items)[:limit] if line is None else [_find_by_line(items, line)]
    taken = {item.id for item in items if item.id}
    for item in chosen:
        if item.id:
            continue
        item_id = make_item_id(item.title, today, taken)
        taken.add(item_id)
        lines[item.first] = _rewrite_item_line(lines[item.first], item.mark, item_id, blocked=False)
    new_text = "".join(lines)
    by_line = {item.line: item for item in parse_items(split_lines(new_text))}
    return new_text, [by_line[item.line] for item in chosen]


def _move_item(text: str, item_id: str, from_mark: str, to_mark: str, verb: str) -> str:
    lines = split_lines(text)
    matches = [item for item in parse_items(lines) if item.id == item_id]
    if not matches:
        raise QueueError(f"no item has the id {item_id}")
    item = matches[0]
    if item.mark != from_mark:
        raise QueueError(f"item {item_id} is {item.status}, so it cannot {verb}")
    lines[item.first] = _rewrite_item_line(lines[item.first], to_mark, item_id, blocked=to_mark == "!")
    return "".join(lines)


def finish_item(text: str, item_id: str, status: str) -> str:
    return _move_item(text, item_id, "~", MARK_BY_FINISH_STATUS[status], "finish")


def reopen_item(text: str, item_id: str) -> str:
    """Take back a `done` mark whose commit failed."""
    return _move_item(text, item_id, "x", "~", "reopen")


def requeue_item(text: str, item_id: str) -> str:
    """Put a blocked item back in the queue. The next run retries it from the item folder."""
    return _move_item(text, item_id, "!", " ", "go back to the queue")


def _detect_eol(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _group_end(items: list[Item], group: str) -> int | None:
    """Where a group ends. A blocked item counts, so that its retry does not split the group."""
    ends = [item.end for item in items if item.mark != "x" and item.parsed.options.group == group]
    return ends[-1] if ends else None


def _insertion_index(lines: list[str], items: list[Item], group: str | None) -> int:
    """After the group of the new item, or else after the last item that is above the Done section."""
    if group and (group_end := _group_end(items, group)) is not None:
        return group_end
    done_index = next(
        (i for i, line in enumerate(lines) if _DONE_HEADING.match(_strip_eol(line)[0])),
        len(lines),
    )
    above_done = [item for item in items if item.end <= done_index]
    return above_done[-1].end if above_done else done_index


@dataclass(frozen=True)
class Added:
    """Where a new item went, for the reply to the user."""

    title: str
    after: str | None  # the pending item above the new one
    after_pauses: bool  # that item has pause=after, so a run stops before the new one
    later: tuple[str, ...]  # the pending items below the new one
    line: int  # the line of the new item, for `assign_ids`


def _describe_added(items: list[Item], first: int) -> Added:
    new = next(item for item in items if item.first == first)
    pending = [item for item in items if item.mark in PENDING_MARKS]
    position = pending.index(new)
    above = pending[position - 1] if position else None
    return Added(
        title=new.title,
        after=above.title if above else None,
        after_pauses=above is not None and above.parsed.options.pauses,
        later=tuple(item.title for item in pending[position + 1 :]),
        line=new.line,
    )


def add_item(text: str, body: str, target_problem: TargetProblem) -> tuple[str, Added]:
    """The queue text with one more item, and where the item went.

    `target_problem` tests the branch of a review item, so that no caller can add
    one that has nothing to read.
    """
    parts = [part.strip() for part in body.strip().splitlines()]
    if not parts:
        raise QueueError("the item text is empty")
    title, *detail_lines = parts
    if ro.is_option_line(title):
        raise QueueError("the first line is the title of the item, and it cannot be an option line")
    details = ro.split_details(detail_lines)
    if details.problems:
        raise QueueError(f"the item has a bad option, so the queue did not change: {'; '.join(details.problems)}")
    target = details.options.target
    if target and (problem := target_problem(target)):
        raise QueueError(f"the queue did not change: {problem}")
    if not text.strip():
        text = NEW_FILE_HEADER
    eol = _detect_eol(text)
    lines = split_lines(text)
    index = _insertion_index(lines, parse_items(lines), details.options.group)

    new_lines = [f"- [ ] {title}{eol}"]
    new_lines += [f"{DETAIL_INDENT}{detail}{eol}" for detail in detail_lines if detail]
    if index < len(lines) and _strip_eol(lines[index])[0].startswith("#") and index > 0:
        new_lines.append(eol)  # keep a blank line before the Done heading
    if index > 0 and not _strip_eol(lines[index - 1])[1]:
        lines[index - 1] += eol  # the file did not end with a newline
    new_text = "".join(lines[:index] + new_lines + lines[index:])
    new_items = parse_items(split_lines(new_text))
    # Only a group that is inside another one, around a blocked item, can still be split.
    if len(_split_groups(new_items)) > len(_split_groups(parse_items(split_lines(text)))):
        raise QueueError(
            "the new item would split another group, so the queue did not change."
            " Edit QUEUE.md to put the items of each group next to each other"
        )
    return new_text, _describe_added(new_items, index)


def clean_done(text: str) -> tuple[str, list[str]]:
    """Remove every done item, with its detail lines, from anywhere in the file.

    Returns the new text and the removed blocks, each as the original text of
    the item. Text that is not an item stays, including a Done heading.
    """
    lines = split_lines(text)
    removed_indexes: set[int] = set()
    blocks: list[str] = []
    for item in parse_items(lines):
        if item.mark != "x":
            continue
        removed_indexes.update(range(item.first, item.end))
        blocks.append("".join(lines[item.first : item.end]))
        after_is_blank = item.end < len(lines) and not lines[item.end].strip()
        before_is_blank = item.first > 0 and not lines[item.first - 1].strip()
        if before_is_blank and after_is_blank:
            removed_indexes.add(item.end)  # do not leave two blank lines in a row
    kept = [line for index, line in enumerate(lines) if index not in removed_indexes]
    return "".join(kept), blocks


def format_archive_entry(blocks: list[str], today: date) -> str:
    body = "".join(block if block.endswith("\n") else block + "\n" for block in blocks)
    return f"## Cleaned {today.isoformat()}\n\n{body}\n"


def read_queue(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_bytes().decode("utf-8")


def _replace(source: str, target: Path) -> None:
    """os.replace, retried because Windows refuses it while another process reads the target.

    The status panel polls these files during a run, so a write can meet a read.
    """
    for _ in range(REPLACE_ATTEMPTS - 1):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(REPLACE_RETRY_SECONDS)
    os.replace(source, target)


def write_text(path: Path, text: str) -> None:
    """Replace the file in one step so a crash cannot leave a half-written queue."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".queue-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as temp_file:
            temp_file.write(text.encode("utf-8"))
        _replace(temp_name, path)
    except BaseException:
        os.unlink(temp_name)
        raise


def lock_path(root: Path, name: str) -> Path:
    """Where a lock file of the project at `root` lives.

    It is in the git folder, so that it never shows in the work tree: an untracked
    file there can stop a later merge or branch switch. Without git, `.relay` holds it.
    """
    git = root / ".git"
    if git.is_file():  # a linked worktree or a submodule names its git folder here
        git = root / git.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
    return git / "relay" / name if git.is_dir() else root / ".relay" / name


def _try_lock(handle: int) -> bool:
    try:
        if os.name == "nt":
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError):
        return False
    return True


@contextmanager
def file_lock(path: Path, timeout: float = LOCK_TIMEOUT_SECONDS) -> Iterator[None]:
    """Hold an exclusive lock on `path` between processes.

    The operating system drops the lock when its process ends, so a crash cannot
    leave a stale one. The file itself stays.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        deadline = time.monotonic() + timeout
        while not _try_lock(handle):
            if time.monotonic() >= deadline:
                raise QueueError(f"another process held {path} for {timeout:g} seconds")
            time.sleep(LOCK_RETRY_SECONDS)
        yield
    finally:
        os.close(handle)  # closing the file releases the lock


def queue_lock(queue_file: Path) -> AbstractContextManager[None]:
    return file_lock(lock_path(queue_file.resolve().parent, QUEUE_LOCK_FILE))


def update_queue(path: Path, change: Callable[[str], str]) -> None:
    """Apply `change` to the queue file while holding the queue lock."""
    with queue_lock(path):
        write_text(path, change(read_queue(path)))


def print_json(value: object) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", type=Path, default=Path(DEFAULT_QUEUE_FILE), help="queue file path")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="print all items as JSON")
    commands.add_parser("validate", help="fail if an item to run has a bad option")
    next_command = commands.add_parser("next", help="print the item to work on next, or null")
    next_command.add_argument("--skip", default="", help="comma-separated item ids to pass over")
    start = commands.add_parser("start", help="give an item an id and mark it in progress")
    start.add_argument("line", type=int, help="line number from list or next")
    assign = commands.add_parser("assign", help="give the items of a run their ids, and print them in run order")
    assign.add_argument("--max", type=int, dest="limit", help="the number of items that the run takes")
    finish = commands.add_parser("finish", help="mark an in-progress item done or blocked")
    finish.add_argument("id")
    finish.add_argument("--status", choices=sorted(MARK_BY_FINISH_STATUS), required=True)
    add = commands.add_parser("add", help="add a queued item, and print where it went")
    add.add_argument(
        "text",
        help="first line is the title, other lines are details; use - to read standard input",
    )
    clean = commands.add_parser("clean", help="move done items out of the queue into an archive file")
    clean.add_argument(
        "--archive",
        type=Path,
        help=f"archive file (default: {DEFAULT_ARCHIVE_FILE} next to the queue file)",
    )
    return parser


def _clean(args: argparse.Namespace, text: str) -> None:
    new_text, blocks = clean_done(text)
    if not blocks:
        print_json({"removed": 0, "archive": None})
        return
    archive = args.archive or args.file.resolve().parent / DEFAULT_ARCHIVE_FILE
    entry = format_archive_entry(blocks, date.today())
    # Archive first: a crash between the two writes then duplicates items and loses none.
    write_text(archive, read_queue(archive) + entry)
    write_text(args.file, new_text)
    print_json({"removed": len(blocks), "archive": str(archive)})


def _change(args: argparse.Namespace) -> None:
    """Run a command that writes. The caller holds the queue lock, so the read here is current."""
    text = read_queue(args.file)
    if args.command == "start":
        new_text, item = start_item(text, args.line, date.today())
        if new_text != text:
            write_text(args.file, new_text)
        print_json(item.to_json())
    elif args.command == "assign":
        new_text, items = assign_ids(text, date.today(), args.limit)
        if new_text != text:
            write_text(args.file, new_text)
        print_json([item.to_json() for item in items])
    elif args.command == "finish":
        write_text(args.file, finish_item(text, args.id, args.status))
    elif args.command == "add":
        root = args.file.resolve().parent
        new_text, added = add_item(text, args.text, partial(rg.branch_problem, root))
        write_text(args.file, new_text)
        print_json(asdict(added))
    elif args.command == "clean":
        _clean(args, text)


def run(args: argparse.Namespace) -> None:
    text = read_queue(args.file)
    if args.command == "list":
        print_json([item.to_json() for item in parse_items(split_lines(text))])
    elif args.command == "next":
        skip = frozenset(part for part in args.skip.split(",") if part)
        item = next_item(parse_items(split_lines(text)), skip)
        if item and item.parsed.problems:
            raise QueueError("; ".join(_item_problems(item)))
        print_json(item.to_json() if item else None)
    elif args.command == "validate":
        problems = queue_problems(text)
        if problems:
            raise QueueError("the queue has bad options:\n" + "\n".join(problems))
        print_json({"valid": True})
    elif args.command == "clean" and not clean_done(text)[1]:
        _clean(args, text)  # writes nothing, so it needs no lock and creates no lock file
    else:
        # Standard input is read first, so that a slow writer does not hold the lock.
        if args.command == "add" and args.text == "-":
            args.text = sys.stdin.read()
        with queue_lock(args.file):
            _change(args)


def use_utf8_streams() -> None:
    """Windows gives a piped stream the system code page, which cannot hold every title.

    Called from the script entry points only, so that importing a module changes no stream.
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors=stream.errors)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        run(args)
    except (QueueError, rg.GitError) as error:
        print(f"queue.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    use_utf8_streams()
    sys.exit(main())
