#!/usr/bin/env python3
"""Plan one queue item before a run, and record the approval of the user.

The `plan` skill holds the conversation, and this script holds the rules: which items can
be planned, when the run lock is held, what the user changed, and when a plan is ready
for an approval. All of the state is in files, so the user can go on in another session.

Each command prints one JSON object. Its `action` tells the skill what to do next.
"""
from __future__ import annotations

import argparse
import difflib
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from functools import partial
from pathlib import Path

import relay_git as rg
import relay_queue as rq
import relay_schedule as sc
import relay_state as rs
import relay_worktree as wt

BRIEF_FILE = "01-brief.md"
PLAN_FILE = "02-impl-plan.md"
DECISIONS_FILE = "decisions.md"
FEEDBACK_FILE = "feedback.md"
# The files of a plan that a person can edit.
PLAN_FILES = (BRIEF_FILE, PLAN_FILE, DECISIONS_FILE, rs.SCOPE_FILE)
# The planner writes the sections of these templates, so they are the one list of headings.
TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"
COPIES_DIR = "plans"
APPROVE_FLAG = "--approve"
AGENT_RESULTS = ("done", "blocked", "failed")
USER_STAGE = "user"
MAX_RANGE = 50
REFRESH_ANSWER = "Refresh the plan for the present code. Keep my decisions."

_FENCE = re.compile(r" {0,3}(?P<mark>`{3,}|~{3,})(?P<info>.*)")
_LIST_NUMBER = re.compile(r"\s*(\d+)[.)]\s")
_TOP_NUMBER = re.compile(r"(\d+)[.)]\s")
_NUMBER = re.compile(r"\b\d{1,3}\b")
_NUMBER_RANGE = re.compile(r"\b(\d{1,3})\s*(?:to|through|-|\u2013)\s*(\d{1,3})\b")
_INLINE_CODE = re.compile(r"`[^`]+`")
_DECISION = re.compile(r"## (?P<stage>[^:]+): (?P<question>.+)")
_REVISION = re.compile(r"(?m)^## Revision (\d+)$")


class PlanError(Exception):
    """A request that the plan command cannot satisfy. The message is for the user."""


# ---- what a plan holds -----------------------------------------------------


def read_sections(text: str) -> dict[str, list[str]]:
    """The lines under each `## ` heading. A heading inside a code block is text."""
    sections: dict[str, list[str]] = {}
    current: list[str] = []
    fence = ""
    for line in text.splitlines():
        match = _FENCE.match(line)
        if fence:
            if match and match["mark"].startswith(fence) and not match["info"].strip():
                fence = ""
        elif match:
            fence = match["mark"]
        elif line.startswith("## "):
            current = sections.setdefault(line[3:].strip(), [])
            continue
        current.append(line)
    return sections


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace") if path.exists() else ""


def _named_numbers(text: str) -> set[int]:
    """The numbers that a plan names, for example in "criteria 2 and 4 to 6". A step number is not one."""
    body = "\n".join(_LIST_NUMBER.sub("", line, count=1) for line in text.splitlines())
    named = {int(number) for number in _NUMBER.findall(body)}
    for first, last in _NUMBER_RANGE.findall(body):
        if int(last) - int(first) <= MAX_RANGE:
            named.update(range(int(first), int(last) + 1))
    return named


def _criteria(brief: dict[str, list[str]]) -> list[int]:
    lines = brief.get("Acceptance criteria", [])
    return [int(match[1]) for line in lines if (match := _TOP_NUMBER.match(line))]


def _has_command(lines: list[str]) -> bool:
    """Whether a section holds a command, as inline code or in a code block that is not empty."""
    blocks = "\n".join("\0" if _FENCE.match(line) else line for line in lines).split("\0")[1::2]
    return any(block.strip() for block in blocks) or any(_INLINE_CODE.search(line) for line in lines)


