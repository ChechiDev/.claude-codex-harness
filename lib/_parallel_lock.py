#!/usr/bin/env python3
"""What a live pair of parallel lines forbids (docs: parallel design, C8 and §3).

Usage: python3 _parallel_lock.py gate <gate>
  exit 1 while a pair is open: <gate> decides on the whole plan (the gates with no plan
  rule in _harness.py ask here: stack, releases)

  live_pair()                      the pair in origin now, None when there is none
  close_lock_problems(line, pair)  the lock of task-close: the lower task closes first.
                                   Only reads; the caller has just fetched origin/main
  task_close_problems(tid)         the same for the gate: it reads origin itself
  kickoff(tid)                     whether a task is kicked off as a line of the pair, and
                                   why not: C8, or not its branch or its token
  gate_problems(gate)              C8: the gates of the whole plan
  start_problems(...)              C8 and D5: an issue out of the pair starts only if it is
  issue_problems(...)              `now`, from a task of the pair, and shares no file. One of
                                   the pair is started only by whoever has its place
  task_here()                      the task of the pair that is in this worktree
  start_place(iid, branch)         the one that a `now` issue started here pauses
  pause_problems(...)              what does not let that issue take the place of the task
  pair_branches(iid)               the branches an issue of the pair goes beside
  release_problems(iid)            an issue of the pair is given up by the pair
  pr_waits(tid)                    D2: the PR of a task of the pair is due at its close

Nothing here writes in origin or in the project. What origin has decides (the copies of
this clone do not): if it cannot be read, that is a problem, never "there is no pair".
Without an `origin` remote there is no pair, and with no pair nothing is forbidden.

Every problem reads `parallel: <reason> → <action>`. This module imports none of the plan
rules, so that `_harness`, `_issue`, `_oracle` and `_contract` can import it.
"""

from __future__ import annotations

import hashlib
import os
import posixpath
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _parallel_registry as registry
from _parallel_registry import Line, Registry, RegistryError
from _status import say

MAIN = "refs/remotes/origin/main"
RE_FIRST_VERDICT = re.compile(rb"^\*\*Verdict:\*\*[ \t]*([A-Z_]+)[ \t]*$", re.MULTILINE)
PAIR = "python3 harness/_parallel_pair.py"
RELEASE = f"{PAIR} release"
# Any close may edit these: a real conflict is solved in `parallel-update`, not refused.
SHARED_DOCS = frozenset({"docs/architecture.md", "docs/conventions.md"})
CLAIMS = "refs/tags/claim/"


@dataclass(frozen=True)
class Refusal:
    reason: str
    action: str

    def __str__(self) -> str:
        return f"parallel: {self.reason} → {self.action}"


# ── the pair in origin ───────────────────────────────────────────────────────


def _has_origin() -> bool:
    res = registry._git("remote")
    if res.returncode != 0 and "not a git repository" not in res.stderr:
        raise RegistryError(f"cannot read the remotes: {res.stderr}", "fix it and run it again")
    return "origin" in res.stdout.split()


def live_pair() -> Registry | None:
    """The registered pair, None when origin says there is none (or there is no origin)."""
    found = registry.read() if _has_origin() else None
    return found.registry if found else None


def _texts(look: Callable[[], list[Refusal]]) -> list[str]:
    """What <look> says no to; whatever it cannot read is one more problem."""
    try:
        return [str(problem) for problem in look()]
    except RegistryError as exc:
        return [str(exc)]


# ── the lock of task-close ───────────────────────────────────────────────────


def _number(tid: str) -> tuple[int, ...]:
    return tuple(int(part) for part in tid.split("."))


def lower_task(tid: str, found: Registry) -> Line | None:
    """The other task of the pair when it has the lower number: it closes first."""
    mine = found.line(tid)
    if mine is None or mine.kind != "task":
        return None
    lower = (e for e in found.lines if e.kind == "task" and _number(e.id) < _number(tid))
    return next(lower, None)


def _git_bytes(*args: str) -> subprocess.CompletedProcess[bytes]:
    """The history as it is: no local replacement nor graft may add a parent to a commit."""
    real = {"LC_ALL": "C", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.devnull}
    env = {**os.environ, **real}
    return subprocess.run(["git", *args], capture_output=True, check=False, env=env)


def _unreadable(what: str, res: subprocess.CompletedProcess[bytes]) -> RegistryError:
    detail = res.stderr.decode("utf-8", "replace")
    return RegistryError(f"cannot read {what}: {detail}", "run git fetch origin and retry")


