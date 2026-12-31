#!/usr/bin/env python3
"""Two lines in one repository (docs: parallel design). Read-only: it writes nothing in
origin, no branch and no project file.

Usage: python3 _parallel.py check <running> <new> [--for <login>]
  <running>, <new>  a task (1.3) or an issue (ISS-14); run it from the running line's clone
  --for <login>     someone else takes the new line: the shared-services rule waits for
                    their join, when their machine is known

Checks: the two slots of the repository (C1), the shape of the pair (C2), the issues
lane (C3) and shared services (C9). Every refusal is one [FAIL] line with what to do.
`footprint` is the effective footprint of the running line, as data (no command yet):
the `files:` its leaves declare plus everything changed in this clone.
`clash_problems` are the clash rules C4-C7 between two lines, pure; `line_data`,
`plan_facts` and `sealed_among` collect what it needs, read-only (no command yet).

`read_origin` and `live_lines` say which lines are open in origin now, `closed_in_main`
whether one is over. The pair is registered, joined and released by `_parallel_pair`.

Anything that cannot be read (origin, gh, harness.toml, the registry) refuses. Without an
`origin` remote there is no pair, so there is nothing to check.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _close_scope
import _config
import _contract
import _harness
import _issue
import _oracle
import _parallel_lock
import _parallel_registry
import _plan_lint
import sync_plan
from _parallel_lock import SHARED_DOCS
from _parallel_lock import Refusal as Refusal
from _parallel_lock import overlap as _overlap
from _parallel_lock import plain_path as _path
from _status import say

REGISTRY_REF = _parallel_registry.REF
CLAIM_PREFIX = "refs/tags/claim/"
HEADS_PREFIX = "refs/heads/"
RE_LINE = re.compile(r"^(\d+\.\d+|ISS-\d+)$")
RE_ISSUE_BRANCH = re.compile(rf"^(?:{'|'.join(_issue.TYPE_LABELS.values())})/(ISS-\d+)-")
RE_CLAIM = re.compile(r"^(?:(ISS-\d+)|task-(\d+\.\d+))$")  # other claim/* tags: ignored
PR_LIMIT = 1000
# Harness records: each line writes its own, and `update` rebuilds the shared ones.
RE_BOOKKEEPING = re.compile(r"^(progress/.*|feature_list\.json|docs/plan/PLAN\.md)\Z", re.DOTALL)
RE_PATHLIKE = re.compile(r"\w[./]|[./]\w")  # "a/b", "x.py", ".flake8"; not "." or "test"
RE_COMMIT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# C7: files every line depends on. The first ones by path, the others wherever they are.
GLOBAL_PATHS = (
    "harness.toml",
    "docs/stack.md",
    "docs/releases.md",
    "progress/parallel.json",
)
GLOBAL_NAMES = frozenset(
    {
        "pyproject.toml",
        ".gitattributes",
        "uv.lock",
        "poetry.lock",
        "pdm.lock",
        "Pipfile.lock",
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lock",
        "bun.lockb",
        "Cargo.lock",
        "go.sum",
        "composer.lock",
        "Gemfile.lock",
    }
)


class ParallelError(Exception):
    """Something that has to be read cannot be: refuse, never assume it is empty."""


class Refused(Exception):
    """What a command says no to, one [FAIL] line per problem."""

    def __init__(self, *problems: Refusal) -> None:
        self.problems = problems
        super().__init__("; ".join(str(problem) for problem in problems))


@dataclass(frozen=True)
class Origin:
    """One snapshot of origin: its refs, its open PRs (by head branch) and its pair."""

    refs: dict[str, str]
    pr_heads: tuple[str, ...]
    pair: _parallel_registry.Registry | None = None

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


def read_origin() -> Origin:
    refs = _origin_refs()
    found = _parallel_registry.read() if REGISTRY_REF in refs else None
    return Origin(refs, _open_pr_heads(), found.registry if found else None)


def _require_fresh_main(origin: Origin) -> None:
    """Closed tasks are read from origin/main: the local ref must be what origin has."""
    remote = origin.refs.get(f"{HEADS_PREFIX}main")
    local = (_issue.git("rev-parse", "-q", "--verify", _issue.BASE) or "").strip()
    if remote is None or remote != local:
        raise ParallelError("origin/main here is out of date: run git fetch origin and retry")


def _git_out(*args: str) -> str:
    """Output of a git read that must work: a failure is never read as "nothing", and
    neither is anything it complains about while exiting 0 (a path it could not read, a
    ref name it had to guess, a hook it could not run). File names keep their bytes."""
    res = subprocess.run(
        ["git", *args], capture_output=True, check=False, env={**os.environ, "LC_ALL": "C"}
    )
    complaints = (b"warning:", b"error:", b"fatal:")
    if res.returncode != 0 or any(word in res.stderr for word in complaints):
        detail = res.stderr.decode("utf-8", "replace").strip()
        raise ParallelError(f"git {' '.join(args)} failed: {detail}")
    return res.stdout.decode("utf-8", "surrogateescape")


def _merged_plan() -> _harness.Item:
    try:
        data = json.loads(_git_out("show", f"{_issue.BASE}:./{_issue.FEATURES}"))
    except ValueError as exc:
        raise ParallelError(f"{_issue.FEATURES} of origin/main is not valid JSON") from exc
    if not isinstance(data, dict) or not isinstance(data.get("features"), list):
        raise ParallelError(f"{_issue.FEATURES} of origin/main is not a plan")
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


def live_lines(origin: Origin, branches: Branches) -> dict[str, list[str]]:
    """Every line open in origin, with what shows it. By identity: the claim and the PR of
    a line of the pair are that line, and those of the issue that pauses a task are the
    task. Whoever takes a place (a pair, a join, a claim) writes its own ref first and then
    looks here: if there are more than two, it takes its ref back. Of two that write at once,
    at least one sees the other."""
    found = [(line.id, "pair") for line in origin.pair.lines] if origin.pair else []
    found += [(line, "claim") for line in origin.claimed_lines()]
    found += [(owner, "open PR") for head in origin.pr_heads if (owner := branches.owner(head))]
    lines: dict[str, list[str]] = {}
    for name, proof in found:
        line = origin.pair.place_of(name) if origin.pair else name
        if proof not in lines.setdefault(line, []):
            lines[line].append(proof)
    return lines


def check_slots(pair: Pair, origin: Origin, branches: Branches) -> list[Refusal]:
    return [
        Refusal(
            f"at most 2 lines per repository: {line} is already open ({', '.join(proofs)})",
            "merge or release it first",
        )
        for line, proofs in sorted(live_lines(origin, branches).items())
        if line not in pair.lines
    ]


# ── C2: shape of the pair ────────────────────────────────────────────────────


def _task_closed_in_main(tid: str) -> bool:
    close = _harness.task_close(tid).as_posix()
    listed = _git_out("ls-tree", "--name-only", _issue.BASE, "--", close).strip()
    merged = _git_out("show", f"{_issue.BASE}:./{close}") if listed else ""
    verdict = _harness.RE_VERDICT.search(merged)
    return verdict is not None and verdict.group(1) == "TASK_CLOSE_APPROVED"


def _issue_closed_in_main(iid: str) -> bool:
    """Issues have no close gate and no baseline: every leaf is done."""
    try:
        leaves = [leaf for leaf in _harness.leaves(_merged_plan()) if leaf["issue"] == iid]
        return bool(leaves) and all(leaf["status"] == "done" for leaf in leaves)
    except (ValueError, KeyError, TypeError) as exc:
        raise ParallelError(f"cannot read the plan of origin/main: {exc!r}") from exc


def closed_in_main(line: str) -> bool:
    """The proof that <line> is over, whatever happened to its branch: what origin/main
    says (the caller checks that it is fresh, _require_fresh_main)."""
    if _harness.RE_ISSUE_ID.match(line):
        return _issue_closed_in_main(line)
    return _task_closed_in_main(line)


def _closed(tid: str, pid: str) -> bool:
    """Closed in this tree or in origin/main, or with every leaf already complete as
    baseline (nothing left to run)."""
    leaves = _harness._task_leaves(tid)
    return (
        _harness.task_closed(tid, pid)
        or _task_closed_in_main(tid)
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


def _check_new_branch(line: str, origin: Origin, branches: Branches) -> list[Refusal]:
    """Somebody has work on <line>, in this clone or in origin."""
    local = _git_out("for-each-ref", HEADS_PREFIX, "--format=%(refname:short)").split()
    branch = branches.of_task(line, local + origin.branches())
    if not branch:
        return []
    kind = "issue" if _harness.RE_ISSUE_ID.match(line) else "task"
    return [
        Refusal(
            f"{kind} {line} already has a branch ({branch})",
            f"delete it (local and origin) or pick another {kind}",
        )
    ]


def _check_new_task(tid: str, origin: Origin) -> list[Refusal]:
    problems = []
    if tid in origin.claimed_lines():
        problems.append(
            Refusal(f"task {tid} is already claimed", "pick another task or wait for its release")
        )
    if _has_specs(tid):
        problems.append(
            Refusal(f"task {tid} already has subtask specs", "it was started: pick another task")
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
        problems += _check_new_task(pair.new, origin)
    if pair.new in issues or _harness._task(pair.new) is not None:
        problems += _check_new_branch(pair.new, origin, branches)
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
        return [
            Refusal(
                f"issue ISS-{n} is being released", f"finish it: ./harness/issue.sh release {n}"
            )
        ]
    paused = claim.get("interrupts") if claim else None
    if paused:
        return [
            Refusal(
                f"ISS-{n} interrupted {paused}, which would be a third line",
                "finish the issue alone and go back to that task",
            )
        ]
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
        issue = _issue._view(n)
        _issue._check_startable(issue, owner or _issue._me())
        _issue.issue_type(issue["labels"])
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


SHARED_SERVICES = Refusal(
    "both lines on this machine would share databases and ports",
    'make the tests isolated and set [parallel] tests = "isolated" in harness.toml, '
    "or give the new line to another machine (--for)",
)


def check_services(pair: Pair, cfg: _config.Config) -> list[Refusal]:
    return [] if pair.owner or cfg.parallel_tests == "isolated" else [SHARED_SERVICES]


# ── effective footprint ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class Footprint:
    """What a line touches. Paths are relative to the project ("../x" is outside it)."""

    line: str
    base: str  # the commit the changes are measured from
    declared: frozenset[str]  # `files:` of all its leaves
    changed: frozenset[str]  # committed since base, staged, unstaged and untracked

    @property
    def paths(self) -> frozenset[str]:
        return self.declared | self.changed


def _specs_plan() -> _harness.Item:
    """Read from the specs themselves: feature_list.json may not be synced yet."""
    parser = sync_plan.PlanParser(sync_plan.PLAN_DIR)
    parser.parse()
    if parser.errors:
        raise ParallelError(f"docs/plan cannot be read: {parser.errors[0]}")
    data: _harness.Item = sync_plan.build(parser)
    return data


def _in_plan(line: str, data: _harness.Item) -> bool:
    return any(str(i["id"]) == line for i in (*data["features"], *_harness.issues(data)))


def _line_leaves(line: str) -> list[_harness.Item]:
    data = _specs_plan()
    if not _in_plan(line, data):
        raise ParallelError(f"{line} does not exist in docs/plan/")
    return [leaf for leaf in _harness.leaves(data) if _harness.parse_id(str(leaf["id"]))[1] == line]


def _declared_files(line: str) -> frozenset[str]:
    return frozenset(
        _harness._normalize(str(path)) for leaf in _line_leaves(line) for path in leaf["files"]
    )


def _require_branch_of(line: str) -> None:
    """The changes of another branch are not the line's: they would leave its own out."""
    branch = _git_out("rev-parse", "--abbrev-ref", "HEAD").strip()
    if Branches(_config.load(Path.cwd())).owner(branch) != line:
        raise ParallelError(f"branch {branch} is not the branch of {line}")