def plan_problems(folder: Path) -> list[str]:
    """Why a plan is not ready for an approval, as far as a script can tell.

    A script finds a missing section, a criterion that the plan never names, and a missing
    proof command. Whether the plan is right is a question for the planner and the user.
    """
    problems = []
    texts = {name: _read(folder / name) for name in (BRIEF_FILE, PLAN_FILE)}
    sections = {name: read_sections(text) for name, text in texts.items()}
    for name, found in sections.items():
        if not texts[name].strip():
            problems.append(f"{name} is missing or empty")
            continue
        for heading in read_sections(_read(TEMPLATES_DIR / name)):
            if not "".join(found.get(heading, [])).strip():
                problems.append(f"{name} has no text under `## {heading}`")
    criteria = _criteria(sections[BRIEF_FILE])
    if sections[BRIEF_FILE] and not criteria:
        problems.append(f"{BRIEF_FILE} has no numbered acceptance criterion")
    if texts[PLAN_FILE].strip():
        named = _named_numbers(texts[PLAN_FILE])
        problems += [f"{PLAN_FILE} does not name criterion {number}" for number in criteria if number not in named]
        proof = sections[PLAN_FILE].get("Proof command", [])
        if "".join(proof).strip() and not _has_command(proof):
            problems.append(f"{PLAN_FILE} has no command under `## Proof command`")
    scope = _read(folder / rs.SCOPE_FILE)
    if sc.parse_scope(scope) is None:
        problems.append(f"{rs.SCOPE_FILE} needs a `files` list with paths inside the repository")
    if sc.parse_reads(scope) is None:
        problems.append(f"{rs.SCOPE_FILE} needs a `reads` list with paths inside the repository. It can be empty")
    return problems


def key_decisions(text: str) -> list[dict]:
    """The decisions with a `Key` line that the user did not answer yet.

    The planner logs an answer as `## user: <the same question>`, so that a later
    session does not ask again.
    """
    decisions: list[dict] = []
    for line in text.splitlines():
        if match := _DECISION.match(line):
            decisions.append({"stage": match["stage"].strip(), "question": match["question"].strip()})
        elif decisions and line.startswith("- "):
            name, _, value = line[2:].partition(":")
            decisions[-1][name.strip().lower()] = value.strip()
    answered = {each["question"].casefold() for each in decisions if each["stage"] == USER_STAGE}
    return [
        {
            "question": each["question"],
            "options": [option.strip() for option in each.get("options", "").split(";") if option.strip()],
            "taken": each.get("taken", ""),
            "key": each["key"],
        }
        for each in decisions
        if each.get("key") and each["stage"] != USER_STAGE and each["question"].casefold() not in answered
    ]


def plan_view(folder: Path) -> dict:
    """What the chat shows of a plan: enough to decide, and never the plan itself."""
    brief = read_sections(_read(folder / BRIEF_FILE))
    steps = read_sections(_read(folder / PLAN_FILE)).get("Steps", [])
    item_path = rs.ITEMS_DIR / folder.name
    return {
        "goal": "\n".join(brief.get("Goal", [])).strip(),
        "key_decisions": key_decisions(_read(folder / DECISIONS_FILE)),
        "files": len(sc.parse_scope(_read(folder / rs.SCOPE_FILE)) or ()),
        "steps": sum(1 for line in steps if _TOP_NUMBER.match(line)),
        "criteria": len(_criteria(brief)),
        "risks": [line[2:].strip() for line in brief.get("Risks", []) if line.startswith("- ")],
        "brief": (item_path / BRIEF_FILE).as_posix(),
        "plan": (item_path / PLAN_FILE).as_posix(),
    }


# ---- what the user changed -------------------------------------------------


def _copies(root: Path, item_id: str) -> Path:
    """What the planner wrote last. It is in the git folder, because a project can ignore `.relay`."""
    return rq.lock_path(root, f"{COPIES_DIR}/{item_id}")


def _save_copies(root: Path, folder: Path) -> None:
    copies = _copies(root, folder.name)
    copies.mkdir(parents=True, exist_ok=True)
    for name in (*PLAN_FILES, FEEDBACK_FILE):
        if (folder / name).exists():
            (copies / name).write_bytes((folder / name).read_bytes())
        else:
            (copies / name).unlink(missing_ok=True)