def _commit(name: str) -> str:
    """The commit <name> is here."""
    res = _git_bytes("rev-parse", "--verify", f"{name}^{{commit}}")
    if res.returncode != 0:
        raise _unreadable("origin/main", res)
    return res.stdout.decode().strip()


def _file_in(commit: str, rel: str) -> bytes:
    """The bytes of a regular file of the project in <commit>, b"" when it is not there or
    is anything else (the content of a symlink is the text of its target)."""
    listed = _git_bytes("ls-tree", commit, "--", rel)
    if listed.returncode != 0:
        raise _unreadable("origin/main", listed)
    mode, _, rest = listed.stdout.decode("utf-8", "replace").partition(" ")
    if mode not in ("100644", "100755"):
        return b""
    shown = _git_bytes("cat-file", *rest.split()[:2])
    if shown.returncode != 0:
        raise _unreadable(f"{rel} of origin/main", shown)
    return shown.stdout


def _close_of(tid: str) -> str:
    return f"progress/task_close_{tid}.md"


def receipt_of(tid: str) -> str:
    return f"progress/verdict_task_close_{tid}.md.sha256"


def _says_closed(verdict: bytes) -> bool:
    found = RE_FIRST_VERDICT.search(verdict)
    return found is not None and found.group(1) == b"TASK_CLOSE_APPROVED"


def approved_close(tid: str, verdict: bytes, receipt: bytes) -> bool:
    """TASK_CLOSE_APPROVED, and the receipt the gate wrote for exactly these bytes."""
    if not _says_closed(verdict):
        return False
    line = f"{hashlib.sha256(verdict).hexdigest()}  {_close_of(tid)}  task-close\n"
    return receipt == line.encode()


def _head_has(main: str) -> bool:
    """HEAD contains <main> itself: the same changes in other commits do not count."""
    res = _git_bytes("merge-base", "--is-ancestor", main, "HEAD")
    if res.returncode not in (0, 1):
        raise _unreadable("origin/main", res)
    return res.returncode == 0


def close_lock_problems(line: str, found: Registry, main: str = MAIN) -> list[Refusal]:
    """Why <line> of the pair <found> cannot close yet, from <main>: the origin/main that the
    caller has just fetched, better as the commit origin said (a fetch elsewhere may move
    the ref). It is read once. Raises RegistryError when it cannot be read."""
    lower = lower_task(line, found)
    if lower is None:
        return []
    main = _commit(main)
    verdict, receipt = (_file_in(main, rel(lower.id)) for rel in (_close_of, receipt_of))
    if not approved_close(lower.id, verdict, receipt):
        return [
            Refusal(
                f"task {lower.id} ({lower.owner}) is not TASK_CLOSE_APPROVED in origin/main "
                f"with a valid receipt, and it closes before {line}",
                "wait for the merge of its PR, then make parallel-update",
            )
        ]
    if not _head_has(main):
        return [
            Refusal(
                f"this branch does not have origin/main, where {lower.id} is closed",
                "make parallel-update (a cherry-pick is not enough)",
            )
        ]
    return []


def _fetch_main() -> str:
    """Bring origin/main here, and nothing else (no tags: a claim copied here could go back
    to origin after its release). Returns the commit that origin has."""
    refspec = f"+{registry.MAIN}:{MAIN}"
    res = registry._git("fetch", "--quiet", "--no-tags", "origin", refspec)
    if res.returncode != 0:
        raise RegistryError(
            f"cannot reach origin: {res.stderr}", "check the connection and run it again"
        )
    # Asked after the fetch: a merge meanwhile is a commit this clone does not have yet.
    listed = registry._remote_oid(registry.MAIN)
    if not listed:
        raise RegistryError("origin has no main branch", "push it and run it again")
    return listed


def task_close_problems(tid: str) -> list[str]:
    def look() -> list[Refusal]:
        found = live_pair()
        if found is None or lower_task(tid, found) is None:
            return []
        return close_lock_problems(tid, found, _fetch_main())

    return _texts(look)


# ── C8: a third line, and the gates of the whole plan ────────────────────────


def _third_line(line: str, found: Registry) -> Refusal:
    return Refusal(
        f"{line} would be a third line: the pair {found} is open",
        f"wait until both are merged and the pair is released ({RELEASE})",
    )


@dataclass(frozen=True)
class Kickoff:
    """What origin says of the kickoff of a task."""

    attempt: str  # its token: a live line, asked from its branch and its worktree; or ""
    problems: tuple[str, ...]


