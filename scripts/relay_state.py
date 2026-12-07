#!/usr/bin/env python3
"""Track the stage of each Relay item and build the dry run and the run report.

The orchestrator asks `next` which stage comes next and reports each result back
with `done`, `review`, `fix`, and `commit`. The stage order, the review loop, and
the fix limit live here, so they are tested code and not model judgment.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

import relay_queue as rq

STATE_FILE = "state.json"
ITEMS_DIR = Path(".relay") / "items"
MAX_FIX_ROUNDS = 2
PRE_REVIEW_STAGES = ("brief", "plan", "impl")
STAGES = ("brief", "plan", "impl", "review", "test_guide")
STOP_AFTER_CHOICES = PRE_REVIEW_STAGES
AGENT_BY_STAGE = {
    "brief": "brief-writer",
    "plan": "plan-writer",
    "impl": "implementer",
    "review": "reviewer",
    "test_guide": "test-guide-writer",
}
REVIEW_RESULTS = ("pass", "fail")
BLOCKED_NOTE_MAX_LINES = 12
RETRY_SEPARATOR = "\n\n---\n\n"


class StateError(Exception):
    """A state change that the item does not allow. The message is for the user."""


@dataclass(frozen=True)
class ItemState:
    completed: tuple[str, ...] = ()
    reviews: tuple[str, ...] = ()
    fix_rounds: int = 0
    commit: str | None = None

    def to_json(self) -> dict:
        return {
            "completed": list(self.completed),
            "reviews": list(self.reviews),
            "fix_rounds": self.fix_rounds,
            "commit": self.commit,
        }

    @classmethod
    def from_json(cls, data: dict) -> "ItemState":
        return cls(
            completed=tuple(data.get("completed", ())),
            reviews=tuple(data.get("reviews", ())),
            fix_rounds=int(data.get("fix_rounds", 0)),
            commit=data.get("commit"),
        )


@dataclass(frozen=True)
class Step:
    stage: str  # a stage name, "fix", "finish", "stop", or "blocked"
    reason: str | None = None

    def to_json(self) -> dict:
        return {"stage": self.stage, "reason": self.reason}


def next_step(state: ItemState, stop_after: str | None = None) -> Step:
    for stage in PRE_REVIEW_STAGES:
        if stage not in state.completed:
            return Step(stage)
        if stage == stop_after:
            return Step("stop", f"stopped after {stage}")
    review_step = _review_step(state)
    if review_step:
        return review_step
    if "test_guide" not in state.completed:
        return Step("test_guide")
    return Step("finish")


def _review_step(state: ItemState) -> Step | None:
    """The review loop: review, then fix and review again, up to MAX_FIX_ROUNDS fixes."""
    rounds = len(state.reviews)
    if rounds == 0:
        return Step("review")
    if state.reviews[-1] == "pass":
        return None
    if state.fix_rounds == rounds:
        return Step("review")
    if state.fix_rounds < MAX_FIX_ROUNDS:
        return Step("fix")
    return Step("blocked", f"the review still fails after {MAX_FIX_ROUNDS} fix rounds")


def _require_stage(state: ItemState, expected: str) -> None:
    actual = next_step(state).stage
    if actual != expected:
        raise StateError(f"the next stage is {actual}, not {expected}")


def mark_done(state: ItemState, stage: str) -> ItemState:
    if stage not in ("brief", "plan", "impl", "test_guide"):
        raise StateError(f"{stage} is not a stage that you mark done")
    _require_stage(state, stage)
    return replace(state, completed=state.completed + (stage,))


def record_review(state: ItemState, result: str) -> ItemState:
    if result not in REVIEW_RESULTS:
        raise StateError(f"a review result is one of {', '.join(REVIEW_RESULTS)}")
    _require_stage(state, "review")
    return replace(state, reviews=state.reviews + (result,))


def record_fix(state: ItemState) -> ItemState:
    _require_stage(state, "fix")
    return replace(state, fix_rounds=state.fix_rounds + 1)


def reset_for_retry(state: ItemState) -> ItemState:
    """Restart a blocked item at the implementation stage.

    Blocking stashes the code changes of the item, so the code must be built
    again. The brief and the plan stay, because the user's answer is read by
    every stage agent through the decision policy. A failed review count must
    reset, or an item that used up its fix rounds could never run again.
    """
    kept = tuple(stage for stage in state.completed if stage in ("brief", "plan"))
    return ItemState(completed=kept)


def archive_blocked_note(folder: Path) -> None:
    """Move blocked.md to blocked.previous.md, so stage agents read the question and the answer."""
    blocked = folder / "blocked.md"
    if not blocked.exists():
        return
    previous = folder / "blocked.previous.md"
    note = blocked.read_text(encoding="utf-8")
    if previous.exists():
        note = previous.read_text(encoding="utf-8") + RETRY_SEPARATOR + note
    rq.write_text(previous, note)
    blocked.unlink()


def remaining_stages(state: ItemState) -> list[str]:
    """Stages still to run, for a dry run. A failed review adds fix rounds at run time."""
    remaining = [stage for stage in PRE_REVIEW_STAGES if stage not in state.completed]
    if not state.reviews or state.reviews[-1] != "pass":
        remaining.append("review")
    if "test_guide" not in state.completed:
        remaining.append("test_guide")
    return remaining


def read_state(folder: Path) -> ItemState:
    path = folder / STATE_FILE
    if not path.exists():
        return ItemState()
    try:
        return ItemState.from_json(json.loads(path.read_bytes().decode("utf-8")))
    except (ValueError, TypeError) as error:
        raise StateError(f"cannot read {path}: {error}") from error


def write_state(folder: Path, state: ItemState) -> None:
    rq.write_text(folder / STATE_FILE, json.dumps(state.to_json(), indent=2) + "\n")


def parse_agent_settings(agent_text: str) -> tuple[str, str]:
    """Return (model, effort) from the frontmatter of an agent file."""
    frontmatter = agent_text.split("---")[1] if agent_text.startswith("---") else ""
    values = dict(re.findall(r"^(model|effort):\s*(\S+)", frontmatter, re.MULTILINE))
    return values.get("model", "default"), values.get("effort", "default")


def load_agent_settings(agents_dir: Path) -> dict[str, tuple[str, str]]:
    return {
        path.stem: parse_agent_settings(path.read_bytes().decode("utf-8"))
        for path in sorted(agents_dir.glob("*.md"))
    }


def render_dry_run(entries: list[tuple[rq.Item, ItemState]], settings: dict[str, tuple[str, str]]) -> str:
    if not entries:
        return "Nothing to run: no queued or in-progress items.\n"
    lines = []
    for item, state in entries:
        lines.append(f"{item.id or '(new)'} [{item.status}] {item.title}")
        for stage in remaining_stages(state):
            agent = AGENT_BY_STAGE[stage]
            model, effort = settings.get(agent, ("unknown", "unknown"))
            lines.append(f"  {stage:<11} {agent:<18} {model}/{effort}")
    lines.append("")
    lines.append(f"A failed review adds up to {MAX_FIX_ROUNDS} fix rounds (implementer, then reviewer).")
    return "\n".join(lines) + "\n"


@dataclass
class ReportRow:
    id: str
    title: str
    outcome: str  # done, blocked, or stopped
    commit: str | None
    reviews: int
    fix_rounds: int
    decisions: int
    has_manual_test: bool
    blocked_note: list[str] = field(default_factory=list)


def _count_decisions(folder: Path) -> int:
    path = folder / "decisions.md"
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("## "))


def _read_blocked_note(folder: Path) -> list[str]:
    path = folder / "blocked.md"
    if not path.exists():
        return []
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return lines[:BLOCKED_NOTE_MAX_LINES]


def collect_report_row(item: rq.Item, items_dir: Path) -> ReportRow:
    folder = items_dir / (item.id or "")
    state = read_state(folder)
    outcome = {"done": "done", "blocked": "blocked"}.get(item.status, "stopped")
    return ReportRow(
        id=item.id or "",
        title=item.title,
        outcome=outcome,
        commit=state.commit,
        reviews=len(state.reviews),
        fix_rounds=state.fix_rounds,
        decisions=_count_decisions(folder),
        has_manual_test=(folder / "05-manual-test.md").exists(),
        blocked_note=_read_blocked_note(folder) if outcome == "blocked" else [],
    )


def render_report(run_id: str, branch: str, rows: list[ReportRow]) -> str:
    lines = [f"# Run report: {run_id}", "", f"Branch: `{branch}`. Nothing was pushed.", ""]
    lines += ["## Items", ""]
    lines += ["| Item | Outcome | Commit | Reviews | Fix rounds | Decisions | Manual test |", "|---|---|---|---|---|---|---|"]
    for row in rows:
        manual = f"`.relay/items/{row.id}/05-manual-test.md`" if row.has_manual_test else "-"
        commit = f"`{row.commit}`" if row.commit else "-"
        lines.append(
            f"| {row.id}: {row.title} | {row.outcome} | {commit} | {row.reviews} | {row.fix_rounds} | {row.decisions} | {manual} |"
        )
    for row in rows:
        if row.outcome == "blocked":
            lines += ["", f"## Blocked: {row.id}", ""]
            lines += [f"> {line}" for line in row.blocked_note] or ["> (no blocked.md found)"]
            lines += ["", "To retry, answer the question, then change `[!]` back to `[ ]` in `QUEUE.md`."]
    stopped = [row for row in rows if row.outcome == "stopped"]
    if stopped:
        lines += ["", "## Stopped early", ""]
        lines += [f"- {row.id}: run `/relay:run` again to continue." for row in stopped]
    return "\n".join(lines) + "\n"


def _items_by_id(queue_file: Path) -> dict[str, rq.Item]:
    items = rq.parse_items(rq.split_lines(rq.read_queue(queue_file)))
    return {item.id: item for item in items if item.id}


def _print_json(value: object) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def add_folder(command: argparse.ArgumentParser) -> None:
        command.add_argument("folder", type=Path, help="the item folder, .relay/items/<id>")

    next_command = commands.add_parser("next", help="print the next stage as JSON")
    add_folder(next_command)
    next_command.add_argument("--stop-after", choices=STOP_AFTER_CHOICES)
    done = commands.add_parser("done", help="mark brief, plan, impl, or test_guide done")
    add_folder(done)
    done.add_argument("stage", choices=("brief", "plan", "impl", "test_guide"))
    review = commands.add_parser("review", help="record a review result")
    add_folder(review)
    review.add_argument("result", choices=REVIEW_RESULTS)
    fix = commands.add_parser("fix", help="record a finished fix round")
    add_folder(fix)
    commit = commands.add_parser("commit", help="record the commit hash of the item")
    add_folder(commit)
    commit.add_argument("hash")
    retry = commands.add_parser("retry", help="restart a blocked item that the user answered")
    add_folder(retry)
    show = commands.add_parser("show", help="print the state as JSON")
    add_folder(show)

    dry_run = commands.add_parser("dry-run", help="print the stages and models that a run would use")
    dry_run.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    dry_run.add_argument("--agents", type=Path, required=True, help="the plugin agents folder")
    report = commands.add_parser("report", help="write RUN-REPORT.md")
    report.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    report.add_argument("--run-id", required=True)
    report.add_argument("--branch", required=True)
    report.add_argument("--items", required=True, help="comma-separated item ids of this run")
    report.add_argument("--out", type=Path, required=True)
    return parser


def run(args: argparse.Namespace) -> None:
    if args.command == "dry-run":
        items = rq.parse_items(rq.split_lines(rq.read_queue(args.queue)))
        items_dir = args.queue.resolve().parent / ITEMS_DIR
        pending = sorted(
            (item for item in items if item.mark in (" ", "~")), key=lambda item: item.mark != "~"
        )
        entries = [(item, read_state(items_dir / (item.id or ""))) for item in pending]
        print(render_dry_run(entries, load_agent_settings(args.agents)), end="")
    elif args.command == "report":
        by_id = _items_by_id(args.queue)
        ids = [part for part in args.items.split(",") if part]
        missing = [item_id for item_id in ids if item_id not in by_id]
        if missing:
            raise StateError(f"no queue item has the id {', '.join(missing)}")
        items_dir = args.queue.resolve().parent / ITEMS_DIR
        rows = [collect_report_row(by_id[item_id], items_dir) for item_id in ids]
        rq.write_text(args.out, render_report(args.run_id, args.branch, rows))
    else:
        run_item_command(args)


def run_item_command(args: argparse.Namespace) -> None:
    state = read_state(args.folder)
    if args.command == "next":
        _print_json(next_step(state, args.stop_after).to_json())
        return
    if args.command == "show":
        _print_json(state.to_json())
        return
    if args.command == "done":
        state = mark_done(state, args.stage)
    elif args.command == "review":
        state = record_review(state, args.result)
    elif args.command == "fix":
        state = record_fix(state)
    elif args.command == "retry":
        archive_blocked_note(args.folder)
        state = reset_for_retry(state)
    elif args.command == "commit":
        state = replace(state, commit=args.hash)
    write_state(args.folder, state)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        run(args)
    except (StateError, rq.QueueError) as error:
        print(f"relay_state.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
