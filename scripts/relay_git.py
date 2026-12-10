#!/usr/bin/env python3
"""Questions about branches that more than one Relay script asks.

`relay_worktree` imports `relay_queue`, so a rule that both need lives here.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

LOCAL_PREFIX = "refs/heads/"
REMOTE_PREFIX = "refs/remotes/"


class GitError(Exception):
    """A git command that failed. The message is for the user."""


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )


def branch_ref(root: Path, name: str) -> str | None:
    """The full ref of the local or remote branch `name`, or None. A local branch comes first.

    A full ref cannot be mistaken for a tag.
    """
    for prefix in (LOCAL_PREFIX, REMOTE_PREFIX):
        # `show-ref --verify` takes an exact name, so `main~1` is not a branch.
        if _git(root, "show-ref", "--verify", "--quiet", prefix + name).returncode == 0:
            return prefix + name
    return None


def remote_branches_named(root: Path, name: str) -> list[str]:
    """The remote branches that are `name` on their remote, for example `origin/<name>`."""
    result = _git(root, "for-each-ref", "--format=%(refname)", REMOTE_PREFIX)
    if result.returncode:
        raise GitError(f"cannot list the remote branches in {root}: {result.stderr.strip()}")
    short_names = (ref.removeprefix(REMOTE_PREFIX) for ref in result.stdout.splitlines())
    return [short for short in short_names if short.partition("/")[2] == name]


def branches_containing(root: Path, commit: str) -> list[str]:
    """The local branches that contain `commit`. A commit that the repository does not hold is on none."""
    if _git(root, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}").returncode:
        return []
    result = _git(root, "for-each-ref", f"--contains={commit}", "--format=%(refname)", LOCAL_PREFIX)
    if result.returncode:
        raise GitError(f"cannot list the branches that contain {commit}: {result.stderr.strip()}")
    return [ref.removeprefix(LOCAL_PREFIX) for ref in result.stdout.splitlines()]


def branch_problem(root: Path, name: str) -> str | None:
    """Why a review cannot read the branch `name`, or None if it can."""
    if branch_ref(root, name):
        return None
    problem = f"the branch {name} does not exist in the repository"
    remotes = remote_branches_named(root, name)
    return f"{problem}. These remote branches have that name: {', '.join(remotes)}" if remotes else problem
