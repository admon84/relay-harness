"""The Relay Lite queue: QUEUE.md, with the markers and id comments of Relay.

A change to the queue is a pure text change. It touches the marker and the id
comment of one item and leaves every other byte as it was, so a person can keep
editing the file by hand. The file and lock helpers are here too.
"""
from __future__ import annotations

import os
import re
import tempfile
import time
import unicodedata
from collections.abc import Callable, Container, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

QUEUE_FILE = "QUEUE.md"
NEW_FILE_HEADER = "# Queue\n\n"
DETAIL_INDENT = " " * 6
SLUG_WORDS = 5
SLUG_MAX_CHARS = 40
LOCK_TIMEOUT_SECONDS = 10.0
RETRY_SECONDS = 0.05
REPLACE_ATTEMPTS = 10

MARK_BY_STATUS = {"queued": " ", "in_progress": "~", "done": "x", "blocked": "!"}
STATUS_BY_MARK = {mark: status for status, mark in MARK_BY_STATUS.items()}
PENDING = ("in_progress", "queued")  # in run order: an item in progress comes first

_ITEM_LINE = re.compile(r"- \[([ ~x!])\] ")
_ID_COMMENT = re.compile(r"\s*<!--\s*id:\s*(?P<id>[A-Za-z0-9][A-Za-z0-9_-]*)\s*(?:;[^>]*?)?-->\s*$")
_DONE_HEADING = re.compile(r"#{1,6}\s+Done\s*$", re.IGNORECASE)
_LINE_WITH_ENDING = re.compile(r"[^\n]*\n|[^\n]+")
_OPTION_LINE = re.compile(r"\s*relay:(?P<option>.*)", re.IGNORECASE)
_UNINDENTED_OPTION = re.compile(r"relay:\s*\w+\s*=", re.IGNORECASE)


class LiteError(Exception):
    """A request that Relay Lite cannot do. The message is for the user."""


def _is_quick_option(line: str) -> bool:
    match = _OPTION_LINE.match(line)
    return match is not None and "".join(match.group("option").split()) == "profile=quick"


@dataclass(frozen=True)
class Item:
    first: int  # 0-based index of the checkbox line
    end: int  # 0-based index after the last detail line
    status: str
    title: str
    id: str | None
    details: tuple[str, ...]

    @property
    def quick(self) -> bool:
        return any(map(_is_quick_option, self.details))

    @property
    def text(self) -> str:
        """The detail lines for the agents, without the option line."""
        return "\n".join(line for line in self.details if not _OPTION_LINE.match(line))


def split_lines(text: str) -> list[str]:
    """Split on newline only, keeping endings, so that joining restores the text."""
    return _LINE_WITH_ENDING.findall(text)


def _body(line: str) -> str:
    return line.rstrip("\r\n")


def _is_detail(line: str) -> bool:
    body = _body(line)
    return body[:1] in (" ", "\t") and body.strip() != ""


def parse_items(text: str) -> list[Item]:
    lines = split_lines(text)
    items, index = [], 0
    while index < len(lines):
        body = _body(lines[index])
        match = _ITEM_LINE.match(body)
        if not match:
            index += 1
            continue
        rest = body[match.end() :]
        id_match = _ID_COMMENT.search(rest)
        end = index + 1
        while end < len(lines) and _is_detail(lines[end]):
            end += 1
        items.append(
            Item(
                first=index,
                end=end,
                status=STATUS_BY_MARK[match.group(1)],
                title=(rest[: id_match.start()] if id_match else rest).strip(),
                id=id_match.group("id") if id_match else None,
                details=tuple(_body(line).strip() for line in lines[index + 1 : end]),
            )
        )
        index = end
    return items


def pending_items(items: list[Item]) -> list[Item]:
    return [item for status in PENDING for item in items if item.status == status]


def queue_problems(text: str) -> list[str]:
    """Each option line that stops a run: a bad one in a pending item, or one that no item owns."""
    lines = split_lines(text)
    items = parse_items(text)
    owned = {index: item for item in items for index in range(item.first, item.end)}
    problems, seen = [], set()
    for index, line in enumerate(map(_body, lines)):
        item = owned.get(index)
        where = f"line {index + 1} (`{line.strip()}`)"
        if item is None:
            # An unindented line counts only in the full form, so a note that starts with "Relay:" stays one.
            indented = line[:1] in (" ", "\t")
            if _OPTION_LINE.match(line) and (indented or _UNINDENTED_OPTION.match(line)):
                problems.append(f"{where}: this option belongs to no item. Keep it indented, under its item")
        elif index > item.first and item.status in PENDING and _OPTION_LINE.match(line):
            if not _is_quick_option(line) or item.first in seen:
                problems.append(f"{where}: an item takes one option line, `relay: profile=quick`")
            seen.add(item.first)
    return problems


def find_item(text: str, item_id: str) -> Item | None:
    return next((item for item in parse_items(text) if item.id == item_id), None)


def make_item_id(title: str, today: date, taken: Container[str]) -> str:
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", ascii_title.lower())[:SLUG_WORDS]
    base = f"{today.isoformat()}-{'-'.join(words)[:SLUG_MAX_CHARS].strip('-') or 'item'}"
    candidate, count = base, 1
    while candidate in taken:
        count += 1
        candidate = f"{base}-{count}"
    return candidate


def _rewrite_item_line(line: str, status: str, item_id: str) -> str:
    body = _body(line)
    rest = body[len("- [x] ") :]
    id_match = _ID_COMMENT.search(rest)
    title = rest[: id_match.start()] if id_match else rest.rstrip()
    note = "; see blocked.md" if status == "blocked" else ""
    return f"- [{MARK_BY_STATUS[status]}] {title}  <!-- id: {item_id}{note} -->{line[len(body):]}"