def _is_finished(root: Path, folder: Path) -> bool:
    """Whether the planner ended after the last feedback. An interrupted planner leaves half a plan."""
    copies = _copies(root, folder.name)
    return copies.is_dir() and _read(copies / FEEDBACK_FILE) == _read(folder / FEEDBACK_FILE)


def edited_files(root: Path, folder: Path) -> list[str]:
    """The plan files that changed after the planner ended. A change of the line endings alone is no edit."""
    copies = _copies(root, folder.name)
    return [
        name for name in PLAN_FILES if _read(folder / name).splitlines() != _read(copies / name).splitlines()
    ]


def _edits(root: Path, folder: Path) -> list[str]:
    copies = _copies(root, folder.name)
    lines: list[str] = []
    for name in edited_files(root, folder):
        before, after = _read(copies / name).splitlines(), _read(folder / name).splitlines()
        lines += difflib.unified_diff(before, after, f"planner/{name}", f"user/{name}", lineterm="")
    return lines


def _last_revision(folder: Path) -> int:
    numbers = _REVISION.findall(_read(folder / FEEDBACK_FILE))
    return int(numbers[-1]) if numbers else 0


def revision_text(number: int, words: str, edits: list[str], changed: tuple[str, ...], problems: list[str]) -> str:
    """One section of feedback.md. The words are a quote, so that they cannot look like a heading."""
    parts = [f"## Revision {number}"]
    if words:
        quote = "\n".join(f"> {line}".rstrip() for line in words.splitlines())
        parts.append(f"### Words of the user\n\n{quote}")
    if edits:
        diff = "\n".join(edits)
        parts.append(
            "### Edits of the user\n\nA `-` line is yours, and a `+` line is of the user.\n\n"
            f"~~~~~~diff\n{diff}\n~~~~~~"
        )
    if changed:
        files = "\n".join(f"- `{name}`" for name in changed)
        parts.append(f"### Changed code\n\nThis code changed after you read it, so read it again:\n\n{files}")
    if problems:
        listed = "\n".join(f"- {problem}" for problem in problems)
        parts.append(f"### Problems that the script found\n\n{listed}")
    return "\n\n".join(parts) + "\n\n"


# ---- the item --------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    """The queue item that one call works on."""

    root: Path
    item: rq.Item
    state: rs.ItemState

    @property
    def folder(self) -> Path:
        return self.root / rs.ITEMS_DIR / (self.item.id or "")

    @property
    def is_blocked(self) -> bool:
        return self.item.mark == "!"

    @property
    def question(self) -> str | None:
        """The open question of the item. After a retry, blocked.md holds an answer and no open question."""
        note = self.folder / rs.BLOCKED_FILE
        is_open = self.is_blocked or self.state.has_draft_plan
        return _read(note).strip() if is_open and note.exists() else None

    def changed_code(self) -> tuple[str, ...]:
        """The code of the plan that changed since its base commit."""
        if self.state.plan_gate is None:
            return ()
        base = self.state.plan_gate.base
        paths = sc.read_plan_paths(self.folder)
        if paths is not None:
            return sc.changed_plan_files(self.root, base, paths)
        # Half a plan does not say what it relies on, so any code counts.
        changed = rg.changed_files(self.root, base, "HEAD")
        if changed is None:
            return (".",)
        records = tuple(f"{path}/" for path in wt.RECORD_PATHS)
        return tuple(name for name in changed if not f"{name}/".startswith(records))


def _queue_file(root: Path) -> Path:
    return root / rq.DEFAULT_QUEUE_FILE


def _read_items(root: Path) -> list[rq.Item]:
    return rq.parse_items(rq.split_lines(rq.read_queue(_queue_file(root))))


def _find_by_id(items: list[rq.Item], item_id: str) -> rq.Item | None:
    return next((item for item in items if item.id == item_id), None)


