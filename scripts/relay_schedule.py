#!/usr/bin/env python3
"""Decide which Relay items run at the same time, and what the run does next.

The rules are pure functions of the queue, the item states, the schedule that the
scheduler agent wrote, and the scope that each plan wrote. A small run state file
holds what only the run knows: which items began, which agents work now, and how long
each stage took. The orchestrator can lose its context and continue from the output
of `next`.

If Relay is not sure that two items are independent, they run one after the other.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path

import relay_budget as rb
import relay_git as rg
import relay_options as ro
import relay_queue as rq
import relay_state as rs

DEFAULT_PARALLEL = 3
MIN_PARALLEL = 1
MAX_PARALLEL = 5
DEFAULT_STAGE_TIMEOUT_MINUTES = 60
MAX_STAGE_TIMEOUT_MINUTES = 24 * 60
TIMEOUT_KEY = "stage_timeout_minutes"
WATCH_INTERVAL_SECONDS = 30
# A watch writes a heartbeat at each interval, so an older one means that no watch runs.
WATCH_STALE_SECONDS = 3 * WATCH_INTERVAL_SECONDS
RUNS_DIR = rs.RUNS_DIR
SCHEDULE_FILE = "schedule.json"
SCOPE_FILE = rs.SCOPE_FILE
OUTCOME_FILE = "outcome.json"
# Only one retro writes `.relay/lessons.md` at a time.
SERIAL_STAGES = ("retro",)
INTEGRATE_STAGE = "integrate"
CHANGED_CODE_TITLE = "# The approved plan does not fit the code"
LISTED_FILES = 5  # the files that a reason names; blocked.md lists them all

_DRIVE = re.compile(r"[A-Za-z]:")


class ScheduleError(Exception):
    """A request that the schedule cannot satisfy. The message is for the user."""


# ---- limit -----------------------------------------------------------------


def parse_limit(value: object, source: str) -> int:
    """A parallel limit is a whole number from 1 to 5. Relay never lowers a bad value on its own."""
    if isinstance(value, bool) or not isinstance(value, int) or not MIN_PARALLEL <= value <= MAX_PARALLEL:
        raise ScheduleError(f"{source} must be a whole number from {MIN_PARALLEL} to {MAX_PARALLEL}, not {value!r}")
    return value


def choose_limit(root: Path, flag: int | None) -> int:
    """The flag replaces the configuration for one run."""
    if flag is not None:
        return parse_limit(flag, "--parallel")
    config = rs.read_config(root)
    if "max_parallel" not in config:
        return DEFAULT_PARALLEL
    return parse_limit(config["max_parallel"], f"max_parallel in {root / rs.CONFIG_FILE}")


def choose_stage_timeout(root: Path) -> int:
    """The seconds that a stage can take, from `stage_timeout_minutes` in the configuration. 0 means no limit."""
    minutes = rs.read_config(root).get(TIMEOUT_KEY, DEFAULT_STAGE_TIMEOUT_MINUTES)
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 0 <= minutes <= MAX_STAGE_TIMEOUT_MINUTES:
        raise ScheduleError(
            f"{TIMEOUT_KEY} in {root / rs.CONFIG_FILE} must be a whole number"
            f" from 0 to {MAX_STAGE_TIMEOUT_MINUTES}, not {minutes!r}"
        )
    return minutes * 60


# ---- schedule and scope ----------------------------------------------------


@dataclass(frozen=True)
class Rule:
    after: tuple[str, ...] = ()  # items that must be on the run branch first
    exclusive: bool = False  # the item runs alone
    reason: str = ""


def parse_schedule(text: str, ids: list[str]) -> tuple[dict[str, Rule], list[str]]:
    """Read the schedule of the scheduler agent. The problems are empty if the schedule is usable."""
    try:
        data = json.loads(text)
    except ValueError as error:
        return {}, [f"{SCHEDULE_FILE} is not JSON: {error}"]
    entries = data.get("items") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        return {}, [f'{SCHEDULE_FILE} needs an "items" object']
    problems = [f"{name} is not an item of this run" for name in entries if name not in ids]
    rules: dict[str, Rule] = {}
    for position, item_id in enumerate(ids):
        entry = entries.get(item_id)
        if not isinstance(entry, dict):
            problems.append(f"{item_id} has no entry")
            continue
        after, exclusive, reason = entry.get("after", []), entry.get("exclusive", False), entry.get("reason")
        if not isinstance(after, list) or not all(isinstance(name, str) for name in after):
            problems.append(f"{item_id}: after must be a list of item ids")
        elif any(name not in ids[:position] for name in after):
            problems.append(f"{item_id}: after names an item that is unknown or not earlier in the run")
        elif not isinstance(exclusive, bool):
            problems.append(f"{item_id}: exclusive must be true or false")
        elif not isinstance(reason, str) or not reason.strip():
            problems.append(f"{item_id}: reason must be one sentence")
        else:
            rules[item_id] = Rule(tuple(after), exclusive, reason.strip())
    return (rules, []) if not problems else ({}, problems)


def normalize_path(path: str) -> str | None:
    """A path of a scope in one spelling, or None if it is not a path inside the repository.

    Case is ignored, so that two spellings of one file on Windows or macOS still meet.
    """
    name = path.strip().replace("\\", "/").lower()
    while name.startswith("./"):
        name = name[2:]
    parts = [part for part in name.split("/") if part]
    if not parts or name.startswith("/") or _DRIVE.match(name) or ".." in parts or parts == ["."]:
        return None
    return "/".join(parts)


def _parse_paths(text: str, key: str) -> tuple[str, ...] | None:
    """The paths of one list in `scope.json`, or None if the list is missing or not usable."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    paths = data.get(key) if isinstance(data, dict) else None
    if not isinstance(paths, list) or not all(isinstance(name, str) for name in paths):
        return None
    names = [normalize_path(name) for name in paths]
    return None if None in names else tuple(sorted(set(names)))  # type: ignore[arg-type]


