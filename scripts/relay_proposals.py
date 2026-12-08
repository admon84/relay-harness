#!/usr/bin/env python3
"""Keep one list of the Relay prompt proposals that retros made in any repository.

The list lives in the home folder of the user, not in a repository: all target
repositories write to it, a plugin update keeps it, and proposals can quote
private code that must not reach the Relay repository. Two runs that import at
the same time can lose one write. A new import restores a lost proposal, but not
a lost decision.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import relay_queue as rq
import relay_state as rs

PROPOSALS_ENV = "RELAY_PROPOSALS_FILE"
DEFAULT_PROPOSALS_FILE = Path(".claude") / "relay" / "proposals.json"  # under the home folder
OPEN = "open"
STATES = (OPEN, "applied", "rejected")
EVIDENCE_MARKER = " Evidence:"


class ProposalError(Exception):
    """A request that the list cannot satisfy. The message is for the user."""


@dataclass(frozen=True)
class Source:
    repo: str
    item: str
    text: str  # the proposal line as the retro wrote it


@dataclass(frozen=True)
class Entry:
    id: int
    file: str  # the Relay file that the proposal changes
    text: str
    state: str = OPEN
    note: str = ""
    sources: tuple[Source, ...] = ()


@dataclass(frozen=True)
class Ledger:
    entries: tuple[Entry, ...] = ()
    next_id: int = 1  # an id is never used again, also after a merge removed its entry

    def entry(self, entry_id: int) -> Entry:
        for entry in self.entries:
            if entry.id == entry_id:
                return entry
        raise ProposalError(f"no proposal has the id {entry_id}")

    def with_entry(self, changed: Entry) -> "Ledger":
        return replace(self, entries=tuple(changed if entry.id == changed.id else entry for entry in self.entries))


def split_proposal(line: str) -> tuple[str, str]:
    """Return (Relay file, change) from a `<file>: <change>. Evidence: <where>.` line.

    The evidence differs for each item, so it is not part of the change.
    """
    statement = line.rsplit(EVIDENCE_MARKER, 1)[0].strip()
    file, colon, change = statement.partition(": ")
    if not colon:
        return "", statement
    return file.strip("`"), change.strip()


def add_sources(ledger: Ledger, sources: list[Source]) -> Ledger:
    """Add each source that the list does not hold yet.

    A source joins the entry that already has a source with the same file and
    change. That also covers the wordings that the user merged into an entry.
    """
    entries = {entry.id: entry for entry in ledger.entries}
    next_id = ledger.next_id
    known = {source for entry in ledger.entries for source in entry.sources}
    id_by_proposal = {split_proposal(source.text): entry.id for entry in ledger.entries for source in entry.sources}
    for source in sources:
        if source in known:
            continue
        known.add(source)
        proposal = split_proposal(source.text)
        if proposal not in id_by_proposal:
            id_by_proposal[proposal] = next_id
            entries[next_id] = Entry(next_id, *proposal)
            next_id += 1
        entry = entries[id_by_proposal[proposal]]
        entries[entry.id] = replace(entry, sources=entry.sources + (source,))
    return Ledger(tuple(entries.values()), next_id)


def merge_entries(ledger: Ledger, entry_id: int, into_id: int) -> Ledger:
    """Move the sources of one entry into another entry, and remove the first one."""
    if entry_id == into_id:
        raise ProposalError(f"cannot merge proposal {entry_id} into itself")
    entry, into = ledger.entry(entry_id), ledger.entry(into_id)
    if entry.state not in (OPEN, into.state):
        raise ProposalError(
            f"proposal {entry_id} is {entry.state} and proposal {into_id} is {into.state}."
            " Set both to the same state first, so that no decision is lost"
        )
    notes = dict.fromkeys(note for note in (into.note, entry.note) if note)
    merged = replace(into, note="; ".join(notes), sources=into.sources + entry.sources)
    kept = replace(ledger, entries=tuple(other for other in ledger.entries if other.id != entry_id))
    return kept.with_entry(merged)


def set_state(ledger: Ledger, entry_id: int, state: str, note: str | None = None) -> Ledger:
    """Record a decision. A note of None keeps the note that the entry has."""
    entry = ledger.entry(entry_id)
    return ledger.with_entry(replace(entry, state=state, note=entry.note if note is None else note))


def collect_sources(root: Path) -> list[Source]:
    """The proposals of every retro in a target repository."""
    root = root.resolve()
    items = root / rs.ITEMS_DIR
    if not items.is_dir():
        raise ProposalError(f"{items} does not exist, so {root} has no Relay items")
    return [
        Source(root.as_posix(), retro.parent.name, line)
        for retro in sorted(items.glob(f"*/{rs.RETRO_FILE}"))
        for line in rs.read_list_section(retro, rs.PROPOSALS_HEADING)
    ]


def proposals_path(env: Mapping[str, str]) -> Path:
    override = env.get(PROPOSALS_ENV)
    return Path(override) if override else Path.home() / DEFAULT_PROPOSALS_FILE


def read_ledger(path: Path) -> Ledger:
    if not path.exists():
        return Ledger()
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
        entries = tuple(
            Entry(**{**entry, "sources": tuple(Source(**source) for source in entry["sources"])})
            for entry in data["entries"]
        )
        return Ledger(entries, data["next_id"])
    except (ValueError, TypeError, KeyError) as error:
        raise ProposalError(f"cannot read {path}: {error!r}") from error


def write_ledger(path: Path, ledger: Ledger) -> None:
    rq.write_text(path, json.dumps(asdict(ledger), indent=2, ensure_ascii=False) + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    import_command = commands.add_parser("import", help="add the proposals of all retros of a repository")
    import_command.add_argument("--root", type=Path, default=Path("."), help="the target repository")
    list_command = commands.add_parser("list", help="print the open proposals as JSON")
    list_command.add_argument("--all", action="store_true", help="print the decided proposals too")
    merge = commands.add_parser("merge", help="move the sources of one proposal into another")
    merge.add_argument("id", type=int)
    merge.add_argument("into_id", type=int)
    decide = commands.add_parser("set", help="record your decision on a proposal")
    decide.add_argument("id", type=int)
    decide.add_argument("state", choices=STATES)
    decide.add_argument("--note", help="why you decided this; without it, the old note stays")
    return parser


def run(args: argparse.Namespace, path: Path) -> None:
    ledger = read_ledger(path)
    if args.command == "list":
        rq.print_json([asdict(entry) for entry in ledger.entries if args.all or entry.state == OPEN])
        return
    if args.command == "import":
        updated = add_sources(ledger, collect_sources(args.root))
        result = {
            "file": str(path),
            "new_proposals": len(updated.entries) - len(ledger.entries),
            "new_sources": sum(len(e.sources) for e in updated.entries) - sum(len(e.sources) for e in ledger.entries),
        }
    elif args.command == "merge":
        updated = merge_entries(ledger, args.id, args.into_id)
        result = asdict(updated.entry(args.into_id))
    else:
        updated = set_state(ledger, args.id, args.state, args.note)
        result = asdict(updated.entry(args.id))
    if updated != ledger:
        write_ledger(path, updated)
    rq.print_json(result)


def main(argv: list[str] | None = None, env: Mapping[str, str] = os.environ) -> int:
    args = build_parser().parse_args(argv)
    try:
        run(args, proposals_path(env))
    except ProposalError as error:
        print(f"relay_proposals.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    rq.use_utf8_streams()
    sys.exit(main())