def _refusal(root: Path, item: rq.Item, state: rs.ItemState) -> str | None:
    """Why this item cannot be planned, or None. The command never removes an option to make it fit."""
    if item.mark == "x":
        return "it is done"
    if item.parsed.problems:
        return f"it has a bad option: {'; '.join(item.parsed.problems)}"
    options = state.settings if item.mark == "~" and state.options else item.parsed.options
    if "plan" not in options.stages:
        return f"it has `profile={options.profile}`, which has no plan stage"
    did_not_fit = item.mark == "!" and state.has_approved_plan and bool(state.integration_failures)
    built = state.landed or state.commit is not None or "impl" in state.completed
    if not built and item.mark == "~" and item.id:
        built = wt.holds_code(root, item.id)
    if built and not did_not_fit:
        answer = f". `/relay:answer {item.id}` answers its question" if item.mark == "!" else ""
        return f"it has code already{answer}"
    return None


def _load(root: Path, item_id: str) -> Target:
    item = _find_by_id(_read_items(root), item_id)
    if item is None:
        raise PlanError(f"no queue item has the id {item_id}")
    state = rs.read_state(root / rs.ITEMS_DIR / item_id)
    if item.mark == " ":
        state = rs.reset_for_retry(state)  # as the run that starts the item will see it
    refusal = _refusal(root, item, state)
    if refusal:
        raise PlanError(f"item {item_id} cannot be planned, because {refusal}")
    return Target(root, item, state)


def _present_commit(root: Path) -> str:
    commit = rg.commit_id(root, "HEAD")
    if commit is None:
        raise PlanError("the repository has no commit yet, and a plan needs one to compare the code with")
    return commit


def _write_state(target: Target, state: rs.ItemState) -> None:
    """Write the state. An item that no run started takes its options from the queue when a run starts it."""
    rs.write_state(target.folder, state if target.item.mark == "~" else replace(state, options=None))


# ---- the lock --------------------------------------------------------------


def _owner(session: str) -> str:
    return f"{rs.PLAN_OWNER_PREFIX}{session}"


def _release(root: Path, session: str) -> None:
    rs.release_run_lock(rq.lock_path(root, rs.RUN_LOCK_FILE), _owner(session))


def _with_lock(root: Path, session: str, work: Callable[[], dict]) -> dict:
    """Do `work` under the run lock. The lock stays only if a planner starts, until `drafted` releases it."""
    rs.acquire_run_lock(rq.lock_path(root, rs.RUN_LOCK_FILE), _owner(session), datetime.now())
    starts_planner = False
    try:
        result = work()
        starts_planner = result["action"] == "plan"
        return result
    finally:
        if not starts_planner:
            _release(root, session)


# ---- start -----------------------------------------------------------------


@dataclass(frozen=True)
class Request:
    """The arguments of `/relay:plan`, in the words of the user."""

    item: rq.Item | None  # None for a new item
    text: str
    approve: bool = False


def _by_title(items: list[rq.Item], text: str) -> rq.Item | None:
    """The pending item with this title. A new item has no id until a run or this command gives it one."""
    matches = [item for item in items if item.mark in rq.PENDING_MARKS and item.title == text]
    if len(matches) > 1:
        lines = ", ".join(str(item.line) for item in matches)
        raise PlanError(f"several items have this title, on the lines {lines}. Change one title in QUEUE.md")
    return matches[0] if matches else None


def read_request(items: list[rq.Item], arguments: str) -> Request:
    text = arguments.strip()
    approve = text.split()[-1:] == [APPROVE_FLAG]
    if approve:
        text = text[: -len(APPROVE_FLAG)].strip()
    words = text.split(None, 1)
    item = _find_by_id(items, words[0]) if words else None
    if item:
        text = words[1].strip() if len(words) > 1 else ""
    elif item := _by_title(items, text):
        text = ""
    if approve and item is None:
        raise PlanError(f"{APPROVE_FLAG} needs the id of an item in the queue")
    if approve and text:
        raise PlanError(f"{APPROVE_FLAG} takes no other text. Give the feedback first, and approve the result")
    if item is None and text.startswith("--"):
        raise PlanError(f"{text.split()[0]} is not an option of /relay:plan")
    return Request(item, text, approve)


def _waiting(root: Path, items: list[rq.Item]) -> list[dict]:
    """The items whose draft waits for an approval."""
    return [
        {"id": item.id, "title": item.title}
        for item in rq.pending_items(items)
        if item.id and rs.read_state(root / rs.ITEMS_DIR / item.id).has_draft_plan
    ]