def parse_scope(text: str) -> tuple[str, ...] | None:
    """The files and folders that a plan will change. None means unknown, so no item can rely on it."""
    return _parse_paths(text, "files") or None  # a plan that names no file says nothing


def parse_reads(text: str) -> tuple[str, ...] | None:
    """The files that a plan relies on and does not change. The list can be empty, but not missing."""
    return _parse_paths(text, "reads")


def _inside(child: str, parent: str) -> bool:
    # A name without a slash can be a folder, so it covers what lies under it.
    return child == parent or child.startswith(parent + "/")


def overlap(first: tuple[str, ...], second: tuple[str, ...]) -> str | None:
    """A name that both scopes cover, or None."""
    for one in first:
        for other in second:
            if _inside(one, other) or _inside(other, one):
                return one if len(one) >= len(other) else other
    return None


# ---- approved plans --------------------------------------------------------


def changed_plan_files(root: Path, base: str, paths: tuple[str, ...]) -> tuple[str, ...]:
    """The files of a plan that differ between the commit that it was written for and the present one.

    If that commit no longer exists, nothing shows that a file is still the same, so all of them count.
    """
    changed = rg.changed_files(root, base, "HEAD")
    if changed is None:
        return paths
    return tuple(name for name in changed if (path := normalize_path(name)) and overlap((path,), paths))


def _changed_code_reason(changed: tuple[str, ...] | None) -> str:
    if changed is None:
        return (
            "scope.json is not usable, so Relay cannot test whether the code changed after you approved the plan."
            " Run `/relay:plan <id>`"
        )
    listed = ", ".join(changed[:LISTED_FILES])
    more = f", and {len(changed) - LISTED_FILES} more" if len(changed) > LISTED_FILES else ""
    return f"the code changed after you approved the plan: {listed}{more}. Run `/relay:plan <id>`"


def write_changed_code_note(folder: Path, base: str, changed: tuple[str, ...] | None) -> None:
    """Write `blocked.md` for an approved item, so that the list of files is complete on every run."""
    if changed is None:
        finding = "`scope.json` is not usable, so Relay cannot test whether the code changed.\n"
    else:
        finding = f"These files of the plan changed after commit `{base}`, or that commit is gone:\n\n"
        finding += "".join(f"- `{name}`\n" for name in changed)
    command = f"Run `/relay:plan {folder.name}` to refresh the plan, or to approve it as it is.\n"
    rq.write_text(folder / rs.BLOCKED_FILE, f"{CHANGED_CODE_TITLE}\n\n{command}\n{finding}")


# ---- run state -------------------------------------------------------------


@dataclass(frozen=True)
class Busy:
    stage: str
    agent: str | None = None
    started: float = 0.0  # seconds since the epoch; 0 where the time is not known


@dataclass(frozen=True)
class RunState:
    items: tuple[str, ...]  # the ids of the run, in run order
    limit: int
    serial: str | None = None  # why the run is serial, if it is
    begun: tuple[str, ...] = ()
    stopped: tuple[str, ...] = ()  # items that stopped and stay in progress
    landed: tuple[str, ...] = ()  # items that reached the run branch, in that order
    stale: tuple[str, ...] = ()  # items whose plan an integrated item made old
    busy: dict[str, Busy] = field(default_factory=dict)
    started: float = 0.0
    peak: int = 0  # the most stages that agents worked on at the same time
    history: tuple[dict, ...] = ()  # one entry for each stage that ended: item, stage, seconds
    budget: rb.Budget | None = None
    lowest_limit: int = 0  # the lowest limit that a brake gave during the run; 0 if none
    begin_blocked: str | None = None  # why the budget stopped new items, once it did
    stage_timeout: int = 0  # the seconds that a stage can take; 0 means no limit

    @property
    def effective_limit(self) -> int:
        return 1 if self.serial else self.limit

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict) -> "RunState":
        budget = data.get("budget")
        return cls(
            items=tuple(data["items"]),
            limit=int(data["limit"]),
            serial=data.get("serial"),
            begun=tuple(data.get("begun", ())),
            stopped=tuple(data.get("stopped", ())),
            landed=tuple(data.get("landed", ())),
            stale=tuple(data.get("stale", ())),
            busy={name: Busy(**entry) for name, entry in data.get("busy", {}).items()},
            started=float(data.get("started", 0.0)),
            peak=int(data.get("peak", 0)),
            history=tuple(data.get("history", ())),
            budget=rb.Budget(**budget) if budget else None,
            lowest_limit=int(data.get("lowest_limit", 0)),
            begin_blocked=data.get("begin_blocked"),
            stage_timeout=int(data.get("stage_timeout", 0)),
        )


def with_member(names: tuple[str, ...], name: str) -> tuple[str, ...]:
    return names if name in names else names + (name,)


def without_member(names: tuple[str, ...], name: str) -> tuple[str, ...]:
    return tuple(each for each in names if each != name)


def mark_begun(run: RunState, item_id: str) -> RunState:
    _require_member(run, item_id)
    return replace(run, begun=with_member(run.begun, item_id))


def mark_busy(run: RunState, item_id: str, stage: str, agent: str | None, now: float = 0.0) -> RunState:
    """A stage agent starts. A new plan makes the plan of the item current again."""
    _require_member(run, item_id)
    if item_id in run.busy:
        raise ScheduleError(f"item {item_id} is busy with {run.busy[item_id].stage}")
    if stage == INTEGRATE_STAGE and any(busy.stage == INTEGRATE_STAGE for busy in run.busy.values()):
        raise ScheduleError("another item is integrating")
    stale = without_member(run.stale, item_id) if stage == "plan" else run.stale
    busy = {**run.busy, item_id: Busy(stage, agent, now)}
    return replace(run, busy=busy, stale=stale, peak=max(run.peak, len(busy)))