def _require_nothing_hidden() -> None:
    """`git status` says nothing about assume-unchanged and skip-worktree files."""
    entries = _git_out("ls-files", "-v", "-z", "--full-name", "--", ":/").split("\0")
    hidden = [e[2:] for e in entries if e and (e[0].islower() or e[0] == "S")]
    if hidden:
        raise ParallelError(
            f"git status cannot see changes of {hidden[0]} (assume-unchanged or skip-worktree)"
        )


def _commit_id(ref: str) -> str:
    return _git_out("rev-parse", "--verify", f"{ref}^{{commit}}").strip()


def _committed_paths(base: str, head: str) -> tuple[list[str], str]:
    """Paths the commits since <base> changed, and the fork commit: each commit (a later
    one may undo it; a merge only where it differs from every parent) and the net diff."""
    forks = _git_out("merge-base", "--all", head, base).split()
    diff = ("diff-tree", "-r", "-z", "--no-renames", "--name-only", "--ignore-submodules=none")
    paths: list[str] = []
    for fork in forks:
        paths += _git_out(*diff, fork, head).split("\0")
    for commit in _git_out("rev-list", head, f"^{base}").split():
        paths += _git_out(*diff, "--root", "-c", "--no-commit-id", commit).split("\0")
    return paths, forks[0]