def _current_branch() -> str:
    res = registry._git("branch", "--show-current")
    if res.returncode != 0:
        raise RegistryError(f"cannot read the current branch: {res.stderr}", "fix it and retry")
    return res.stdout.strip()


def paused_problems(entry: Line) -> list[Refusal]:
    """A task goes through no gate while a `now` issue works in its place."""
    if entry.interrupt is None:
        return []
    iid = entry.interrupt.id
    return [
        Refusal(
            f"{entry.id} is paused by {iid} ({entry.owner})",
            f"merge {iid}, then ./harness/issue.sh resume; or give it back "
            f"(./harness/issue.sh release {iid.removeprefix('ISS-')}, or with work done "
            f"make parallel-release ABANDON={iid})",
        )
    ]


def member_problems(entry: Line) -> list[Refusal]:
    """Why this worktree is not the one that works on <entry> of the live pair."""
    tid, owner = entry.id, entry.owner
    join = f"{PAIR} join {tid}"
    if entry.state == "abandoned":
        return [Refusal(f"{tid} was abandoned", f"take it again, on a new branch: {join}")]
    if entry.state == "reserved":
        action = f"{owner} takes it first, from its worktree: {join}"
        return [Refusal(f"{tid} is reserved for {owner}", action)]
    if not registry.is_mine(entry):
        return [
            Refusal(
                f"{tid} is the line of {owner}, and this worktree does not have its token",
                f"run it in the worktree of {tid} ({entry.branch})",
            )
        ]
    if entry.state != "active":
        action = f"run the same register again, or {join}"
        return [Refusal(f"{tid} has not finished taking its place ({entry.state})", action)]
    current = _current_branch()
    if current != entry.branch and not entry.interrupt:
        return [
            Refusal(
                f"{tid} is registered on branch {entry.branch}, not {current or 'a detached HEAD'}",
                f"git switch {entry.branch}",
            )
        ]
    return paused_problems(entry)


def kickoff(tid: str) -> Kickoff:
    """Origin decides, never the ledger. With no pair, <tid> is one more of the queue."""
    entries: list[Line] = []

    def look() -> list[Refusal]:
        found = live_pair()
        if found is None:
            return []
        entry = found.line(tid)
        if entry is None:
            return [_third_line(tid, found)]
        entries.append(entry)
        return member_problems(entry)

    problems = tuple(_texts(look))
    return Kickoff(entries[0].token if entries and not problems else "", problems)


def gate_problems(gate: str) -> list[str]:
    def look() -> list[Refusal]:
        found = live_pair()
        if found is None:
            return []
        return [
            Refusal(
                f"{gate} changes what both lines stand on, and the pair {found} is open",
                f"wait until both are merged and the pair is released ({RELEASE})",
            )
        ]

    return _texts(look)


# ── C8 and D5: issues ────────────────────────────────────────────────────────


def _task_of_worktree(found: Registry) -> Line | None:
    """The active task of the pair whose token this worktree has."""
    mine = (e for e in found.lines if e.kind == "task" and e.state == "active")
    return next((entry for entry in mine if registry.is_mine(entry)), None)


def _pauses(found: Registry, branch: str) -> Line | None:
    """The task that a `now` issue started from this worktree, on <branch>, pauses."""
    entry = _task_of_worktree(found)
    return entry if entry and entry.branch == branch else None


def task_here() -> tuple[Line, str] | None:
    """The task of the live pair in this worktree and the branch of the other line, None when
    there is none. Raises RegistryError."""
    found = live_pair() if has_line_here() else None
    entry = _task_of_worktree(found) if found else None
    return (entry, _branch_beside(found, entry)) if found and entry else None


def _branch_beside(found: Registry, entry: Line) -> str:
    return next(line.branch for line in found.lines if line.id != entry.id)


def start_place(iid: str, branch: str) -> tuple[Line | None, frozenset[str]]:
    """Of one reading of origin: the task that issue <iid>, started here on <branch>, pauses,
    and the branches whose leaf in progress is not in its way. Raises RegistryError."""
    found = live_pair()
    if found is None:
        return None, frozenset()
    if found.line(iid):  # a line of the pair pauses nothing
        return None, frozenset(entry.branch for entry in found.lines)
    paused = _pauses(found, branch)
    return paused, frozenset({_branch_beside(found, paused)} if paused else ())


