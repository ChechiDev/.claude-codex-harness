#!/usr/bin/env python3
"""Register, join and release the pair of parallel lines (docs: parallel design, §1, §3).

Usage: python3 _parallel_pair.py register <running> <new> [--for <login>]
       python3 _parallel_pair.py join <line>
       python3 _parallel_pair.py release [--abandon <line>]
       python3 _parallel_pair.py reserve <line or subtask>
       python3 _parallel_pair.py skipped <N.M>
  register  from the worktree of <running>, on its branch: check the pair, reserve both
            places in origin and commit the ledger. <new> stays reserved until its join
  join      from the worktree of <line>, on its branch: take the reserved place, or do an
            abandoned line again
  release   from anywhere: delete the registry once every line is closed in origin/main or
            abandoned. --abandon gives up one line, whose branch, worktree and PR a person
            has already deleted, and deletes its claim (an issue goes back to the queue).
            A `now` issue that pauses a task is given up in the same way, from any clone and
            with the worktree of the task in its place: then the task goes on
            While another line is open the pair stays registered: the higher task still
            waits for the lower one, abandoned or not
  reserve   at every gate that can widen what a line touches, before Codex (task, issue,
            plan, doc, close and task-close; the PR does the same in `_parallel_publish`):
            the clash rules C4-C7 on its effective footprint, which goes to origin in that
            same write. A clash writes nothing. The other line reads it only from there.
            An issue that pauses a task is crossed with both lines, as they published theirs
  skipped   what the task gate asks Codex of the tasks the pair jumps over: they have no
            specs yet, so no rule can see that <N.M> needs one. Only that text on stdout

Whoever takes a place writes first and looks afterwards: its entry is born `provisional`,
the live lines of origin are listed again, and if there are more than two it is taken
back. Only then is the ledger committed and the entry `active`. Every command can be run
again after a crash or a lost answer: it goes on from what origin has.

`reserve` and `skipped` say nothing and exit 0 without an `origin` remote, without a pair
and for a line outside it. A worktree that has no token of the line was never that line, so
there an origin that does not answer stops nobody.

Every refusal is one line: `[FAIL] parallel: <reason> → <action>`.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import _harness
import _issue
import _parallel
import _parallel_ledger
import _parallel_lock
import _parallel_registry as registry
import _parallel_task
from _parallel import LineData, Pair, Refusal, Refused
from _parallel_registry import Line, Registry, RegistryError
from _status import say

TAKEN = ("provisional", "active")  # somebody's clone has its token and may work on it
NO_PAIR = "no pair is registered in origin"


def _require_project() -> None:
    if not _harness.FEATURES_FILE.is_file():  # the proofs are read from the same place
        raise Refused(
            Refusal(f"{_harness.FEATURES_FILE} is not here", "run it in the project root")
        )
    if not _parallel._has_origin():
        raise Refused(
            Refusal("no origin remote, so there is no pair", "add it (git remote add origin)")
        )


def _fetch() -> None:
    """Without the tags: a claim copied here could go back to origin after its release."""
    res = registry._git("fetch", "--quiet", "--no-tags", "origin")
    if res.returncode != 0:
        raise RegistryError(
            f"cannot reach origin: {res.stderr}", "check the connection and run it again"
        )


def _refresh_main() -> _parallel.Origin:
    """The proofs are read from the origin/main of this clone: bring it up to origin.
    Returns the refs of origin, without the PRs: most commands do not need GitHub."""
    _fetch()
    origin = _parallel.Origin(_parallel._origin_refs(), ())
    _parallel._require_fresh_main(origin)
    return origin


def _other(found: Registry, line: str) -> Line:
    first, second = found.lines
    return second if first.id == line else first


def _entry(found: Registry, line: str) -> Line:
    entry = found.line(line)
    if entry is None:
        raise RegistryError(f"{line} is not in the pair ({found})", "name one of its lines")
    return entry


def _member(found: Registry, name: str) -> Line:
    """The entry of a line, or the one of the issue that pauses one."""
    return found.member(name) or _entry(found, name)


def _as_pair(found: Registry) -> Pair:
    first, second = found.lines
    return Pair(first.id, second.id)


def _branches() -> _parallel.Branches:
    return _parallel.Branches(_config.load(Path.cwd()))


# ── write, then look, then go active ─────────────────────────────────────────


def _unconfirmed(found: Registry, line: str) -> bool:
    """<line> is provisional and nobody is in the other place: no work hangs on the pair."""
    return _entry(found, line).state == "provisional" and (
        _other(found, line).state in registry.HOSTLESS
    )


def _given_back(line: str, state: str) -> registry.Change:
    """Undo a place that was just taken: the whole pair when nobody else is in it, or the
    entry back in the <state> it had."""

    def change(found: Registry) -> Registry | None:
        entry = _entry(found, line)
        if entry.state in registry.HOSTLESS:
            return found  # already given back
        if entry.state == "active":
            raise RegistryError(f"{line} is active now", "look at the pair again")
        if _unconfirmed(found, line):
            return None
        return found.with_line(_emptied(entry, state))

    return change


def _emptied(entry: Line, state: str) -> Line:
    nothing: tuple[str, ...] = ()
    empty = replace(entry, files=nothing, context=nothing, depends=nothing, interrupt=None)
    return replace(empty, state=state, host=None)


def _with_data(entry: Line, data: _parallel.LineData) -> Line:
    return replace(
        entry,
        files=tuple(data.footprint),
        context=tuple(data.context),
        depends=tuple(data.depends),
    )


def _activated(data: _parallel.LineData) -> registry.Change:
    line = data.line

    def change(found: Registry) -> Registry:
        entry = _entry(found, line)
        if entry.state not in TAKEN:
            raise RegistryError(f"{line} is {entry.state} now", "look at the pair again")
        return found.with_line(replace(_with_data(entry, data), state="active"))

    return change


def _issue_problems(
    line: str, origin: _parallel.Origin, running: bool, who: str = ""
) -> list[Refusal]:
    """C3: a claimed issue is of the clone that has its claim, a <running> one is claimed,
    and any other one can still be started by <who> (by default, whoever runs this)."""
    if not _harness.RE_ISSUE_ID.match(line):
        return []
    n = int(line.removeprefix("ISS-"))
    if running or line in origin.claimed_lines():
        return _parallel._check_running_issue(n, origin)
    return _parallel._check_new_issue(n, origin, who or _issue._me())


def _shared_host() -> str:
    """This machine if two lines cannot be on it (C9), "" when its tests are isolated."""
    isolated = _config.load(Path.cwd()).parallel_tests == "isolated"
    return "" if isolated else registry.host_id()


def _services_problems(other: Line, shared_host: str) -> list[Refusal]:
    return [_parallel.SHARED_SERVICES] if shared_host and other.host == shared_host else []


def _in_the_way(found: Registry, line: str, over: str) -> list[Refusal]:
    """What the place of <line> cannot live with, as everything is now that it is written:
    a third line, somebody who started the reserved line by another way meanwhile, and the
    rules that were right when an earlier run took the place, <over> an entry of that
    state ("": it registered the pair, so the line was running before)."""
    origin, branches, other = _parallel.read_origin(), _branches(), _other(found, line)
    problems = _parallel.check_slots(_as_pair(found), origin, branches)
    problems += _issue_problems(line, origin, running=not over)
    problems += _parallel_task.foreign_claim(line, origin)
    problems += _services_problems(other, _shared_host())
    live = _parallel.live_lines(origin, branches)
    if "open PR" in live.get(line, []):
        problems.append(Refusal(f"{line} already has an open PR", "merge or close it first"))
    proofs = [proof for proof in live.get(other.id, []) if proof != "pair"]
    if other.state == "reserved" and proofs:
        problems.append(
            Refusal(
                f"somebody else has started {other.id} ({', '.join(proofs)})",
                "pick another line, or wait for its release",
            )
        )
    elif other.state == "reserved" and not over:
        problems += _issue_problems(other.id, origin, running=False, who=other.owner)
    return problems


def _give_back(line: str, state: str, problems: list[Refusal]) -> None:
    """Always raises: <problems>, and why the place could not be given back, if so."""
    try:
        registry.update(line, "give back", _given_back(line, state))
    except RegistryError as exc:
        again = Refusal(
            f"the place of {line} could not be given back: {exc.reason}",
            "run the same command again",
        )
        raise Refused(*problems, again) from exc
    raise Refused(*problems)


def _confirm(found: Registry, line: str) -> str:
    """The place of <line> is ours in origin: finish taking it, maybe after a crash.
    Returns what to say."""
    entry = _entry(found, line)
    current = _parallel._git_out("branch", "--show-current").strip()
    if current != entry.branch:
        raise Refused(
            Refusal(f"{line} is registered on branch {entry.branch}, not {current}", "switch to it")
        )
    data = None
    if entry.state == "provisional":
        over = registry.taken_over(line)
        data = _parallel.published_data(line)  # an earlier run may have read older specs
        problems = [*_parallel.migrates_problems(data), *_in_the_way(found, line, over)]
        if problems:
            _give_back(line, over or "reserved", problems)
    skipped = tuple(_parallel._skipped(_as_pair(found)))
    _parallel_ledger.commit(
        _parallel_ledger.Record(line, _other(found, line).id, entry.branch, entry.token, skipped)
    )
    if data:
        registry.update(line, "activate", _activated(data))
    note = f"skipped: {', '.join(skipped)}; " if skipped else ""
    return f"({found}; {note}ledger committed in {entry.branch})"


# ── register ─────────────────────────────────────────────────────────────────


def _branch_of_new(line: str) -> str:
    """The branch the new line will have. Its join publishes the one it really has."""
    if not _harness.RE_ISSUE_ID.match(line):
        return _harness.task_branch(line, _config.load(Path.cwd()))
    issue = _issue._view(int(line.removeprefix("ISS-")))
    return _issue._names(issue, _issue.issue_type(issue["labels"]))[0]


def _phase(pair: Pair) -> str:
    tasks = [task for line in pair.lines if (task := _harness._task(line))]
    return str(tasks[0]["phase"])


def _kind(line: str) -> str:
    return "issue" if _harness.RE_ISSUE_ID.match(line) else "task"


def _first_entry(data: _parallel.LineData, owner: str) -> Line:
    """The entry of the line of this worktree, with no token yet."""
    entry = Line(
        kind=_kind(data.line),
        id=data.line,
        branch=_parallel._git_out("branch", "--show-current").strip(),
        owner=owner,
        host=registry.host_id(),
        token="",
        state="provisional",
    )
    return _with_data(entry, data)


def _create(pair: Pair) -> Registry:
    _fetch()
    problems = _parallel.problems_of(pair)
    if problems:
        raise Refused(*problems)
    data = _parallel.published_data(pair.running)  # only from its own branch (D8)
    problems = _parallel.migrates_problems(data)
    if problems:
        raise Refused(*problems)
    me = _issue._me()
    mine = _first_entry(data, me)
    other = Line(
        kind=_kind(pair.new),
        id=pair.new,
        branch=_branch_of_new(pair.new),
        owner=pair.owner or me,
        host=None,
        token=str(uuid.uuid4()),  # nobody has it: the join changes it for its own
        state="reserved",
    )
    base = _parallel._commit_id(f"refs/remotes/{_issue.BASE}")
    mine = replace(mine, token=registry.begin(pair.running))
    made = registry.create(pair.running, Registry(_phase(pair), base, (mine, other)))
    return made.registry


def register(pair: Pair) -> int:
    _require_project()
    before = registry.read()
    found = before.registry if before else None
    entry = found.line(pair.running) if found else None
    if found is None or set(_as_pair(found).lines) != set(pair.lines) or entry is None:
        found = _create(pair)
    elif not (registry.is_mine(entry) and entry.state in TAKEN):
        raise Refused(
            Refusal(
                f"the pair is already registered in origin ({found})",
                f"run it in the worktree that has {pair.running}, or release the pair",
            )
        )
    say("OK", f"parallel: {pair.new} goes with {pair.running} {_confirm(found, pair.running)}")
    return 0


# ── join ─────────────────────────────────────────────────────────────────────


def _join_problems(found: Registry, line: str, me: str, shared_host: str) -> list[Refusal]:
    """Why <me> cannot take the place of <line> as the registry is now."""
    entry, other = _entry(found, line), _other(found, line)
    problems = []
    if entry.state in TAKEN:
        problems.append(
            Refusal(
                f"{line} is already taken by {entry.owner} ({entry.state})",
                "work in the clone that has it, or give it up: "
                f"make parallel-release ABANDON={line}",
            )
        )
    elif entry.state == "reserved" and entry.owner.casefold() != me.casefold():
        problems.append(Refusal(f"{line} is reserved for {entry.owner}", f"{entry.owner} joins it"))
    if other.state == "provisional":
        problems.append(
            Refusal(
                f"{other.owner} has not finished taking {other.id}",
                f"{other.owner} runs the same command again in its worktree",
            )
        )
    return problems + _services_problems(other, shared_host)


def _take(found: Registry, line: str) -> Registry:
    """Put this clone in the place of <line>, provisionally."""
    origin = _refresh_main()
    me, shared_host = _issue._me(), _shared_host()
    problems = _join_problems(found, line, me, shared_host)
    if _parallel.closed_in_main(line):
        problems.append(Refusal(f"{line} is closed in origin/main", "there is nothing left to do"))
    problems += _issue_problems(line, origin, running=False)
    if problems:
        raise Refused(*problems)
    data = _parallel.published_data(line)  # only from its own branch
    problems = _parallel.migrates_problems(data)
    if problems:
        raise Refused(*problems)
    mine = replace(_first_entry(data, me), token=registry.begin(line))

    def change(current: Registry) -> Registry:
        entry = _entry(current, line)
        if entry.token == mine.token and entry.state in TAKEN:
            return current  # an earlier push of this join did land
        problems = _join_problems(current, line, me, shared_host)
        if problems:
            raise Refused(*problems)
        return current.with_line(mine)

    made = registry.update(line, "join", change, seen=_entry(found, line).token)
    if made is None:
        raise RegistryError(NO_PAIR, "run it again")
    return made.registry


def join(line: str, resumes: bool = False) -> int:
    """With <resumes>, only go on with the attempt this clone has: never take a place."""
    _require_project()
    before = registry.read()
    if before is None:
        raise RegistryError(NO_PAIR, "whoever runs the other line registers the pair first")
    found = before.registry
    entry = _entry(found, line)
    if not (entry.state in TAKEN and registry.is_mine(entry)):
        if resumes:  # given up meanwhile: what this clone has is of the old attempt
            raise RegistryError(f"{line} is not yours any more", "look at the pair again")
        found = _take(found, line)
    say("OK", f"parallel: {line} is yours {_confirm(found, line)}")
    return 0


# ── reserve: the footprint of a line, at each of its gates ───────────────────


def _holds(entry: Line) -> LineData:
    """What <entry> keeps from the other line, as it published it. A line that is over holds
    nothing any more: what it did is in origin/main."""
    nothing: frozenset[str] = frozenset()
    if entry.state == "abandoned" or _parallel.closed_in_main(entry.id):
        return LineData("", nothing, nothing, nothing, nothing)
    files, context, depends = map(frozenset, (entry.files, entry.context, entry.depends))
    return LineData(entry.id, files, context, depends, migrates=nothing)


def clashes(data: LineData, found: Registry) -> list[Refusal]:
    """C4-C7 of <data>, the line of this worktree, with whoever else holds files in <found>:
    the other line and, if a `now` issue pauses a task, that issue and that task. The caller
    has just refreshed origin/main."""
    problems: list[Refusal] = []
    for other in found.members:
        if other.id != data.line:
            theirs = _holds(other)
            sealed = _parallel.sealed_among(data.footprint | theirs.footprint)
            facts = _parallel.plan_facts(data.line, other.id, sealed)
            problems += _parallel.clash_problems(data, theirs, facts)
    return list(dict.fromkeys(problems))  # what <data> does wrong alone is said once


def _never_in_a_pair(line: str) -> bool:
    """No token of <line> here, and no registry in origin that says anything else."""
    if registry._load(line).token:
        return False
    try:
        return not registry._remote_oid()
    except RegistryError:  # not readable, and nothing here says that there is a pair
        return True


def _pair_with(line: str) -> Registry | None:
    """The live pair where <line> works, None when there is none."""
    if not _parallel_lock._has_origin() or _never_in_a_pair(line):
        return None
    found = registry.read()
    if found is None:
        return None
    require_not_given_up(found.registry, line)
    return found.registry if found.registry.member(line) else None


def require_not_given_up(found: Registry, line: str) -> None:
    """An issue that had a place in the pair, and has it no more, is a third line."""
    if _kind(line) == "issue" and not found.member(line) and registry._load(line).token:
        raise Refused(
            Refusal(
                f"{line} was given up and has no place in the pair ({found})",
                f"start it again (make issue-start N={line.removeprefix('ISS-')}) from the "
                "branch of the task, once its old branch is gone",
            )
        )


def _require_member(found: Registry, line: str) -> Line:
    entry = _member(found, line)
    problems = _parallel_lock.member_problems(entry)
    problems = problems or _parallel_lock.leaving_problems(found, line)
    if problems:
        raise Refused(*problems)
    return entry


def _reserved(line: str) -> registry.Change:
    """Everything is looked at again on each attempt: the other line may have written, or
    may have been merged, since the last one."""

    def change(found: Registry) -> Registry:
        entry = _require_member(found, line)
        _refresh_main()
        data = _parallel.published_data(line)
        problems = clashes(data, found)
        if problems:
            raise Refused(*problems)
        return found.with_line(_with_data(entry, data))

    return change


def reserve(line: str) -> int:
    found = _pair_with(line)
    if found is None:
        return 0
    _require_member(found, line)
    made = registry.update(found.place_of(line), "reserve", _reserved(line))
    held = len(_member(made.registry, line).files) if made else 0
    say("OK", f"parallel: {line} clashes with nothing, and origin has its {held} paths")
    return 0


def skipped(tid: str) -> str:
    """The question about the skipped tasks for the prompt of the task gate, "" with none."""
    found = _pair_with(tid)
    if found is None:
        return ""
    tasks = _parallel.skipped_tasks(_as_pair(found))
    if not tasks:
        return ""
    goals = "\n".join(f"  - {t['id']} {t['title']}: {t['goal'] or '(no goal)'}" for t in tasks)
    return f"""Skipped tasks: {tid} is a line of a parallel pair ({found}), which jumps over these