def _tree_paths() -> list[str]:
    """Staged, unstaged and untracked, without refreshing (writing) the index."""
    status = _git_out(
        "--no-optional-locks",
        "status",
        "--porcelain=v1",
        "-z",
        "--no-renames",
        "--untracked-files=all",
        "--ignore-submodules=none",
    )
    changes = _close_scope.parse_porcelain(status.encode("utf-8", "surrogateescape"))
    return [path for change in changes for path in change.paths()]


def _changed_files(base: str) -> tuple[frozenset[str], str]:
    _require_nothing_hidden()
    prefix = _git_out("rev-parse", "--show-prefix").rstrip("\n")
    # Both ends are pinned once: a fetch in the background must not move them. A commit
    # landing before the tree is read would be in neither read.
    head = _commit_id("HEAD")
    committed, fork = _committed_paths(_commit_id(base), head)
    paths = committed + _tree_paths()
    if _commit_id("HEAD") != head:
        raise ParallelError("HEAD moved while its changes were being read: retry")
    found = (posixpath.relpath(path, prefix) if prefix else path for path in paths if path)
    return frozenset(p for p in found if not RE_BOOKKEEPING.match(p)), fork


def footprint(line: str, base: str = f"refs/remotes/{_issue.BASE}") -> Footprint:
    """The effective footprint of <line>, from its own clone (the current directory).
    Raises ParallelError when anything cannot be read: there is no partial answer."""
    try:
        declared = _declared_files(line)
        _require_branch_of(line)
        changed, fork = _changed_files(base)
    except (OSError, ValueError, KeyError, TypeError, _config.ConfigError) as exc:
        raise ParallelError(f"cannot read the footprint of {line}: {exc!r}") from exc
    return Footprint(line, fork, declared, changed)


