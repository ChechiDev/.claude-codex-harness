#!/usr/bin/env python3
"""Two lines in one repository (docs: parallel design). Read-only: it writes nothing in
origin, no branch and no project file.

Usage: python3 _parallel.py check <running> <new> [--for <login>]
  <running>, <new>  a task (1.3) or an issue (ISS-14); run it from the running line's clone
  --for <login>     someone else takes the new line: the shared-services rule waits for
                    their join, when their machine is known

Checks: the two slots of the repository (C1), the shape of the pair (C2), the issues
lane (C3) and shared services (C9). Every refusal is one [FAIL] line with what to do.
The registry in origin does not exist yet: finding its tag refuses the check.
Anything that cannot be read (origin, gh, harness.toml) refuses too. Without an
`origin` remote there is no pair, so there is nothing to check.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import _config
import _harness
import _issue
from _status import say

REGISTRY_REF = "refs/tags/harness/parallel"
CLAIM_PREFIX = "refs/tags/claim/"
HEADS_PREFIX = "refs/heads/"
RE_LINE = re.compile(r"^(\d+\.\d+|ISS-\d+)$")
RE_ISSUE_BRANCH = re.compile(rf"^(?:{'|'.join(_issue.TYPE_LABELS.values())})/(ISS-\d+)-")
RE_CLAIM = re.compile(r"^(?:(ISS-\d+)|task-(\d+\.\d+))$")  # other claim/* tags: ignored
PR_LIMIT = 1000


class ParallelError(Exception):
    """Something the check needs cannot be read: it refuses."""


@dataclass(frozen=True)
class Refusal:
    reason: str
    action: str

    def __str__(self) -> str:
        return f"parallel: {self.reason} → {self.action}"


@dataclass(frozen=True)
class Origin:
    """One snapshot of origin: its refs and its open PRs (by head branch)."""

    refs: dict[str, str]
    pr_heads: tuple[str, ...]

    def branches(self) -> list[str]:
        return [r.removeprefix(HEADS_PREFIX) for r in self.refs if r.startswith(HEADS_PREFIX)]

    def claimed_lines(self) -> list[str]:
        names = (r.removeprefix(CLAIM_PREFIX) for r in self.refs if r.startswith(CLAIM_PREFIX))
        return [m.group(1) or m.group(2) for name in names if (m := RE_CLAIM.match(name))]


@dataclass(frozen=True)
class Pair:
    running: str
    new: str
    owner: str = ""  # --for: who takes the new line; their machine is not known yet

    @property
    def lines(self) -> tuple[str, str]:
        return self.running, self.new


def _has_origin() -> bool:
    remotes = _issue.git("remote")
    if remotes is None:
        raise ParallelError("this is not a git repository")
    return "origin" in remotes.split()


def _origin_refs() -> dict[str, str]:
    res = _issue._run("git", "ls-remote", "origin")
    if res.returncode != 0:
        raise ParallelError(f"cannot reach origin: {res.stderr.strip()}")
    return {ref: oid for oid, _, ref in (line.partition("\t") for line in res.stdout.splitlines())}


def _open_pr_heads() -> tuple[str, ...]:
    out = _issue.gh(
        "pr", "list", "--state", "open", "--limit", str(PR_LIMIT), "--json", "headRefName"
    )
    prs = json.loads(out.strip() or "null")
    if not isinstance(prs, list):
        raise ParallelError("gh pr list gave no list of open PRs")
    heads = tuple(str(pr["headRefName"]) for pr in prs)
    if len(heads) >= PR_LIMIT:
        raise ParallelError(f"gh lists {PR_LIMIT} or more open PRs: they cannot all be checked")
    return heads


def _require_fresh_main(origin: Origin) -> None:
    """Closed tasks are read from origin/main: the local ref must be what origin has."""
    remote = origin.refs.get(f"{HEADS_PREFIX}main")
    local = (_issue.git("rev-parse", "-q", "--verify", _issue.BASE) or "").strip()
    if remote is None or remote != local:
        raise ParallelError("origin/main here is out of date: run git fetch origin and retry")


def _git_out(*args: str) -> str:
    """Output of a git read that must work: a failure is never read as "nothing"."""
    out = _issue.git(*args)
    if out is None:
        raise ParallelError(f"git {' '.join(args)} failed")
    return out


def _merged_plan() -> _harness.Item:
    try:
        data: _harness.Item = json.loads(_git_out("show", f"{_issue.BASE}:{_issue.FEATURES}"))
    except ValueError as exc:
        raise ParallelError(f"{_issue.FEATURES} of origin/main is not valid JSON") from exc
    return data


# ── which line a branch belongs to ───────────────────────────────────────────


def _pattern_regex(pattern: str) -> re.Pattern[str] | None:
    """[git] branch as a regex capturing the task id (survives a retitled task)."""
    if "{task}" not in pattern:
        return None
    groups = {r"\{task\}": r"(\d+\.\d+)", r"\{slug\}": r".*", r"\{ticket\}": r"[A-Za-z0-9_-]+"}
    text = re.escape(pattern)
    for placeholder, group in groups.items():
        text = text.replace(placeholder, group)
    return re.compile(f"^{text}$")


class Branches:
    """Maps a branch name to the task or issue line it belongs to, or None."""

    def __init__(self, cfg: _config.Config) -> None:
        # Both titles of a retitled task count: its branch may carry either.
        self.rendered = {
            _config.render(
                cfg.branch,
                str(task["id"]),
                str(task.get("title", "")),
                str(task.get("ticket", "")),
            ): str(task["id"])
            for data in (_harness.plan_data(), _merged_plan())
            for task in data.get("features", [])
        }
        self.pattern = _pattern_regex(cfg.branch)

    def owner(self, branch: str) -> str | None:
        if branch in self.rendered:
            return self.rendered[branch]
        found = RE_ISSUE_BRANCH.match(branch)
        if found is None and self.pattern is not None:
            found = self.pattern.match(branch)
        return found.group(1) if found else None

    def of_task(self, tid: str, names: list[str]) -> str | None:
        """A branch of task <tid>: by the configured pattern, or any `*N.M-*`."""
        loose = re.compile(rf"(?<![\d.]){re.escape(tid)}-")
        for name in names:
            owner = self.owner(name)
            if owner == tid or (owner is None and loose.search(name)):
                return name
        return None


# ── C1: the two slots ────────────────────────────────────────────────────────


def check_slots(pair: Pair, origin: Origin, branches: Branches) -> list[Refusal]:
    problems = []
    if REGISTRY_REF in origin.refs:
        problems.append(
            Refusal("a pair is already registered in origin", "wait until both lines are released")
        )
    others: dict[str, list[str]] = {}
    found = [(line, "claim") for line in origin.claimed_lines()]
    found += [(owner, "open PR") for head in origin.pr_heads if (owner := branches.owner(head))]
    for line, proof in found:
        if line not in pair.lines and proof not in others.setdefault(line, []):
            others[line].append(proof)
    problems += [
        Refusal(
            f"at most 2 lines per repository: {line} is already open ({', '.join(proofs)})",
            "merge or release it first",
        )
        for line, proofs in sorted(others.items())
    ]
    return problems


# ── C2: shape of the pair ────────────────────────────────────────────────────


def _closed(tid: str, pid: str) -> bool:
    """Closed in this tree or in origin/main, or with every leaf already complete as
    baseline (nothing left to run)."""
    close = _harness.task_close(tid).as_posix()
    listed = _git_out("ls-tree", "--name-only", _issue.BASE, "--", close).strip()
    merged = _git_out("show", f"{_issue.BASE}:{close}") if listed else ""
    verdict = _harness.RE_VERDICT.search(merged)
    leaves = _harness._task_leaves(tid)
    return (
        _harness.task_closed(tid, pid)
        or (verdict is not None and verdict.group(1) == "TASK_CLOSE_APPROVED")
        or (bool(leaves) and all(leaf["status"] == "baseline" for leaf in leaves))
    )


def _has_specs(tid: str) -> bool:
    """Specs in the plan of this tree or of origin/main, or a spec file not synced yet."""
    spec = re.compile(rf"^docs/plan/phase-[^/]+/{re.escape(tid)}\.[^/]*\.md$")
    files = [p.as_posix() for p in Path("docs/plan").glob("phase-*/*.md")]
    files += _git_out("ls-tree", "-r", "--name-only", _issue.BASE, "--", "docs/plan").splitlines()
    if any(spec.match(f) for f in files):
        return True
    return any(
        str(task["id"]) == tid and task.get("subtasks")
        for data in (_harness.plan_data(), _merged_plan())
        for task in data.get("features", [])
    )


def _check_new_task(tid: str, origin: Origin, branches: Branches) -> list[Refusal]:
    problems = []
    if _has_specs(tid):
        problems.append(
            Refusal(f"task {tid} already has subtask specs", "it was started: pick another task")
        )
    local = _git_out("for-each-ref", HEADS_PREFIX, "--format=%(refname:short)").split()
    branch = branches.of_task(tid, local + origin.branches())
    if branch:
        problems.append(
            Refusal(
                f"task {tid} already has a branch ({branch})",
                "delete it (local and origin) or pick another task",
            )
        )
    return problems


def _check_task(tid: str) -> list[Refusal]:
    task = _harness._task(tid)
    if task is None:
        return [Refusal(f"task {tid} does not exist in docs/plan/", "pick a task of the plan")]
    pid = str(task["phase"])
    problems = []
    if _closed(tid, pid):
        problems.append(Refusal(f"task {tid} is not pending", "pick a pending task"))
    return problems


def _check_phase(pair: Pair) -> list[Refusal]:
    running, new = (_harness._task(tid) for tid in pair.lines)
    if running is None or new is None:
        return []  # _check_task already says which one is missing
    pid = str(running["phase"])
    if str(new["phase"]) != pid:
        return [
            Refusal(
                f"tasks {pair.running} and {pair.new} are not in the same phase",
                f"pick a task of phase {pid}",
            )
        ]
    if _harness.phase_flow(pid) != _harness.TASK_FLOW:
        return [Refusal(f"phase {pid} is not in the task flow", "run its tasks one at a time")]
    return []


def check_shape(pair: Pair, origin: Origin, branches: Branches) -> list[Refusal]:
    if pair.running == pair.new:
        return [
            Refusal("a pair needs two different lines", "name the running line and the new one")
        ]
    issues = [line for line in pair.lines if _harness.RE_ISSUE_ID.match(line)]
    if len(issues) == 2:
        return [Refusal("two issues cannot pair", "pair an issue with a task")]
    tasks = [line for line in pair.lines if line not in issues]
    problems = [p for tid in tasks for p in _check_task(tid)]
    if len(tasks) == 2:
        problems += _check_phase(pair)
    if pair.new in tasks and _harness._task(pair.new) is not None:
        problems += _check_new_task(pair.new, origin, branches)
    owners = {branches.owner(head) for head in origin.pr_heads}
    problems += [
        Refusal(f"{line} already has an open PR", "merge or close it first")
        for line in pair.lines
        if line in owners
    ]
    return problems


# ── C3: the issues lane ──────────────────────────────────────────────────────


def _claim_token(oid: str) -> str:
    """The token in claim tag object <oid>, "" when this clone does not have it. Read
    without fetching (_issue._remote_token creates refs): the clone that claimed made it."""
    lines = (_issue.git("cat-file", "-p", oid) or "").strip().splitlines()
    return lines[-1].strip() if lines else ""


def _check_running_issue(n: int, origin: Origin) -> list[Refusal]:
    claim = _issue._load_claim(n)
    if claim and claim.get("releasing"):
        return [Refusal(f"issue ISS-{n} is being released", f"finish it: make issue-release N={n}")]
    oid = origin.refs.get(f"{CLAIM_PREFIX}ISS-{n}")
    if claim and oid and claim.get("token") == _claim_token(oid):
        return []
    return [
        Refusal(
            f"issue ISS-{n} is not claimed by this clone",
            f"run the check where make issue-start N={n} ran",
        )
    ]


def _check_new_issue(n: int, origin: Origin, owner: str) -> list[Refusal]:
    if f"ISS-{n}" in origin.claimed_lines():
        return [Refusal(f"issue ISS-{n} is already claimed", "pick another issue or release it")]
    try:
        _issue._check_startable(_issue._view(n), owner or _issue._me())
    except _issue.IssueError as exc:
        return [Refusal(str(exc), "fix it or pick another issue")]
    return []


def check_issues(pair: Pair, origin: Origin) -> list[Refusal]:
    problems = []
    if _harness.RE_ISSUE_ID.match(pair.running):
        problems += _check_running_issue(int(pair.running.removeprefix("ISS-")), origin)
    if _harness.RE_ISSUE_ID.match(pair.new):
        problems += _check_new_issue(int(pair.new.removeprefix("ISS-")), origin, pair.owner)
    return problems


# ── C9: shared services ──────────────────────────────────────────────────────


def check_services(pair: Pair, cfg: _config.Config) -> list[Refusal]:
    if pair.owner or cfg.parallel_tests == "isolated":
        return []
    return [
        Refusal(
            "both lines on this machine would share databases and ports",
            'make the tests isolated and set [parallel] tests = "isolated" in harness.toml, '
            "or give the new line to another machine (--for)",
        )
    ]


# ── check ────────────────────────────────────────────────────────────────────


def problems_of(pair: Pair) -> list[Refusal]:
    cfg = _config.load(Path.cwd())
    origin = Origin(_origin_refs(), _open_pr_heads())
    _require_fresh_main(origin)
    branches = Branches(cfg)
    shape = check_shape(pair, origin, branches)
    if pair.running == pair.new:
        return shape
    return (
        check_slots(pair, origin, branches)
        + shape
        + check_issues(pair, origin)
        + check_services(pair, cfg)
    )


def _skipped(pair: Pair) -> list[str]:
    """Pending tasks of the phase before the higher member, outside the pair."""
    tasks = [_harness._task(line) for line in pair.lines]
    if tasks[0] is None or tasks[1] is None:
        return []
    pid = str(tasks[0]["phase"])
    ordered = [str(t["id"]) for t in _harness.phase_tasks(pid)]
    last = max(ordered.index(line) for line in pair.lines)
    return [t for t in ordered[:last] if t not in pair.lines and not _closed(t, pid)]


def check(pair: Pair) -> int:
    if not _has_origin():
        say("SKIP", "parallel: no origin remote, so there is no pair to check")
        return 0
    problems = problems_of(pair)
    for problem in problems:
        say("FAIL", str(problem))
    if problems:
        return 1
    skipped = _skipped(pair)
    note = f" (skipped: {', '.join(skipped)})" if skipped else ""
    say("OK", f"parallel: {pair.new} can go with {pair.running}{note}")
    return 0


def _parse(argv: list[str]) -> Pair | None:
    owner = argv[4] if len(argv) == 5 and argv[3] == "--for" else ""
    if not (len(argv) == 3 or owner) or argv[0] != "check":
        return None
    if not all(RE_LINE.match(line) for line in argv[1:3]):
        return None
    return Pair(argv[1], argv[2], owner)


def main(argv: list[str]) -> int:
    pair = _parse(argv)
    if pair is None:
        print("usage: _parallel.py check <N.M|ISS-n> <N.M|ISS-n> [--for LOGIN]", file=sys.stderr)
        return 2
    try:
        return check(pair)
    except (ParallelError, _issue.IssueError, _config.ConfigError) as exc:
        say("FAIL", str(Refusal(str(exc), "fix it and retry")))
    except (OSError, ValueError, KeyError, TypeError) as exc:  # unreadable plan or gh answer
        say("FAIL", str(Refusal(f"cannot read the project state: {exc!r}", "fix it and retry")))
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
