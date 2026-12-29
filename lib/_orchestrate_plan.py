"""What comes next for a task, from git, the plan and the gates.

The journal adds only what those cannot say: the user's OK and the gaps that a task-close
found, each tied to the commit it was about. So a new window goes on where the last one was.

  kickoff → subtask … → ready (the user's OK) → finish (task-close, PR, CI, merge) → done
                          ↑ gaps (new subtasks) ← finish
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

import _harness
import _parallel
import _parallel_lock
import _parallel_publish
import _plan_seal
import _resume
import plan_status
from _orchestrate_base import Halt, base_ref, git, pid_of, try_git
from _orchestrate_store import Entry, Journal, Kind

__all__ = [
    "Stage",
    "Step",
    "covers",
    "in_main",
    "is_approved",
    "is_over",
    "next_step",
    "require_unit",
]

CLOSED: Final = "TASK_CLOSE_APPROVED"
HUMAN: Final = "needs human"


class Stage(StrEnum):
    """Where a task is."""

    KICKOFF = "kickoff"
    SUBTASK = "subtask"
    GAPS = "gaps"  # the task-close asks for more subtasks
    READY = "ready"  # everything is done: the user looks at it
    FINISH = "finish"  # with the user's OK
    DONE = "done"
    RUNNING = "running"  # a gate is at work
    BLOCKED = "blocked"  # a person has to do something


@dataclass(frozen=True, slots=True)
class Step:
    """The next step: its stage, its task or subtask, and why."""

    stage: Stage
    unit: str
    text: str


# ── facts ────────────────────────────────────────────────────────────────────


def _finished(tid: str) -> bool:
    """Every subtask is done, each in its close commit."""
    leaves = _harness._task_leaves(tid)
    done = bool(leaves) and all(_harness.complete(leaf) for leaf in leaves)
    return done and not _harness.missing_close_commits(tid)


def in_main(tid: str) -> bool:
    """Whether origin has the whole task merged, however it was merged.

    Args:
        tid: the task, N.M.
    Returns:
        True when its plan there says so, with its task-close.
    """
    ref = base_ref()
    plan = try_git("show", f"{ref}:./{_harness.FEATURES_FILE}")
    if plan is None:
        return False
    found = [leaf for leaf in _harness.leaves(json.loads(plan))
             if _harness.parse_id(str(leaf["id"])) == ("task", tid)]  # fmt: skip
    if not found or any(leaf["status"] not in ("done", "baseline") for leaf in found):
        return False
    if _harness.task_exempt(tid, pid_of(tid)):
        return True
    close = try_git("show", f"{ref}:./{_harness.task_close(tid)}") or ""
    verdict = _harness.RE_VERDICT.search(close)
    return verdict is not None and verdict.group(1) == CLOSED


def _is_close(tid: str, parent: str, commit: str) -> bool:
    """Whether a commit is the approved task-close and nothing else, by what git has in it."""
    try:
        _parallel_publish._require_exact(tid, parent, commit)
    except _parallel.Refused:
        return False
    return True


def covers(tid: str, given: Entry | None, head: str = "") -> bool:
    """Whether what was said of a commit holds here: that commit, or its task-close on it.

    Args:
        tid: the task, N.M.
        given: the entry that names the commit.
        head: the commit to look at, "" for HEAD.
    Returns:
        False as soon as there is any other commit after it, whatever it changes.
    """
    if given is None or not given.sha:
        return False
    found, *parents = git("rev-list", "--parents", "-n", "1", head or "HEAD").split()
    if found == given.sha:
        return True
    return parents == [given.sha] and _is_close(tid, given.sha, found)


def is_approved(tid: str, journal: Journal) -> bool:
    """Whether the user's OK is of what is here.

    Args:
        tid: the task, N.M.
        journal: its journal.
    Returns:
        True while nothing but the task-close came after it.
    """
    return covers(tid, journal.last(Kind.APPROVED))


def _planned(tid: str) -> bool:
    """The task gate approved the subtasks there are now, each of them in its seal."""
    leaves = _harness._task_leaves(tid)
    if not leaves or not _harness.task_approved(tid, pid_of(tid)):
        return False
    seal = _plan_seal.task_manifest(Path.cwd(), tid)
    if not seal.is_file():  # only a task from before the seals has none
        return _harness.phase_flow(pid_of(tid)) != _harness.TASK_FLOW
    specs = {str(leaf["spec"]) for leaf in leaves}
    return specs <= set(_plan_seal.read(seal))


def _has_gaps(journal: Journal) -> bool:
    found = journal.last(Kind.GAPS)
    return found is not None and found.sha == try_git("rev-parse", "HEAD")


def is_over(stage: Stage, unit: str, tid: str) -> bool:
    """Whether what a session was launched for is there.

    Args:
        stage: what it was launched for.
        unit: its task or subtask.
        tid: the task, N.M.
    Returns:
        True when git and the plan say so.
    """
    if stage is Stage.SUBTASK:
        leaf = _harness._leaf(unit)
        return bool(leaf and _harness.complete(leaf) and _harness.tagged_commits(unit))
    if _resume.index_stale() or not _planned(tid):
        return False
    return stage is Stage.KICKOFF or not _finished(tid)


# ── the next step ────────────────────────────────────────────────────────────


def _own_steps(tid: str) -> Iterator[str]:
    """What `make status` would say of this task alone: the project may have another open."""
    leaves = _harness._task_leaves(tid)
    yield plan_status._pending_close(leaves, "") or ""
    yield plan_status._pending_pr(leaves, "") or ""
    for leaf in leaves:
        if leaf["status"] == "in_progress":
            yield plan_status._leaf_next(str(leaf["id"]))
    if not _planned(tid):
        yield plan_status._capped("task", tid) or ""
    elif _finished(tid) and not _harness.task_closed(tid, pid_of(tid)):
        yield plan_status._capped("task-close", tid) or ""


def _blocker(tid: str) -> str:
    """What stops any step of the task, "" when nothing does."""
    if _resume.index_stale():
        return "the plan changed and its index did not: run make plan"
    for leaf in _harness.leaves():
        if leaf["status"] == "in_progress" and _harness.parse_id(str(leaf["id"]))[1] != tid:
            return f"{leaf['id']} is in progress here, and it is not of {tid}"
    return next((why for why in _own_steps(tid) if why.startswith(HUMAN)), "")


def _kickoff(tid: str) -> Step:
    pid = pid_of(tid)
    if _harness.read_verdict(_harness.phase_review(pid)) != "PHASE_APPROVED":
        return Step(Stage.BLOCKED, tid, f"phase {pid} is not PHASE_APPROVED")
    seen = _parallel_lock.kickoff(tid)
    problems = list(seen.problems) or _harness._kickoff_order_problems(tid, pid, seen.attempt)
    if problems:
        return Step(Stage.BLOCKED, tid, "; ".join(problems))
    return Step(Stage.KICKOFF, tid, f"write the subtasks of {tid} and pass its task gate")


def _gaps(tid: str) -> Step:
    close = _harness.task_close(tid)
    return Step(Stage.GAPS, tid, f"the task-close found gaps ({close}): plan their subtasks")


def _waiting(leaf: _harness.Item) -> list[str]:
    done = _harness._complete_ids()
    return [str(dep) for dep in leaf["depends"] if str(dep) not in done]


def _subtask(tid: str) -> Step:
    leaves = _harness._task_leaves(tid)
    unclosed = set(_harness.missing_close_commits(tid))
    half = [leaf for leaf in leaves if leaf["status"] == "in_progress"]
    half += [leaf for leaf in leaves if leaf["status"] == "done" and str(leaf["id"]) in unclosed]
    if half:
        return Step(Stage.SUBTASK, str(half[0]["id"]), f"go on with {half[0]['id']}")
    for leaf in leaves:
        if leaf["status"] == "pending" and not _waiting(leaf):
            return Step(Stage.SUBTASK, str(leaf["id"]), f"start {leaf['id']}")
    left = [str(leaf["id"]) for leaf in leaves if not _harness.complete(leaf)]
    return Step(Stage.BLOCKED, tid, f"no subtask can start: {', '.join(left)} wait")


def _early(tid: str) -> Step | None:
    """The step that comes before looking at its subtasks, None when there is none."""
    if in_main(tid):
        return Step(Stage.DONE, tid, f"{tid} is merged")
    if run := _resume.running():
        return Step(Stage.RUNNING, tid, _resume.wait_text(run))
    if blocker := _blocker(tid):
        return Step(Stage.BLOCKED, tid, blocker)
    return None


def _last(tid: str, journal: Journal) -> Step:
    """The step of a task whose subtasks are all closed."""
    if _has_gaps(journal):
        return _gaps(tid)
    if is_approved(tid, journal):
        return Step(Stage.FINISH, tid, "the user gave the OK: task-close, PR, CI and merge")
    return Step(Stage.READY, tid, "every subtask is closed: the user looks at it and gives the OK")


def next_step(tid: str, journal: Journal) -> Step:
    """What the orchestrator does now for a task.

    Args:
        tid: the task, N.M.
        journal: its journal.
    Returns:
        The step.
    """
    pid_of(tid)
    if early := _early(tid):
        return early
    if not _planned(tid):
        return _gaps(tid) if _has_gaps(journal) else _kickoff(tid)
    return _last(tid, journal) if _finished(tid) else _subtask(tid)


def require_unit(tid: str, unit: str) -> None:
    """Refuse a subtask chosen by hand that cannot start now.

    Args:
        tid: the task, N.M.
        unit: the subtask.
    """
    leaf = _harness._leaf(unit)
    if leaf is None or _harness.parse_id(unit) != ("task", tid):
        raise Halt(f"{unit} is not a subtask of {tid}", "choose one of make status")
    if is_over(Stage.SUBTASK, unit, tid):
        raise Halt(f"{unit} is closed", "choose one that is pending")
    if waiting := _waiting(leaf):
        raise Halt(f"{unit} waits for {', '.join(waiting)}", "do those first")