# ── C4-C7: clashes between the two lines ─────────────────────────────────────


@dataclass(frozen=True)
class LineData:
    """What one line brings to the clash rules. Paths are relative to the project."""

    line: str
    footprint: frozenset[str]  # effective: declared and changed
    context: frozenset[str]  # `## Context` paths of its specs
    depends: frozenset[str]  # leaves of other owners its leaves depend on
    migrates: frozenset[str]  # sealed acceptance tests it rewrites


@dataclass(frozen=True)
class PlanFacts:
    """What the rules need to know outside the two lines."""

    complete: frozenset[str]  # leaves done or baseline in origin/main
    skipped: frozenset[str]  # pending tasks the pair jumps over
    sealed: frozenset[str]  # I4/I5 sealed inputs that the footprints could touch


def _touching(paths: frozenset[str], others: frozenset[str]) -> list[str]:
    return sorted(p for p in paths if any(_overlap(p, o) for o in others))


def _without_shared_docs(data: LineData) -> LineData:
    """<data> as C4 and C5 compare it with the other line."""
    footprint, context = (
        frozenset(p for p in paths if _path(p) not in SHARED_DOCS)
        for paths in (data.footprint, data.context)
    )
    return replace(data, footprint=footprint, context=context)


def _is_global(rel: str) -> bool:
    return not GLOBAL_NAMES.isdisjoint(_path(rel).split("/")) or any(
        _overlap(rel, known) for known in GLOBAL_PATHS
    )