def mark_agent(run: RunState, item_id: str, agent: str) -> RunState:
    """Name the agent of a stage that was marked busy before the agent started."""
    if item_id not in run.busy:
        raise ScheduleError(f"item {item_id} is not busy")
    return replace(run, busy={**run.busy, item_id: replace(run.busy[item_id], agent=agent)})


def mark_idle(run: RunState, item_id: str, now: float = 0.0) -> RunState:
    """The stage of an item ended. Its time goes into the history."""
    _require_member(run, item_id)
    busy = run.busy.get(item_id)
    history = run.history
    if busy and busy.started:
        history += ({"item": item_id, "stage": busy.stage, "seconds": round(max(now - busy.started, 0.0), 1)},)
    return replace(run, busy={name: each for name, each in run.busy.items() if name != item_id}, history=history)


def mark_finished(run: RunState, agent: str, now: float = 0.0) -> tuple[RunState, str, Busy]:
    """An agent reported. Returns the item that it worked for."""
    for item_id, busy in run.busy.items():
        if busy.agent == agent:
            return mark_idle(run, item_id, now), item_id, busy
    raise ScheduleError(f"no stage is busy with the agent {agent}")


def mark_stopped(run: RunState, item_id: str) -> RunState:
    _require_member(run, item_id)
    return replace(run, stopped=with_member(run.stopped, item_id))


def _require_member(run: RunState, item_id: str) -> None:
    if item_id not in run.items:
        raise ScheduleError(f"item {item_id} is not an item of this run")


