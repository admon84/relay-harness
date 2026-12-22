#!/usr/bin/env python3
"""Track the stage of each Relay item and build the dry run and the run report.

The orchestrator asks `next` which stage comes next and reports each result back
with `done`, the loop commands (`review` and `fix`, `quality` and `refactor`),
`integration`, and `commit`. `init` starts an item: it stores the queue options of
the item and writes its request file. The stage order, the review loops, and the round
limits live here, so they are tested code and not model judgment.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path

import relay_instructions as ri
import relay_options as ro
import relay_queue as rq

STATE_FILE = "state.json"
ITEMS_DIR = Path(".relay") / "items"
RUNS_DIR = Path(".relay") / "runs"
PAUSE_FILE = Path(".relay") / "PAUSE"
HALT_DIR = Path(".relay") / "halt"
CONFIG_FILE = Path(".relay") / "config.json"
RUN_LOCK_FILE = "RUN.lock"
PLAN_DRAFT = "draft"
PLAN_APPROVED = "approved"
PLAN_HELD_REASON = "its plan waits for your approval"
MAX_FIX_ROUNDS = 2
MAX_INTEGRATION_FAILURES = 2
# `/relay:plan` holds the run lock while its planner reads the main checkout. The prefix keeps
# its owner apart from a run in the same session, whose owner is the plain session id.
PLAN_OWNER_PREFIX = "plan-"
# Versions before 0.15.0 wrote the brief in a stage of its own, before the plan.
REMOVED_STAGES = frozenset({"brief"})
INTEGRATION_FAILURES = ("conflict", "check-failed")
INTEGRATION_CHECK_AGENT = "integration-checker"
# The stages of each profile, in order, are in `relay_options.PROFILES`.
PRE_REVIEW_STAGES = ("plan", "impl")
POST_REVIEW_STAGES = ro.LATE_STAGES
BRANCH_REVIEW_STAGE = "branch_review"
DONE_STAGES = PRE_REVIEW_STAGES + POST_REVIEW_STAGES + (BRANCH_REVIEW_STAGE,)
STOP_AFTER_CHOICES = PRE_REVIEW_STAGES
AGENT_BY_STAGE = {
    "plan": "planner",
    "impl": "implementer",
    "review": "reviewer",
    "quality": "quality-reviewer",
    "test_guide": "test-guide-writer",
    "retro": "retro-writer",
    "branch_review": "branch-reviewer",
}
HOOK_AGENT = "hook-runner"
QUALITY_FILE = "05-quality.md"
MANUAL_TEST_FILE = "06-manual-test.md"
RETRO_FILE = "07-retro.md"
REQUEST_FILE = "00-request.md"
REVIEW_FILE = "04-review.md"
BRANCH_REVIEW_FILE = "08-branch-review.md"
SCOPE_FILE = "scope.json"
MIN_EVIDENCE_CHARS = 3
COMMIT_MESSAGE_FILE = "commit-message.txt"
BLOCKED_FILE = "blocked.md"
ANSWER_HEADING = "## Answer"
INTEGRATION_FILE = "integration.md"
COMMIT_TITLE_MAX_LENGTH = 72
WIP_TITLE_SUFFIX = " (work in progress)"
PROPOSALS_HEADING = "Prompt proposals"
BLOCKED_NOTE_MAX_LINES = 12
RETRY_SEPARATOR = "\n\n---\n\n"


class StateError(Exception):
    """A state change that the item does not allow. The message is for the user."""


@dataclass(frozen=True)
class LoopSpec:
    """A review stage that sends failed work back to the implementer for another round.

    `debt_results` are failing results that the item may keep when the rounds run
    out: the code still works, so it is committed and the open findings are
    reported as debt. Any other failing result blocks the item.

    `after_fix_results` are results that only a fix round can cause, so the
    first round does not take them.
    """

    stage: str
    fix_stage: str
    results: tuple[str, ...]
    debt_results: frozenset[str] = frozenset()
    after_fix_results: frozenset[str] = frozenset()


REVIEW_LOOP = LoopSpec("review", "fix", ("pass", "fail"))
# "regressed" means the proof command fails. Broken code is never committed as debt.
# The correctness review ran that command on the same code, so only a refactor can regress it.
QUALITY_LOOP = LoopSpec(
    "quality", "refactor", ("pass", "fail", "regressed"), frozenset({"fail"}), frozenset({"regressed"})
)
LOOPS = (REVIEW_LOOP, QUALITY_LOOP)
LOOP_BY_STAGE = {spec.stage: spec for spec in LOOPS}
LOOP_BY_FIX_STAGE = {spec.fix_stage: spec for spec in LOOPS}


@dataclass(frozen=True)
class LoopState:
    results: tuple[str, ...] = ()
    rounds: int = 0

    @property
    def last(self) -> str | None:
        return self.results[-1] if self.results else None


@dataclass(frozen=True)
class PlanGate:
    """The approval of a plan that `/relay:plan` made. An item without one never waits for the user."""

    status: str  # "draft" or "approved"
    base: str  # the commit that the plan was written for

    @property
    def is_draft(self) -> bool:
        return self.status == PLAN_DRAFT

    @classmethod
    def from_json(cls, data: dict) -> "PlanGate":
        gate = cls(status=str(data["status"]), base=str(data["base"]))
        # An unknown status must not read as an approval, or a run could build a plan that nobody read.
        if gate.status not in (PLAN_DRAFT, PLAN_APPROVED):
            raise ValueError(f"plan_gate has the unknown status {gate.status!r}")
        return gate


@dataclass(frozen=True)
class ItemState:
    completed: tuple[str, ...] = ()
    review: LoopState = LoopState()
    quality: LoopState = LoopState()
    commit: str | None = None
    integration_failures: tuple[str, ...] = ()
    options: ro.Options | None = None  # None until `init` stores them
    landed: bool = False  # a grouped item whose code is on the run branch, before its late stages
    plan_gate: PlanGate | None = None

    # Each loop is stored in the field named after its stage, so LOOPS and the
    # fields of this class must change together.
    def loop(self, spec: LoopSpec) -> LoopState:
        return getattr(self, spec.stage)

    def with_loop(self, spec: LoopSpec, loop: LoopState) -> "ItemState":
        return replace(self, **{spec.stage: loop})

    @property
    def settings(self) -> ro.Options:
        """The stored options, or the defaults for an item that stored none."""
        return self.options or ro.Options()

    @property
    def has_draft_plan(self) -> bool:
        return self.plan_gate is not None and self.plan_gate.is_draft

    @property
    def has_approved_plan(self) -> bool:
        return self.plan_gate is not None and not self.plan_gate.is_draft

    @property
    def quality_debt(self) -> bool:
        return has_debt(self.quality, QUALITY_LOOP)

    def to_json(self) -> dict:
        # The review keys predate the quality loop. They keep their names, so
        # that an older state.json loads without a migration.
        data = {
            "completed": list(self.completed),
            "reviews": list(self.review.results),
            "fix_rounds": self.review.rounds,
            "quality_reviews": list(self.quality.results),
            "refactor_rounds": self.quality.rounds,
            "commit": self.commit,
            "integration_failures": list(self.integration_failures),
        }
        if self.options is not None:
            data["options"] = self.options.to_json()
        if self.landed:
            data["landed"] = True
        if self.plan_gate is not None:
            data["plan_gate"] = asdict(self.plan_gate)
        return data

    @classmethod
    def from_json(cls, data: dict) -> "ItemState":
        return cls(
            completed=tuple(stage for stage in data.get("completed", ()) if stage not in REMOVED_STAGES),
            review=LoopState(tuple(data.get("reviews", ())), int(data.get("fix_rounds", 0))),
            quality=LoopState(tuple(data.get("quality_reviews", ())), int(data.get("refactor_rounds", 0))),
            commit=data.get("commit"),
            integration_failures=tuple(data.get("integration_failures", ())),
            options=ro.Options.from_json(data["options"]) if "options" in data else None,
            landed=bool(data.get("landed", False)),
            plan_gate=PlanGate.from_json(data["plan_gate"]) if "plan_gate" in data else None,
        )


@dataclass(frozen=True)
class Step:
    stage: str  # a stage name, "fix", "finish", "close", "stop", or "blocked"
    reason: str | None = None

    def to_json(self) -> dict:
        return {"stage": self.stage, "reason": self.reason}


def next_step(state: ItemState, stop_after: str | None = None) -> Step:
    if state.integration_failures and state.has_approved_plan:
        return Step(
            "blocked",
            f"the item did not fit the run branch ({state.integration_failures[-1]}), and a run does not"
            " replace an approved plan. See integration.md. Run `/relay:plan <id>` to refresh the plan,"
            " or to approve it as it is",
        )
    if len(state.integration_failures) >= MAX_INTEGRATION_FAILURES:
        failures = ", ".join(state.integration_failures)
        return Step("blocked", f"the item did not fit the run branch twice ({failures}). See integration.md")
    if state.landed:
        stop_after = None  # the code is on the run branch already
    for stage in state.settings.stages:
        if _waits_for_landing(state, stage):
            break
        step = _pending_step(state, stage)
        if step is None:
            continue
        if stop_after and _is_past(step.stage, stop_after):
            reached = stop_after in state.completed
            return Step("stop", f"stopped after {stop_after}" if reached else f"stopped before {step.stage}")
        return step
    if stop_after and stop_after in state.completed:
        return Step("stop", f"stopped after {stop_after}")
    # `finish` integrates the item. `close` marks an item done that was integrated earlier.
    return Step("close" if state.landed else "finish")


def _waits_for_landing(state: ItemState, stage: str) -> bool:
    return state.settings.group is not None and not state.landed and stage in ro.LATE_STAGES


def _pending_step(state: ItemState, stage: str) -> Step | None:
    """The step that a stage still needs, or None once the stage is over."""
    if stage in LOOP_BY_STAGE:
        spec = LOOP_BY_STAGE[stage]
        return _loop_step(state.loop(spec), spec)
    return None if stage in state.completed else Step(stage)


def _is_past(stage: str, stop_after: str) -> bool:
    """Whether `--stop-after` keeps this stage from running. A branch review changes no code."""
    allowed = PRE_REVIEW_STAGES[: PRE_REVIEW_STAGES.index(stop_after) + 1]
    return stage not in allowed and stage != BRANCH_REVIEW_STAGE


def _loop_step(loop: LoopState, spec: LoopSpec) -> Step | None:
    """Review, then fix and review again, up to MAX_FIX_ROUNDS fixes. None means the loop is over."""
    if not loop.results:
        return Step(spec.stage)
    if loop.last == "pass":
        return None
    if loop.rounds == len(loop.results):
        return Step(spec.stage)
    if loop.rounds < MAX_FIX_ROUNDS:
        return Step(spec.fix_stage)
    if loop.last in spec.debt_results:
        return None
    return Step(
        "blocked",
        f"the {spec.stage} still fails after {MAX_FIX_ROUNDS} {spec.fix_stage} rounds (last result: {loop.last})",
    )


def has_debt(loop: LoopState, spec: LoopSpec) -> bool:
    """The loop is over, but its last review did not pass."""
    return bool(loop.results) and loop.last != "pass" and _loop_step(loop, spec) is None


def _require_stage(state: ItemState, expected: str) -> None:
    actual = next_step(state).stage
    if actual != expected:
        raise StateError(f"the next stage is {actual}, not {expected}")


def mark_done(state: ItemState, stage: str) -> ItemState:
    if stage not in DONE_STAGES:
        raise StateError(f"{stage} is not a stage that you mark done")
    _require_stage(state, stage)
    return replace(state, completed=state.completed + (stage,))


def review_evidence_problem(folder: Path) -> str | None:
    """Why the last review round does not show that anything was checked, or None.

    A pass without evidence is a claim. Each criterion row of the round must name
    what the reviewer ran or read.
    """
    path = folder / REVIEW_FILE
    rounds = re.split(r"(?m)^## Round ", path.read_text(encoding="utf-8") if path.exists() else "")[1:]
    if not rounds:
        return f"{REVIEW_FILE} has no round"
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in rounds[-1].splitlines()
        if line.strip().startswith("|")
    ]
    rows = [row for row in rows if len(row) >= 3 and set("".join(row)) - set("-: ") and row[0] != "Criterion"]
    if not rows:
        return "the last round has no criterion row"
    if any(len(row[2].strip("-")) < MIN_EVIDENCE_CHARS for row in rows):
        return "a criterion row of the last round has no evidence"
    return None


def record_loop_result(state: ItemState, spec: LoopSpec, result: str) -> ItemState:
    if result not in spec.results:
        raise StateError(f"a {spec.stage} result is one of {', '.join(spec.results)}")
    _require_stage(state, spec.stage)
    loop = state.loop(spec)
    if result in spec.after_fix_results and not loop.rounds:
        raise StateError(f"a {spec.stage} result of {result} needs a {spec.fix_stage} round before it")
    return state.with_loop(spec, replace(loop, results=loop.results + (result,)))


def record_loop_round(state: ItemState, spec: LoopSpec) -> ItemState:
    _require_stage(state, spec.fix_stage)
    loop = state.loop(spec)
    return state.with_loop(spec, replace(loop, rounds=loop.rounds + 1))


def reset_for_retry(state: ItemState) -> ItemState:
    """Restart a blocked item at the implementation stage.

    The code of a blocked item stays on its old branch, so the code must be built
    again. The plan and its brief stay, because the user's answer is read by
    every stage agent through the decision policy. Both review loops must
    reset, or an item that used up its rounds could never run again.

    A grouped item whose code is on the run branch keeps it, and runs only its late stages again.
    """
    if state.landed:
        return replace(state, completed=tuple(stage for stage in state.completed if stage not in ro.LATE_STAGES))
    kept = tuple(stage for stage in state.completed if stage == "plan")
    return ItemState(completed=kept, plan_gate=state.plan_gate)


def draft_plan(state: ItemState, base: str) -> ItemState:
    """`/relay:plan` starts or changes the plan, so the plan needs an approval before a run builds it.

    The results of an earlier try go away, because the next build starts from this plan.
    """
    return ItemState(options=state.options, plan_gate=PlanGate(PLAN_DRAFT, base))


def approve_plan(state: ItemState, base: str) -> ItemState:
    """The user accepts the plan for the code at `base`. A run then starts at the implementation."""
    if state.plan_gate is None:
        raise StateError("the item has no plan from /relay:plan to approve")
    return ItemState(completed=("plan",), options=state.options, plan_gate=PlanGate(PLAN_APPROVED, base))


def reset_for_replan(state: ItemState) -> ItemState:
    """Plan again. An item that the run branch took in changed code that this plan reads.

    Only an item without code can plan again: after the implementation, the
    integration test finds the same problem. An approved plan belongs to the user, so a
    run never writes it again.
    """
    if state.has_approved_plan:
        raise StateError("the user approved this plan, so a run cannot replace it")
    if state.completed != ("plan",):
        raise StateError("only an item with a plan, and no code, can plan again")
    return replace(state, completed=())


def note_replan(folder: Path) -> None:
    """Tell the planner why the plan must be written again."""
    note = folder / INTEGRATION_FILE
    entry = (
        "## Replan\n\nAn item that the run branch took in changed code that this plan reads."
        " Read the code again, and write the plan again.\n\n"
    )
    rq.write_text(note, rq.read_queue(note) + entry)


def record_integration_failure(state: ItemState, failure: str) -> ItemState:
    """A finished item did not fit the run branch.

    The first time, the item runs again from the plan stage, on the new tip. The
    second time, the state stays and `next_step` reports it as blocked. With an
    approved plan, that happens the first time, because a new plan needs the user.
    """
    if failure not in INTEGRATION_FAILURES:
        raise StateError(f"an integration failure is one of {', '.join(INTEGRATION_FAILURES)}")
    _require_stage(state, "finish")
    failures = state.integration_failures + (failure,)
    if state.has_approved_plan or len(failures) >= MAX_INTEGRATION_FAILURES:
        return replace(state, integration_failures=failures)
    return ItemState(integration_failures=failures, options=state.options)


def archive_blocked_note(folder: Path) -> None:
    """Move blocked.md to blocked.previous.md, so stage agents read the question and the answer."""
    blocked = folder / BLOCKED_FILE
    if not blocked.exists():
        return
    previous = folder / "blocked.previous.md"
    note = blocked.read_text(encoding="utf-8")
    if previous.exists():
        note = previous.read_text(encoding="utf-8") + RETRY_SEPARATOR + note
    rq.write_text(previous, note)
    blocked.unlink()


def request_text(title: str, details: tuple[str, ...]) -> str:
    body = "\n".join(details)
    return f"# {title}\n\n{body}\n" if body else f"# {title}\n"


def init_item(folder: Path, item: rq.Item) -> dict:
    """Start or resume an item: store its options, and write the request that the agents read.

    Stored options stay until the item ends, so that a queue edit cannot change the
    stages of an item that is under way. The request text follows the queue, as before.
    """
    parsed = item.parsed
    state = read_state(folder)
    warning = None
    if state.options is None:
        if parsed.problems:
            raise StateError(f"item {item.id} has a bad option: {'; '.join(parsed.problems)}")
        state = replace(state, options=parsed.options)
        write_state(folder, state)
    elif parsed.problems or state.options != parsed.options:
        warning = (
            f"the options of {item.id} in the queue differ from the ones that the item started with."
            " The item keeps the earlier ones"
        )
    rq.write_text(folder / REQUEST_FILE, request_text(item.title, parsed.text))
    return {"options": state.settings.to_json(), "warning": warning}


def with_queue_options(state: ItemState, item: rq.Item) -> ItemState:
    """The options of an item that has not started come from the queue."""
    return state if state.options is not None else replace(state, options=item.parsed.options)


def request_pause(flag: Path) -> None:
    """Ask the active run to stop after its current item. The run checks the flag between items.

    The run commits the `.relay` folder, and the flag can appear in the middle of
    an item, so the flag is listed in `.relay/.gitignore` to keep it out of the
    commit.
    """
    _ignore_in_folder(flag.parent, flag.name)
    rq.write_text(flag, "")


def _ignore_in_folder(folder: Path, name: str) -> None:
    gitignore = folder / ".gitignore"
    text = rq.read_queue(gitignore)
    if name in text.splitlines():
        return
    separator = "" if not text or text.endswith("\n") else "\n"
    rq.write_text(gitignore, f"{text}{separator}{name}\n")


def clear_pause(flag: Path) -> bool:
    """Remove the pause flag. Return whether a pause was requested.

    The run calls this between items, to take the request, and at its start,
    so that a request left from an earlier run does not stop it.
    """
    if not flag.exists():
        return False
    flag.unlink()
    return True


def request_halt(root: Path, item_id: str) -> None:
    """Ask the active run to stop one item now, and to keep its code on its branch.

    The flag is a file in `.relay/halt/`, which the run does not commit.
    """
    folder = root / HALT_DIR
    _ignore_in_folder(folder.parent, f"{HALT_DIR.name}/")
    rq.write_text(folder / item_id, "")


def halt_requests(root: Path) -> frozenset[str]:
    folder = root / HALT_DIR
    return frozenset(path.name for path in folder.iterdir()) if folder.is_dir() else frozenset()


def clear_halt(root: Path, item_id: str | None) -> list[str]:
    """Remove the halt request of one item, or of every item. Return the ids that had one."""
    wanted = [item_id] if item_id else sorted(halt_requests(root))
    cleared = [name for name in wanted if (root / HALT_DIR / name).exists()]
    for name in cleared:
        (root / HALT_DIR / name).unlink()
    return cleared


def _lock_holder(lock: Path) -> dict | None:
    if not lock.exists():
        return None
    try:
        holder = json.loads(lock.read_bytes().decode("utf-8"))
        started = str(holder["started"])
        return {"owner": str(holder["owner"]), "started": started, "heartbeat": str(holder.get("heartbeat", started))}
    except (ValueError, TypeError, KeyError) as error:
        raise StateError(f"cannot read {lock}: {error}. If no run is active, run `state unlock --force`") from error


def write_answer(folder: Path, answer: str) -> None:
    """Add the answer of the user to blocked.md, where each stage agent reads it as a decision."""
    note = folder / BLOCKED_FILE
    question = note.read_text(encoding="utf-8").rstrip()
    rq.write_text(note, f"{question}\n\n{ANSWER_HEADING}\n\n{answer.strip()}\n")


def requeue_with_answer(root: Path, queue_file: Path, item_id: str, answer: str) -> None:
    """Write the answer of the user into blocked.md, and put the blocked item back in the queue.

    Every refusal comes before the first write, so a refusal changes neither file. The next run
    moves blocked.md to blocked.previous.md. The caller makes sure that no run is active.
    """
    if not answer.strip():
        raise StateError("the answer is empty")
    folder = root / ITEMS_DIR / item_id
    with rq.queue_lock(queue_file):
        new_queue = rq.requeue_item(rq.read_queue(queue_file), item_id)
        if not (folder / BLOCKED_FILE).is_file():
            raise StateError(f"{folder / BLOCKED_FILE} does not exist, so item {item_id} has no question to answer")
        write_answer(folder, answer)
        rq.write_text(queue_file, new_queue)


def answer_blocked(root: Path, queue_file: Path, item_id: str, answer: str) -> dict:
    """Answer a blocked item while no run is active."""
    holder = _lock_holder(rq.lock_path(root, RUN_LOCK_FILE))
    if holder:
        raise StateError(f"{_holder_name(holder)} holds the run lock. Answer after it ends")
    requeue_with_answer(root, queue_file, item_id, answer)
    return {"id": item_id, "status": "queued"}


def _holder_name(holder: dict) -> str:
    kind = "a /relay:plan command" if holder["owner"].startswith(PLAN_OWNER_PREFIX) else "a run"
    return f"{kind} that started at {holder['started']}"


def touch_run_lock(lock: Path, now: datetime) -> None:
    """Record the time of the last action of the run, so that a person can tell a dead run from a slow one.

    Nothing takes the lock from a run because of this time. Only `unlock --force` does.
    """
    with rq.file_lock(lock.with_name(f"{lock.name}.guard")):
        holder = _lock_holder(lock)
        if holder:
            holder["heartbeat"] = now.isoformat(timespec="seconds")
            rq.write_text(lock, json.dumps(holder) + "\n")


def lock_info(lock: Path, now: datetime) -> dict:
    holder = _lock_holder(lock)
    if not holder:
        return {"held": False}
    idle = int((now - datetime.fromisoformat(holder["heartbeat"])).total_seconds())
    return {"held": True, **holder, "idle_seconds": max(idle, 0)}


def acquire_run_lock(lock: Path, owner: str, now: datetime) -> None:
    """Allow one run in a repository at a time. The same owner can take its lock again.

    A run spans many script calls, so the lock is a file and not a process lock.
    A run that crashed leaves it, and only the user can tell that it is dead.
    """
    with rq.file_lock(lock.with_name(f"{lock.name}.guard")):
        holder = _lock_holder(lock)
        if holder and holder["owner"] != owner:
            raise StateError(
                f"{_holder_name(holder)} holds {lock}. Its last action was at {holder['heartbeat']}."
                " If it is not active, run `relay-script state unlock --force`"
            )
        if holder:
            return
        stamp = now.isoformat(timespec="seconds")
        rq.write_text(lock, json.dumps({"owner": owner, "started": stamp, "heartbeat": stamp}) + "\n")


def release_run_lock(lock: Path, owner: str | None) -> bool:
    """Remove the lock of `owner`, or any lock if `owner` is None. Return whether a lock was removed."""
    with rq.file_lock(lock.with_name(f"{lock.name}.guard")):
        if not lock.exists():
            return False
        if owner is not None and _lock_holder(lock)["owner"] != owner:
            raise StateError(f"another run holds {lock}")
        lock.unlink()
        return True


def remaining_stages(state: ItemState) -> list[str]:
    """Stages still to run, for a dry run. A failed review adds fix rounds at run time."""
    return [stage for stage in state.settings.stages if _pending_step(state, stage) is not None]


def _stage_entry(stage: str, state: str, **extra: object) -> dict:
    agent = AGENT_BY_STAGE["impl" if stage in LOOP_BY_FIX_STAGE else stage]
    return {"stage": stage, "agent": agent, "state": state, **extra}


def _loop_history(loop: LoopState, spec: LoopSpec) -> list[dict]:
    entries = []
    for number, result in enumerate(loop.results, start=1):
        entries.append(_stage_entry(spec.stage, "done", result=result))
        if number <= loop.rounds:
            entries.append(_stage_entry(spec.fix_stage, "done", round=number))
    return entries


def _history(state: ItemState) -> list[dict]:
    entries = []
    for stage in state.settings.stages:
        if stage in LOOP_BY_STAGE:
            entries += _loop_history(state.loop(LOOP_BY_STAGE[stage]), LOOP_BY_STAGE[stage])
        elif stage in state.completed:
            entries.append(_stage_entry(stage, "done"))
    return entries


def _assume_success(state: ItemState, stage: str) -> ItemState:
    """The state after `stage` succeeds, where success for a review is a pass."""
    if stage in LOOP_BY_STAGE:
        return record_loop_result(state, LOOP_BY_STAGE[stage], "pass")
    if stage in LOOP_BY_FIX_STAGE:
        return record_loop_round(state, LOOP_BY_FIX_STAGE[stage])
    return mark_done(state, stage)


def stage_timeline(state: ItemState, stop_after: str | None = None) -> list[dict]:
    """Every stage of an item, for display: the ones that ran, the next one, and the ones expected after it.

    The expected stages assume that every later review passes. They come from
    the same transitions as a real run, so the stage rules live in one place.
    """
    entries = _history(state)
    step = next_step(state, stop_after)
    if step.stage == "blocked":
        # The last stage that ran is the one that blocked. A failed integration comes after them all.
        stages = state.settings.stages
        unreachable = stages[stages.index(entries[-1]["stage"]) + 1 :]
        return entries + [_stage_entry(stage, "skipped") for stage in unreachable]
    label = "next"
    while step.stage not in ("close", "stop"):
        if step.stage == "finish":
            if state.settings.group is None or state.landed:
                break
            state = replace(state, landed=True)  # the late stages of a group follow its integration
        else:
            loop = LOOP_BY_FIX_STAGE.get(step.stage)
            extra = {"round": state.loop(loop).rounds + 1} if loop else {}
            entries.append(_stage_entry(step.stage, label, **extra))
            state = _assume_success(state, step.stage)
            label = "planned"
        step = next_step(state, stop_after)
    return entries


def item_status(item: rq.Item, state: ItemState, stop_after: str | None) -> dict:
    stages = stage_timeline(state, stop_after)
    if item.status == "blocked":
        # A failed agent blocks the item without a trace in state.json.
        stages = [
            {**entry, "state": "skipped"} if entry["state"] in ("next", "planned") else entry for entry in stages
        ]
    return {
        "id": item.id,
        "title": item.title,
        "status": item.status,
        "next": next_step(state, stop_after).to_json(),
        "stages": stages,
    }


def queue_status(queue_file: Path, ids: list[str], stop_after: str | None) -> dict:
    """What the status panel shows. Reads only.

    `ids` are the items that a run already picked up, so `left` counts the
    items that the run still picks.
    """
    root = _project_root(queue_file)
    items = rq.parse_items(rq.split_lines(rq.read_queue(queue_file)))
    by_id = {item.id: item for item in items if item.id}
    return {
        "pause_requested": (root / PAUSE_FILE).exists(),
        "left": len(rq.pending_items(items, frozenset(ids))),
        "max_rounds": MAX_FIX_ROUNDS,
        "items": [
            item_status(
                by_id[item_id], with_queue_options(read_state(root / ITEMS_DIR / item_id), by_id[item_id]), stop_after
            )
            if item_id in by_id
            # The user can edit the queue during a run, so a lost id is not an error.
            else {"id": item_id, "title": "", "status": "missing", "next": None, "stages": []}
            for item_id in ids
        ],
    }


def _effective_state(root: Path, item: rq.Item) -> ItemState:
    """The state that decides what a run does with a pending item.

    A queued item takes its options from the queue, because a retry reads them again.
    """
    if item.status != "in_progress":
        return ItemState(options=item.parsed.options)
    return with_queue_options(read_state(root / ITEMS_DIR / (item.id or "")), item)


def _overview_entry(item: rq.Item, state: ItemState, open_groups: set[str]) -> dict:
    options = state.settings.to_json()
    # The group goes first: the next stage of a waiting item reads `test_guide`, which cannot start yet.
    waits = state.landed and state.settings.group in open_groups
    started = item.status == "in_progress"
    return {
        "id": item.id,
        "title": item.title,
        "status": item.status,
        "options": options,
        "options_changed": options != item.parsed.options.to_json(),
        "waiting_for_group": waits,
        "next": next_step(state).stage if started and not waits else None,
    }


def queue_overview(queue_file: Path, now: datetime) -> dict:
    """What `/relay:status` shows. Reads only."""
    root = _project_root(queue_file)
    text = rq.read_queue(queue_file)
    items = rq.parse_items(rq.split_lines(text))
    pending = [(item, _effective_state(root, item)) for item in rq.pending_items(items)]
    # A group is open while one of its items is not on the run branch.
    open_groups = {state.settings.group for _, state in pending if state.settings.group and not state.landed}
    counts = dict.fromkeys(rq.STATUS_BY_MARK.values(), 0)
    for item in items:
        counts[item.status] += 1
    return {
        "counts": counts,
        "problems": rq.queue_problems(text),
        "pending": [_overview_entry(item, state, open_groups) for item, state in pending],
        "blocked": [{"id": item.id, "title": item.title} for item in items if item.status == "blocked"],
        "pause_requested": (root / PAUSE_FILE).exists(),
        "lock": lock_info(rq.lock_path(root, RUN_LOCK_FILE), now),
    }


def read_config(root: Path) -> dict:
    """The project settings in `.relay/config.json`. A missing file means no settings."""
    path = root / CONFIG_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except ValueError as error:
        raise StateError(f"cannot read {path}: {error}") from error
    if not isinstance(data, dict):
        raise StateError(f"{path} must hold a JSON object")
    return data


def read_state(folder: Path) -> ItemState:
    path = folder / STATE_FILE
    if not path.exists():
        return ItemState()
    try:
        return ItemState.from_json(json.loads(path.read_bytes().decode("utf-8")))
    except (ValueError, TypeError, KeyError) as error:
        raise StateError(f"cannot read {path}: {error}") from error


def write_state(folder: Path, state: ItemState) -> None:
    rq.write_text(folder / STATE_FILE, json.dumps(state.to_json(), indent=2) + "\n")


def _short_title(title: str, limit: int) -> str:
    """Drop a final period, and cut a title over `limit` characters after a whole word."""
    title = title.strip().rstrip(". ")
    if len(title) <= limit:
        return title
    head, space, _ = title[: limit + 1].rpartition(" ")
    return (head if space else title[:limit]).rstrip(". ")


def format_commit_message(text: str, wip: bool = False) -> str:
    """Make a git message from text whose first line is the title and whose other lines are the body."""
    title, _, body = text.strip().partition("\n")
    suffix = WIP_TITLE_SUFFIX if wip else ""
    title = _short_title(title, COMMIT_TITLE_MAX_LENGTH - len(suffix)) + suffix
    body = body.strip()
    return f"{title}\n\n{body}\n" if body else f"{title}\n"


def _read_stripped(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def commit_message(folder: Path, wip: bool = False) -> tuple[str, str | None]:
    """Return the commit message of an item, and a warning if the implementer wrote none.

    The item title stands in then, so that a missing file does not block finished work.
    """
    written = _read_stripped(folder / COMMIT_MESSAGE_FILE)
    if written:
        return format_commit_message(written, wip), None
    request = _read_stripped(folder / REQUEST_FILE)
    title = request.partition("\n")[0].removeprefix("# ")
    if not title:
        raise StateError(f"{folder} has no {COMMIT_MESSAGE_FILE} and no title in {REQUEST_FILE}")
    if read_state(folder).settings.profile == "review":
        return format_commit_message(title, wip), None  # no agent of a review item writes a message
    warning = f"{COMMIT_MESSAGE_FILE} is missing or empty, so the message is the item title"
    return format_commit_message(title, wip), warning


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


def _dry_run_agent(agent: str, settings: dict[str, tuple[str, str]]) -> str:
    model, effort = settings.get(agent, ("unknown", "unknown"))
    return f"{agent}, {model}/{effort}"


def _dry_run_line(label: str, agent: str, settings: dict[str, tuple[str, str]]) -> str:
    model, effort = settings.get(agent, ("unknown", "unknown"))
    return f"{label:<13} {agent:<18} {model}/{effort}"


def render_dry_run(
    entries: list[tuple[rq.Item, ItemState]],
    settings: dict[str, tuple[str, str]],
    instructions: dict[str, str],
    problems: list[str] | None = None,
) -> str:
    hook_lines = {hook: _dry_run_line(hook, HOOK_AGENT, settings) for hook in instructions}
    lines = [hook_lines[ri.BEFORE_RUN]] if ri.BEFORE_RUN in hook_lines else []
    # A run without items still does its "Before run" step, but not its "After run" step.
    if not entries:
        return "\n".join(lines + ["Nothing to run: no queued or in-progress items."]) + "\n"
    for item, state in entries:
        lines.append(f"{item.id or '(new)'} [{item.status}] {item.title}")
        if state.has_draft_plan:
            lines.append(f"  held: {PLAN_HELD_REASON}")
            continue
        if state.options is None and item.parsed.problems:
            lines += [f"  error: {problem}" for problem in item.parsed.problems]
            continue
        lines += [
            _dry_run_line(f"  {stage}", AGENT_BY_STAGE[stage], settings) for stage in remaining_stages(state)
        ]
    if ri.AFTER_RUN in hook_lines:
        lines.append(hook_lines[ri.AFTER_RUN])
    if problems:
        lines += ["", "A run stops before its first item:"] + [f"  {problem}" for problem in problems]
    lines.append("")
    for spec in LOOPS:
        lines.append(
            f"A failed {spec.stage} adds up to {MAX_FIX_ROUNDS} {spec.fix_stage} rounds"
            f" (implementer, then {AGENT_BY_STAGE[spec.stage]})."
        )
    lines.append(
        "If the run branch has new code when an item is ready, one more check runs"
        f" ({_dry_run_agent(INTEGRATION_CHECK_AGENT, settings)})."
    )
    return "\n".join(lines) + "\n"


@dataclass
class ReportRow:
    id: str
    title: str
    outcome: str  # done, blocked, stopped, or landed
    commit: str | None = None
    reviews: int = 0
    fix_rounds: int = 0
    quality_reviews: int = 0
    refactor_rounds: int = 0
    quality_debt: bool = False
    decisions: int = 0
    has_manual_test: bool = False
    blocked_note: list[str] = field(default_factory=list)
    proposals: list[str] = field(default_factory=list)
    profile: str = "full"
    has_branch_review: bool = False
    group: str | None = None
    landed: bool = False  # the commit of a grouped item is on the run branch


def _count_decisions(folder: Path) -> int:
    path = folder / "decisions.md"
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("## "))


def _read_blocked_note(folder: Path) -> list[str]:
    path = folder / BLOCKED_FILE
    if not path.exists():
        return []
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return lines[:BLOCKED_NOTE_MAX_LINES]


def read_list_section(path: Path, heading: str) -> list[str]:
    """Return the `- ` items under the `## <heading>` line of a Markdown file, up to the next heading."""
    if not path.exists():
        return []
    items, inside = [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            inside = line[3:].strip() == heading
        elif inside and line.startswith("- "):
            items.append(line[2:].strip())
    return items


def collect_report_row(item: rq.Item, items_dir: Path) -> ReportRow:
    folder = items_dir / (item.id or "")
    state = read_state(folder)
    outcome = {"done": "done", "blocked": "blocked"}.get(item.status, "landed" if state.landed else "stopped")
    return ReportRow(
        id=item.id or "",
        title=item.title,
        outcome=outcome,
        commit=state.commit,
        reviews=len(state.review.results),
        fix_rounds=state.review.rounds,
        quality_reviews=len(state.quality.results),
        refactor_rounds=state.quality.rounds,
        quality_debt=outcome == "done" and state.quality_debt,
        decisions=_count_decisions(folder),
        has_manual_test=(folder / MANUAL_TEST_FILE).exists(),
        blocked_note=_read_blocked_note(folder) if outcome == "blocked" else [],
        proposals=read_list_section(folder / RETRO_FILE, PROPOSALS_HEADING),
        profile=state.settings.profile,
        has_branch_review=(folder / BRANCH_REVIEW_FILE).exists(),
        group=state.settings.group,
        landed=state.landed,
    )


def render_report(run_id: str, branch: str, rows: list[ReportRow], paused: bool = False) -> str:
    lines = [f"# Run report: {run_id}", "", f"Branch: `{branch}`. Nothing was pushed.", ""]
    if any(row.commit and row.outcome != "done" and not row.landed for row in rows):
        lines += ["The commit of a blocked or stopped item is on its `relay/item-` branch, not on this one.", ""]
    if paused:
        lines += ["The run paused on request. Run `/relay:run` to continue with the next item.", ""]
    lines += ["## Items", ""]
    lines += [
        "| Item | Outcome | Commit | Reviews | Fix rounds | Quality reviews | Refactor rounds | Decisions | Manual test |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        manual = f"`.relay/items/{row.id}/{MANUAL_TEST_FILE}`" if row.has_manual_test else "-"
        commit = f"`{row.commit}`" if row.commit else "-"
        lines.append(
            f"| {row.id}: {row.title} | {row.outcome} | {commit} | {row.reviews} | {row.fix_rounds}"
            f" | {row.quality_reviews} | {row.refactor_rounds} | {row.decisions} | {manual} |"
        )
    debt = [row for row in rows if row.quality_debt]
    if debt:
        lines += ["", "## Quality debt", ""]
        lines += ["These items are committed with open quality findings. The last round of each file lists them.", ""]
        lines += [f"- {row.id}: `.relay/items/{row.id}/{QUALITY_FILE}`" for row in debt]
    groups: dict[str, list[str]] = {}
    for row in rows:
        if row.group:
            groups.setdefault(row.group, []).append(row.id)
    if groups:
        lines += ["", "## Groups", ""]
        lines += [f"- `{name}`: {', '.join(ids)}" for name, ids in groups.items()]
    waiting = [row for row in rows if row.outcome == "landed"]
    if waiting:
        lines += ["", "## Waiting for their group", ""]
        lines += ["The code of these items is on the run branch. Their test guide is not written yet.", ""]
        lines += [f"- {row.id}: run `/relay:run` again to continue." for row in waiting]
    unreviewed = [row for row in rows if row.profile == "quick" and row.commit]
    if unreviewed:
        lines += ["", "## Not reviewed", ""]
        lines += ["No agent reviewed these quick items. Read or test each change yourself.", ""]
        lines += [f"- {row.id}: {row.title}" for row in unreviewed]
    findings = [row for row in rows if row.has_branch_review]
    if findings:
        lines += ["", "## Branch reviews", ""]
        lines += [f"- {row.id}: `.relay/items/{row.id}/{BRANCH_REVIEW_FILE}`" for row in findings]
    for row in rows:
        if row.outcome == "blocked":
            lines += ["", f"## Blocked: {row.id}", ""]
            lines += [f"> {line}" for line in row.blocked_note] or ["> (no blocked.md found)"]
            lines += ["", "To retry, answer the question, then change `[!]` back to `[ ]` in `QUEUE.md`."]
    stopped = [row for row in rows if row.outcome == "stopped"]
    if stopped:
        lines += ["", "## Stopped early", ""]
        lines += [f"- {row.id}: run `/relay:run` again to continue." for row in stopped]
    with_proposals = [row for row in rows if row.proposals]
    if with_proposals:
        lines += ["", "## Process proposals", ""]
        lines.append("The retro proposed these changes to the Relay prompts. Relay did not apply them.")
        for row in with_proposals:
            lines += ["", f"### {row.id}", ""] + [f"- {proposal}" for proposal in row.proposals]
    return "\n".join(lines) + "\n"


def _split_ids(value: str) -> list[str]:
    return [part for part in value.split(",") if part]


def _items_by_id(queue_file: Path) -> dict[str, rq.Item]:
    items = rq.parse_items(rq.split_lines(rq.read_queue(queue_file)))
    return {item.id: item for item in items if item.id}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def add_folder(command: argparse.ArgumentParser) -> None:
        command.add_argument("folder", type=Path, help="the item folder, .relay/items/<id>")

    next_command = commands.add_parser("next", help="print the next stage as JSON")
    add_folder(next_command)
    next_command.add_argument("--stop-after", choices=STOP_AFTER_CHOICES)
    done = commands.add_parser("done", help=f"mark {', '.join(DONE_STAGES)} done")
    add_folder(done)
    done.add_argument("stage", choices=DONE_STAGES)
    for spec in LOOPS:
        result = commands.add_parser(spec.stage, help=f"record a {spec.stage} result")
        add_folder(result)
        result.add_argument("result", choices=spec.results)
        fix_round = commands.add_parser(spec.fix_stage, help=f"record a finished {spec.fix_stage} round")
        add_folder(fix_round)
    commit = commands.add_parser("commit", help="record the commit hash of the item")
    add_folder(commit)
    commit.add_argument("hash")
    integration = commands.add_parser("integration", help="record that the item did not fit the run branch")
    add_folder(integration)
    integration.add_argument("failure", choices=INTEGRATION_FAILURES)
    message = commands.add_parser("message", help="print the commit message of the item; changes nothing")
    add_folder(message)
    message.add_argument("--wip", action="store_true", help="mark the title as work in progress")
    retry = commands.add_parser("retry", help="restart a blocked item that the user answered")
    add_folder(retry)
    replan = commands.add_parser("replan", help="plan again, because the run branch changed while the item waited")
    add_folder(replan)
    show = commands.add_parser("show", help="print the state as JSON")
    add_folder(show)

    init = commands.add_parser("init", help="store the options of an item, and write its request file")
    add_folder(init)
    init.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))

    dry_run = commands.add_parser("dry-run", help="print the stages and models that a run would use")
    dry_run.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    dry_run.add_argument("--agents", type=Path, required=True, help="the plugin agents folder")
    report = commands.add_parser("report", help="write RUN-REPORT.md")
    report.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    report.add_argument("--run-id", required=True)
    report.add_argument("--branch", required=True)
    report.add_argument("--items", required=True, help="comma-separated item ids of this run")
    report.add_argument("--out", type=Path, required=True)
    report.add_argument("--paused", action="store_true", help="the run stopped because a pause was requested")
    pause = commands.add_parser("pause", help="ask the active run to stop after its current item")
    pause.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    pause.add_argument("--clear", action="store_true", help="remove the request and print whether there was one")
    stop_item = commands.add_parser("stop-item", help="ask the active run to stop one item now")
    stop_item.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    stop_item.add_argument("id", nargs="?", help="the item id; with --clear, no id clears every request")
    stop_item.add_argument("--clear", action="store_true", help="remove the request, and print the ids that had one")
    lock_info_command = commands.add_parser("lock-info", help="print who holds the run lock and when it last acted")
    lock_info_command.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    lock = commands.add_parser("lock", help="take the run lock, so that a second run cannot start")
    lock.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    lock.add_argument("--owner", required=True, help="the session id of the run")
    unlock = commands.add_parser("unlock", help="release the run lock")
    unlock.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    holder = unlock.add_mutually_exclusive_group(required=True)
    holder.add_argument("--owner", help="the session id of the run")
    holder.add_argument("--force", action="store_true", help="remove the lock of a run that is not active")
    status = commands.add_parser("status", help="print the queue and stage progress as JSON; changes nothing")
    status.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    status.add_argument("--items", default="", help="comma-separated item ids of this run")
    status.add_argument("--stop-after", choices=STOP_AFTER_CHOICES)
    answer = commands.add_parser("answer", help="answer a blocked item from standard input, and queue it again")
    answer.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    answer.add_argument("id", help="the id of the blocked item")
    overview = commands.add_parser("overview", help="print the pending items and queue errors as JSON; changes nothing")
    overview.add_argument("--queue", type=Path, default=Path(rq.DEFAULT_QUEUE_FILE))
    return parser


def _project_root(queue_file: Path) -> Path:
    return queue_file.resolve().parent


def run(args: argparse.Namespace) -> None:
    if args.command == "dry-run":
        items = rq.parse_items(rq.split_lines(rq.read_queue(args.queue)))
        root = _project_root(args.queue)
        entries = [
            (item, with_queue_options(read_state(root / ITEMS_DIR / (item.id or "")), item))
            for item in rq.pending_items(items)
        ]
        instructions = ri.read_instructions(root / ri.INSTRUCTIONS_FILE)
        problems = rq.layout_problems(rq.read_queue(args.queue))
        print(render_dry_run(entries, load_agent_settings(args.agents), instructions, problems), end="")
    elif args.command == "init":
        item = _items_by_id(args.queue).get(args.folder.name)
        if item is None:
            raise StateError(f"no queue item has the id {args.folder.name}")
        rq.print_json(init_item(args.folder, item))
    elif args.command == "report":
        by_id = _items_by_id(args.queue)
        ids = _split_ids(args.items)
        missing = [item_id for item_id in ids if item_id not in by_id]
        if missing:
            raise StateError(f"no queue item has the id {', '.join(missing)}")
        items_dir = _project_root(args.queue) / ITEMS_DIR
        rows = [collect_report_row(by_id[item_id], items_dir) for item_id in ids]
        rq.write_text(args.out, render_report(args.run_id, args.branch, rows, args.paused))
    elif args.command == "status":
        rq.print_json(queue_status(args.queue, _split_ids(args.items), args.stop_after))
    elif args.command == "overview":
        rq.print_json(queue_overview(args.queue, datetime.now()))
    elif args.command == "pause":
        flag = _project_root(args.queue) / PAUSE_FILE
        if args.clear:
            rq.print_json({"was_requested": clear_pause(flag)})
        else:
            request_pause(flag)
            rq.print_json({"pause_requested": True})
    elif args.command == "stop-item":
        root = _project_root(args.queue)
        if args.clear:
            rq.print_json({"cleared": clear_halt(root, args.id)})
        elif args.id:
            request_halt(root, args.id)
            rq.print_json({"stop_requested": args.id})
        else:
            raise StateError("stop-item needs the id of an item, or --clear")
    elif args.command == "answer":
        rq.print_json(answer_blocked(_project_root(args.queue), args.queue, args.id, sys.stdin.read()))
    elif args.command == "lock-info":
        rq.print_json(lock_info(rq.lock_path(_project_root(args.queue), RUN_LOCK_FILE), datetime.now()))
    elif args.command == "lock":
        acquire_run_lock(rq.lock_path(_project_root(args.queue), RUN_LOCK_FILE), args.owner, datetime.now())
    elif args.command == "unlock":
        # --force and --owner exclude each other, so a forced release has no owner.
        released = release_run_lock(rq.lock_path(_project_root(args.queue), RUN_LOCK_FILE), args.owner)
        rq.print_json({"released": released})
    else:
        run_item_command(args)


def print_commit_message(folder: Path, wip: bool) -> None:
    message, warning = commit_message(folder, wip)
    if warning:
        print(f"relay_state.py: warning: {warning}", file=sys.stderr)
    print(message, end="")


def run_item_command(args: argparse.Namespace) -> None:
    if args.command == "message":
        print_commit_message(args.folder, args.wip)
        return
    state = read_state(args.folder)
    if args.command == "next":
        rq.print_json(next_step(state, args.stop_after).to_json())
        return
    if args.command == "show":
        rq.print_json(state.to_json())
        return
    if args.command == "done":
        state = mark_done(state, args.stage)
    elif args.command in LOOP_BY_STAGE:
        if args.command == "review" and args.result == "pass":
            problem = review_evidence_problem(args.folder)
            if problem:
                raise StateError(f"the review has no evidence: {problem}")
        state = record_loop_result(state, LOOP_BY_STAGE[args.command], args.result)
    elif args.command in LOOP_BY_FIX_STAGE:
        state = record_loop_round(state, LOOP_BY_FIX_STAGE[args.command])
    elif args.command == "retry":
        archive_blocked_note(args.folder)
        state = reset_for_retry(state)
    elif args.command == "replan":
        state = reset_for_replan(state)
        note_replan(args.folder)
    elif args.command == "commit":
        state = replace(state, commit=args.hash)
    elif args.command == "integration":
        state = record_integration_failure(state, args.failure)
    write_state(args.folder, state)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        run(args)
    except (StateError, rq.QueueError, ri.InstructionsError) as error:
        print(f"relay_state.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    rq.use_utf8_streams()
    sys.exit(main())
