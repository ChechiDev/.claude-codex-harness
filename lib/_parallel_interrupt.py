"""The `now` issue that pauses a task of the pair (docs: parallel design, D5).

A library for the issues lane (`_issue.py`), which decides when. The issue works in the
worktree of the task and in its place: there are still two lines. Its reservation is the
`interrupt` of the entry of the task in origin, written before the issue is claimed and
taken away once the issue is merged, or seen to be given back. While it is there, no gate
of the task runs (`_parallel_lock.member_problems`).

  pause(iid, branch, tid, token)   reserve the place of task <tid> for the issue
  restore(iid, token)              give it back to the task

Both can be run again after a crash or a lost answer. <token> is the unique part of the
token of the claim: what one attempt reserved, another one does not take away.
"""

from __future__ import annotations

from dataclasses import replace

import _parallel_lock as lock
import _parallel_registry as registry
from _parallel_registry import Interrupt, Registry, RegistryError


def pause(iid: str, branch: str, tid: str, token: str) -> None:
    """Raises RegistryError when the pair does not let it. The caller lists the lines of
    origin afterwards: it is written first, and looked at then."""

    def change(found: Registry) -> Registry:
        entry = found.line(tid)
        if entry is None:
            raise RegistryError(f"{tid} is not in the pair ({found})", "look at the pair again")
        if entry.interrupt and entry.interrupt.token == token:
            return found  # an earlier push of this attempt did land
        problems = lock.pause_problems(found, entry, "")
        if problems:
            raise RegistryError(problems[0].reason, problems[0].action)
        return found.with_line(replace(entry, interrupt=Interrupt(iid, branch, token)))

    registry.adopt(iid, token)  # first: the gates of the issue know that it is in a pair
    registry.update(tid, "interrupt", change)


def restore(iid: str, token: str) -> None:
    """Nothing to do when origin does not have the reservation of this attempt."""

    def change(found: Registry) -> Registry:
        entry = found.paused_by(iid)
        if entry is None or entry.interrupt is None or entry.interrupt.token != token:
            return found
        after = found.with_line(replace(entry, interrupt=None))
        return replace(after, pr=None) if after.pr and after.pr.id == iid else after

    found = lock.live_pair()
    paused = found.paused_by(iid) if found else None
    if paused and paused.interrupt and paused.interrupt.token == token:
        registry.update(paused.id, "restore", change)
    registry.forget(iid)