def assign_ids(text: str, today: date, taken: set[str], limit: int | None = None) -> tuple[str, list[str]]:
    """Give an id to each of the first `limit` items to run, and keep every mark.

    `taken` holds the ids that earlier runs used, so that a new item never gets
    the folder of an old one.
    """
    lines = split_lines(text)
    items = parse_items(text)
    taken = taken | {item.id for item in items if item.id}
    ids = []
    for item in pending_items(items)[:limit]:
        item_id = item.id
        if not item_id:
            item_id = make_item_id(item.title, today, taken)
            taken.add(item_id)
            lines[item.first] = _rewrite_item_line(lines[item.first], item.status, item_id)
        ids.append(item_id)
    return "".join(lines), ids


def _move_item(text: str, item_id: str, sources: tuple[str, ...], status: str) -> str:
    item = find_item(text, item_id)
    if item is None:
        raise LiteError(f"no queue item has the id {item_id}")
    if item.status not in sources:
        raise LiteError(f"item {item_id} is {item.status}, so it cannot become {status}")
    lines = split_lines(text)
    lines[item.first] = _rewrite_item_line(lines[item.first], status, item_id)
    return "".join(lines)


def start_item(text: str, item_id: str) -> str:
    return _move_item(text, item_id, PENDING, "in_progress")


def finish_item(text: str, item_id: str, status: str) -> str:
    return _move_item(text, item_id, ("in_progress",), status)


def requeue_item(text: str, item_id: str) -> str:
    """Put a blocked item back in the queue."""
    return _move_item(text, item_id, ("blocked",), "queued")


def add_item(text: str, body: str) -> tuple[str, str]:
    """The queue text with one more item above the Done section, and the title of the item."""
    parts = [part.strip() for part in body.strip().splitlines() if part.strip()]
    if not parts:
        raise LiteError("the item text is empty")
    title, *details = parts
    if _OPTION_LINE.match(title):
        raise LiteError("the first line is the title of the item, and it cannot be an option line")
    options = [line for line in details if _OPTION_LINE.match(line)]
    if len(options) > 1 or not all(map(_is_quick_option, options)):
        raise LiteError(f"an item takes one option line, `relay: profile=quick`, not: {'; '.join(options)}")
    text = text if text.strip() else NEW_FILE_HEADER
    eol = "\r\n" if "\r\n" in text else "\n"
    lines = split_lines(text)
    done = next((i for i, line in enumerate(lines) if _DONE_HEADING.match(_body(line))), len(lines))
    index = next((item.end for item in reversed(parse_items(text)) if item.end <= done), done)
    new_lines = [f"- [ ] {title}{eol}"] + [f"{DETAIL_INDENT}{detail}{eol}" for detail in details]
    if 0 < index < len(lines) and lines[index].startswith("#"):
        new_lines.append(eol)  # keep a blank line before the heading
    if index > 0 and lines[index - 1] == _body(lines[index - 1]):
        lines[index - 1] += eol  # the file did not end with a newline
    return "".join(lines[:index] + new_lines + lines[index:]), title


def archive_done(text: str, today: date) -> tuple[str, str]:
    """The queue without its done items, and an archive entry that holds them, or ""."""
    lines = split_lines(text)
    removed: set[int] = set()
    blocks = []
    for item in parse_items(text):
        if item.status != "done":
            continue
        removed.update(range(item.first, item.end))
        block = "".join(lines[item.first : item.end])
        blocks.append(block if block.endswith("\n") else block + "\n")
        blank_before = item.first > 0 and not lines[item.first - 1].strip()
        if blank_before and item.end < len(lines) and not lines[item.end].strip():
            removed.add(item.end)  # do not leave two blank lines in a row
    kept = "".join(line for index, line in enumerate(lines) if index not in removed)
    return kept, f"## Cleaned {today.isoformat()}\n\n{''.join(blocks)}\n" if blocks else ""


def read_text(path: Path) -> str:
    """The text of a file with its line endings, or "" for a missing file."""
    return path.read_bytes().decode("utf-8") if path.exists() else ""


def write_text(path: Path, text: str) -> None:
    """Replace the file in one step, so that a crash cannot leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".lite-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as temp_file:
            temp_file.write(text.encode("utf-8"))
        _replace(temp_name, path)
    except BaseException:
        os.unlink(temp_name)
        raise


def _replace(source: str, target: Path) -> None:
    """os.replace, retried because Windows refuses it while another process reads the target."""
    for _ in range(REPLACE_ATTEMPTS - 1):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(RETRY_SECONDS)
    os.replace(source, target)


def lock_path(root: Path, name: str) -> Path:
    """Where Relay and Relay Lite keep a lock file of the project at `root`: in the git folder."""
    git = root / ".git"
    if git.is_file():  # a linked worktree or a submodule names its git folder here
        git = root / git.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
    return git / "relay" / name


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
def file_lock(path: Path) -> Iterator[None]:
    """Hold an exclusive lock between processes. The system drops it when the process ends."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while not _try_lock(handle):
            if time.monotonic() >= deadline:
                raise LiteError(f"another process held {path} for {LOCK_TIMEOUT_SECONDS:g} seconds")
            time.sleep(RETRY_SECONDS)
        yield
    finally:
        os.close(handle)


def update_queue(root: Path, change: Callable[[str], str]) -> None:
    """Apply `change` to the queue file under the queue lock, which Relay takes too."""
    path = root / QUEUE_FILE
    with file_lock(lock_path(root, "queue.lock")):
        text = read_text(path)
        new_text = change(text)
        if new_text != text:
            write_text(path, new_text)