def _add(root: Path, text: str, today: date) -> tuple[str, dict]:
    """Add the text as a new item, with an id. Returns the id, and where the item went."""
    queue = _queue_file(root)
    with rq.queue_lock(queue):
        new_text, added = rq.add_item(rq.read_queue(queue), text, partial(rg.branch_problem, root))
        new_text, (item,) = rq.assign_ids(new_text, today, line=added.line)
        refusal = _refusal(root, item, rs.ItemState())
        if refusal:
            raise PlanError(f"the queue did not change. The item cannot be planned, because {refusal}")
        rq.write_text(queue, new_text)
    return item.id or "", {"title": added.title, "after": added.after, "later": list(added.later)}


def _give_id(root: Path, item: rq.Item, today: date) -> str:
    queue = _queue_file(root)
    with rq.queue_lock(queue):
        new_text, (named,) = rq.assign_ids(rq.read_queue(queue), today, line=item.line)
        rq.write_text(queue, new_text)
    return named.id or ""


def _branch_warning(root: Path) -> list[str]:
    target = rs.read_config(root).get("target_branch")
    if not target or rg.commit_id(root, "HEAD") is None:
        return []
    current = rg.current_branch(root)
    if current == target:
        return []
    return [
        f"the present branch is {current or 'a detached HEAD'}, and target_branch is {target}. A run cannot switch"
        " branches while QUEUE.md or .relay has uncommitted changes"
    ]


def _start_planner(target: Target, revision: int) -> dict:
    """Make the item a draft for the present commit, and give the prompt of the planner."""
    base = _present_commit(target.root)
    target.folder.mkdir(parents=True, exist_ok=True)
    rs.init_item(target.folder, target.item)
    _write_state(target, rs.draft_plan(rs.read_state(target.folder), base))
    prompt = [f"Item folder: {target.folder}", f"Work folder: {target.root}", f"Base commit: {base}"]
    if revision:
        prompt.append(f"Revision: {revision}")
    return {
        "action": "plan",
        "id": target.item.id,
        "title": target.item.title,
        "prompt": "\n".join(prompt),
        "warnings": _branch_warning(target.root),
    }


def _write_revision(target: Target, words: str, edits: list[str], changed: tuple[str, ...], problems: list[str]) -> int:
    number = _last_revision(target.folder) + 1
    path = target.folder / FEEDBACK_FILE
    text = rq.read_queue(path) + revision_text(number, words, edits, changed, problems)
    rq.write_text(path, text)
    return number


def _resume(target: Target) -> dict:
    """Start the planner for the first time, or again after it did not end."""
    wt.check(target.root)
    rs.archive_blocked_note(target.folder)  # an answered question of an earlier try
    changed = target.changed_code()
    if changed:
        return _start_planner(target, _write_revision(target, "", [], changed, []))
    return _start_planner(target, _last_revision(target.folder) if target.state.plan_gate else 0)


def _show(target: Target) -> dict:
    gate = target.state.plan_gate
    return {
        "action": "show",
        "id": target.item.id,
        "title": target.item.title,
        "status": "blocked" if target.is_blocked else gate.status if gate else None,
        **plan_view(target.folder),
        "problems": plan_problems(target.folder),
        "question": target.question,
        "edited": edited_files(target.root, target.folder),
        "changed": list(target.changed_code()),
        "integration_failures": list(target.state.integration_failures),
    }


def _ask(target: Target) -> dict:
    return {
        "action": "question",
        "id": target.item.id,
        "title": target.item.title,
        "question": target.question,
    }


def _open(target: Target) -> dict:
    """Go on with an item where it is: ask its question, show its plan, or start the planner."""
    if target.state.has_approved_plan:
        return _show(target)
    if target.question:
        return _ask(target)
    if target.is_blocked:
        raise PlanError(f"item {target.item.id} is blocked, but it has no blocked.md to answer")
    if target.state.has_draft_plan and _is_finished(target.root, target.folder):
        return _show(target)
    return _resume(target)


