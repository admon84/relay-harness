#!/usr/bin/env python3
"""Run the Relay Lite queue: one item at a time, one commit for each item.

The orchestrator calls `start` once and then `step` until it prints `done`. Each
rule that must always hold is here: the stage order, the round limit, the git
work, and the run lock. The first section is pure and the rest does the I/O.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from pathlib import Path

import lite_queue as lq

HOME = Path(".relay-lite")
RUN_LOCK = "RUN.lock"  # the lock of Relay, so that the two plugins never run in one checkout
OWNER_PREFIX = "relay-lite:"
PROTECTED_BRANCHES = ("main", "master")
CONFIG_KEYS = ("proof_command", "before_run")
LESSONS_MAX_LINES = 40
AGENTS = {"plan": "planner", "implement": "implementer", "fix": "implementer", "review": "reviewer", "finish": "finisher"}
MAX_FIX_ROUNDS = 2
MAX_WEAK_REVIEWS = 2
MIN_EVIDENCE_CHARS = 3
COMMIT_TITLE_MAX = 72
ACCEPTED_VERDICTS = {
    "plan": ("done",),
    "implement": ("done",),
    "review": ("pass", "fail"),
    "fix": ("done",),
    "finish": ("done", "fail"),
}

_STATUS_LINE = re.compile(r"STATUS:\s*(done|pass|fail|blocked)(?:\s+-\s+(.*))?")
_ROUND_HEADING = re.compile(r"(?m)^## Round ")


@dataclass(frozen=True)
class ItemState:
    """What one item has passed. It is stored in the `state.json` of the item."""

    quick: bool = False
    planned: bool = False
    built: bool = False
    reviews: tuple[str, ...] = ()
    fixes: int = 0
    weak_reviews: tuple[str, ...] = ()  # why review.md did not back a verdict
    reviewed_tree: str = ""  # the code that the last review read, so that the next one reads only the repair
    outcome: str = ""  # "done" or "blocked" once the item is closed

    @classmethod
    def from_json(cls, data: dict) -> "ItemState":
        return cls(**{name: tuple(value) if isinstance(value, list) else value for name, value in data.items()})


def next_stage(state: ItemState) -> str:
    """"plan", "implement", "review", "fix", "commit", or "block"."""
    if not (state.quick or state.planned):
        return "plan"
    if not state.built:
        return "implement"
    if len(state.reviews) == state.fixes:
        return "review"
    if state.reviews[-1] == "pass":
        return "commit"
    return "fix" if state.fixes < MAX_FIX_ROUNDS else "block"


def apply_result(state: ItemState, stage: str, verdict: str) -> ItemState:
    """The state after a stage that ended with one of its accepted verdicts."""
    if stage == "plan":
        return replace(state, planned=True)
    if stage == "implement":
        return replace(state, built=True)
    if stage == "review":
        return replace(state, reviews=state.reviews + (verdict,))
    return replace(state, fixes=state.fixes + 1)


def retry_state(state: ItemState, quick: bool) -> ItemState:
    """A blocked item runs again from `implement`, or from `plan` if it has no plan."""
    return ItemState(quick=quick, planned=state.planned)


def parse_result(report: str) -> tuple[str, str]:
    """(verdict, reason) from the last line of an agent report. The verdict is "" for any other line."""
    lines = [line.strip().strip("`*").strip() for line in report.splitlines()]
    last = next((line for line in reversed(lines) if line), "")
    match = _STATUS_LINE.fullmatch(last)
    return (match.group(1), match.group(2) or "") if match else ("", last)


def round_count(review: str) -> int:
    return len(_ROUND_HEADING.findall(review))


def review_problem(review: str, rounds_before: int, verdict: str) -> str:
    """Why review.md does not back a verdict, or "".

    A pass without evidence is a claim. Each criterion row of the new round must
    name what the reviewer ran or read.
    """
    if round_count(review) <= rounds_before:
        return "review.md has no new round"
    if verdict != "pass":
        return ""
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in _ROUND_HEADING.split(review)[-1].splitlines()
        if line.strip().startswith("|")
    ]
    rows = [row for row in rows if set("".join(row)) - set("-: ") and row[0] != "Criterion"]
    if not rows:
        return "the last round of review.md has no criterion row"
    if any(len(row) < 3 or len(row[2].strip("- ")) < MIN_EVIDENCE_CHARS for row in rows):
        return "a criterion row of the last round of review.md has no evidence"
    return ""


def commit_message(written: str, title: str) -> str:
    """A git message from commit.txt, or from the item title when the file is empty."""
    head, _, body = (written.strip() or title).partition("\n")
    head = head.strip().rstrip(". ")
    if len(head) > COMMIT_TITLE_MAX:
        cut, space, _ = head[: COMMIT_TITLE_MAX + 1].rpartition(" ")
        head = (cut if space else head[:COMMIT_TITLE_MAX]).rstrip(". ")
    return f"{head}\n\n{body.strip()}\n" if body.strip() else f"{head}\n"


@dataclass
class Run:
    """The active run, stored in `run.json`."""

    id: str
    owner: str
    branch: str
    start: str  # the commit that the run started from
    base: str  # the commit that HEAD must be at until the script moves it
    items: list[str]
    protected: dict[str, str]  # files that had changes before the run, by content hash
    current: str = ""
    closed: dict[str, str] = field(default_factory=dict)  # item id to "done", "blocked", or "skipped"
    commits: dict[str, str] = field(default_factory=dict)
    issued: dict | None = None  # the stage whose agent is at work
    finisher: str = ""


def item_dir(root: Path, item_id: str) -> Path:
    return root / HOME / "items" / item_id


def run_dir(root: Path, run_id: str) -> Path:
    return root / HOME / "runs" / run_id


def read_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except ValueError as error:
        raise lq.LiteError(f"cannot read {path}: {error}") from error
    if not isinstance(data, dict):
        raise lq.LiteError(f"{path} must hold a JSON object")
    return data


def write_json(path: Path, data: dict) -> None:
    lq.write_text(path, json.dumps(data, indent=2) + "\n")


def read_config(root: Path) -> dict:
    path = root / HOME / "config.json"
    config = read_json(path) or {}
    unknown = [key for key, value in config.items() if key not in CONFIG_KEYS or not isinstance(value, str)]
    if unknown:
        raise lq.LiteError(f"{path}: {', '.join(unknown)} must be one of {', '.join(CONFIG_KEYS)}, with a string value")
    return config


def read_state(root: Path, item_id: str) -> ItemState | None:
    data = read_json(item_dir(root, item_id) / "state.json")
    return None if data is None else ItemState.from_json(data)


def write_state(root: Path, item_id: str, state: ItemState) -> None:
    write_json(item_dir(root, item_id) / "state.json", asdict(state))


def read_run(root: Path) -> Run | None:
    data = read_json(root / HOME / "run.json")
    return None if data is None else Run(**data)


def save_run(root: Path, run: Run) -> None:
    write_json(root / HOME / "run.json", asdict(run))


def read_items(root: Path) -> list[lq.Item]:
    return lq.parse_items(lq.read_text(root / lq.QUEUE_FILE))


def git(root: Path, *args: str, stdin: str | None = None) -> str:
    result = subprocess.run(
        ["git", "--literal-pathspecs", *args],
        cwd=root,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        raise lq.LiteError(f"git {' '.join(args)} failed: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def git_ok(root: Path, *args: str) -> bool:
    return subprocess.run(["git", *args], cwd=root, capture_output=True).returncode == 0


def git_paths(root: Path, files: list[str], *command: str) -> None:
    """Run a git command on `files`, which must not be empty: git reads no path as every path."""
    git(root, *command, "--pathspec-from-file=-", "--pathspec-file-nul", stdin="\0".join(files))


def head(root: Path) -> str:
    return git(root, "rev-parse", "HEAD").strip()


def current_branch(root: Path) -> str:
    if not git_ok(root, "symbolic-ref", "--quiet", "HEAD"):
        raise lq.LiteError("the checkout is on no branch. Switch to a branch first")
    return git(root, "symbolic-ref", "--short", "HEAD").strip()


def changed_files(root: Path) -> list[str]:
    """Every file with a change, apart from the queue and the records of Relay Lite."""
    output = git(root, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all")
    paths = (entry[3:] for entry in output.split("\0") if entry)
    return sorted(path for path in paths if path != lq.QUEUE_FILE and not path.startswith(f"{HOME.name}/"))


def content_hash(root: Path, name: str) -> str:
    path = root / name
    if path.is_symlink():
        data = os.readlink(path).encode()
    elif path.is_dir():  # a submodule or a nested repository
        commands = (("rev-parse", "HEAD"), ("status", "--porcelain"), ("diff", "HEAD"))
        data = "".join(git(path, *command) for command in commands).encode()
    elif path.is_file():
        data = path.read_bytes()
    else:
        return ""
    return hashlib.sha256(data).hexdigest()


def fingerprints(root: Path, files: list[str]) -> dict[str, str]:
    return {name: content_hash(root, name) for name in files}


def item_files(root: Path, run: Run) -> list[str]:
    return [name for name in changed_files(root) if name not in run.protected]


def require_protected(root: Path, run: Run) -> None:
    touched = [name for name, digest in run.protected.items() if content_hash(root, name) != digest]
    if touched:
        raise lq.LiteError(
            f"the run stopped: {', '.join(touched)} had changes before the run, and changed during it."
            " Each file holds both changes. Commit or restore it, then run /relay-lite:run again"
        )


def refuse_staged(root: Path) -> None:
    if not git_ok(root, "diff", "--cached", "--quiet"):
        raise lq.LiteError("the checkout has staged files. Commit or unstage them first")


def snapshot(root: Path, files: list[str]) -> str:
    """The tree that holds HEAD and the changes of `files`. The index ends as it was, at HEAD."""
    if files:
        git_paths(root, files, "add", "-A")
    tree = git(root, "write-tree").strip()
    git(root, "reset", "-q")
    return tree


def commit_files(root: Path, files: list[str], message: str) -> None:
    git_paths(root, files, "add", "-A")
    git_paths(root, files, "commit", "-q", "-m", message)


def save_to_branch(root: Path, files: list[str], item_id: str) -> str:
    """Move the changes of `files` to a new branch, and restore those files in the checkout."""
    base = f"relay-lite/blocked/{item_id}"
    names = itertools.chain([base], (f"{base}-{count}" for count in itertools.count(2)))
    branch = next(name for name in names if not git_ok(root, "show-ref", "--verify", "--quiet", f"refs/heads/{name}"))
    git_paths(root, files, "add", "-A")
    tree = git(root, "write-tree").strip()
    commit = git(root, "commit-tree", tree, "-p", "HEAD", "-m", f"Keep the partial code of {item_id}").strip()
    git(root, "branch", branch, commit)
    git_paths(root, files, "restore", "--source=HEAD", "--staged", "--worktree")
    return branch


def lock_holder(lock: Path) -> dict | None:
    if not lock.exists():
        return None
    try:
        holder = json.loads(lock.read_bytes().decode("utf-8"))
        return {"owner": str(holder["owner"]), "started": str(holder["started"]), "heartbeat": holder.get("heartbeat")}
    except (ValueError, TypeError, KeyError) as error:
        raise lq.LiteError(f"cannot read {lock}: {error}. If no run is active, delete that file") from error


def change_lock(root: Path, change) -> object:
    """Apply `change(lock, holder)` under the guard that Relay takes for the same lock."""
    lock = lq.lock_path(root, RUN_LOCK)
    with lq.file_lock(lock.with_name(f"{lock.name}.guard")):
        return change(lock, lock_holder(lock))


def take_lock(root: Path, owner: str, must_hold: bool = False) -> None:
    """Take the run lock, or record that its owner is still at work."""

    def change(lock: Path, holder: dict | None) -> None:
        if holder and holder["owner"] != owner:
            raise lq.LiteError(
                f"a run of {holder['owner']} that started at {holder['started']} holds {lock}."
                " If that run is not active, run `relay-lite unlock`, or `relay-script state unlock --force` for Relay"
            )
        if must_hold and not holder:
            raise lq.LiteError("this session does not hold the run lock. Run `relay-lite start` first")
        now = datetime.now().isoformat(timespec="seconds")
        started = holder["started"] if holder else now
        write_json(lock, {"owner": owner, "started": started, "heartbeat": now})

    change_lock(root, change)


def release_lock(root: Path, owner: str) -> None:
    change_lock(root, lambda lock, holder: lock.unlink() if holder and holder["owner"] == owner else None)


def unlock(root: Path) -> dict:
    """Remove the lock of a dead Relay Lite run. A lock of Relay stays."""

    def change(lock: Path, holder: dict | None) -> dict:
        if not holder:
            return {"released": False}
        if not holder["owner"].startswith(OWNER_PREFIX):
            raise lq.LiteError("the lock belongs to Relay. Run `relay-script state unlock --force`")
        lock.unlink()
        return {"released": True}

    return change_lock(root, change)


def run_before(root: Path, command: str) -> None:
    shell = shutil.which("sh")
    result = subprocess.run(
        [shell, "-c", command] if shell else command,
        shell=not shell,
        cwd=root,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        output = (result.stdout + result.stderr).strip()[-2000:]
        raise lq.LiteError(f"before_run failed with exit code {result.returncode}: {command}\n{output}")


def ensure_excluded(root: Path) -> None:
    """Keep the records out of git without a change to a tracked file."""
    path = root / git(root, "rev-parse", "--git-path", "info/exclude").strip()
    text = lq.read_text(path)
    if f"{HOME.name}/" not in text.splitlines():
        separator = "" if not text or text.endswith("\n") else "\n"
        lq.write_text(path, f"{text}{separator}{HOME.name}/\n")


def check_queue(root: Path) -> None:
    if problems := lq.queue_problems(lq.read_text(root / lq.QUEUE_FILE)):
        raise lq.LiteError("\n".join(["the queue has bad options:", *problems]))


def switch_to_run_branch(root: Path, run_id: str, before_run: str | None) -> str:
    """Leave main or master, run `before_run`, and return the branch of the run."""
    original = branch = current_branch(root)
    if original in PROTECTED_BRANCHES:
        branch = f"relay-lite/{run_id}"
        git(root, "switch", "-q", "-c", branch)
    if before_run:
        try:
            run_before(root, before_run)
            refuse_staged(root)
        except lq.LiteError:
            # Best effort, so that the error of before_run is the one that the user sees.
            if branch != original and git_ok(root, "switch", "-q", original):
                git_ok(root, "branch", "-q", "-d", branch)
            raise
    return branch


def archive_done(root: Path) -> None:
    def change(text: str) -> str:
        new_text, entry = lq.archive_done(text, date.today())
        if entry:  # the archive first: a crash between the two writes then loses no item
            path = root / HOME / "queue-archive.md"
            lq.write_text(path, lq.read_text(path) + entry)
        return new_text

    lq.update_queue(root, change)


def new_run(root: Path, owner: str, limit: int | None) -> Run | None:
    config = read_config(root)
    refuse_staged(root)
    check_queue(root)
    if not lq.pending_items(read_items(root)):
        return None
    today = date.today()
    ids = (f"{today.isoformat()}-{count}" for count in itertools.count(1))
    run_id = next(
        run_id
        for run_id in ids
        if not run_dir(root, run_id).exists()
        and not git_ok(root, "show-ref", "--verify", "--quiet", f"refs/heads/relay-lite/{run_id}")
    )
    branch = switch_to_run_branch(root, run_id, config.get("before_run"))
    archive_done(root)
    taken = {folder.name for folder in (root / HOME / "items").glob("*")}
    items: list[str] = []

    def assign(text: str) -> str:
        new_text, assigned = lq.assign_ids(text, today, taken, limit)
        items.extend(assigned)
        return new_text

    lq.update_queue(root, assign)
    run_dir(root, run_id).mkdir(parents=True)
    commit = head(root)
    return Run(run_id, owner, branch, commit, commit, items, fingerprints(root, changed_files(root)))


def resume_run(root: Path, run: Run, owner: str) -> Run:
    """Continue a run that stopped. A file that the user committed or restored is not protected any more."""
    refuse_staged(root)
    check_queue(root)
    if current_branch(root) != run.branch:
        raise lq.LiteError(f"the run {run.id} is on {run.branch}. Switch to it, or delete {HOME / 'run.json'}")
    changed = changed_files(root)
    run.protected = {name: digest for name, digest in run.protected.items() if name in changed}
    require_protected(root, run)
    run.owner, run.base, run.issued = owner, head(root), None
    return run


def start(root: Path, session: str, limit: int | None) -> dict:
    owner = OWNER_PREFIX + session
    if limit is not None and limit < 1:
        raise lq.LiteError("--max is at least 1")
    if not git_ok(root, "rev-parse", "--verify", "--quiet", "HEAD"):
        raise lq.LiteError("the repository has no commit. Make the first commit")
    ensure_excluded(root)
    take_lock(root, owner)
    try:
        previous = read_run(root)
        run = resume_run(root, previous, owner) if previous else new_run(root, owner, limit)
    except BaseException:
        release_lock(root, owner)
        raise
    if run is None:
        release_lock(root, owner)
        return {"run": None, "items": []}
    (root / HOME / "stop").unlink(missing_ok=True)
    save_run(root, run)
    return {
        "run": run.id,
        "continued": previous is not None,
        "branch": run.branch,
        "items": run.items,
        "protected": sorted(run.protected),
        "uncommitted": item_files(root, run),
    }


def context_lines(root: Path, run: Run) -> list[str]:
    lines = []
    if command := read_config(root).get("proof_command"):
        lines.append(f"Proof command: {command}")
    if run.protected:
        lines.append(f"Leave alone, changed before the run: {', '.join(sorted(run.protected))}")
    return lines


def agent_action(root: Path, run: Run, issued: dict, description: str, lines: list[str]) -> dict:
    run.issued = issued
    save_run(root, run)
    return {
        "action": "agent",
        "agent": f"relay-lite:{AGENTS[issued['stage']]}",
        "description": description,
        "prompt": "\n".join(lines + context_lines(root, run)),
    }


def stage_action(root: Path, run: Run, item: lq.Item, state: ItemState, stage: str) -> dict:
    folder = item_dir(root, item.id)
    issued = {"stage": stage}
    lines = [f"Item folder: {folder.as_posix()}"]
    if state.quick:
        lines.append("Quick item: yes")
    if stage == "fix":
        lines.append(f"Round: {state.fixes + 1}")
    if stage == "review":
        lines.append(f"Round: {len(state.reviews) + 1}")
        issued["tree"] = snapshot(root, item_files(root, run))
        issued["rounds"] = round_count(lq.read_text(folder / "review.md"))
        if state.reviewed_tree:
            lines.append(f"Repair: git diff {state.reviewed_tree} {issued['tree']}")
        if state.weak_reviews:
            lines.append(f"Evidence: your last round did not count, because {state.weak_reviews[-1]}")
    number = run.items.index(item.id) + 1
    return agent_action(root, run, issued, f"{number}/{len(run.items)} {stage}: {item.title}", lines)


def finish_action(root: Path, run: Run) -> dict:
    lines = [
        f"Run folder: {run_dir(root, run.id).as_posix()}",
        f"Base commit: {run.start}",
        f"Lessons file: {(root / HOME / 'lessons.md').as_posix()}",
        *(f"Item folder: {item_dir(root, item_id).as_posix()}" for item_id in run.commits),
        *(
            f"Blocked item folder: {item_dir(root, item_id).as_posix()}"
            for item_id, outcome in run.closed.items()
            if outcome == "blocked"
        ),
    ]
    return agent_action(root, run, {"stage": "finish"}, "finish: test the run", lines)


def close_item(root: Path, run: Run, item_id: str, outcome: str) -> None:
    lq.update_queue(root, lambda text: lq.finish_item(text, item_id, outcome))
    write_state(root, item_id, replace(read_state(root, item_id), outcome=outcome))
    run.closed[item_id] = outcome
    run.current = ""
    save_run(root, run)


def block_item(root: Path, run: Run, item_id: str, stage: str, reason: str) -> None:
    note = f"## Blocked at {stage}\n\n{reason}\n"
    if files := item_files(root, run):
        note += f"\nThe partial code is on the branch `{save_to_branch(root, files, item_id)}`.\n"
    path = item_dir(root, item_id) / "blocked.md"
    earlier = lq.read_text(path)
    lq.write_text(path, f"{earlier.rstrip()}\n\n{note}" if earlier else note)
    close_item(root, run, item_id, "blocked")


def commit_item(root: Path, run: Run, item: lq.Item) -> None:
    files = item_files(root, run)
    message = commit_message(lq.read_text(item_dir(root, item.id) / "commit.txt"), item.title)
    if files:
        try:
            commit_files(root, files, message)
        except lq.LiteError as error:  # for example a commit hook that refuses this code
            return block_item(root, run, item.id, "commit", str(error))
    elif git(root, "log", "-1", "--format=%B").strip() != message.strip():  # a crash can come after the commit
        return block_item(root, run, item.id, "commit", "the item changed no file")
    run.base = run.commits[item.id] = head(root)
    close_item(root, run, item.id, "done")


def begin_item(root: Path, run: Run, item: lq.Item) -> ItemState:
    """Start or continue an item. It is safe to call again after a crash."""
    state = read_state(root, item.id)
    if state is None or state.outcome:
        state = retry_state(state, item.quick) if state else ItemState(quick=item.quick)
        # A change that is here before the item starts is not a change of the item.
        run.protected.update(fingerprints(root, item_files(root, run)))
        save_run(root, run)
        write_state(root, item.id, state)
    if run.current != item.id:
        title_and_details = f"# {item.title}\n\n{item.text}".rstrip()
        lq.write_text(item_dir(root, item.id) / "request.md", f"{title_and_details}\n")
        lq.update_queue(root, lambda text: lq.start_item(text, item.id))
        run.current = item.id
        save_run(root, run)
    return state


def next_item_id(root: Path, run: Run) -> str | None:
    if run.current:
        return run.current
    if (root / HOME / "stop").exists():
        return None
    return next((item_id for item_id in run.items if item_id not in run.closed), None)


def advance(root: Path, run: Run) -> dict:
    """Do the git work that is due, and return the next agent or the end of the run."""
    while item_id := next_item_id(root, run):
        item = next((item for item in read_items(root) if item.id == item_id), None)
        if item is None or item.status not in lq.PENDING:  # the user removed or closed it
            run.closed[item_id], run.current = "skipped", ""
            continue
        state = begin_item(root, run, item)
        stage = next_stage(state)
        if stage == "commit":
            commit_item(root, run, item)
        elif stage == "block":
            reason = f"the review still fails after {MAX_FIX_ROUNDS} fix rounds. Read review.md"
            block_item(root, run, item_id, "review", reason)
        else:
            return stage_action(root, run, item, state, stage)
    if run.commits and not run.finisher:
        return finish_action(root, run)
    return end_run(root, run)


def record(root: Path, run: Run, report: str) -> None:
    """Apply the result of the agent that is at work."""
    if not run.issued:
        raise lq.LiteError("no agent is at work, so there is no result to record")
    issued, run.issued = run.issued, None
    stage = issued["stage"]
    verdict, reason = parse_result(report)
    if stage == "finish":
        run.finisher = verdict if verdict == "done" else f"{verdict or 'no status line'}: {reason}"
        return save_run(root, run)
    item_id, folder = run.current, item_dir(root, run.current)
    state = read_state(root, item_id)
    if verdict == "blocked":
        return block_item(root, run, item_id, stage, reason or "the agent could not continue")
    if verdict not in ACCEPTED_VERDICTS[stage]:
        return block_item(root, run, item_id, stage, f"the agent ended with no usable status line: `{reason}`")
    if stage == "plan" and not lq.read_text(folder / "plan.md").strip():
        return block_item(root, run, item_id, stage, "the planner wrote no plan.md")
    if stage == "implement" and not item_files(root, run):
        return block_item(root, run, item_id, stage, "the item changed no file")
    if stage == "review":
        problem = review_problem(lq.read_text(folder / "review.md"), issued["rounds"], verdict)
        if problem:
            state = replace(state, weak_reviews=state.weak_reviews + (problem,))
            write_state(root, item_id, state)
            if len(state.weak_reviews) >= MAX_WEAK_REVIEWS:
                return block_item(root, run, item_id, stage, problem)
            return save_run(root, run)
        state = replace(state, reviewed_tree=issued["tree"])
    write_state(root, item_id, apply_result(state, stage, verdict))
    save_run(root, run)


def step(root: Path, session: str, report: str | None) -> dict:
    """Record the result of the last agent, and give the next action. A script error stops the run."""
    owner = OWNER_PREFIX + session
    run = read_run(root)
    if run is None:
        raise lq.LiteError("no run is active. Run `relay-lite start` first")
    take_lock(root, owner, must_hold=True)
    try:
        if current_branch(root) != run.branch or head(root) != run.base:
            raise lq.LiteError(
                f"the run stopped: the branch or HEAD changed during it. It expects {run.branch} at {run.base[:8]}."
                " Look at `git log`, then run /relay-lite:run again"
            )
        if not run.issued or run.issued["stage"] != "finish":  # after the last item, a change is only reported
            require_protected(root, run)
        git(root, "reset", "-q")  # an agent that staged a file must not put it into a commit
        if report is not None:
            record(root, run, report)
        return advance(root, run)
    except lq.LiteError:
        release_lock(root, owner)
        raise


def open_question(root: Path, item_id: str) -> str:
    """The part of blocked.md that has no answer yet."""
    sections = re.split(r"(?m)^(?=## )", lq.read_text(item_dir(root, item_id) / "blocked.md"))
    answered = max((index for index, part in enumerate(sections) if part.startswith("## Answer")), default=-1)
    return "".join(sections[answered + 1 :]).strip()


def run_warnings(root: Path, run: Run) -> list[str]:
    warnings = []
    if run.commits and run.finisher != "done":
        warnings.append(f"The finisher reported a problem: {run.finisher}")
    if extra := item_files(root, run):
        warnings.append(f"No commit holds these changes: {', '.join(extra)}")
    if changed := [name for name, digest in run.protected.items() if content_hash(root, name) != digest]:
        warnings.append(f"These files had changes before the run, and changed again: {', '.join(changed)}")
    if len(lq.read_text(root / HOME / "lessons.md").splitlines()) > LESSONS_MAX_LINES:
        warnings.append(f"lessons.md is over {LESSONS_MAX_LINES} lines. Cut it by hand")
    return warnings


def as_section(text: str) -> str:
    """A file as a section of the report: without its title, and with each subheading one level down.

    A line with one `#` stays, because in a code block it is a shell comment.
    """
    unix = "\n".join(text.strip().splitlines())  # an agent on Windows can write CRLF
    body = re.sub(r"\A# .*", "", unix).strip()
    return re.sub(r"(?m)^(##+ )", r"#\1", body)


def render_report(root: Path, run: Run) -> str:
    titles = {item.id: item.title for item in read_items(root)}
    lines = [f"# Relay Lite run {run.id}", "", f"Branch: `{run.branch}`. Nothing was pushed.", "", "## Items", ""]
    lines += ["| Item | Outcome | Commit |", "|---|---|---|"]
    for item_id in run.items:
        title = titles.get(item_id, item_id).replace("|", "\\|")
        lines.append(f"| {title} | {run.closed.get(item_id, 'not run')} | {run.commits.get(item_id, '')[:8]} |")
    if blocked := [item_id for item_id, outcome in run.closed.items() if outcome == "blocked"]:
        lines += ["", "## Open questions", "", "`/relay-lite:run` asks these again."]
        for item_id in blocked:
            question = open_question(root, item_id).replace("## ", "#### ")
            lines += ["", f"### {titles.get(item_id, item_id)} (`{item_id}`)", "", question]
    if run.commits:
        steps = as_section(lq.read_text(run_dir(root, run.id) / "test-steps.md"))
        lines += ["", "## Test steps", "", steps or "None."]
    if warnings := run_warnings(root, run):
        lines += ["", "## Warnings", "", *(f"- {warning}" for warning in warnings)]
    return "\n".join(lines) + "\n"


def end_run(root: Path, run: Run) -> dict:
    report = render_report(root, run)
    path = run_dir(root, run.id) / "REPORT.md"
    lq.write_text(path, report)
    (root / HOME / "run.json").unlink()
    (root / HOME / "stop").unlink(missing_ok=True)
    release_lock(root, run.owner)
    return {"action": "done", "report_file": path.as_posix(), "report": report}


def add(root: Path, body: str) -> dict:
    titles: list[str] = []

    def change(text: str) -> str:
        new_text, title = lq.add_item(text, body)
        titles.append(title)
        return new_text

    lq.update_queue(root, change)
    return {"added": titles[0]}


def stop(root: Path) -> dict:
    """Ask the run to end after its current item. A flag file cannot race with `step`."""
    if read_run(root) is None:
        raise lq.LiteError("no run is active")
    lq.write_text(root / HOME / "stop", "")
    return {"stop_requested": True}


def answer(root: Path, item_id: str, text: str) -> dict:
    if not text.strip():
        raise lq.LiteError("the answer is empty")
    if holder := lock_holder(lq.lock_path(root, RUN_LOCK)):
        raise lq.LiteError(f"a run of {holder['owner']} holds the run lock. Answer after it ends")
    note = item_dir(root, item_id) / "blocked.md"

    def change(queue: str) -> str:
        new_queue = lq.requeue_item(queue, item_id)  # every refusal comes before the first write
        if not note.is_file():
            raise lq.LiteError(f"item {item_id} has no blocked.md, so it has no question to answer")
        lq.write_text(note, f"{lq.read_text(note).rstrip()}\n\n## Answer\n\n{text.strip()}\n")
        return new_queue

    lq.update_queue(root, change)
    return {"id": item_id, "status": "queued"}


def describe_item(root: Path, item: lq.Item) -> dict:
    entry = {"id": item.id, "title": item.title, "status": item.status, "quick": item.quick}
    if item.status == "blocked":
        entry["question"] = open_question(root, item.id)
    elif item.status == "in_progress" and (state := read_state(root, item.id)):
        entry["stage"] = next_stage(state)
    return entry


def status(root: Path) -> dict:
    run = read_run(root)
    items = read_items(root)
    return {
        "run": asdict(run) | {"protected": sorted(run.protected)} if run else None,
        "lock": lock_holder(lq.lock_path(root, RUN_LOCK)),
        "problems": lq.queue_problems(lq.read_text(root / lq.QUEUE_FILE)),
        "done": sum(item.status == "done" for item in items),
        "items": [describe_item(root, item) for item in items if item.status != "done"],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="relay-lite", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("add", help="add the item on standard input to the queue")
    start_command = commands.add_parser("start", help="take the lock and start or continue a run")
    start_command.add_argument("--owner", required=True, help="the id of the session")
    start_command.add_argument("--max", type=int, dest="limit", help="the number of items that a new run takes")
    step_command = commands.add_parser("step", help="record a result and print the next action")
    step_command.add_argument("--owner", required=True, help="the id of the session")
    step_command.add_argument("--result", action="store_true", help="read the last agent report from standard input")
    commands.add_parser("stop", help="end the run after the current item")
    answer_command = commands.add_parser("answer", help="answer a blocked item with the text on standard input")
    answer_command.add_argument("id")
    commands.add_parser("status", help="print the queue and the run")
    commands.add_parser("unlock", help="remove the lock of a dead run")
    return parser


def run_command(root: Path, args: argparse.Namespace) -> dict:
    if not git_ok(root, "rev-parse", "--git-dir") or git(root, "rev-parse", "--show-cdup").strip():
        raise lq.LiteError(f"{root} is not the top folder of a git checkout")
    if args.command == "add":
        return add(root, sys.stdin.read())
    if args.command == "start":
        return start(root, args.owner, args.limit)
    if args.command == "step":
        return step(root, args.owner, sys.stdin.read() if args.result else None)
    if args.command == "answer":
        return answer(root, args.id, sys.stdin.read())
    return {"stop": stop, "status": status, "unlock": unlock}[args.command](root)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        output = run_command(Path.cwd(), args)
    except lq.LiteError as error:
        print(f"relay-lite: {error}", file=sys.stderr)
        return 1
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    # Windows gives a piped stream the system code page, which cannot hold every title.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main())