def _shared_files(first: LineData, second: LineData) -> list[Refusal]:
    one, two = sorted((first, second), key=lambda data: data.line)
    paths = sorted(
        {*_touching(one.footprint, two.footprint), *_touching(two.footprint, one.footprint)}
    )
    if not paths:
        return []
    return [
        Refusal(
            f"{one.line} and {two.line} both touch {', '.join(paths)}",
            "take them out of one (undo the change, or re-plan it), or run them one at a time",
        )
    ]


def _open_dependency(data: LineData, other: LineData, dep: str, facts: PlanFacts) -> str:
    """Why <dep> is not closed for this line, "" when it is."""
    owner = _harness.parse_id(dep)[1]
    if owner == other.line:
        return "is in the other line"
    if owner in facts.skipped:
        return "is in a skipped task"
    return "" if dep in facts.complete else "is not complete in origin/main"


def _needs(data: LineData, other: LineData, facts: PlanFacts) -> list[Refusal]:
    """C5, one direction: what <data> reads or waits for."""
    problems = [
        Refusal(
            f"{data.line} depends on {dep}, which {why}",
            "merge it first, or pick another line",
        )
        for dep in sorted(data.depends)
        if (why := _open_dependency(data, other, dep, facts))
    ]
    read = _touching(data.context, other.footprint)
    if read:
        problems.append(
            Refusal(
                f"## Context of {data.line} reads {', '.join(read)}, which {other.line} changes",
                "run them one at a time, or re-plan so it is not needed",
            )
        )
    return problems


def _sealed_and_global(data: LineData, facts: PlanFacts) -> list[Refusal]:
    """C6 and C7: what a line may not touch while there is another one."""
    problems = migrates_problems(data)
    sealed = _touching(data.footprint, facts.sealed)
    if sealed:
        problems.append(
            Refusal(
                f"{data.line} touches sealed inputs: {', '.join(sealed)}",
                "take them out of its files (undo the change), or run it alone",
            )
        )
    shared = sorted(p for p in data.footprint if _is_global(p))
    if shared:
        problems.append(
            Refusal(
                f"{data.line} touches global paths: {', '.join(shared)}",
                "take them out of its files (undo the change), or run it alone",
            )
        )
    return problems


def clash_problems(first: LineData, second: LineData, facts: PlanFacts) -> list[Refusal]:
    """Rules C4-C7, always in both directions. Pure: it reads and writes nothing."""
    first, second = _without_shared_docs(first), _without_shared_docs(second)
    return [
        *_shared_files(first, second),
        *_needs(first, second, facts),
        *_needs(second, first, facts),
        *_sealed_and_global(first, facts),
        *_sealed_and_global(second, facts),
    ]


def _with_link_targets(paths: Iterable[str], every_link: bool = False) -> frozenset[str]:
    try:
        return _parallel_lock.with_link_targets(paths, every_link)
    except _parallel_registry.RegistryError as exc:
        raise ParallelError(exc.reason) from exc


def _context_paths(text: str) -> list[str]:
    """What the plan lint reads as paths, plus what exists here that it skips (no
    extension, no trailing slash): backticked spans, and prose words with a `/`."""
    found = _plan_lint.context_paths(text)
    for raw in _plan_lint._context_lines(text):
        ticked = _plan_lint.RE_TICKED.findall(raw)
        prose = _plan_lint.RE_TICKED.sub(" ", raw).split()
        words = [*ticked, *(w for w in prose if "/" in w)]
        cleaned = (_plan_lint._clean(word) for word in words)
        found += [w for w in cleaned if _path(w) and not w.startswith("/") and os.path.exists(w)]
    return found