def start(root: Path, session: str, arguments: str, today: date) -> dict:
    """Read the arguments of the command, and say what comes next."""
    items = _read_items(root)
    if not arguments.strip():
        return {"action": "list", "waiting": _waiting(root, items)}
    request = read_request(items, arguments)
    if request.approve:
        if request.item.id is None:
            raise PlanError("this item has no plan to approve. Run `/relay:plan` with its title first")
        return {"action": "approve", "id": request.item.id}

    def work() -> dict:
        if request.item is None:
            wt.check(root)  # before the queue changes
            _present_commit(root)
            item_id, added = _add(root, request.text, today)
            return {**_open(_load(root, item_id)), "added": added}
        item_id = request.item.id or _give_id(root, request.item, today)
        target = _load(root, item_id)
        return _revise(target, request.text) if request.text else _open(target)

    return _with_lock(root, session, work)


# ---- the planner ended -----------------------------------------------------


def drafted(root: Path, session: str, item_id: str, result: str) -> dict:
    """The planner ended. Keep a copy of what it wrote, release the lock, and test the plan."""
    try:
        target = _load(root, item_id)
        if not target.state.has_draft_plan:
            raise PlanError(f"item {item_id} has no draft")
        # Without a copy, the next `start` runs the planner again for the same feedback.
        if result == "failed" or (result == "blocked" and target.question is None):
            return {"action": "failed", "id": item_id}
        _save_copies(root, target.folder)
    finally:
        _release(root, session)
    if target.question:
        shown = _ask(target)
    else:
        shown = _show(target)
        if shown["problems"]:
            shown["action"] = "repair"
    return {**shown, "warnings": _stray_changes(root)}


def _stray_changes(root: Path) -> list[str]:
    """The planner worked in the main checkout, so a file that it wrote there by mistake shows here."""
    try:
        wt.check(root)
    except wt.WorktreeError as error:
        return [str(error)]
    return []


# ---- feedback --------------------------------------------------------------


def _answer(target: Target, words: str) -> None:
    """Give the open question its answer, and move both to blocked.previous.md for the planner."""
    if target.question is None:
        return
    if target.is_blocked:
        rs.requeue_with_answer(target.root, _queue_file(target.root), target.item.id or "", words)
    else:
        rs.write_answer(target.folder, words)
    rs.archive_blocked_note(target.folder)


def _revise(target: Target, words: str) -> dict:
    """Write what the user wants changed, and start a planner that reads it."""
    words = words.strip()
    if target.state.plan_gate is None and target.question is None:
        raise PlanError(f"item {target.item.id} has no plan to change. Run `/relay:plan {target.item.id}` first")
    wt.check(target.root)
    is_finished = _is_finished(target.root, target.folder)
    edits = _edits(target.root, target.folder) if is_finished else []
    problems = plan_problems(target.folder) if is_finished else []
    changed = target.changed_code()
    if target.question and not words:
        if not target.state.has_approved_plan:
            raise PlanError(f"item {target.item.id} has an open question, so the feedback needs an answer")
        words = REFRESH_ANSWER
    if not (words or edits or changed or problems):
        raise PlanError(f"there is no feedback for item {target.item.id}, and nothing changed")
    _answer(target, words)
    rs.archive_blocked_note(target.folder)
    return _start_planner(target, _write_revision(target, words, edits, changed, problems))


def feedback(root: Path, session: str, item_id: str, words: str) -> dict:
    return _with_lock(root, session, lambda: _revise(_load(root, item_id), words))


# ---- approve ---------------------------------------------------------------


def _earlier_items(target: Target) -> tuple[int, list[dict], list[str]]:
    """The position of the item, the earlier items that change a file of its plan, and those that nobody knows."""
    paths = sc.read_plan_paths(target.folder) or ()
    shared, unknown = [], []
    pending = rq.pending_items(_read_items(target.root))
    position = next(index for index, item in enumerate(pending) if item.id == target.item.id)
    for item in pending[:position]:
        folder = target.root / rs.ITEMS_DIR / (item.id or "")
        state = rs.read_state(folder) if item.id else rs.ItemState()
        scope = sc.read_scope(folder, item.mark, rs.with_queue_options(state, item))
        if scope is None:
            unknown.append(item.title)
        elif file := sc.overlap(paths, scope):
            shared.append({"title": item.title, "file": file})
    return position + 1, shared, unknown


