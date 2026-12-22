#!/usr/bin/env python3
"""Create, integrate, and remove the git worktree of a Relay item.

Each item works in its own worktree on its own branch, and arrives on the run
branch as one commit. Integration has two commands, `prepare` and `land`, because
an agent tests the combined code between them. `check` finds a write that missed
the worktree.

An error means that the repository is not in a state that Relay can act on, so
the run stops. A problem of the item itself (a conflict, a forbidden change, lost
work) is an `outcome`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path

import relay_git as rg
import relay_queue as rq
import relay_state as rs

WORKTREES_DIR = Path(".claude") / "worktrees"
INCLUDE_FILE = ".worktreeinclude"
LESSONS_FILE = Path(".relay") / "lessons.md"
# Kept in the git folder of the worktree, so that it is never committed and goes away with the worktree.
RECORD_FILE = "relay-worktree.json"
PROTECTED_BRANCHES = ("main", "master")
RUN_BRANCH_PREFIX = "relay/run-"
ITEM_BRANCH_PREFIX = "relay/item-"
CLOSE_MESSAGE = "Record a finished queue item"
# Only the orchestrator writes these, in the main checkout.
RECORD_PATHS = (rq.DEFAULT_QUEUE_FILE, ".relay")
OUTSIDE_RECORDS = (".", *(f":(exclude){path}" for path in RECORD_PATHS))
SHORT_ID_LENGTH = 8
ERROR_OUTPUT_LINES = 20
ALLOW_KEY = "allow_uncommitted"
LISTED_CHANGES = 20

_ITEM_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_ITEM_BRANCH = re.compile(rf"{ITEM_BRANCH_PREFIX}[^/]+/(?P<name>{_ITEM_ID.pattern})")
_RETRY_SUFFIX = re.compile(r"-\d+$")


class WorktreeError(Exception):
    """A step that Relay cannot do safely. The message is for the user."""


@dataclass(frozen=True)
class Record:
    base: str  # the commit that the item commits start after
    moved: bool = False  # the run branch moved since the item started, so the result needs a test
    ready: bool = False  # the included files are copied, the submodules are there, and the setup command passed
    prepared: str = ""  # the item branch commit that `prepare` moved onto the run branch


def _run(command: list[str], cwd: Path, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        command, cwd=cwd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )


def _failure(label: str, result: subprocess.CompletedProcess) -> WorktreeError:
    output = (result.stderr.strip() or result.stdout.strip()).splitlines()[-ERROR_OUTPUT_LINES:]
    return WorktreeError(f"{label} failed with code {result.returncode}:\n" + "\n".join(output))


def _git(cwd: Path, *args: str, stdin: str | None = None, allow: tuple[int, ...] = ()) -> subprocess.CompletedProcess:
    """Run git. An exit code that is not 0 and not in `allow` is an error."""
    result = _run(["git", *args], cwd, stdin)
    if result.returncode not in (0, *allow):
        raise _failure(f"git {' '.join(args)}", result)
    return result


def _git_line(cwd: Path, *args: str) -> str:
    return _git(cwd, *args).stdout.strip()


def _git_paths(cwd: Path, *args: str, stdin: str | None = None, allow: tuple[int, ...] = ()) -> list[str]:
    """The paths from a git command that ends each one with NUL (`-z`)."""
    return [path for path in _git(cwd, *args, stdin=stdin, allow=allow).stdout.split("\0") if path.strip()]


def _commit_id(cwd: Path, revision: str) -> str:
    return _git_line(cwd, "rev-parse", "--verify", f"{revision}^{{commit}}")


def _has_staged_changes(cwd: Path) -> bool:
    return _git(cwd, "diff", "--cached", "--quiet", allow=(1,)).returncode == 1


def _changes(cwd: Path, excluded: tuple[str, ...] = ()) -> list[str]:
    """The `XY path` status entry of each uncommitted file that no `excluded` pathspec matches.

    Each file has its own entry, also in a new folder and for both sides of a rename.
    """
    pathspecs = (".", *(f":(exclude){pattern}" for pattern in excluded))
    return _git_paths(
        cwd, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all", "--", *pathspecs
    )


def _allowed_patterns(root: Path) -> tuple[str, ...]:
    """The git pathspecs of the files that the project lets stay uncommitted."""
    patterns = rs.read_config(root).get(ALLOW_KEY, [])
    if not isinstance(patterns, list) or not all(isinstance(each, str) and each.strip() for each in patterns):
        raise WorktreeError(f"{root / rs.CONFIG_FILE}: {ALLOW_KEY} must be a list of patterns")
    return tuple(patterns)


def _require_accepted(changes: list[str], problem: str) -> None:
    if not changes:
        return
    listed = changes[:LISTED_CHANGES]
    if len(changes) > len(listed):
        listed.append(f"and {len(changes) - len(listed)} more")
    raise WorktreeError(
        f"{problem}. Commit, stash, or discard these changes, or allow them with {ALLOW_KEY}"
        f" in {rs.CONFIG_FILE.as_posix()}:\n" + "\n".join(listed)
    )


def _require_clean_files(root: Path) -> None:
    """Fail on a change that an item commit could take, or that an agent wrote past its worktree."""
    changes = _changes(root, (*RECORD_PATHS, *_allowed_patterns(root)))
    _require_accepted(changes, f"the main checkout has changes outside {' and '.join(RECORD_PATHS)}")
    if _has_staged_changes(root):
        raise WorktreeError("the main checkout has staged changes, and the item commit would take them")


def _require_untouched(root: Path, item_id: str, code: list[str]) -> None:
    """Fail if the item changes a file that holds uncommitted work.

    `_undo_squash` restores the item files from HEAD, so it would erase that work.
    Case is ignored, and a file can stand where the item has a folder, or the reverse.
    """
    item_paths = [name.casefold() for name in code]

    def collides(dirty: str) -> bool:
        dirty = dirty.rstrip("/").casefold()
        return any(
            dirty == name or dirty.startswith(f"{name}/") or name.startswith(f"{dirty}/") for name in item_paths
        )

    at_risk = [entry for entry in _changes(root, RECORD_PATHS) if collides(entry[3:])]
    _require_accepted(at_risk, f"item {item_id} changes files that you have not committed")


def worktree_path(root: Path, item_id: str) -> Path:
    """A short folder name, because Windows limits the length of a whole path."""
    short_id = hashlib.sha1(item_id.encode("utf-8")).hexdigest()[:SHORT_ID_LENGTH]
    return root.resolve() / WORKTREES_DIR / f"relay-{short_id}"


def _registered_worktrees(root: Path) -> set[Path]:
    lines = _git(root, "worktree", "list", "--porcelain").stdout.splitlines()
    return {Path(line.removeprefix("worktree ")).resolve() for line in lines if line.startswith("worktree ")}


def _require_worktree(root: Path, item_id: str) -> Path:
    path = worktree_path(root, item_id)
    if path not in _registered_worktrees(root) or not path.is_dir():
        raise WorktreeError(f"item {item_id} has no worktree at {path}")
    return path


def _item_branch(path: Path, item_id: str) -> str:
    """The branch of a worktree. An agent or a stopped rebase can leave another HEAD."""
    branch = _git_line(path, "branch", "--show-current")
    if not (branch.startswith(ITEM_BRANCH_PREFIX) and re.search(rf"/{re.escape(item_id)}(-\d+)?$", branch)):
        raise WorktreeError(f"{path} is on `{branch or 'a detached HEAD'}`, not on the branch of item {item_id}")
    return branch


def _record_path(path: Path) -> Path:
    return Path(_git_line(path, "rev-parse", "--absolute-git-dir")) / RECORD_FILE


def _read_record(path: Path) -> Record:
    record = _record_path(path)
    try:
        return Record(**json.loads(record.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError) as error:
        raise WorktreeError(f"cannot read {record}: {error}. Remove the worktree {path} and start again") from error


def _write_record(path: Path, record: Record) -> None:
    rq.write_text(_record_path(path), json.dumps(asdict(record)) + "\n")


def _require_run_branch(branch: str) -> None:
    if branch in PROTECTED_BRANCHES:
        raise WorktreeError(f"Relay never commits to {branch}")


def _exclude_worktrees(root: Path) -> None:
    git_dir = Path(_git_line(root, "rev-parse", "--git-common-dir"))
    exclude = root / git_dir / "info" / "exclude"
    pattern = f"/{WORKTREES_DIR.as_posix()}/"
    text = rq.read_queue(exclude)
    if pattern in text.splitlines():
        return
    separator = "" if not text or text.endswith("\n") else "\n"
    rq.write_text(exclude, f"{text}{separator}{pattern}\n")


def _free_branch(root: Path, run_id: str, item_id: str) -> str:
    """A retried item gets a new branch, because the old one keeps the earlier try."""
    base = f"{ITEM_BRANCH_PREFIX}{run_id}/{item_id}"
    taken = set(_git(root, "branch", "--list", f"{base}*", "--format=%(refname:short)").stdout.split())
    candidate, count = base, 1
    while candidate in taken:
        count += 1
        candidate = f"{base}-{count}"
    return candidate


def included_files(root: Path) -> list[str]:
    """The files that `.worktreeinclude` names and that git ignores.

    A file that git does not ignore is left out, because the item commit would take it.
    """
    if not (root / INCLUDE_FILE).is_file():
        return []
    named = _git_paths(root, "ls-files", "-z", "--others", "--ignored", f"--exclude-from={INCLUDE_FILE}")
    candidates = [path for path in named if not path.startswith(f"{WORKTREES_DIR.as_posix()}/")]
    if not candidates:
        return []
    stdin = "".join(f"{path}\0" for path in candidates)
    return _git_paths(root, "check-ignore", "-z", "--stdin", stdin=stdin, allow=(1,))


def _copy_included(root: Path, path: Path) -> None:
    for name in included_files(root):
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, target)


def read_setup_command(root: Path) -> str | None:
    command = rs.read_config(root).get("setup_command")
    if command is not None and not isinstance(command, str):
        raise WorktreeError(f"{root / rs.CONFIG_FILE}: setup_command must be a string")
    return command


def _run_setup(root: Path, path: Path) -> None:
    command = read_setup_command(root)
    if not command:
        return
    shell = shutil.which("sh")  # the same shell on every system, as for the proof command
    if not shell:
        raise WorktreeError("setup_command needs `sh` on PATH")
    result = _run([shell, "-c", command], path)
    if result.returncode:
        raise _failure(f"setup_command in {path}", result)


def _submodules(path: Path) -> dict[str, str]:
    """The path of each submodule that `.gitmodules` of a worktree names, by submodule name."""
    if not (path / ".gitmodules").is_file():
        return {}
    lines = _git(path, "config", "-f", ".gitmodules", "--get-regexp", r"^submodule\..*\.path$", allow=(1,))
    names = {}
    for line in lines.stdout.splitlines():
        key, _, where = line.partition(" ")
        names[key.removeprefix("submodule.").removesuffix(".path")] = where
    return names


def _init_submodules(root: Path, path: Path) -> None:
    """Fill the submodule folders of a new worktree, because `git worktree add` leaves them empty.

    A submodule that the main checkout has is the source, so that the work needs no network.
    `protocol.file.allow` is for that local source only.
    """
    for name, where in _submodules(path).items():
        source = root / where
        local = ["-c", f"submodule.{name}.url={source.as_posix()}"] if (source / ".git").exists() else []
        _git(path, "-c", "protocol.file.allow=always", *local, "submodule", "update", "--init", "--", where)


def _require_removable(path: Path) -> None:
    """Refuse a worktree with uncommitted work, as `git worktree remove` does without `--force`.

    Git refuses every worktree that has had a submodule, even a clean one. Files that a build
    leaves inside a submodule are not work of the item, so they are ignored here.
    """
    changes = _git_line(path, "status", "--porcelain", "--ignore-submodules=dirty")
    if changes:
        raise WorktreeError(f"{path} has uncommitted work, so it is not removed:\n{changes}")


def _add_worktree(root: Path, path: Path, item_id: str, run_id: str, tip: str, base: str | None = None) -> None:
    if path.exists():
        raise WorktreeError(f"{path} exists and is not a worktree")
    _exclude_worktrees(root)
    _git(root, "worktree", "add", "-b", _free_branch(root, run_id, item_id), str(path), tip)
    _write_record(path, Record(base=base or tip))


def _is_untouched(path: Path, record: Record) -> bool:
    return _commit_id(path, "HEAD") == record.base and not _git_line(path, "status", "--porcelain")


def holds_code(root: Path, item_id: str) -> bool:
    """Whether the worktree of an item holds work, committed or not, that the item state does not name."""
    path = worktree_path(root, item_id)
    return path in _registered_worktrees(root) and path.is_dir() and not _is_untouched(path, _read_record(path))


def _follow_tip(path: Path, record: Record, tip: str) -> Record:
    """Move a worktree that holds no work of its own to the tip of the run branch.

    An item that stopped before the implementation then plans against current code.
    """
    if record.base == tip or not _is_untouched(path, record):
        return record
    _git(path, "reset", "-q", "--keep", tip)
    moved = replace(record, base=tip)
    _write_record(path, moved)
    return moved


def _review_refs(root: Path, target: str, tip: str) -> dict:
    """The full name of the branch that a review item reads, and its merge base with the run branch.

    A full name cannot be mistaken for a tag. A `reason` says why there is nothing to review.
    """
    ref = rg.branch_ref(root, target)
    if ref is None:
        return {"reason": f"the target branch {target} does not exist in the repository"}
    base = _git(root, "merge-base", ref, tip, allow=(1,)).stdout.strip()
    if not base:
        return {"reason": f"the branch {target} has no common commit with the run branch"}
    return {"target": ref, "review_base": base}


def create(root: Path, item_id: str, run_id: str, run_branch: str) -> dict:
    """Make the worktree of an item, or return the one that an earlier run left.

    The outcome is `lost` for an item whose code was built and whose worktree is
    gone, because a new worktree would not hold that code. It is `no-target` for a
    review item whose branch is not there.
    """
    _require_run_branch(run_branch)
    path = worktree_path(root, item_id)
    tip = _commit_id(root, run_branch)
    review = {}
    options = rs.read_state(root / rs.ITEMS_DIR / item_id).settings
    if options.profile == "review":
        review = _review_refs(root, options.target, tip)
        if "reason" in review:
            return {"outcome": "no-target", **review}
    if path not in _registered_worktrees(root):
        state = rs.read_state(root / rs.ITEMS_DIR / item_id)
        if state.landed and state.commit:
            # The late stages of a grouped item need its changes only, and the item commit holds them.
            _add_worktree(root, path, item_id, run_id, state.commit, _commit_id(root, f"{state.commit}^"))
        elif "impl" in state.completed:
            return {"outcome": "lost"}
        else:
            _add_worktree(root, path, item_id, run_id, tip)
    elif not path.is_dir():
        raise WorktreeError(f"git lists a worktree at {path}, but the folder is gone. Run `git worktree prune`")
    branch = _item_branch(path, item_id)
    record = _read_record(path)
    if record.ready:
        record = _follow_tip(path, record, tip)
    else:
        _copy_included(root, path)
        _init_submodules(root, path)
        _run_setup(root, path)
        _write_record(path, replace(record, ready=True))
    return {"outcome": "ready", "path": str(path), "branch": branch, "base": record.base, **review}


def _commit_all(root: Path, path: Path, item_id: str, wip: bool) -> str | None:
    _git(path, "add", "-A")
    if not _has_staged_changes(path):
        return None
    _git(path, "commit", "-F", "-", stdin=_commit_message(root, item_id, wip))
    return _git_line(path, "rev-parse", "--short", "HEAD")


def _commit_message(root: Path, item_id: str, wip: bool = False) -> str:
    message, warning = rs.commit_message(root / rs.ITEMS_DIR / item_id, wip)
    if warning:
        print(f"relay_worktree.py: warning: {warning}", file=sys.stderr)
    return message


def save(root: Path, item_id: str, wip: bool = False) -> dict:
    """Commit the code of an item on its own branch, for an item that stops or blocks."""
    if rs.read_state(root / rs.ITEMS_DIR / item_id).landed:
        return {"commit": None}  # the code is on the run branch already
    path = _require_worktree(root, item_id)
    _item_branch(path, item_id)
    return {"commit": _commit_all(root, path, item_id, wip)}


def check(root: Path, run_branch: str | None = None) -> dict:
    """Fail if the main checkout holds changes that Relay does not accept.

    With a run branch, also fail if the main checkout left it. A run has none before it starts.
    """
    if run_branch is None:
        _require_clean_files(root)
    else:
        _require_clean_checkout(root, run_branch)
    return {"outcome": "clean"}


def _checkouts(root: Path) -> dict[str, Path]:
    """The worktree, the main checkout included, of each branch that is checked out."""
    checkouts: dict[str, Path] = {}
    path = root
    for line in _git(root, "worktree", "list", "--porcelain").stdout.splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
        elif line.startswith("branch "):
            checkouts[line.removeprefix("branch ").removeprefix(rg.LOCAL_PREFIX)] = path
    return checkouts


def _branch_holder(root: Path, branch: str) -> Path | None:
    """The other worktree that has `branch` checked out, if there is one."""
    holder = _checkouts(root).get(branch)
    return holder if holder and holder.resolve() != root.resolve() else None


def _free_run_id(root: Path, wanted: str) -> str:
    """`wanted`, or `wanted` with a number added if a run holds it, so that no run overwrites another report.

    A run branch holds many runs, for example after a pause. The added number keeps
    the later ones apart from the ids of other branches, whose folders are not
    visible from here.
    """
    candidate, count = wanted, 1
    while (root / rs.RUNS_DIR / candidate).exists():
        count += 1
        candidate = f"{wanted}-{count}"
    return candidate


def _use_target_branch(root: Path, target: str, today: date) -> dict:
    """Make the main checkout ready to collect the items on a branch that the user named.

    A typing error must not create a branch, and a branch that another worktree
    holds cannot be switched to, so both stop the run.
    """
    _require_run_branch(target)
    if _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{target}", allow=(1,)).returncode:
        raise WorktreeError(f"the target branch {target} does not exist, and Relay does not create it")
    holder = _branch_holder(root, target)
    if holder:
        raise WorktreeError(f"the target branch {target} is checked out in {holder}")
    if _git_line(root, "branch", "--show-current") != target:
        # `git switch` keeps an allowed change, and refuses if the target would overwrite it.
        _require_accepted(
            _changes(root, _allowed_patterns(root)),
            f"the main checkout has uncommitted changes, so Relay cannot switch to {target}",
        )
        _git(root, "switch", "-q", target)
    runs = root / rs.RUNS_DIR
    taken = len(list(runs.glob(f"{today.isoformat()}-*"))) if runs.is_dir() else 0
    run_id = _free_run_id(root, f"{today.isoformat()}-{taken + 1}")
    return {"branch": target, "run_id": run_id, "target": True, "created": False}


def start_branch(root: Path, flag: str | None, today: date) -> dict:
    """Choose the branch that collects the items of a run, and switch to it.

    The target branch of the project is `target_branch` in `.relay/config.json`, and the
    flag replaces it. Without a target, the run uses a branch `relay/run-<date>-<n>`.
    Each run gets its own `run_id`, also a run that stays on the branch of an earlier one.
    """
    target = flag if flag is not None else rs.read_config(root).get("target_branch")
    if target is not None and (not isinstance(target, str) or not target.strip()):
        raise WorktreeError(f"target_branch must be the name of a branch, not {target!r}")
    if target:
        return _use_target_branch(root, target.strip(), today)
    current = _git_line(root, "branch", "--show-current")
    if current.startswith(RUN_BRANCH_PREFIX):
        run_id = _free_run_id(root, current.removeprefix(RUN_BRANCH_PREFIX))
        return {"branch": current, "run_id": run_id, "target": False, "created": False}
    existing = _git_line(root, "branch", "--list", f"{RUN_BRANCH_PREFIX}{today.isoformat()}-*").splitlines()
    number = f"{today.isoformat()}-{len(existing) + 1}"
    run_id = _free_run_id(root, number)  # a deleted run branch can leave its runs behind
    branch = f"{RUN_BRANCH_PREFIX}{number}"
    _git(root, "switch", "-q", "-c", branch)
    return {"branch": branch, "run_id": run_id, "target": False, "created": True}


def _require_clean_checkout(root: Path, run_branch: str) -> None:
    _require_run_branch(run_branch)
    current = _git_line(root, "branch", "--show-current")
    if current != run_branch:
        raise WorktreeError(f"the main checkout is on `{current or 'a detached HEAD'}`, not on {run_branch}")
    _require_clean_files(root)


def _forbidden_changes(path: Path, base: str) -> list[str]:
    """The Relay records that any item commit touches, also if a later commit undid the change."""
    changed = _git_paths(
        path, "log", "-z", "--format=", "--name-only", "--no-renames", f"{base}..HEAD", "--", *RECORD_PATHS
    )
    return sorted({name.strip("\n") for name in changed})


def _rebase(path: Path, onto: str, base: str) -> list[str]:
    """Move the item commits onto `onto`. On a conflict, undo the rebase and return the files.

    The options stop a user setting from resolving a conflict, using the stash,
    or moving another branch.
    """
    options = ("-c", "rerere.enabled=false", "-c", "rebase.autoStash=false", "-c", "rebase.updateRefs=false")
    result = _run(["git", *options, "rebase", "--onto", onto, base], path)
    if result.returncode == 0:
        return []
    conflicts = _git_paths(path, "diff", "-z", "--name-only", "--diff-filter=U")
    _git(path, "rebase", "--abort", allow=(128,))  # 128: the rebase failed before it started
    if not conflicts:
        raise _failure(f"git rebase in {path}", result)
    return conflicts


def _code_differs(root: Path, old: str, new: str) -> bool:
    """Whether two commits differ outside the Relay records, which no test reads."""
    return _git(root, "diff", "--quiet", old, new, "--", *OUTSIDE_RECORDS, allow=(1,)).returncode == 1


def _note_conflict(root: Path, item_id: str, branch: str, run_branch: str, files: list[str]) -> None:
    """Tell the next plan why this try did not fit."""
    note = root / rs.ITEMS_DIR / item_id / rs.INTEGRATION_FILE
    listed = "".join(f"- `{name}`\n" for name in files)
    entry = f"## Conflict\n\nBranch `{branch}` conflicts with `{run_branch}` in these files:\n\n{listed}\n"
    rq.write_text(note, rq.read_queue(note) + entry)


def prepare(root: Path, item_id: str, run_branch: str) -> dict:
    """Commit the item code and move it onto the tip of the run branch."""
    _require_clean_checkout(root, run_branch)
    path = _require_worktree(root, item_id)
    branch = _item_branch(path, item_id)
    record = _read_record(path)
    _commit_all(root, path, item_id, wip=False)
    forbidden = _forbidden_changes(path, record.base)
    if forbidden:
        return {"outcome": "refused", "files": forbidden}
    tip = _commit_id(root, run_branch)
    conflicts = _rebase(path, tip, record.base)
    if conflicts:
        _note_conflict(root, item_id, branch, run_branch, conflicts)
        return {"outcome": "conflict", "files": conflicts}
    head = _commit_id(path, "HEAD")
    # An item without code of its own, such as a branch review, has nothing to test.
    moved = head != tip and (record.moved or _code_differs(root, record.base, tip))
    _write_record(path, replace(record, base=tip, moved=moved, prepared=head))
    return {"outcome": "ready", "needs_check": moved}


def _record_files(root: Path, item_id: str) -> list[str]:
    names = (rq.DEFAULT_QUEUE_FILE, (rs.ITEMS_DIR / item_id).as_posix(), LESSONS_FILE.as_posix())
    return [
        name
        for name in names
        if (root / name).exists() and _git(root, "check-ignore", "-q", name, allow=(1,)).returncode == 1
    ]


def _undo_squash(root: Path, code: list[str], records: list[str]) -> None:
    """Return the main checkout to its state before the squash. The records keep their content."""
    if code:
        _git(root, "--literal-pathspecs", "restore", "--source=HEAD", "--staged", "--worktree", "--", *code)
    staged = _git_paths(root, "--literal-pathspecs", "diff", "--cached", "-z", "--name-only", "--", *records)
    if staged:
        _git(root, "--literal-pathspecs", "restore", "--staged", "--", *staged)


def _record_quick_scope(root: Path, item_id: str, files: list[str]) -> None:
    """A quick item has no plan, so the files that it changed stand in for `scope.json`.

    The scheduler then sends an item to plan again only if it names one of them.
    """
    folder = root / rs.ITEMS_DIR / item_id
    if files and rs.read_state(folder).settings.profile == "quick":
        rq.write_text(folder / rs.SCOPE_FILE, json.dumps({"files": files}) + "\n")


def land(root: Path, item_id: str, run_branch: str) -> dict:
    """Squash a prepared item into one commit on the run branch, with its records.

    The item is marked done in that commit. A grouped item is marked `landed` in its
    state instead, and stays open until `close`, because its late stages are to come.
    """
    _require_clean_checkout(root, run_branch)
    path = _require_worktree(root, item_id)
    branch = _item_branch(path, item_id)
    record = _read_record(path)
    if record.prepared != _commit_id(path, "HEAD"):
        raise WorktreeError(f"item {item_id} was not prepared, or changed after it was prepared. Prepare it again")
    tip = _commit_id(root, run_branch)
    if record.base != tip or _git(root, "merge-base", "--is-ancestor", tip, branch, allow=(1,)).returncode:
        raise WorktreeError(f"{run_branch} moved since item {item_id} was prepared. Prepare it again")
    forbidden = _forbidden_changes(path, tip)
    if forbidden:
        raise WorktreeError(f"item {item_id} changes Relay records: {', '.join(forbidden)}")
    message = _commit_message(root, item_id)
    code = _git_paths(root, "diff", "-z", "--name-only", "--no-renames", tip, branch)
    _require_untouched(root, item_id, code)
    _record_quick_scope(root, item_id, code)
    folder = root / rs.ITEMS_DIR / item_id
    state = rs.read_state(folder)
    grouped = state.settings.group is not None
    queue = root / rq.DEFAULT_QUEUE_FILE
    if grouped:
        rs.write_state(folder, replace(state, landed=True))
    else:
        rq.update_queue(queue, lambda text: rq.finish_item(text, item_id, "done"))
    records = _record_files(root, item_id)
    try:
        # --ff overrides a `merge.ff=false` setting, which git refuses to combine with --squash.
        _git(root, "-c", "rerere.enabled=false", "merge", "--squash", "--ff", branch)
        if records:
            _git(root, "add", "--", *records)
        if not _has_staged_changes(root):
            return {"commit": None, "open": grouped}
        _git(root, "commit", "-F", "-", stdin=message)
    except WorktreeError:
        # For example, a commit hook refused the commit.
        _undo_squash(root, code, records)
        if grouped:
            rs.write_state(folder, state)
        else:
            rq.update_queue(queue, lambda text: rq.reopen_item(text, item_id))
        raise
    return {"commit": _git_line(root, "rev-parse", "--short", "HEAD"), "open": grouped}


def close(root: Path, item_id: str, run_branch: str) -> dict:
    """Mark a grouped item done after its late stages, and commit its records."""
    _require_clean_checkout(root, run_branch)
    if not rs.read_state(root / rs.ITEMS_DIR / item_id).landed:
        raise WorktreeError(f"item {item_id} is not on the run branch yet, so it cannot close")
    queue = root / rq.DEFAULT_QUEUE_FILE
    rq.update_queue(queue, lambda text: rq.finish_item(text, item_id, "done"))
    records = _record_files(root, item_id)
    try:
        if records:
            _git(root, "add", "--", *records)
        if not _has_staged_changes(root):
            return {"commit": None}
        _git(root, "commit", "-q", "-m", CLOSE_MESSAGE)
    except WorktreeError:
        _undo_squash(root, [], records)
        rq.update_queue(queue, lambda text: rq.reopen_item(text, item_id))
        raise
    return {"commit": _git_line(root, "rev-parse", "--short", "HEAD")}


def remove(root: Path, item_id: str) -> dict:
    """Remove the worktree and keep the branch. Git refuses if the worktree holds uncommitted work."""
    path = _require_worktree(root, item_id)
    forced = ("--force",) if _submodules(path) else ()
    if forced:
        _require_removable(path)
    try:
        _git(root, "worktree", "remove", *forced, str(path))
    except WorktreeError as error:
        if path in _registered_worktrees(root):
            raise  # git refused and changed nothing
        # Windows: git forgets the worktree first, then cannot delete a folder that holds an open file.
        raise WorktreeError(
            f"git no longer lists the worktree, but files remain in {path}."
            f" Delete the folder when no program uses it. {error}"
        ) from error
    return {"removed": str(path)}


def _item_statuses(root: Path) -> dict[str, str]:
    """The status of each item id that an item folder, the archive, or the queue knows."""
    items_dir = root / rs.ITEMS_DIR
    statuses = {folder.name: "unlisted" for folder in items_dir.glob("*") if folder.is_dir()}
    # The queue comes last, so that it wins over an archived item with the same id.
    for file in (rq.DEFAULT_ARCHIVE_FILE, Path(rq.DEFAULT_QUEUE_FILE)):
        items = rq.parse_items(rq.split_lines(rq.read_queue(root / file)))
        statuses.update({item.id: item.status for item in items if item.id})
    return statuses


def _candidate_ids(branch: str, branches: list[str], known: dict[str, str]) -> list[str]:
    """The items that an item branch can belong to.

    A final `-<n>` is part of an item id, or it marks a retry in the same run. The
    retry reading needs the first branch of that run, which `_free_branch` found taken.
    """
    match = _ITEM_BRANCH.fullmatch(branch)
    if not match:
        return []
    names = [match["name"]]
    suffix = _RETRY_SUFFIX.search(branch)
    if suffix and branch[: suffix.start()] in branches:
        names.append(match["name"][: -len(suffix[0])])
    return [name for name in names if name in known]


def _unfinished_reason(root: Path, item_id: str, status: str) -> str | None:
    """Why an item branch of this item can hold work that exists nowhere else, or None."""
    if status == "unlisted":
        return f"item {item_id} is not in the queue or the archive"
    if status != "done":
        return f"item {item_id} is {status}"
    commit = rs.read_state(root / rs.ITEMS_DIR / item_id).commit
    if not commit:
        return f"item {item_id} has no recorded commit"
    if all(branch.startswith(ITEM_BRANCH_PREFIX) for branch in rg.branches_containing(root, commit)):
        return f"commit {commit} of item {item_id} is on no branch outside {ITEM_BRANCH_PREFIX}"
    return None


def _keep_reason(root: Path, ids: list[str], statuses: dict[str, str], holder: Path | None) -> str | None:
    """Why an item branch must stay, or None if Relay can delete it."""
    if rq.lock_path(root, rs.RUN_LOCK_FILE).exists():
        return "a run holds the run lock"
    if not ids:
        return "no item has the name of this branch"
    # A name that ends in a number can fit two items, so each one must allow the delete.
    for item_id in ids:
        reason = _unfinished_reason(root, item_id, statuses[item_id])
        if reason:
            return reason
    return f"it is checked out in {holder}" if holder else None


def item_branches(root: Path, delete: bool = False) -> dict:
    """Sort the item branches into the ones that Relay no longer needs and the ones to keep.

    With `delete`, delete the first list. A squash commit takes the item to the run
    branch, so git sees the item branch as not merged, and only `-D` deletes it.
    """
    refs = _git(root, "for-each-ref", "--format=%(refname)", f"{rg.LOCAL_PREFIX}relay/").stdout.splitlines()
    names = (ref.removeprefix(rg.LOCAL_PREFIX) for ref in refs)
    branches = [name for name in names if name.startswith(ITEM_BRANCH_PREFIX)]
    statuses, checkouts = _item_statuses(root), _checkouts(root)
    result: dict = {"delete": [], "keep": [], "deleted": delete}
    for branch in branches:
        ids = _candidate_ids(branch, branches, statuses)
        reason = _keep_reason(root, ids, statuses, checkouts.get(branch))
        if reason:
            result["keep"].append({"branch": branch, "reason": reason})
        else:
            result["delete"].append({"branch": branch, "reason": f"item {ids[0]} is done and its commit is kept"})
    if delete:
        for entry in result["delete"]:
            _git(root, "branch", "-q", "-D", entry["branch"])
    return result


def _item_id(value: str) -> str:
    """The id goes into a path and a branch name, so check it at the command line."""
    if not _ITEM_ID.fullmatch(value):
        raise argparse.ArgumentTypeError(f"{value!r} is not an item id")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."), help="the main checkout")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str, run_branch: bool = False) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text)
        command.add_argument("id", type=_item_id)
        if run_branch:
            command.add_argument("--run-branch", required=True)
        return command

    add("create", "make the worktree of an item, or return it", run_branch=True).add_argument(
        "--run-id", required=True
    )
    add("save", "commit the item code on the item branch").add_argument(
        "--wip", action="store_true", help="mark the title as work in progress"
    )
    add("prepare", "commit the item and move it onto the run branch tip", run_branch=True)
    add("land", "squash a prepared item into the run branch", run_branch=True)
    add("close", "mark a grouped item done and commit its records", run_branch=True)
    add("remove", "remove the worktree and keep the branch")
    commands.add_parser("branches", help="list the item branches that Relay no longer needs").add_argument(
        "--delete", action="store_true", help="delete them"
    )
    commands.add_parser("check", help="fail if the main checkout has changes").add_argument(
        "--run-branch", help="also fail if the main checkout is on another branch"
    )
    commands.add_parser("branch", help="choose and switch to the branch that collects the items of a run").add_argument(
        "--target", help="the branch that collects the items; replaces target_branch in .relay/config.json"
    )
    return parser


def run(args: argparse.Namespace) -> dict:
    root = args.root.resolve()
    if args.command == "branch":
        return start_branch(root, args.target, date.today())
    if args.command == "branches":
        return item_branches(root, args.delete)
    if args.command == "check":
        return check(root, args.run_branch)
    if args.command == "create":
        return create(root, args.id, args.run_id, args.run_branch)
    if args.command == "save":
        return save(root, args.id, args.wip)
    if args.command == "prepare":
        return prepare(root, args.id, args.run_branch)
    if args.command == "land":
        return land(root, args.id, args.run_branch)
    if args.command == "close":
        return close(root, args.id, args.run_branch)
    return remove(root, args.id)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        rq.print_json(run(args))
    except (WorktreeError, rg.GitError, rs.StateError, rq.QueueError) as error:
        print(f"relay_worktree.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    rq.use_utf8_streams()
    sys.exit(main())