def overdue(run: RunState, now: float) -> list[dict]:
    """The busy stages that passed the time limit of the run.

    While an item integrates, only that stage can be late. To block another item
    commits on the run branch, and that makes the prepared item old.
    """
    if not run.stage_timeout:
        return []
    integrating = {name for name, busy in run.busy.items() if busy.stage == INTEGRATE_STAGE}
    return [
        {"id": name, "stage": busy.stage, "agent": busy.agent, "minutes": run.stage_timeout // 60}
        for name, busy in run.busy.items()
        if (not integrating or name in integrating) and busy.started and now - busy.started > run.stage_timeout
    ]


# ---- the next actions ------------------------------------------------------


@dataclass(frozen=True)
class RunItem:
    """An item of the run as the rules see it."""

    id: str
    line: int
    title: str
    mark: str  # the queue mark: " " queued, "~" in progress, "x" done, "!" blocked
    state: rs.ItemState
    scope: tuple[str, ...] | None  # None while the plan is not written, or if its scope is not usable
    halt: bool = False  # the user asked to stop this item now
    problem: str | None = None  # why the options of an item that has not started are not usable
    group_open: bool = False  # an item of its group is not on the run branch yet
    # Both only for an approved plan that is not built yet.
    reads: tuple[str, ...] = ()  # the files that the plan relies on and does not change
    changed: tuple[str, ...] | None = ()  # the files of the plan that changed; None if no test is possible

    @property
    def options(self) -> ro.Options:
        return self.state.settings

    @property
    def parked(self) -> bool:
        """Its code is on the run branch, and its late stages wait for the rest of the group."""
        return self.state.landed and self.group_open


@dataclass(frozen=True)
class Plan:
    status: str  # actions, waiting, done, or stuck
    actions: list[dict] = field(default_factory=list)
    waiting: list[dict] = field(default_factory=list)  # items that could act but must wait, with the reason
    held: list[dict] = field(default_factory=list)  # items that cannot start in this run, with the reason
    begun: list[str] = field(default_factory=list)
    landed: list[str] = field(default_factory=list)
    active: list[str] = field(default_factory=list)  # the items that began and have not ended
    busy: list[dict] = field(default_factory=list)  # the stages that agents work on now
    limit: int = 1  # the number of items that can run at the same time now
    begin_blocked: str | None = None  # why no new item starts
    paused_by: str | None = None  # the item with `pause=after` that holds back later items
    options_error: dict | None = None  # the item whose bad option holds back it and later items

    def to_json(self) -> dict:
        return asdict(self)


def plan_next(
    items: list[RunItem],
    run: RunState,
    rules: dict[str, Rule],
    stop_after: str | None,
    paused: bool,
    limit: int | None = None,
    begin_blocked: str | None = None,
    now: float = 0.0,
) -> Plan:
    """What the run does next. `limit` and `begin_blocked` come from the brakes; they default to the run's."""
    limit = run.effective_limit if limit is None else limit
    by_id = {item.id: item for item in items}
    order = {item.id: position for position, item in enumerate(items)}

    def step_of(item: RunItem) -> rs.Step:
        return rs.next_step(item.state, stop_after)

    active = [
        item
        for item in items
        if item.id in run.begun and item.mark == "~" and item.id not in run.stopped
    ]
    # The items whose code is not on the run branch yet. Only these hold back later items.
    unlanded = [item for item in active if not item.state.landed]
    actions: list[dict] = []
    waiting: list[dict] = []
    integrating = any(busy.stage == INTEGRATE_STAGE for busy in run.busy.values())
    busy_stages = {busy.stage for busy in run.busy.values()}
    late = {entry["id"]: entry for entry in overdue(run, now)}

    def wait(item: RunItem, reason: str) -> None:
        waiting.append({"id": item.id, "reason": reason})

    for item in active:
        busy = run.busy.get(item.id)
        # A stop request wins, because it keeps the item in progress. It cannot stop an integration.
        if item.id in late and not (item.halt and busy.stage != INTEGRATE_STAGE):
            actions.append({"action": "timeout", **late[item.id]})
            continue
        if item.halt:
            if busy and busy.stage == INTEGRATE_STAGE:
                wait(item, "it integrates now, and the stop request waits for that")
            else:
                actions.append({"action": "halt", "id": item.id, "agent": busy.agent if busy else None})
            continue
        if busy:
            continue
        if item.parked:
            wait(item, f"the items of group {item.options.group} are not all on the run branch")
            continue
        step = step_of(item)
        ahead = [other for other in unlanded if order[other.id] < order[item.id]]
        if step.stage in ("blocked", "stop"):
            if integrating:
                wait(item, "an integration is in progress")
            elif step.stage == "blocked":
                actions.append({"action": "block", "id": item.id, "reason": step.reason})
            else:
                actions.append({"action": "stop", "id": item.id})
        elif step.stage == "finish":
            if integrating or any(action["action"] == "integrate" for action in actions):
                wait(item, "another item is integrating")
            elif ahead:
                wait(item, f"{ahead[0].id} comes first in the queue and is not integrated")
            else:
                actions.append({"action": "integrate", "id": item.id})
        elif step.stage == "close":
            if integrating:
                wait(item, "an integration is in progress")
            else:
                actions.append({"action": "close", "id": item.id})
        elif item.state.landed and len(run.busy) + _stage_count(actions) >= limit:
            wait(item, f"{limit} agents are at work already")  # a whole group is ready at once
        elif step.stage == "impl" and item.state.has_approved_plan:
            # An integration in this list can still change a file of the plan before the agent starts.
            if integrating or any(action["action"] == "integrate" for action in actions):
                wait(item, "another item is integrating")
            elif item.changed != ():
                actions.append({"action": "block", "id": item.id, "reason": _changed_code_reason(item.changed)})
            elif reason := _impl_wait_reason(item, ahead):
                wait(item, reason)
            else:
                actions.append(_stage_action(item, step.stage))
        elif step.stage == "impl":
            if item.id in run.stale:
                actions.append({"action": "replan", "id": item.id})
            elif reason := _impl_wait_reason(item, ahead):
                wait(item, reason)
            else:
                actions.append(_stage_action(item, step.stage))
        elif step.stage in SERIAL_STAGES:
            if step.stage in busy_stages or any(action.get("stage") == step.stage for action in actions):
                wait(item, f"only one {step.stage} runs at a time")
            elif first := _earlier_without_retro(item, active, order):
                wait(item, f"the retros of a group run in queue order, so it waits for {first}")
            else:
                actions.append(_stage_action(item, step.stage, _earlier_members(item, items, order)))
        else:
            actions.append(_stage_action(item, step.stage))

    if any(action["action"] == "integrate" for action in actions):
        # An integration check runs in the background. A commit of the run branch in that time would
        # make the prepared item old, so the records of a blocked or stopped item wait for it.
        for action in [each for each in actions if each["action"] in ("block", "stop", "close", "timeout")]:
            actions.remove(action)
            waiting.append({"id": action["id"], "reason": "an integration is about to start"})

    held = _held_items(items, run, rules, by_id)
    held_ids = {entry["id"] for entry in held}
    startable, barrier = _before_barrier(items, run, _waiting_for_approval(items, held_ids, rules))
    if begin_blocked is None:
        staged = {action["id"] for action in actions}
        # A parked item takes no place, because no agent works for it.
        occupied = [item for item in active if not item.state.landed or item.id in run.busy or item.id in staged]
        actions += _begin_actions(startable, items, run, rules, occupied, held_ids, paused, limit)
    left_out = any(item.id not in run.begun and item.mark in (" ", "~") for item in items[len(startable) :])

    facts = {
        "waiting": waiting,
        "held": held,
        "begun": list(run.begun),
        "landed": list(run.landed),
        "active": [item.id for item in active],
        "busy": [{"id": name, "stage": busy.stage, "agent": busy.agent} for name, busy in run.busy.items()],
        "limit": limit,
        "begin_blocked": begin_blocked,
        "paused_by": barrier.id if left_out and barrier and not barrier.problem else None,
        "options_error": {"id": barrier.id, "reason": barrier.problem} if left_out and barrier and barrier.problem else None,
    }
    if actions:
        return Plan("actions", actions, **facts)
    if run.busy:
        return Plan("waiting", **facts)
    return Plan("stuck" if any(not item.parked for item in active) else "done", **facts)


def _stage_action(item: RunItem, stage: str, group: list[str] | None = None) -> dict:
    action = {"action": "stage", "id": item.id, "stage": stage}
    if item.options.profile != "full":
        action["profile"] = item.options.profile  # the prompt of the agent names it
    if group:
        action["group"] = group
    return action


def _stage_count(actions: list[dict]) -> int:
    return sum(1 for action in actions if action["action"] == "stage")


def _earlier_members(item: RunItem, items: list[RunItem], order: dict[str, int]) -> list[str]:
    """The ids of the items before this one in its group, whose retros its retro can read."""
    if item.options.group is None:
        return []
    return [
        other.id
        for other in items
        if order[other.id] < order[item.id] and other.options.group == item.options.group and other.state.landed
    ]


def _earlier_without_retro(item: RunItem, active: list[RunItem], order: dict[str, int]) -> str | None:
    if item.options.group is None:
        return None
    return next(
        (
            other.id
            for other in active
            if order[other.id] < order[item.id]
            and other.options.group == item.options.group
            and "retro" in other.options.stages
            and "retro" not in other.state.completed
        ),
        None,
    )


def _impl_wait_reason(item: RunItem, ahead: list[RunItem]) -> str | None:
    """The code of an item must not be written while an earlier item may change the same files."""
    for other in ahead:
        if other.scope == ():
            continue  # a review item changes no code
        if item.scope is None:
            why = "it is a quick item" if item.options.profile == "quick" else "the scope of its plan is not usable"
            return f"{why}, so it waits for {other.id}"
        if other.scope is None:
            return f"the scope of {other.id} is not known yet"
        shared = overlap(item.scope, other.scope)
        if shared:
            return f"{other.id} changes {shared} too"
        read = overlap(item.reads, other.scope)
        if read:
            return f"{other.id} changes {read}, and the approved plan relies on it"
    return None


def _held_items(
    items: list[RunItem], run: RunState, rules: dict[str, Rule], by_id: dict[str, RunItem]
) -> list[dict]:
    """Items that stay queued: their plan has no approval, or an item that they need is blocked or stopped."""
    held: dict[str, str] = {}
    for item in items:
        # An item whose code is on the run branch needs nothing from other items any more.
        if item.id in run.begun or item.mark not in (" ", "~") or item.state.landed:
            continue
        if item.state.has_draft_plan:
            held[item.id] = rs.PLAN_HELD_REASON
            continue
        for needed in rules.get(item.id, Rule()).after:
            other = by_id.get(needed)
            if other is not None and other.state.landed:
                continue  # its code is on the run branch, whatever became of its late stages
            if other is None:
                held[item.id] = f"it needs {needed}, which left the queue"
            elif other.id in held:
                held[item.id] = f"it needs {needed}, which is held"
            elif other.mark == "!":
                held[item.id] = f"it needs {needed}, which is blocked"
            elif other.id in run.stopped:
                held[item.id] = f"it needs {needed}, which stopped"
    return [{"id": name, "reason": reason} for name, reason in held.items()]


def _waiting_for_approval(items: list[RunItem], held_ids: set[str], rules: dict[str, Rule]) -> set[str]:
    """The held drafts, and the held items that need one of them."""
    waiting: set[str] = set()
    for item in items:
        needs_one = any(needed in waiting for needed in rules.get(item.id, Rule()).after)
        if item.id in held_ids and (item.state.has_draft_plan or needs_one):
            waiting.add(item.id)
    return waiting


def _before_barrier(
    items: list[RunItem], run: RunState, unapproved: set[str]
) -> tuple[list[RunItem], RunItem | None]:
    """The items that can start in this run, and the item that holds back the others.

    A `pause=after` item is the last one that starts. An item with a bad option does
    not start, and neither do the items after it. A grouped item that reached the run
    branch in an earlier run paused that run already, so it does not pause this one.
    An item in `unapproved` never starts, so its `pause=after` holds nothing back.
    """
    for position, item in enumerate(items):
        if item.problem and item.id not in run.begun:
            return items[:position], item
        paused_before = item.state.landed and item.id not in run.landed
        if item.options.pauses and not paused_before and item.id not in unapproved:
            return items[: position + 1], item
    return items, None


def _begin_actions(
    startable: list[RunItem],
    items: list[RunItem],
    run: RunState,
    rules: dict[str, Rule],
    active: list[RunItem],
    held_ids: set[str],
    paused: bool,
    limit: int,
) -> list[dict]:
    """Start items in run order, up to the limit. A pause starts none."""
    if paused:
        return []
    done_ids = {item.id for item in items if item.mark == "x" or item.state.landed}
    count = len(active)
    exclusive_running = any(rules.get(item.id, Rule()).exclusive for item in active)
    actions: list[dict] = []
    for item in startable:
        if item.id in run.begun or item.id in held_ids or item.mark not in (" ", "~"):
            continue
        rule = Rule() if item.state.landed else rules.get(item.id, Rule())
        if exclusive_running or count >= limit:
            break
        if rule.exclusive and count > 0:
            break  # a later item must not take its turn, or the exclusive item never starts
        if any(needed not in done_ids for needed in rule.after):
            continue
        status = "queued" if item.mark == " " else "in_progress"
        actions.append({"action": "begin", "id": item.id, "line": item.line, "status": status, "title": item.title})
        if not item.parked:
            count += 1
        exclusive_running = rule.exclusive
    return actions


def landed(items: list[RunItem], run: RunState, item_id: str) -> RunState:
    """An item reached the run branch. A plan that its files could change is old now."""
    by_id = {item.id: item for item in items}
    done = by_id[item_id]
    stale = run.stale
    for item in items:
        if item.id == item_id or item.id not in run.begun or item.mark != "~" or item.id in run.busy:
            continue
        if item.state.has_approved_plan:
            continue  # the test for changed code covers it, and a run never writes its plan again
        planned = "plan" in item.state.completed and "impl" not in item.state.completed
        if planned and done.scope != () and (item.scope is None or done.scope is None or overlap(item.scope, done.scope)):
            stale = with_member(stale, item.id)
    return replace(run, stale=stale, landed=with_member(run.landed, item_id))


# ---- the outcome of a run --------------------------------------------------


def _item_outcome(item: RunItem, run: RunState) -> str:
    if item.mark == "x":
        return "done"
    if item.mark == "!":
        return "blocked"
    if item.id in run.stopped:
        return "stopped"
    if item.state.landed:
        return "landed"
    return "active" if item.id in run.begun else "queued"


def build_outcome(
    run_id: str, items: list[RunItem], run: RunState, now: float, spent: float | None
) -> dict:
    """What the run did and what it took, so that the limit can be tuned from numbers and not from guesses."""
    rows = {}
    for item in items:
        stages = [entry for entry in run.history if entry["item"] == item.id]
        rows[item.id] = {
            "outcome": _item_outcome(item, run),
            "commit": item.state.commit,
            "seconds": round(sum(entry["seconds"] for entry in stages), 1),
            "stages": [{"stage": entry["stage"], "seconds": entry["seconds"]} for entry in stages],
            "fix_rounds": item.state.review.rounds,
            "refactor_rounds": item.state.quality.rounds,
            "integration_failures": list(item.state.integration_failures),
        }
    return {
        "run_id": run_id,
        "seconds": round(max(now - run.started, 0.0), 1) if run.started else None,
        "limit": run.limit,
        "lowest_limit": run.lowest_limit or run.effective_limit,
        "serial": run.serial,
        "peak_agents": run.peak,
        "cost_usd": None if spent is None else round(spent, 2),
        "budget_usd": run.budget.limit_usd if run.budget else None,
        "begin_blocked": run.begin_blocked,
        "items": rows,
    }


def render_notes(
    run: RunState,
    held: list[dict],
    spent: float | None,
    paused_by: str | None = None,
    options_error: dict | None = None,
) -> str:
    """The part of the run report that the schedule adds."""
    lines = ["## Parallel run", ""]
    lines.append(f"- Limit: {run.limit} items at the same time.")
    if run.serial:
        lines.append(f"- The run went one item at a time, because {run.serial}.")
    elif run.lowest_limit and run.lowest_limit < run.limit:
        lines.append(f"- A brake lowered the limit to {run.lowest_limit} for a time, because of the usage windows of the account.")
    lines.append(f"- At most {run.peak} agents worked at the same time.")
    if spent is not None:
        budget = f" of the budget of ${run.budget.limit_usd:.2f}" if run.budget else ""
        lines.append(f"- The session spent ${spent:.2f} in this run{budget}.")
    if run.begin_blocked:
        lines.append(f"- The budget stopped new items: {run.begin_blocked}.")
    if paused_by:
        lines.append(
            f"- The run paused after item {paused_by}, because it has `pause=after`."
            " Run `/relay:run` to continue."
        )
    if options_error:
        lines.append(
            f"- The run stopped before item {options_error['id']}, because of its options:"
            f" {options_error['reason']}."
        )
    if held:
        lines += ["", "### Items that stayed queued", ""]
        lines += [f"- {entry['id']}: {entry['reason']}" for entry in held]
    return "\n".join(lines) + "\n"


# ---- files -----------------------------------------------------------------


def run_state_path(root: Path, run_id: str) -> Path:
    return rq.lock_path(root, f"runs/{run_id}.json")


def read_run_state(root: Path, run_id: str) -> RunState:
    path = run_state_path(root, run_id)
    if not path.exists():
        raise ScheduleError(f"run {run_id} has no state. Run `schedule init` first")
    return RunState.from_json(json.loads(path.read_text(encoding="utf-8")))


def write_run_state(root: Path, run_id: str, run: RunState) -> None:
    rq.write_text(run_state_path(root, run_id), json.dumps(run.to_json(), indent=2) + "\n")


def _read_optional(path: Path) -> str | None:
    return path.read_text(encoding="utf-8-sig") if path.exists() else None


def read_rules(root: Path, run_id: str, run: RunState) -> dict[str, Rule]:
    """The rules of the schedule. A serial run has none, because the limit is 1."""
    if run.serial:
        return {}
    text = _read_optional(root / RUNS_DIR / run_id / SCHEDULE_FILE)
    rules, problems = parse_schedule(text, list(run.items)) if text is not None else ({}, ["no schedule"])
    if problems:
        raise ScheduleError(f"the schedule is not usable ({'; '.join(problems)}). Run `schedule check`")
    return rules


def read_scope(folder: Path, mark: str, state: rs.ItemState) -> tuple[str, ...] | None:
    """The files that an item changes. None while nothing says, and empty for an item that changes none."""
    profile = state.settings.profile
    if profile == "review":
        return ()
    # A quick item has no plan. `land` writes its scope from the files that it changed.
    known = mark == "x" if profile == "quick" else "plan" in state.completed
    text = _read_optional(folder / SCOPE_FILE) if known else None
    return parse_scope(text) if text is not None else None


def read_plan_paths(folder: Path) -> tuple[str, ...] | None:
    """The files that a plan changes or relies on. None if `scope.json` does not give both lists."""
    text = _read_optional(folder / SCOPE_FILE)
    files, reads = (parse_scope(text), parse_reads(text)) if text is not None else (None, None)
    return None if files is None or reads is None else tuple(sorted({*files, *reads}))


def _changed_since_approval(root: Path, folder: Path, state: rs.ItemState) -> tuple[str, ...] | None:
    paths = read_plan_paths(folder)
    return None if paths is None else changed_plan_files(root, state.plan_gate.base, paths)


def _open_groups(root: Path, entries: list[rq.Item]) -> set[str]:
    """The groups with an item whose code is not on the run branch yet.

    It looks at the whole queue, because a run can take only a part of a group. A
    blocked item does not hold its group back.
    """
    groups = set()
    for entry in entries:
        if entry.mark not in rq.PENDING_MARKS:
            continue
        stored = rs.read_state(root / rs.ITEMS_DIR / entry.id) if entry.id else rs.ItemState()
        state = rs.with_queue_options(stored, entry)
        if state.settings.group and not state.landed:
            groups.add(state.settings.group)
    return groups


def read_items(root: Path, run: RunState) -> list[RunItem]:
    """Join the queue, the item states, and the scopes of the plans that exist."""
    entries = rq.parse_items(rq.split_lines(rq.read_queue(root / rq.DEFAULT_QUEUE_FILE)))
    queue = {item.id: item for item in entries if item.id}
    halts = rs.halt_requests(root)
    open_groups = _open_groups(root, entries)
    result = []
    for name in run.items:
        entry = queue.get(name)
        if entry is None:
            continue  # The user can edit the queue during a run, so an item that left it is not an error.
        folder = root / rs.ITEMS_DIR / name
        stored = rs.read_state(folder)
        problem = "; ".join(entry.parsed.problems) if stored.options is None and entry.parsed.problems else None
        state = rs.with_queue_options(stored, entry)
        scope = read_scope(folder, entry.mark, state)
        gated = state.has_approved_plan and "impl" not in state.completed and name in run.begun
        result.append(
            RunItem(
                name,
                entry.line,
                entry.title,
                entry.mark,
                state,
                scope,
                name in halts,
                problem,
                state.settings.group in open_groups,
                parse_reads(_read_optional(folder / SCOPE_FILE) or "") or () if gated else (),
                _changed_since_approval(root, folder, state) if gated else (),
            )
        )
    return result


# ---- watch -----------------------------------------------------------------


def watch_path(root: Path, run_id: str) -> Path:
    return rq.lock_path(root, f"watch-{run_id}.json")


def watch_alive(root: Path, run_id: str, now: float) -> bool:
    text = _read_optional(watch_path(root, run_id))
    return text is not None and now - json.loads(text)["at"] <= WATCH_STALE_SECONDS


def needs_watch(root: Path, run_id: str, run: RunState, now: float) -> bool:
    """Whether the orchestrator must start a watch before it waits for its agents.

    A late stage that is still busy would end a new watch at once, so it starts none.
    """
    return (
        bool(run.stage_timeout)
        and any(busy.agent for busy in run.busy.values())
        and not overdue(run, now)
        and not watch_alive(root, run_id, now)
    )


def _lock_identity(lock: Path) -> tuple[str, str] | None:
    info = rs.lock_info(lock, datetime.now())
    return (info["owner"], info["started"]) if info["held"] else None


def watch(
    root: Path,
    run_id: str,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.time,
) -> list[dict]:
    """Wait until a stage passes its time limit, and return the late stages. Empty if the run ends first.

    The run starts this command in the background, so that its exit wakes the
    orchestrator, which otherwise acts only when an agent ends.
    """
    lock = rq.lock_path(root, rs.RUN_LOCK_FILE)
    holder = _lock_identity(lock)
    heartbeat = watch_path(root, run_id)
    try:
        while holder and _lock_identity(lock) == holder:
            late = overdue(read_run_state(root, run_id), clock())
            if late:
                return late
            rq.write_text(heartbeat, json.dumps({"at": clock()}) + "\n")
            sleep(WATCH_INTERVAL_SECONDS)
        return []
    finally:
        # The next `schedule next` must see at once that no watch runs.
        heartbeat.unlink(missing_ok=True)


# ---- command line ----------------------------------------------------------


def init_run(root: Path, run_id: str, ids: list[str], flag: int | None, budget_flag: float | None, now: float) -> dict:
    if not ids or len(set(ids)) != len(ids):
        raise ScheduleError("the run needs one or more different item ids")
    limit = choose_limit(root, flag)
    serial = None
    if len(ids) < 2:
        serial = "the run has one item"
    elif limit == 1:
        serial = "the limit is 1"
    stage_timeout = choose_stage_timeout(root)
    budget = _start_budget(root, budget_flag, now)
    run = RunState(tuple(ids), limit, serial, started=now, budget=budget, stage_timeout=stage_timeout)
    write_run_state(root, run_id, run)
    folder = root / RUNS_DIR / run_id
    folder.mkdir(parents=True, exist_ok=True)
    return {
        "limit": limit,
        "serial": serial,
        "needs_schedule": serial is None,
        "run_folder": str(folder),
        "budget_usd": budget.limit_usd if budget else None,
    }


def _start_budget(root: Path, flag: float | None, now: float) -> rb.Budget | None:
    """The budget of the run, or None. A budget that cannot be measured stops the run before it starts."""
    try:
        limit, estimate = rb.budget_settings(rs.read_config(root), flag)
        if limit is None:
            return None
        session = rb.read_session(root, now)
        if session is None:
            raise rb.BudgetError(
                "the cost of the session is not readable. The Relay hooks module writes it after each turn."
                " Wait for one turn and run again, or remove the budget"
            )
        return rb.Budget(limit, estimate, session.cost_usd)
    except rb.BudgetError as error:
        raise ScheduleError(str(error)) from error


def check_schedule(root: Path, run_id: str) -> dict:
    """Make the run serial if the schedule is missing or not usable."""
    run = read_run_state(root, run_id)
    text = _read_optional(root / RUNS_DIR / run_id / SCHEDULE_FILE)
    rules, problems = parse_schedule(text, list(run.items)) if text is not None else ({}, ["there is no schedule"])
    if problems:
        write_run_state(root, run_id, replace(run, serial="the schedule is not usable"))
        return {"valid": False, "problems": problems}
    return {"valid": True, "exclusive": [name for name, rule in rules.items() if rule.exclusive]}


def _ended(items: list[RunItem], run: RunState) -> int:
    return sum(1 for item in items if item.id in run.begun and (item.mark in ("x", "!") or item.id in run.stopped))


def next_plan(root: Path, run_id: str, stop_after: str | None, now: float) -> dict:
    run = read_run_state(root, run_id)
    items = read_items(root, run)
    session = rb.read_session(root, now)
    limit, brake = rb.brake_limit(run.effective_limit, session)
    blocked = rb.begin_blocker(run.budget, session, _ended(items, run))
    paused = (root / rs.PAUSE_FILE).exists()
    result = plan_next(items, run, read_rules(root, run_id, run), stop_after, paused, limit, blocked, now).to_json()
    _note_changed_code(root, items, result["actions"])
    result["brake"] = brake
    result["start_watch"] = result["status"] == "waiting" and needs_watch(root, run_id, run, now)
    # The brakes act on what the account holds now, so the run state only keeps the worst case, for the report.
    lowest = limit if brake and (run.lowest_limit == 0 or limit < run.lowest_limit) else run.lowest_limit
    if lowest != run.lowest_limit or (blocked and blocked != run.begin_blocked):
        write_run_state(root, run_id, replace(run, lowest_limit=lowest, begin_blocked=blocked or run.begin_blocked))
    return result


def _note_changed_code(root: Path, items: list[RunItem], actions: list[dict]) -> None:
    blocked = {action["id"] for action in actions if action["action"] == "block"}
    for item in items:
        if item.id in blocked and item.changed != ():
            write_changed_code_note(root / rs.ITEMS_DIR / item.id, item.state.plan_gate.base, item.changed)


def outcome(root: Path, run_id: str, now: float) -> dict:
    run = read_run_state(root, run_id)
    session = rb.read_session(root, now)
    spent = rb.spent_usd(run.budget, session) if run.budget and session else None
    result = build_outcome(run_id, read_items(root, run), run, now, spent)
    rq.write_text(root / RUNS_DIR / run_id / OUTCOME_FILE, json.dumps(result, indent=2) + "\n")
    return {"written": str(root / RUNS_DIR / run_id / OUTCOME_FILE)}


def add_notes(root: Path, run_id: str, report: Path, now: float) -> dict:
    """Append the schedule section to the run report."""
    run = read_run_state(root, run_id)
    items = read_items(root, run)
    session = rb.read_session(root, now)
    spent = rb.spent_usd(run.budget, session) if run.budget and session else None
    plan = plan_next(items, run, read_rules(root, run_id, run), None, True)
    notes = render_notes(run, plan.held, spent, plan.paused_by, plan.options_error)
    rq.write_text(report, rq.read_queue(report).rstrip("\n") + "\n\n" + notes)
    return {"appended": str(report)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."), help="the main checkout")
    parser.add_argument("--run-id", required=True)
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="start the run state, and choose the parallel limit")
    init.add_argument("--items", required=True, help="comma-separated item ids, in run order")
    init.add_argument("--parallel", type=int, help="the limit for this run; replaces max_parallel")
    init.add_argument("--budget", type=float, help="the money that the run can spend, in dollars; replaces max_cost_usd")
    commands.add_parser("check", help="make the run serial if the schedule is missing or not usable")
    next_command = commands.add_parser("next", help="print what the run does next")
    next_command.add_argument("--stop-after", choices=rs.STOP_AFTER_CHOICES)
    commands.add_parser("watch", help="wait until a stage passes its time limit, and print it")
    commands.add_parser("outcome", help="write outcome.json: what each item and stage took")
    commands.add_parser("notes", help="append the schedule section to the run report").add_argument(
        "--out", type=Path, required=True, help="the run report"
    )
    for name, help_text in (
        ("begin", "an item starts"),
        ("idle", "the stage of an item ended without an agent report"),
        ("stopped", "an item stopped and stays in progress"),
        ("landed", "an item reached the run branch"),
    ):
        commands.add_parser(name, help=help_text).add_argument("id")
    busy = commands.add_parser("busy", help="a stage of an item starts")
    busy.add_argument("id")
    busy.add_argument("stage")
    busy.add_argument("--agent", help="the id of the background agent that the Agent tool returned")
    agent = commands.add_parser("agent", help="name the agent of a busy stage")
    agent.add_argument("id")
    agent.add_argument("agent")
    commands.add_parser("finished", help="an agent reported; print its item and stage").add_argument(
        "--agent", required=True
    )
    return parser


def _change(root: Path, run_id: str, args: argparse.Namespace, now: float) -> dict:
    run = read_run_state(root, run_id)
    result: dict = {}
    if args.command == "begin":
        run = mark_begun(run, args.id)
    elif args.command == "busy":
        run = mark_busy(run, args.id, args.stage, args.agent, now)
    elif args.command == "agent":
        run = mark_agent(run, args.id, args.agent)
    elif args.command == "idle":
        run = mark_idle(run, args.id, now)
    elif args.command == "stopped":
        run = mark_stopped(run, args.id)
    elif args.command == "landed":
        run = landed(read_items(root, run), run, args.id)
    else:
        run, item_id, busy = mark_finished(run, args.agent, now)
        result = {"id": item_id, "stage": busy.stage}
    write_run_state(root, run_id, run)
    # The orchestrator ends its turn after it starts an agent, so the call that names the agent says it too.
    if args.command == "agent" or (args.command == "busy" and args.agent):
        result["start_watch"] = needs_watch(root, run_id, run, now)
    return result


def run(args: argparse.Namespace) -> dict | None:
    root = args.root.resolve()
    now = time.time()
    if args.command == "init":
        ids = [name for name in args.items.split(",") if name]
        return init_run(root, args.run_id, ids, args.parallel, args.budget, now)
    if args.command == "watch":
        late = watch(root, args.run_id)
        return {"late": late} if late else None  # the watch is no action of the run, so the lock stays as it is
    # Each call is an action of the run, so the lock shows how long ago the run last acted.
    rs.touch_run_lock(rq.lock_path(root, rs.RUN_LOCK_FILE), datetime.now())
    if args.command == "check":
        return check_schedule(root, args.run_id)
    if args.command == "next":
        return next_plan(root, args.run_id, args.stop_after, now)
    if args.command == "outcome":
        return outcome(root, args.run_id, now)
    if args.command == "notes":
        return add_notes(root, args.run_id, args.out, now)
    return _change(root, args.run_id, args, now)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = run(args)
        if result is not None:
            rq.print_json(result)
    except (ScheduleError, rs.StateError, rq.QueueError, rg.GitError) as error:
        print(f"relay_schedule.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    rq.use_utf8_streams()
    sys.exit(main())