def pair_is_open() -> bool:
    """Origin says now that there is a pair. When it cannot be asked, nobody knows, and what
    this clone kept of an earlier one says nothing."""
    try:
        return live_pair() is not None
    except RegistryError:
        return False


def has_place(iid: str, token: str) -> bool:
    """The attempt <token> of the issue <iid> still has the place of a task."""
    found = live_pair()
    paused = found.paused_by(iid) if found else None
    entry = paused.interrupt if paused else None
    return bool(entry and entry.token == token and not entry.leaving)


def leaving_problems(found: Registry, name: str) -> list[Refusal]:
    """Nothing of the issue <name> is published while somebody gives it up."""
    paused = found.paused_by(name)
    if paused is None or paused.interrupt is None or not paused.interrupt.leaving:
        return []
    return [
        Refusal(
            f"{name} is being given up",
            f"make parallel-release ABANDON={name} ends it, or leaves it as it was if its "
            "branch or its PR is still there",
        )
    ]


def has_line_here() -> bool:
    """This worktree has the token of a task, of this pair or of an earlier one. No network."""
    folder = registry._git("rev-parse", "--git-path", "harness-parallel-0.0").stdout.strip()
    names = (path.name for path in Path(folder).parent.glob("harness-parallel-*.*"))
    return any(registry.RE_LINE.fullmatch(n.removeprefix("harness-parallel-")) for n in names)


def _claimed_lines() -> set[str]:
    """The lines with a claim in origin."""
    res = registry._git("ls-remote", "origin", f"{CLAIMS}*")
    if res.returncode != 0:
        raise RegistryError(
            f"cannot reach origin: {res.stderr}", "check the connection and run it again"
        )
    names = (row.partition("\t")[2].removeprefix(CLAIMS) for row in res.stdout.splitlines())
    lines = {name.removeprefix("task-") for name in names if not name.endswith("^{}")}
    return {line for line in lines if registry.RE_LINE.fullmatch(line)}


def pause_problems(found: Registry, entry: Line, iid: str) -> list[Refusal]:
    """Why issue <iid> cannot take the place of the task <entry>. With "", the ones of the
    registry alone, for an issue that has no place yet."""
    paused = [
        problem
        for line in found.lines
        if not (line.interrupt and line.interrupt.id == iid)
        for problem in paused_problems(line)
    ]
    if paused:
        return paused
    if found.pr and found.pr.id == entry.id:
        return [
            Refusal(
                f"{entry.id} has the PR of the pair, so there is no work to pause",
                "merge or close it first",
            )
        ]
    if not iid:
        return []
    main = _commit(MAIN)  # the lane has just fetched it
    if _says_closed(_file_in(main, _close_of(entry.id))):
        return [
            Refusal(
                f"{entry.id} is closed in origin/main, so there is no task to pause",
                f"wait until the pair is released ({RELEASE})",
            )
        ]
    known = {iid, *(member.id for member in found.members)}
    return [
        Refusal(
            f"{line} is claimed too, and there are two lines at most", "merge or release it first"
        )
        for line in sorted(_claimed_lines() - known)
    ]


def _own_line_problems(found: Registry, entry: Line, branch: str, me: str) -> list[Refusal]:
    """Why <me> cannot claim here the issue that is the line <entry> of the pair <found>."""
    taken = entry.state not in registry.HOSTLESS
    if taken and not registry.is_mine(entry):
        return [
            Refusal(
                f"{entry.id} is the line of {entry.owner}, and this worktree has not its token",
                f"run it in the worktree of {entry.id} ({entry.branch})",
            )
        ]
    if entry.state == "reserved" and entry.owner.casefold() != me.casefold():
        return [
            Refusal(
                f"{entry.id} is the line of {entry.owner}",
                f"{entry.owner} starts it, or pick another issue",
            )
        ]
    if any(line.branch == branch for line in found.lines if line.id != entry.id):
        return [
            Refusal(
                f"this is the worktree of the other line of the pair ({branch})",
                f"make parallel-join T={entry.id}, which gives {entry.id} its own",
            )
        ]
    return []


def start_problems(iid: str, priority: str, branch: str, me: str) -> list[str]:
    """Why <me> cannot claim issue <iid> from this worktree, which is on <branch>."""

    def look() -> list[Refusal]:
        found = live_pair()
        if found is None:
            return []
        entry = found.line(iid)
        if entry:
            return _own_line_problems(found, entry, branch, me)
        if priority != "now":
            return [_third_line(iid, found)]
        paused = _pauses(found, branch)
        if paused and paused.owner.casefold() != me.casefold():
            return [
                Refusal(
                    f"{paused.id} is of {paused.owner}, not of {me}",
                    f"log in gh as {paused.owner}: whoever has the task has the issue",
                )
            ]
        if paused:
            return pause_problems(found, paused, iid)
        return [
            Refusal(
                f"{iid} is `now`, and it has to pause a task of the open pair ({found})",
                "start it from the worktree of one of them, between two subtasks",
            )
        ]

    return _texts(look)


