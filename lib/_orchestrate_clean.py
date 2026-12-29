"""After the merge: our tabs, the base branch and the branch of the task.

Nothing that is not in the base branch of origin is ever deleted, and each branch is deleted
only at the very commit that was looked at.
"""

from __future__ import annotations

from pathlib import Path

import _config
import _parallel
from _orchestrate_base import BASE, base_branch, fetch_base, git, try_git, worktrees
from _orchestrate_herdr import Panes
from _orchestrate_launch import close_tabs
from _orchestrate_store import Entry, Journal, Kind

__all__ = ["clean", "is_inside", "task_branches"]


def task_branches(tid: str) -> list[str]:
    """The local branches of a task.

    Args:
        tid: the task, N.M.
    Returns:
        Their names.
    """
    owner = _parallel.Branches(_config.load(Path.cwd())).owner
    names = git("for-each-ref", "refs/heads", "--format=%(refname:strip=2)").splitlines()
    return [name for name in names if owner(name) == tid]


def is_inside(ref: str, base: str) -> bool:
    """Whether a branch has a commit.

    Args:
        ref: the commit.
        base: the branch.
    Returns:
        True when nothing would be lost without `ref`.
    """
    return try_git("merge-base", "--is-ancestor", ref, base) is not None


def _drop_here(name: str, base: str) -> bool:
    """Delete a local branch, if `base` has the commit it is at and it does not move; True
    as well when it is not there."""
    ref = f"refs/heads/{name}"
    sha = try_git("rev-parse", "-q", "--verify", ref)
    if sha is None:
        return True
    if not is_inside(sha, base) or name in worktrees().values():
        return False
    if try_git("update-ref", "-d", ref, sha) is None:
        return False
    try_git("config", "--remove-section", f"branch.{name}")
    return True


def _drop_there(name: str, base: str) -> bool:
    """The same in origin; True as well when it is not there."""
    sha = try_git("rev-parse", "-q", "--verify", f"refs/remotes/{BASE}/{name}")
    if sha is None:
        return True
    if not is_inside(sha, base):
        return False
    lease = f"--force-with-lease=refs/heads/{name}:{sha}"
    return try_git("push", "-q", lease, BASE, f":refs/heads/{name}") is not None


def _drop_branch(name: str, base: str) -> str:
    """Delete a branch here and in origin; what could not be deleted, in words."""
    kept = [] if _drop_here(name, base) else ["here"]
    kept += [] if _drop_there(name, base) else [f"in {BASE}"]
    where = " and ".join(kept)
    return f"; {name} stays {where} (more commits, in use, or it moved)" if kept else ""


def clean(tid: str, root: Path, journal: Journal, panes: Panes) -> str:
    """After the merge: close our tabs, go back to the base branch, drop the task's branch.

    Args:
        tid: the task, N.M.
        root: its worktree.
        journal: its journal.
        panes: the terminal.
    Returns:
        What was done, and what is left for the user.
    """
    left = close_tabs(journal, panes)
    open_ = f"; still open, their session is not over: {', '.join(left)}" if left else ""
    main = next(iter(worktrees()))
    if not root.resolve().is_relative_to(main.resolve()):  # the second line of a pair
        said = (
            f"{tid} is merged; its worktree {root} and its branch stay: once both lines are "
            "merged, make parallel-release, and the user removes them"
        )
    else:
        said = f"{tid} is merged into {base_branch()} and cleaned{_go_back(tid, journal)}"
    journal.add(Entry(Kind.CLEANED, tid))
    return said + open_


def _candidates(tid: str, journal: Journal) -> list[str]:
    """The branches to delete, written before the first one goes: after a crash one may be
    left only in origin."""
    names = task_branches(tid)
    before = journal.last(Kind.CLEANING)
    names += [name for name in before.text.split() if name not in names] if before else []
    journal.add(Entry(Kind.CLEANING, tid, " ".join(names)))
    return names


def _go_back(tid: str, journal: Journal) -> str:
    """Each step looks at what is there: a crash in the middle is finished the next time."""
    git("fetch", "-q", "--prune", BASE)
    base, there = base_branch(), fetch_base()
    names = _candidates(tid, journal)
    if git("branch", "--show-current") in names:
        git("switch", "-q", base)
    late = ""
    if git("branch", "--show-current") == base:
        moved = try_git("merge", "-q", "--ff-only", there)
        late = f"; {base} here could not go forward to the one of {BASE}" if moved is None else ""
    return late + "".join(_drop_branch(name, there) for name in names)