def line_data(line: str) -> LineData:
    """The data of <line>, from its own clone (the current directory). The other line's
    comes from what it published: its worktree is never read."""
    found = footprint(line)
    try:
        leaves = _line_leaves(line)
        context = _with_link_targets(
            (
                path
                for leaf in leaves
                for path in _context_paths(Path(leaf["spec"]).read_text(encoding="utf-8"))
            ),
            every_link=True,
        )
        touched = _with_link_targets(found.paths)
        depends = frozenset(
            str(dep)
            for leaf in leaves
            for dep in leaf["depends"]
            if _harness.parse_id(str(dep))[1] != line
        )
        migrates = frozenset(str(path) for leaf in leaves for path in leaf["migrates"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ParallelError(f"cannot read the specs of {line}: {exc!r}") from exc
    return LineData(line, touched, context, depends, migrates)


def published_data(line: str) -> LineData:
    """What the registry says of <line>: `line_data`, or only what it has changed while it
    is an issue that has no header in the plan yet."""
    if not _harness.RE_ISSUE_ID.match(line) or _in_plan(line, _specs_plan()):
        return line_data(line)
    _require_branch_of(line)
    changed, _ = _changed_files(f"refs/remotes/{_issue.BASE}")
    nothing: frozenset[str] = frozenset()
    return LineData(line, _with_link_targets(changed), nothing, nothing, nothing)


def migrates_problems(data: LineData) -> list[Refusal]:
    """C6: the registry has no field for it, so such a line is never in a pair."""
    if not data.migrates:
        return []
    return [
        Refusal(
            f"{data.line} has migrates: ({', '.join(sorted(data.migrates))})",
            "run it alone: it rewrites sealed tests",
        )
    ]


def complete_in_main() -> frozenset[str]:
    """Leaves done or baseline in origin/main (the caller checks that it is fresh)."""
    try:
        return frozenset(
            str(leaf["id"])
            for leaf in _harness.leaves(_merged_plan())
            if leaf["status"] in sync_plan.COMPLETE
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise ParallelError(f"cannot read the plan of origin/main: {exc!r}") from exc


def skipped_tasks(pair: Pair) -> list[_harness.Item]:
    """The tasks that <pair> jumps over and nobody has closed yet, in the order of the plan."""
    try:
        tasks = [task for tid in _skipped(pair) if (task := _harness._task(tid))]
        return [task for task in tasks if not _closed(str(task["id"]), str(task["phase"]))]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ParallelError(f"cannot read the skipped tasks: {exc!r}") from exc


def plan_facts(running: str, new: str, sealed: frozenset[str]) -> PlanFacts:
    """<sealed> is `sealed_among` both footprints."""
    skipped = frozenset(str(task["id"]) for task in skipped_tasks(Pair(running, new)))
    return PlanFacts(complete_in_main(), skipped, sealed)


def _baseline_inputs() -> tuple[_oracle.Inventory, _contract.Inventory]:
    """The sealed inventories of I4 and I5, empty when there is no baseline."""
    i4, i4_intact = _oracle.baseline()
    i5, i5_intact = _contract.baseline()
    if i4 is None and (_oracle.ROOT / _oracle.BASELINE_SEAL).is_file():
        raise ParallelError(f"{_oracle.BASELINE} is sealed but missing")
    for data, intact, name in ((i4, i4_intact, "I4"), (i5, i5_intact, "I5")):
        if data is not None and not intact:
            raise ParallelError(f"the {name} baseline does not match its seal")
    if i5 and i5.get("version") != _contract.VERSION and isinstance(i5.get("from"), str):
        # a version-1 baseline reads its flake8 side from git, and gives nothing on failure
        if not RE_COMMIT_ID.fullmatch(i5["from"]):
            raise ParallelError(f"{_contract.BASELINE} is not from a commit id")
        _git_out("ls-tree", "-r", "--name-only", i5["from"])
    selection = dict((i4 or {}).get("selection") or {})
    return selection, _contract.sealed_inputs(i5) if i5 else {}


def _named_files(inventory: dict[str, str]) -> set[str]:
    """The files a sealed inventory names, in its keys or its values: what exists here,
    and what only looks like a path (it may exist in the other line's clone)."""
    words = {key.split("[", 1)[0].split(":", 1)[-1] for key in inventory}
    words.update(word for value in inventory.values() for word in str(value).split())
    return {w for w in words if w and (RE_PATHLIKE.search(w) or (_oracle.ROOT / w).is_file())}


def sealed_among(paths: frozenset[str]) -> frozenset[str]:
    """The I4/I5 inputs among <paths>, plus the files the sealed baselines name (so that a
    directory among <paths> meets them)."""
    if Path.cwd().resolve() != _oracle.ROOT:
        raise ParallelError("run this from the project root")
    try:
        selection, contract = _baseline_inputs()
        hits = {
            path
            for path in paths
            if _oracle.selection_input(path, selection)
            or _contract.config_input(path, contract)
            or posixpath.basename(_path(path)) == "tox.ini"  # its content may be elsewhere
        }
        inputs = hits | _named_files(selection) | _named_files(contract)
        return _with_link_targets(inputs, every_link=True)  # editing a target edits them
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ParallelError(f"cannot read the sealed inputs: {exc!r}") from exc


# ── check ────────────────────────────────────────────────────────────────────


def problems_of(pair: Pair) -> list[Refusal]:
    cfg = _config.load(Path.cwd())
    origin = read_origin()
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
    """Tasks of the phase before the higher member, outside the pair, that this branch does
    not show as closed: what `validate` will ask the ledger about, offline. One that is
    closed only in origin/main is here too, until this branch has that merge."""
    tasks = [_harness._task(line) for line in pair.lines]
    if tasks[0] is None or tasks[1] is None:
        return []
    pid = str(tasks[0]["phase"])
    ordered = [str(t["id"]) for t in _harness.phase_tasks(pid)]
    last = max(ordered.index(line) for line in pair.lines)
    return [t for t in ordered[:last] if t not in pair.lines and not _harness.task_closed(t, pid)]


def check(pair: Pair) -> int:
    if not _has_origin():
        say("SKIP", "parallel: no origin remote, so there is no pair to check")
        return 0
    problems = problems_of(pair)
    if problems:
        raise Refused(*problems)
    skipped = _skipped(pair)
    note = f" (skipped: {', '.join(skipped)})" if skipped else ""
    say("OK", f"parallel: {pair.new} can go with {pair.running}{note}")
    return 0


def _problems_in(exc: Exception) -> tuple[Refusal, ...]:
    if isinstance(exc, Refused):
        return exc.problems
    if isinstance(exc, _parallel_registry.RegistryError):
        return (Refusal(exc.reason, exc.action),)
    if isinstance(exc, ParallelError | _issue.IssueError | _config.ConfigError):
        text = " ".join(str(exc).split())
        reason, _, action = text.removeprefix("parallel: ").rpartition(" → ")
        if reason and text.startswith("parallel: "):  # a rule of the pair, seen by the lane
            return (Refusal(reason, action),)
        return (Refusal(text, "fix it and retry"),)
    return (Refusal(f"cannot read the project state: {exc!r}", "fix it and retry"),)


def refusing(command: Callable[[], int]) -> int:
    """Run <command>: whatever it refuses or cannot read is one [FAIL] line each, rc 1."""
    try:
        return command()
    except (
        *(Refused, _parallel_registry.RegistryError, ParallelError),
        *(_issue.IssueError, _config.ConfigError),
        *(OSError, ValueError, KeyError, TypeError),  # unreadable plan or gh answer
    ) as exc:
        for problem in _problems_in(exc):
            say("FAIL", str(problem))
    return 1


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
    return refusing(lambda: check(pair))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