tasks of its phase. They are not done, and with no specs no check can see that {tid} needs one:
{goals}
Read each goal against every spec of {tid} and confirm that {tid} does not need it. Your
verdict adds a `## Skipped tasks` section, one line per task: `<N.M>: not needed (why)` or
`<N.M>: needed (what for)`. Any needed one means CHANGES_REQUESTED."""


# ── release ──────────────────────────────────────────────────────────────────


def _open_lines(found: Registry) -> list[Line]:
    """The lines that still hold the pair: neither abandoned nor closed in origin/main."""
    return [
        line
        for line in found.lines
        if line.state != "abandoned" and not _parallel.closed_in_main(line.id)
    ]


def _claimed_by(line: str) -> str:
    """The login in the claim that issue <line> has in origin, "" when it has none."""
    return _claim_seen(line).split(" ", 1)[0] if _kind(line) == "issue" else ""


def _not_joined(line: str, holder: str) -> Refusal:
    return Refusal(
        f"{holder} has the claim of {line} and has not joined it",
        f"{holder} finishes (make parallel-join T={line}), or gives it up: "
        f"make parallel-release ABANDON={line}",
    )


def _being_redone(found: Registry) -> list[Refusal]:
    """Abandoned issues that somebody has claimed again: with the pair gone, the claim of a
    join that died could neither go on nor be given up."""
    return [
        _not_joined(line.id, holder)
        for line in found.lines
        if line.state == "abandoned"
        and not _parallel.closed_in_main(line.id)
        and (holder := _claimed_by(line.id))
    ]


def _paused(found: Registry) -> list[Refusal]:
    return [problem for line in found.lines for problem in _parallel_lock.paused_problems(line)]


def _update_or_gone(line: Line, step: str, change: registry.Change) -> Registry | None:
    """The update of the entry that was seen, None when there is no registry any more:
    whoever deleted it meanwhile did it by the same rules."""
    try:
        made = registry.update(line.id, step, change, seen=line.token)
    except RegistryError:
        if registry.read() is not None:
            raise
        return None
    return made.registry if made else None


def release() -> int:
    _require_project()
    _refresh_main()
    before = registry.read()
    if before is None:
        say("OK", f"parallel: {NO_PAIR}, so there is nothing to release")
        return 0
    found = before.registry
    seen = next((line for line in found.lines if registry.is_mine(line)), found.lines[0])

    def change(current: Registry) -> None:
        waiting = [
            Refusal(
                f"{line.id} ({line.owner}) is not closed in origin/main",
                f"merge it, or give it up: make parallel-release ABANDON={line.id}",
            )
            for line in _open_lines(current)
        ] or _being_redone(current)
        waiting = _paused(current) or waiting
        if waiting:
            raise Refused(*waiting)

    _update_or_gone(seen, "release", change)
    say("OK", f"parallel: the pair is released ({found})")
    return 0


# ── release --abandon ────────────────────────────────────────────────────────


def _git_common() -> Path:
    return Path(_parallel._git_out("rev-parse", "--git-common-dir").rstrip("\n"))


def _linked_with(name: str) -> list[tuple[Path, Path]]:
    """Linked worktrees of this clone with the file <name> in their git dir, and that file.
    Git also remembers worktrees that were deleted by hand: those do not count."""
    found = []
    for path in _git_common().glob(f"worktrees/*/{name}"):
        dot_git = path.parent / (path.parent / "gitdir").read_text("utf-8").rstrip("\n")
        if dot_git.exists():
            found.append((dot_git.parent, path))
    return found


def _worktrees_of(entry: Line) -> list[str]:
    """Linked worktrees of this clone that have the token of <entry>. Their branch may be
    gone, so the branch does not show them."""
    return [
        str(worktree)
        for worktree, intent in _linked_with(f"harness-parallel-{entry.id}")
        if entry.token in intent.read_text("utf-8")
    ]


def _can_go_on(entry: Line, claim: str) -> bool:
    """The issue <entry> can go on, or be released, without the pair: the file of its <claim>
    is in a worktree of this clone. Raises Refused when it is of another machine: with no
    pair, a claim whose worktree is gone there could not be given back."""
    if not claim:
        return True
    if entry.host != registry.host_id():
        raise Refused(
            Refusal(
                f"{entry.id} has a claim of {entry.owner}, made on another machine",
                f"{entry.owner} gives it up there: make parallel-release ABANDON={entry.id}",
            )
        )
    name = f"harness-claim-{entry.id}"
    files = [_git_common() / name, *(path for _, path in _linked_with(name))]
    return any(path.is_file() and claim in path.read_text("utf-8") for path in files)


def _left_behind(entry: Line, pausing: bool = False) -> list[Refusal]:
    """What a person has to delete before the line can be given up. An issue that is
    <pausing> a task has no worktree of its own."""
    origin, branches = _parallel.read_origin(), _branches()
    local = _parallel._git_out("for-each-ref", "refs/heads", "--format=%(refname:short)").split()

    def of_line(names: list[str]) -> list[str]:
        return [n for n in names if n == entry.branch or branches.of_task(entry.id, [n])]

    problems = [
        Refusal(f"worktree {path} is still here", f"git worktree remove {path}")
        for path in ([] if pausing else _worktrees_of(entry))
    ]
    problems += [
        Refusal(f"branch {name} is still here", f"git branch -D {name}") for name in of_line(local)
    ]
    problems += [
        Refusal(f"branch {name} is still in origin", f"git push origin --delete {name}")
        for name in of_line(origin.branches())
    ]
    problems += [
        Refusal(f"{entry.id} has an open PR ({name})", "close it")
        for name in of_line(list(origin.pr_heads))
    ]
    if _parallel.closed_in_main(entry.id):
        problems.append(Refusal(f"{entry.id} is closed in origin/main", "use release alone"))
    return problems


def _abandoned(seen: Line) -> Callable[[Registry], Registry | None]:
    def change(found: Registry) -> Registry | None:
        entry = _entry(found, seen.id)
        if entry.state not in (seen.state, "abandoned"):
            raise RegistryError(f"{seen.id} is {entry.state} now", "look at the pair again")
        if entry.interrupt:
            raise Refused(*_parallel_lock.paused_problems(entry))
        if _unconfirmed(found, seen.id):
            return None
        after = found.with_line(_emptied(entry, "abandoned"))
        if after.pr and after.pr.id == seen.id:
            after = replace(after, pr=None)
        if _open_lines(after):
            return after
        redone = _being_redone(found)
        if redone:
            raise Refused(*redone)
        return None

    return change


def _claim_seen(line: str) -> str:
    """The claim of <line> in origin, whoever made it: the id of its tag for a task, its
    token for an issue. "" when there is none."""
    if _kind(line) == "task":
        return _parallel_task.claimed(line)
    return _issue._remote_token(int(line.removeprefix("ISS-"))) or ""


def _claim_holder(entry: Line, claim: str) -> str:
    """Whose attempt left something out of the registry, "" when there is nothing to undo. The
    claim of an issue comes before its place: a start or a join that failed there left it
    while the line is still reserved or abandoned, and only whoever made it knows that nobody
    works on it: anybody else is refused."""
    if entry.state in TAKEN:
        return entry.owner if claim or entry.kind == "issue" else ""
    holder = claim.split(" ", 1)[0] if entry.kind == "issue" else ""
    if holder and holder.casefold() != _issue._me().casefold():
        raise Refused(_not_joined(entry.id, holder))
    return holder


def _give_claim_up(entry: Line, holder: str, claim: str) -> None:
    """An issue also goes back to the queue, even if its PR took the claim away already."""
    if entry.kind == "task":
        _parallel_task.give_up(entry.id, claim)
    else:
        _issue.give_up(int(entry.id.removeprefix("ISS-")), holder, claim)


def _forget_attempt(entry: Line) -> None:
    """What this worktree keeps of the issue <entry>, if it is this very attempt."""
    if registry.is_mine(entry):
        registry.forget(entry.id)
    n = int(entry.id.removeprefix("ISS-"))
    claim = _issue._load_claim(n)
    if claim and str(claim.get("token", "")).endswith(entry.token):
        _issue._claim_file(n).unlink(missing_ok=True)


def _leaving(entry: Line, leaving: bool) -> registry.Change:
    """Mark that the attempt <entry> of an issue is being given up, or take the mark away."""

    def change(found: Registry) -> Registry:
        paused = found.paused_by(entry.id)
        if paused is None or paused.interrupt is None:
            return found  # its own clone gave it back
        if paused.interrupt.token != entry.token:
            raise RegistryError(f"{entry.id} was started again", "look at the pair again")
        return found.with_line(
            replace(paused, interrupt=replace(paused.interrupt, leaving=leaving))
        )

    return change


def _without(entry: Line) -> registry.Change:
    """The task has its place again. Only if the mark is there: without it the issue goes on."""

    def change(found: Registry) -> Registry:
        paused = found.paused_by(entry.id)
        if paused is None or paused.interrupt is None:
            return found
        if paused.interrupt.token != entry.token or not paused.interrupt.leaving:
            raise RegistryError(f"{entry.id} goes on", "look at the pair again")
        after = found.with_line(replace(paused, interrupt=None))
        return replace(after, pr=None) if after.pr and after.pr.id == entry.id else after

    return change


def _give_up_interrupt(found: Registry, paused: Line) -> int:
    """The `now` issue that pauses <paused> is over, or nobody goes on with it. It works in
    the worktree of the task, which stays: only its branches and its PR have to be gone.

    The mark goes first. Its own clone looks at the registry after each thing it writes and
    before its PR: what it wrote before the mark is seen here, and after it, it stops."""
    assert paused.interrupt
    entry = _member(found, paused.interrupt.id)
    registry.update(paused.id, "leave", _leaving(entry, True), seen=paused.token)
    merged = _parallel.closed_in_main(entry.id)
    problems = [] if merged else _left_behind(entry, pausing=True)
    if problems:
        registry.update(paused.id, "stay", _leaving(entry, False), seen=paused.token)
        raise Refused(*problems)
    claim = _claim_seen(entry.id)
    own = claim if claim.endswith(entry.token) else ""  # only the claim of this attempt
    if not merged:
        _give_claim_up(entry, entry.owner, own)
    elif own:
        _issue._delete_own_claim(int(entry.id.removeprefix("ISS-")), own)
    registry.update(paused.id, "give up", _without(entry), seen=paused.token)
    _forget_attempt(entry)
    say(
        "OK",
        f"parallel: {entry.id} is given up, and {paused.id} ({paused.owner}) goes on in "
        f"{paused.branch}: git switch it, and make parallel-update",
    )
    return 0


def abandon(line: str) -> int:
    _require_project()
    _refresh_main()
    # Before the registry: a claim seen here is not of an attempt newer than its entry.
    claim = _claim_seen(line)
    before = registry.read()
    if before is None:
        say("OK", f"parallel: {NO_PAIR}, so there is nothing to abandon")
        return 0
    found = before.registry
    waiting = found.paused_by(line)
    if waiting:
        return _give_up_interrupt(found, waiting)
    if _kind(line) == "issue" and not claim and found.line(line) is None:
        say("OK", f"parallel: {line} has no claim and no place in the pair ({found})")
        return 0
    entry = _entry(found, line)
    if entry.interrupt:
        raise Refused(
            Refusal(
                f"{line} is paused by {entry.interrupt.id}",
                f"give that up first: make parallel-release ABANDON={entry.interrupt.id}",
            )
        )
    if registry.forget_old(entry, "abandon", "abandoned"):
        raise Refused(
            Refusal(
                f"an earlier --abandon of {line} was about another attempt: {entry.owner} "
                f"has it now ({entry.state})",
                "leave it, or run it again to give up this one",
            )
        )
    # Only the pair ends, and the line continues alone: an issue, if there is where.
    goes_on = _unconfirmed(found, line) and (entry.kind == "task" or _can_go_on(entry, claim))
    problems = [] if goes_on else _left_behind(entry)
    if problems:
        raise Refused(*problems)
    holder = "" if goes_on else _claim_holder(entry, claim)
    if holder:
        # First, while the pair still shows the line: a crash here leaves nothing behind.
        registry.intend(entry, "abandon")
        _give_claim_up(entry, holder, claim)
    after = _update_or_gone(entry, "abandon", _abandoned(entry))
    if after is None:
        say("OK", f"parallel: {line} is abandoned and the pair is released ({found})")
        return 0
    say("OK", f"parallel: {line} is abandoned{_elsewhere(entry)}")
    for other in _open_lines(after):
        say(
            "OK",
            f"parallel: {other.id} ({other.owner}) is still open, so the pair stays in origin; "
            f"to do {line} again: join {line}, on a new branch from {_issue.BASE}",
        )
    return 0


def _elsewhere(entry: Line) -> str:
    if entry.host in (None, registry.host_id()):
        return ""
    return f"; it was on another machine ({entry.owner}): its worktree there is not checked"


# ── command line ─────────────────────────────────────────────────────────────

_LINE = r"(?:\d+\.\d+|ISS-\d+)"
RE_REGISTER = re.compile(rf"register ({_LINE}) ({_LINE})(?: --for (\S+))?")
RE_JOIN = re.compile(rf"join ({_LINE})")
RE_RELEASE = re.compile(rf"release(?: --abandon ({_LINE}))?")
RE_RESERVE = re.compile(rf"reserve ({_LINE})(?:\.\d+)?")  # a line, or one of its subtasks
RE_SKIPPED = re.compile(r"skipped (\d+\.\d+)")


def _answer_skipped(tid: str) -> int:
    """The text goes in a prompt: anything else is said on stderr."""
    answer = ""

    def command() -> int:
        nonlocal answer
        answer = skipped(tid)
        return 0

    with contextlib.redirect_stdout(sys.stderr):
        rc = _parallel.refusing(command)
    if answer:
        print(answer)
    return rc


def _command(argv: list[str]) -> Callable[[], int] | None:
    text = " ".join(argv)
    if found := RE_REGISTER.fullmatch(text):
        pair = Pair(found[1], found[2], found[3] or "")
        return lambda: register(pair)
    if found := RE_JOIN.fullmatch(text):
        line = found[1]
        return lambda: join(line)
    if found := RE_RELEASE.fullmatch(text):
        given_up = found[1]
        return (lambda: abandon(given_up)) if given_up else release
    if found := RE_RESERVE.fullmatch(text):
        held = found[1]
        return lambda: reserve(held)
    return None


def main(argv: list[str]) -> int:
    if found := RE_SKIPPED.fullmatch(" ".join(argv)):
        return _answer_skipped(found[1])
    command = _command(argv)
    if command is None:
        print(
            "usage: _parallel_pair.py register <N.M|ISS-n> <N.M|ISS-n> [--for LOGIN]\n"
            "       _parallel_pair.py join <N.M|ISS-n>\n"
            "       _parallel_pair.py release [--abandon <N.M|ISS-n>]\n"
            "       _parallel_pair.py reserve <N.M|ISS-n|N.M.K|ISS-n.k>\n"
            "       _parallel_pair.py skipped <N.M>",
            file=sys.stderr,
        )
        return 2
    return _parallel.refusing(command)


if __name__ == "__main__":
    # Every git below, also those of the other modules: the history that other clones see.
    os.environ.update(GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE=os.devnull)
    raise SystemExit(main(sys.argv[1:]))