def pair_branches(iid: str) -> frozenset[str]:
    """The branches of the live pair that has issue <iid>, none when it is in no pair. Raises
    RegistryError when origin cannot be read."""
    found = live_pair()
    return frozenset(e.branch for e in found.lines) if found and found.line(iid) else frozenset()


def release_problems(iid: str) -> list[str]:
    """Why the lane cannot give issue <iid> back: somebody works on it as a line of the pair,
    which would go on without its claim."""

    def look() -> list[Refusal]:
        found = live_pair()
        entry = found.line(iid) if found else None
        if entry is None or entry.state in registry.HOSTLESS:
            return []
        return [
            Refusal(
                f"{iid} is a line of the open pair ({found})",
                f"give it up with the pair: make parallel-release ABANDON={iid}",
            )
        ]

    return _texts(look)


def plain_path(rel: str) -> str:
    """Comparable form of a path; "" is the whole project."""
    norm = posixpath.normpath(rel)
    return "" if norm == "." else norm


def overlap(one: str, other: str) -> bool:
    """The same path, or one inside the other (git gives a nested repository as `x/`)."""
    a, b = plain_path(one), plain_path(other)
    return a == b or not a or not b or a.startswith(f"{b}/") or b.startswith(f"{a}/")


def _link_hop(path: str, root: str) -> tuple[str, str] | None:
    """(the first symlink on <path>, the path it leads to), None when there is none."""
    parts = path.split("/")
    for i in range(1, len(parts) + 1):
        link = "/".join(parts[:i])
        if link != ".." and os.path.islink(link):
            target = os.path.join(os.path.dirname(link), os.readlink(link), *parts[i:])
            return link, os.path.relpath(os.path.abspath(target), root)
    return None


def _real_names(path: str, every_link: bool) -> set[str]:
    """<path> and what it is when symlinks lead to it. <every_link> adds the links on the
    way (retargeting one changes what is read); without it, only those it is itself."""
    root = os.path.realpath(os.curdir)
    names, current = {path}, plain_path(path)
    for _ in range(40):
        hop = _link_hop(current, root)
        if hop is None:
            real = os.path.relpath(os.path.realpath(path), root)  # a `..` after a link
            return names | {current or ".", real}
        if every_link or hop[0] == current:
            names.add(hop[0])
        current = hop[1]
    raise RegistryError(f"{path} goes through too many symlinks", "fix the link and retry")


def with_link_targets(paths: Iterable[str], every_link: bool = False) -> frozenset[str]:
    return frozenset(name for path in paths for name in _real_names(path, every_link))


def issue_problems(iid: str, priority: str, files: Iterable[str]) -> list[str]:
    """Why the breakdown of <iid> cannot be approved: it is no `now` issue, or its files (or
    what they are through a symlink) are in what a line of the pair has published."""

    def look() -> list[Refusal]:
        found = live_pair()
        if found is None or found.line(iid):
            return []
        if priority != "now":
            return [_third_line(iid, found)]
        own = (path for path in files if plain_path(path) not in SHARED_DOCS)
        declared = sorted(with_link_targets(own, every_link=True))
        shared = {
            entry.id: [path for path in declared if any(overlap(path, o) for o in entry.files)]
            for entry in found.lines
        }
        return [
            Refusal(
                f"{iid} and {line} both touch {', '.join(paths)}",
                f"re-plan {iid} without them, or wait for the merge of {line}",
            )
            for line, paths in shared.items()
            if paths
        ]

    return _texts(look)


# ── D2: the PR waits for the task-close ──────────────────────────────────────


def pr_waits(tid: str) -> str:
    """The pair that makes the PR of task <tid> wait for its task-close, "" when nothing
    does. Raises RegistryError when origin cannot be read."""
    found = live_pair()
    return str(found) if found and found.line(tid) else ""


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "gate":
        print("usage: _parallel_lock.py gate <gate>", file=sys.stderr)
        return 2
    problems = gate_problems(argv[1])
    for problem in problems:
        say("FAIL", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