def _asks_for_approval(target: Target) -> bool:
    """Whether a blocked item waits for the word of the user on its approved plan, and not for another answer."""
    asked = (target.question or "").startswith(sc.CHANGED_CODE_TITLE)
    return asked or bool(target.state.integration_failures)


def _require_ready(target: Target) -> None:
    item_id = target.item.id
    if target.state.plan_gate is None:
        raise PlanError(f"item {item_id} has no plan to approve. Run `/relay:plan {item_id}` first")
    if target.state.has_draft_plan:
        if target.question:
            raise PlanError(f"the planner has an open question. Run `/relay:plan {item_id}` to answer it")
        if not _is_finished(target.root, target.folder):
            raise PlanError(f"the planner did not finish this plan. Run `/relay:plan {item_id}` to go on")
    if target.is_blocked and not _asks_for_approval(target):
        raise PlanError(f"an approval does not answer the question of item {item_id}. Run `/relay:answer {item_id}`")
    problems = plan_problems(target.folder)
    if problems:
        raise PlanError(f"the plan of item {item_id} is not complete:\n" + "\n".join(problems))


def approve(root: Path, session: str, item_id: str, keep_edits: bool = False, accept_changes: bool = False) -> dict:
    """Mark the plan approved for the present commit. It changes no file of the plan.

    Edits that no planner read, and code that changed, each need the word of the user
    first. The user of a blocked item read the list of changed files in blocked.md.
    """

    def work() -> dict:
        target = _load(root, item_id)
        _require_ready(target)
        base = _present_commit(root)
        edited = edited_files(root, target.folder)
        changed = list(target.changed_code())
        open_edits = [] if keep_edits else edited
        open_changes = [] if accept_changes or target.is_blocked else changed
        if open_edits or open_changes:
            return {"action": "confirm", "id": item_id, "edited": open_edits, "changed": open_changes}
        if target.is_blocked:
            _answer(target, f"Approve the plan as it is, at commit {base}.")
        rs.archive_blocked_note(target.folder)
        _write_state(target, rs.approve_plan(target.state, base))
        position, shared, unknown = _earlier_items(target)
        return {
            "action": "approved",
            "id": item_id,
            "title": target.item.title,
            "position": position,
            "edited": edited,
            "changed": changed,
            "earlier_items_with_the_same_file": shared,
            "earlier_items_not_planned": unknown,
        }

    return _with_lock(root, session, work)


# ---- command line ----------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."), help="the main checkout")
    parser.add_argument("--session", required=True, help="the session id")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start", help="read the arguments of /relay:plan from standard input, and say what comes next")
    ended = commands.add_parser("drafted", help="the planner ended: release the lock, and test the plan")
    ended.add_argument("id")
    ended.add_argument("--result", choices=AGENT_RESULTS, required=True, help="how the planner ended")
    commands.add_parser(
        "feedback", help="read the words of the user from standard input, and start a revision"
    ).add_argument("id")
    accept = commands.add_parser("approve", help="mark the plan of an item approved")
    accept.add_argument("id")
    accept.add_argument("--keep-edits", action="store_true", help="the user accepts edits that no planner read")
    accept.add_argument("--accept-changes", action="store_true", help="the user accepts that the code changed")
    return parser


def run(args: argparse.Namespace) -> dict:
    root = args.root.resolve()
    if args.command == "start":
        return start(root, args.session, sys.stdin.read(), date.today())
    if args.command == "drafted":
        return drafted(root, args.session, args.id, args.result)
    if args.command == "feedback":
        return feedback(root, args.session, args.id, sys.stdin.read())
    return approve(root, args.session, args.id, args.keep_edits, args.accept_changes)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        rq.print_json(run(args))
    except (PlanError, wt.WorktreeError, sc.ScheduleError, rg.GitError, rs.StateError, rq.QueueError) as error:
        print(f"relay_plan.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    rq.use_utf8_streams()
    sys.exit(main())
