#!/usr/bin/env python3
"""`make project-sync`: mirror the plan into a GitHub Project (one way, deterministic).

The plan in git is the source of truth; the Project is a view of it. Nothing here
reads the Project to change the plan, and no model runs: 0 tokens.

Opt-in: `[project]` in harness.toml (owner, number, timeout; gh is `[pr] gh`).
Without it the sync says so and exits 0.

Items are the plan's phases, tasks and subtasks, one draft each (a task also keeps
its subtasks as a checklist in its body and the `Subtasks` field, "3/5"); issues of
the issues lane are not mirrored. Fields (created when missing, never removed; views
are the human's, set by hand in the web; on a subtask, Subtasks and Changelog stay
empty, and PR is its task's):

  Status    Planned | In progress | In review | Done | Closed | Superseded
  Level     Phase | Task | Subtask   Phase  the phase id   Subtasks  done/total
  Gate      the last gate round   PR        #n of the task    Rounds    review rounds
  Started   first commit (git) or, on a subtask, its first gate round if earlier (its
            task never starts later than it)    Finished  merge or close (git)
  Plan ID   the plan id           Area      [[areas]] + General (only with [[areas]])
  Release   the phase's release (only with an approved, sealed docs/releases.md)
  Changelog yes | no: the task's changelog fragment exists (only once activated)

Assignees (GitHub's own field, drafts of tasks and subtasks): the author of the task's PR; with
no PR yet and the task In progress or In review on the run's own branch, the login
gh runs as. Set only on a
draft with no assignee (never changed nor cleared: by hand or an earlier run, it
stays), checked in GitHub's answer; a bot or unreadable login leaves it empty, and a
failed assignment only warns. The draft is read again right before the write: one
set meanwhile stays (GitHub has no assign-if-empty: only that very instant can lose).

Milestones (with that release plan only): one per release, `<release> — <goal>`,
adopted by title or renamed by its `<release> — ` prefix, else created; closed once
every phase of the release is Closed (never reopened nor deleted); given to the PR of
each task that has none. A row off the table's grammar only warns.

Order: each phase, its tasks, under each task its subtasks, as the plan lists them:
the fewest moves (the longest run in order stays; GraphQL updateProjectV2ItemPosition),
no write when in order, and only by a run whose plan is the base's (status aside) or
one person's outside git: a re-plan on a branch waits for its merge (no ping-pong).
A Level field from before subtasks (Phase | Task): phases and tasks synced, no subtask
row, a WARN with the steps to add the option in the web (never rewritten here).

Status of a subtask: Planned · In progress · Done (complete) · Closed (its task is).
Status of a task: Planned (nothing started) · In progress (started, not all done) ·
In review (all done; task-close gate pending or its PR open) · Done (closed, not
merged) · Closed (closed and merged, or no branch left to merge). A phase: the same
with the phase-close gate, Closed once every task is Closed. Superseded: an item the
plan no longer has (a re-plan). A task's or a subtask's is deleted instead when it was
only planned, nobody touched it and git proves the approved plan dropped it (Drops); a
task's, only with none of its subtasks' cards left; a phase's never is. The Superseded
cards of earlier releases, with no such proof: project_clean.py (by hand).

The text of a task's and a subtask's card (what it does, files, links...): _project_card.

A team (several clones, one Project; each person on their own task branch): a run
rewrites a task's card (title, body, every field) only when it is the task of the
branch it runs on (when the card carries another branch, only if this checkout
carries that branch's work: a renumbering on its own line), or Closed in its checkout
with its close record (task_close, unchanged here) in the base's history. Any other
card
it creates when missing and fills where a field is empty, never more: another
person's work never moves back. A task worked on a branch with another name (not its
[git] branch) is not the run's own: its card waits for the merge. A subtask's card
follows its task's (same branch, same licence). A phase's card is
rewritten only by a run that sees it further along (status, then done subtasks;
Closed too): it never goes back. Not in a git repository (one person): every unit is the run's.

Identity comes from the Project itself, never from a map: the body's marker (`<!--
project-sync: Task 1.2 branch=feat/1.2-x -->`; a subtask's also names its task's card,
`parent=<item id>`, and it pairs only under that card), else the Level and Plan ID
fields. A
unit pairs by its PR, then by its title at the same level, then by its branch, then
(a card whose title the Project does not show) by its Plan ID; key by key over the
whole plan, closest first (a live card, then the same plan id); a card whose title
is another unit's exact title goes to that unit only (a PR or branch a renumbering
passed on never takes it). A Plan ID alone with another title never pairs; a body
with several markers (pasted by hand) is never touched. A tie left after that is a
WARN: those units and cards are left alone (the human deletes the extra card), never
a FAIL. After a re-plan a card no unit took becomes Superseded only when this clone
had it and it is the run's own (the card's branch is the run's), or the base's plan
has no unit with its title (at that level) but had it once (a drop, not a unit
never added there) and nobody started it (no Started, PR or done subtask on the
card, no PR nor local, fetched or pushed ref of its branch, Status empty or
Planned); a new card of another branch's re-plan is never touched, and only the
owner's plan revives a Superseded card. A merge's licence holds only while the card
is still that task (same plan id and branch). Two clones running
at the same instant can still race (GitHub has no lock): a card created twice is
then a WARN until the human deletes one.

The map item -> plan unit (progress/project_items/<item>.json) is each clone's own
memory, only for that supersede rule and the deletion: its directory ignores itself in git (a
`.gitignore` of `*`, repaired when it says anything else), so nothing of it reaches a
commit. Entries a project committed
with the first releases stay tracked (git keeps them; the close still admits them):
`git rm -r --cached progress/project_items` makes them local too.

Idempotent: a run with nothing to change makes no write call and touches no file.
A gh failure stops the run; every item created is found again by its marker, so the
next run resumes without duplicates. One run at a time per checkout (a lock in the
git dir); a run sweeps the temporary map files a killed run left.

The gates run it themselves (review_with_codex.sh, after a final verdict or a close) with
`--gate --budget 120`: silent without [project], and any failure is a WARN naming
`make project-sync` (exit 3), since the gate's verdict and exit code are not its
business. The budget is cooperative (each gh call gets what is left) with a SIGALRM
watchdog behind it. No map write while a close repair snapshot is pending or another
gate run of the project is alive; the close and the PR refuse while a sync runs.

  project_sync.py [--dry-run] [--timeout SECONDS] [--budget SECONDS] [--gate] [-v]
  project_sync.py --busy   exit 0 while a sync runs in this checkout (the close waits)
  project_sync.py --configured   exit 1 only when harness.toml has no [project]

Exit: 0 synced, up to date, or no [project]; 1 a failure (config, plan index, gh,
Project schema, the budget used up, another run in progress, a pending close
repair); 2 usage; 3 (--gate only) a failure, already reported as a WARN.
"""

from __future__ import annotations

import argparse
import datetime
import fcntl
import hashlib
import json
import logging
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _changelog
import _config
import _harness
import _plan_seal
import _project_card
import _release_table
import _releases
import _resume
import plan_status
from _gate_run import live_run
from _project_card import one_line as one_line  # project_init uses it from here
from _status import say

LOG = logging.getLogger("project_sync")
Value = str | float | None
Runner = Callable[[Sequence[str], float], "Result"]

PLANNED, IN_PROGRESS, IN_REVIEW, DONE, CLOSED, SUPERSEDED = (
    "Planned",
    "In progress",
    "In review",
    "Done",
    "Closed",
    "Superseded",
)
STATUSES = (PLANNED, IN_PROGRESS, IN_REVIEW, DONE, CLOSED, SUPERSEDED)
PHASE, TASK, SUBTASK = "Phase", "Task", "Subtask"
LEVELS = (PHASE, TASK, SUBTASK)
DELETABLE = (TASK, SUBTASK)  # a card that leaves the Project when its unit was only planned
RELEASE, CHANGELOG, YES, NO = "Release", "Changelog", "yes", "no"
RE_SLUG = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
RE_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}(:\d{1,5})?$")
PAGE = 100
ELIGIBLE = ("OPEN", "MERGED")  # the PR states that get a release milestone
TEXT, SINGLE_SELECT, DATE, NUMBER = "TEXT", "SINGLE_SELECT", "DATE", "NUMBER"
MAP_DIR = Path("progress/project_items")
MAP_SCHEMA = 1
RE_NODE_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
# A person's login (an Enterprise Managed User adds `_<shortcode>`); a bot never fits.
RE_PERSON = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}(?:_[A-Za-z0-9]{1,20})?$")
# write_entry's temporary files (their own namespace): what a run killed mid-write
# leaves; the next run sweeps the untracked ones.
# The first releases wrote `.<item>.<random>.tmp`: swept too (same protections).
TMP_PREFIX = ".project-sync-"
RE_MAP_TMP = re.compile(r"^\.(?:project-sync-)?[A-Za-z0-9_-]{1,100}\.[A-Za-z0-9_]{1,64}\.tmp$")
LOCK_NAME = "harness-project-sync.lock"
REPAIR_GLOB = "harness-doc-repair-*.json"  # review_with_codex.sh doc_repair_snap
GATE_ADVICE = "the gate's verdict stands; run make project-sync"
GATE_WARNED = 3  # --gate: the run failed and said so (one WARN line)
WATCHDOG_GRACE = 2  # seconds past --budget before the watchdog stops a stalled run
RE_ERE = re.compile(r"[\\.^$*+?()\[\]{}|]")  # what git's regular expressions give a meaning
BLANK = r"([[:space:]]|\\[tnrf]|\\u[0-9a-f]{4})"  # and a blank in a JSON text
TITLE_CUT = 230  # from here on a card may show the title cut (one_line, its id included)
RE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_WHEN = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
CLOCK = "--date=format:%Y-%m-%d %H:%M"  # with %cd: as the gate rounds are stamped
RE_JSON_CHAR = re.compile(r"\\u([0-9a-fA-F]{4})")
RE_SECRET = re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,})")
RE_ROUND = re.compile(
    r"^## Round \d+: (\S+) gate, (\S+) \((\d{4}-\d{2}-\d{2} \d{2}:\d{2})\)", re.MULTILINE
)
RE_PR_MERGE = re.compile(r"^Merge pull request #(\d+) from [^/\s]+/(\S+)$")
RE_BRANCH_MERGE = re.compile(r"^Merge branch '([^']+)'")
DEFAULT_BASES = ("main", "master")
ERR_MAX = 300
MAX_PAGES = 100
NOTICE = "Mirrored from the plan by `make project-sync`; edits here are overwritten."

ITEM_SELECTION = """
id
isArchived
content {
  __typename
  ... on DraftIssue { id title body assignees(first: 1) { totalCount } }
  ... on Issue { title }
  ... on PullRequest { title }
}
fieldValues(first: 100) {
  pageInfo { hasNextPage }
  nodes {
    __typename
    ... on ProjectV2ItemFieldTextValue {
      text field { ... on ProjectV2FieldCommon { name } }
    }
    ... on ProjectV2ItemFieldNumberValue {
      number field { ... on ProjectV2FieldCommon { name } }
    }
    ... on ProjectV2ItemFieldDateValue {
      date field { ... on ProjectV2FieldCommon { name } }
    }
    ... on ProjectV2ItemFieldSingleSelectValue {
      name field { ... on ProjectV2FieldCommon { name } }
    }
  }
}
"""
QUERY = """
query($owner: String!, $number: Int!, $cursor: String) {
  viewer { login }
  repositoryOwner(login: $owner) {
    ... on ProjectV2Owner {
      projectV2(number: $number) {
        id
        fields(first: 100) {
          pageInfo { hasNextPage }
          nodes {
            ... on ProjectV2FieldCommon { id name dataType }
            ... on ProjectV2SingleSelectField { options { id name } }
          }
        }
        items(first: 100, after: $cursor, orderBy: {field: POSITION, direction: ASC}) {
          pageInfo { hasNextPage endCursor }
          nodes {
            ITEM
          }
        }
      }
    }
  }
}
""".replace("ITEM\n", ITEM_SELECTION)
ITEM_QUERY = """
query($item: ID!) {
  node(id: $item) {
    ... on ProjectV2Item {
      ITEM
    }
  }
}
""".replace("ITEM\n", ITEM_SELECTION)
TARGET_QUERY = """
query($login: String!, $item: ID!) {
  user(login: $login) { id }
  node(id: $item) {
    ... on ProjectV2Item {
      content { __typename ... on DraftIssue { id assignees(first: 1) { totalCount } } }
    }
  }
}
"""
ASSIGN_MUTATION = """
mutation($draft: ID!, $assignee: ID!) {
  updateProjectV2DraftIssue(input: {draftIssueId: $draft, assigneeIds: [$assignee]}) {
    draftIssue { id assignees(first: 10) { nodes { login } } }
  }
}
"""
NO_CARD = "-"  # a subtask whose task has no card yet: it takes no task's card
NEW = "new:"  # a dry run's draft in the order (never an item id: ids have no colon)
MOVE_MUTATION = """
mutation($project: ID!, $item: ID!, $after: ID) {
  updateProjectV2ItemPosition(input: {projectId: $project, itemId: $item, afterId: $after}) {
    clientMutationId
  }
}
"""
ASSIGNABLE = (IN_PROGRESS, IN_REVIEW)  # a task under way: with no PR, the runner's
RE_PLAIN_BRANCH = re.compile(r"^[A-Za-z0-9._/+-]{1,200}$")
RE_MARKER = re.compile(
    r"<!-- project-sync: (Phase|Task|Subtask) ([A-Za-z0-9._-]{1,40})"
    r"(?: branch=([A-Za-z0-9._/+-]{1,200}))?(?: parent=([A-Za-z0-9_-]{1,100}))? -->"
)
RE_SUBTASKS = re.compile(r"^(\d{1,6})/\d{1,6}$", re.ASCII)
RE_PR_VALUE = re.compile(r"^#(\d{1,9})$", re.ASCII)
RE_PLAN_ID = re.compile(r"^[A-Za-z0-9._-]{1,40}$")  # a card's id from the Project: plain text
IGNORE_ALL = "*\n"
PROGRESS = (PLANNED, IN_PROGRESS, IN_REVIEW, DONE, CLOSED)  # a status moves forward only
RANK_FIELDS = {"Subtasks": 1, "Status": 2}  # how far along a card is: written last
# A task's or subtask's card with any of these set saw work: never deleted.
WORK_FIELDS = ("gate", "rounds", "pr", "started", "finished")
HISTORY_MAX = 10  # base commits that changed a title's text, read to prove a drop


class SyncError(Exception):
    """The sync cannot go on: the message says why (and what the human does)."""


class BudgetError(SyncError):
    """--budget used up: the run stops (never swallowed as an optional lookup)."""


class StoppedError(BudgetError):
    """A signal (the gate forwards INT/TERM/HUP): the run stops like a used-up budget."""


# ── text ─────────────────────────────────────────────────────────────────────


def _normal(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").split("\n")).strip()


def same_text(a: str, b: str) -> bool:
    return _normal(a) == _normal(b)


# ── the plan as the Project should show it ───────────────────────────────────


@dataclass(frozen=True)
class FieldSpec:
    name: str
    kind: str
    options: tuple[str, ...] = ()


CHECK_PREFIX = len("- [x] ")


@dataclass(frozen=True)
class Unit:
    """One phase or task as its item should be. A field missing from `values` is
    left as it is; a None value is cleared."""

    level: str
    plan_id: str
    title: str  # the plan title (one line): the pairing key after a re-plan
    item_title: str
    body: str
    branch: str = ""
    pr: int | None = None
    values: dict[str, Value] = field(default_factory=dict)
    assignee: str | None = None  # the login its draft gets when it has none (tasks)
    own: bool = True  # this run may rewrite it (its branch's task; everything when solo)
    merged: bool = False  # a task Closed with a positive proof of its merge (any run's)
    parent: str = ""  # a subtask's task (its plan id): its card anchors the subtask's pairing
    parent_card: str = ""  # pairing only: that task's card (NO_CARD: a task with none yet)
    # a phase's checklist: (line, done subtasks, subtasks) of each task in this checkout
    checks: tuple[tuple[str, int, int], ...] = ()


def field_specs(
    areas: Sequence[_config.Area], release: bool = False, changelog: bool = False
) -> list[FieldSpec]:
    specs = [
        FieldSpec("Status", SINGLE_SELECT, STATUSES),
        FieldSpec("Level", SINGLE_SELECT, LEVELS),
        FieldSpec("Phase", TEXT),
        FieldSpec("Subtasks", TEXT),
        FieldSpec("Gate", TEXT),
        FieldSpec("PR", TEXT),
        FieldSpec("Started", DATE),
        FieldSpec("Finished", DATE),
        FieldSpec("Rounds", NUMBER),
        FieldSpec("Plan ID", TEXT),
    ]
    if areas:
        names = (*(a.name for a in areas), _config.GENERAL)
        specs.append(FieldSpec("Area", SINGLE_SELECT, names))
    if release:  # text: gh cannot add an option to a field, and releases come and go
        specs.append(FieldSpec(RELEASE, TEXT))
    if changelog:
        specs.append(FieldSpec(CHANGELOG, SINGLE_SELECT, (YES, NO)))
    return specs


@dataclass(frozen=True)
class PullRequest:
    number: int
    state: str  # OPEN | CLOSED | MERGED
    base: str = ""  # the branch it targets ("" unknown)
    milestone: str | None = None  # the title of its milestone (None: it has none)
    author: str | None = None  # its author's login (None: a bot, unreadable or unknown)


@dataclass(frozen=True)
class Pulls:
    """Branch -> its latest PR (the PR field, the Status), and -> its latest open or
    merged one (the one that gets the release milestone)."""

    latest: dict[str, PullRequest]
    eligible: dict[str, PullRequest] | None  # None: unknown, no PR gets a milestone
    truncated: bool = False  # gh listed its maximum: some branches were asked apart


@dataclass(frozen=True)
class Round:
    stamp: str
    gate: str
    fid: str
    verdict: str


def history_rounds(names: Iterable[str]) -> list[Round]:
    """The gate rounds recorded in progress/review_history/<name>.md, oldest first."""
    rounds: list[Round] = []
    for name in names:
        text = _read(Path("progress/review_history") / f"{name}.md")
        rounds += [Round(m[3], m[1], name, m[2]) for m in RE_ROUND.finditer(text)]
    return sorted(rounds, key=lambda r: r.stamp)  # stable: file order breaks a tie


def _stamps(rounds: Iterable[Round]) -> list[str]:
    """When some gate rounds were (a day no calendar has is not a date)."""
    return [r.stamp for r in rounds if _is_day(r.stamp[:10])]


def _is_day(text: str) -> bool:
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _gate_values(rounds: list[Round]) -> dict[str, Value]:
    last = rounds[-1] if rounds else None
    gate = f"{last.gate} {last.fid}: {last.verdict}" if last else None
    return {"Gate": gate, "Rounds": float(len(rounds)) if rounds else None}


def _tagged(log: Iterable[tuple[str, str]], sid: str) -> list[tuple[str, str]]:
    """(when, commit) of the commits of a log (GitFacts._log) that name <sid>, in order."""
    tag = f"[{sid}]"
    return sorted((d, said.partition(" ")[0]) for d, said in log if tag in said)


class GitFacts:
    """What git says about the plan's work: close commits, branches and merges. Every
    query fails soft (no git, no repository: no facts)."""

    def __init__(self, deadline: float | None = None) -> None:
        self.deadline = deadline  # --budget: every git query gets what is left
        self.log = self._log()
        listed = self._run("for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes")
        self.refs_known = listed is not None  # False: no branch found is no proof of none
        self.refs = set((listed or "").split())
        self.base = self._base()
        self.base_sha = ""  # base_plan(): the commit of the base its plan was read from
        self._abreast: bool | None = None  # abreast(), asked once
        self.head_log: list[tuple[str, str]] | None = None  # _own_closes(), read once
        self.subjects: dict[str, list[tuple[str, str]]] = {}  # close_commit(), read once
        self.plans: dict[str, set[PlanRow]] = {}  # plan_at(), each read once
        self.tips: dict[str, str] | None = None  # origin_tip()'s answers, when kept (a dict)
        self.merges = self._merges()
        self.repository = self._run("rev-parse", "--is-inside-work-tree") is not None
        head = (self._run("symbolic-ref", "-q", "--short", "HEAD") or "").strip()
        self.head = head or None  # the branch this checkout is on (None: detached)

    def _run(self, *args: str) -> str | None:
        limit = None if self.deadline is None else self.deadline - monotonic()
        if limit is not None and limit <= 0:
            raise BudgetError(f"time budget used up before git {args[0]}")
        try:
            res = subprocess.run(
                ["git", *args],
                text=True,
                capture_output=True,
                check=False,
                stdin=subprocess.DEVNULL,
                timeout=limit,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            )
        except subprocess.TimeoutExpired as exc:
            raise BudgetError(f"time budget used up during git {args[0]}") from exc
        except OSError:
            return None
        return res.stdout if res.returncode == 0 else None

    def query(self, *args: str) -> str | None:
        """One git query for the cards' text (_project_card.Git)."""
        return self._run(*args)

    def _lines(self, *args: str) -> list[str]:
        out = self._run(*args)
        return [line for line in (out or "").splitlines() if line]

    def _log(self) -> list[tuple[str, str]]:
        """(when, "<commit> <subject>") of every commit on a local or remote branch."""
        return self._rows("log", "--branches", "--remotes", CLOCK, "--format=%cd%x00%H %s")

    def _rows(self, *args: str) -> list[tuple[str, str]]:
        rows = self._lines(*args)
        found = (row.partition("\0") for row in rows)
        return [(d, s) for d, _, s in found if RE_DATE.match(d) or RE_WHEN.match(d)]

    def _merges(self) -> list[tuple[str, str]]:
        """(date, subject) of the merge commits on the base's own line, oldest first:
        only a merge that reached the base counts (never one on another branch)."""
        if self.base is None:
            return []
        args = ("--merges", "--first-parent", "--reverse", "--format=%cs%x00%s", self.base)
        return self._rows("log", *args)

    def _base(self) -> str | None:
        head = (
            self._run("symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD") or ""
        ).strip()
        if head:
            return head
        return next((b for b in DEFAULT_BASES if f"refs/heads/{b}" in self.refs), None)

    def is_base(self, name: str) -> bool:
        """A PR's target is the base this sync measures merges against."""
        if self.base is None:  # git cannot tell: only the conventional default branches
            return name in DEFAULT_BASES
        return bool(name) and name == self.base.removeprefix("origin/")

    def ref(self, branch: str) -> str | None:
        for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"):
            if branch and ref in self.refs:
                return ref
        return None

    def own_close_dates(self, sid: str) -> list[str]:
        """The close commits of <sid> in this checkout's history (HEAD), else on any
        branch: a stale branch's close of an old unit with a reused id never wins."""
        return [d[:10] for d, _ in self._own_closes(sid) or _tagged(self.log, sid)]

    def _own_closes(self, sid: str) -> list[tuple[str, str]]:
        """(when, commit) of each commit of <sid> in this checkout's history, in order."""
        if self.head_log is None:
            self.head_log = self._rows("log", "HEAD", CLOCK, "--format=%cd%x00%H %s")
        return _tagged(self.head_log, sid)

    def first_day(self, sid: str, title: str, rounds: Sequence[str]) -> str | None:
        """The day the work of subtask <sid> began: the first of its gate rounds (<rounds>)
        and of its commits. What another unit did under the same id (a re-plan reuses
        them) is not its own: nothing up to that unit's last close counts."""
        closes = self._own_closes(sid) or _tagged(self.log, sid)
        others = [d for d, sha in closes if self._another(sha, sid, title)]
        own = [d for d, sha in closes if not self._another(sha, sid, title)]
        floor = max(others, default="")
        first = min((d for d in [*rounds, *own] if d > floor), default=min(own, default=""))
        return first[:10] or None

    def _another(self, commit: str, sid: str, title: str) -> bool:
        """The plan at <commit> gives the id <sid> to a subtask with another title."""
        named = {t for lv, i, t in self.plan_at(commit) or () if lv == SUBTASK and i == sid}
        return bool(named) and title not in named

    def close_commit(self, sid: str, merged: bool, record: Path) -> str:
        """The commit that closed <sid>, "" when there is none: in this checkout's history
        or, once its task is merged, in the base's (every clone finds the same one; after
        a squash merge, the commit that brought its task's close <record>)."""
        rev = self.base if merged and self.base is not None else "HEAD"
        if rev not in self.subjects:
            rows = self._lines("log", rev, "--format=%H%x00%s")
            self.subjects[rev] = [(h, t) for h, _, t in (row.partition("\0") for row in rows)]
        tag = f"[{sid}]"
        found = next((sha for sha, subject in self.subjects[rev] if tag in subject), "")
        if found or rev == "HEAD":
            return found
        return (self._run("log", "-1", "--format=%H", rev, "--", str(record)) or "").strip()

    def merge(self, branch: str) -> tuple[str, int | None] | None:
        """(date, PR number) of the merge of `branch` into the base, from the subject of
        its merge commit (GitHub's or git's own)."""
        for date, subject in self.merges:
            pr = RE_PR_MERGE.match(subject)
            if pr and pr[2] == branch:
                return date, int(pr[1])
            local = RE_BRANCH_MERGE.match(subject)
            if local and local[1] == branch:
                return date, None
        return None

    def first_commit(self, branch: str) -> str | None:
        ref = self.ref(branch)
        if ref is None or self.base is None:
            return None
        dates = self._lines("log", "--format=%cs", f"{self.base}..{ref}")
        return min(dates) if dates else None

    def merged(self, branch: str) -> bool | None:
        """Did the branch reach the base? None when git cannot tell (no ref, no base)."""
        ref = self.ref(branch)
        if ref is None or self.base is None:
            return None
        return _harness.branch_merged(ref, self.base)

    def base_plan(self) -> tuple[set[PlanRow], list[PlanRow] | None] | None:
        """(level, plan id, title) of every unit in the base's feature_list.json, and
        its units in the mirror's order (None: not readable as a plan); None when git
        cannot tell (no base, no such file there, not readable)."""
        if self.base is None:
            return None
        sha = (self._run("rev-parse", "--verify", "-q", f"{self.base}^{{commit}}") or "").strip()
        if not sha:
            return None
        self.base_sha = sha  # the very commit the order was read from (base_current)
        text = self._run("show", f"{sha}:./{_harness.FEATURES_FILE.as_posix()}")
        units = plan_units(text) if text is not None else None
        return (units, plan_rows(text)) if units is not None and text is not None else None

    def in_base(self, path: Path) -> bool:
        """The last commit of <path> in this checkout is in the base's history: the
        record (a task's close) this checkout has is the one that reached the base."""
        last = (self._run("log", "-1", "--format=%H", "--", str(path)) or "").strip()
        if not last or self.base is None:
            return False
        if self._run("diff", "--quiet", "HEAD", "--", str(path)) is None:
            return False  # the record read is not the committed one (changed here)
        if self._run("diff", "--quiet", self.base, "--", str(path)) is None:
            return False  # the base holds another version of it now (replaced or removed)
        return self._run("merge-base", "--is-ancestor", last, self.base) is not None

    def origin_tip(self, branch: str) -> str | None:
        """The commit <branch> is at on origin right now (`git ls-remote`), "" when it
        is not there; None when origin does not answer."""
        if self.tips is not None and branch in self.tips:
            return self.tips[branch]
        out = self._run("ls-remote", "--heads", "origin", f"refs/heads/{branch}")
        tip = None if out is None else (out.split() or [""])[0]
        if self.tips is not None and tip is not None:
            self.tips[branch] = tip
        return tip

    def base_behind(self) -> bool | None:
        """The base read here is not origin's tip right now; None: cannot tell. False
        without an origin (one clone: its base is the only one)."""
        if self.base is None:
            return None
        shared = self.has_origin()
        if not shared:
            return shared
        tip = self.origin_tip(self.base.removeprefix("origin/"))
        return tip != self.base_sha if tip and self.base_sha else None

    def base_current(self) -> bool:
        """The base read here is origin's tip right now: a clone that has not fetched a
        merge never imposes an older plan's order."""
        return self.base_behind() is False

    def branch_behind(self, branch: str) -> bool | None:
        """origin has work of <branch> that this checkout does not (its other machine
        pushed it); None: cannot tell."""
        shared = self.has_origin()
        if not shared:
            return shared
        tip = self.origin_tip(branch)
        if not tip:  # gone from origin since (merged there): nobody can compare with it
            return None if tip is None or self._was_pushed(branch) else False
        return self._run("merge-base", "--is-ancestor", tip, "HEAD") is None

    def _was_pushed(self, branch: str) -> bool:
        """This clone knows <branch> from origin: its remote branch, or its upstream."""
        known = f"refs/remotes/origin/{branch}" in self.refs
        return known or self._run("config", "--get", f"branch.{branch}.merge") is not None

    def has_origin(self) -> bool | None:
        """A remote named origin; None when git cannot tell."""
        names = self._run("remote")
        return None if names is None else "origin" in names.split()

    def published_without(self, branch: str, title: str, level: str = SUBTASK) -> bool:
        """No other clone of <branch> can still plan a unit <title>: the branch is not
        on origin, or its plan there has none. False when git cannot tell."""
        shared = self.has_origin()
        tip = self.origin_tip(branch) if shared else ""
        if shared is None or tip is None:
            return False
        if not tip:
            return True
        units = self.plan_at(tip)
        return units is not None and not has_unit(units, title, level=level)

    def pushed(self, branch: str) -> bool:
        """<branch> exists on origin now (no fetch needed: someone pushed it). True when
        origin cannot be asked: no answer is no proof that nobody started."""
        return self.origin_tip(branch) != ""

    def carries(self, branch: str) -> bool:
        """This checkout holds <branch>'s work (its tip is in HEAD's history): a card
        of that branch may pass to this run's task (a renumbering on its own line)."""
        ref = self.ref(branch)
        return ref is not None and self._run("merge-base", "--is-ancestor", ref, "HEAD") is not None

    def base_had(self, level: str, title: str) -> bool:
        """The base's plan had, at some point, a unit of this level and title: a unit it
        no longer has was dropped there, not never added."""
        if self.base is None or not title:
            return False
        hits = self._title_commits(title, "--first-parent", self.base) or []
        return any(lv == level and t == title for units in self._plans(hits) for lv, _, t in units)

    def ever(self, task: str, title: str, rev: str, level: str = SUBTASK) -> bool | None:
        """The plan had a subtask <title> under a task <task> (or, with that level, a task
        <title>) at some commit of <rev>,
        merged branches included; None: git cannot tell, or one of the commits that
        touched the title holds no readable plan."""
        hits = self._title_commits(title, rev)
        if hits is None:
            return None
        known = True
        for commit in hits:  # each plan read once: a failed read stays unknown
            now, past = self.plan_at(commit), self.plan_at(f"{commit}^1")
            if any(has_unit(units or (), title, task, level) for units in (now, past)):
                return True
            # it wrote the title (the first plan has no parent to read) or removed it
            here = now is not None and has_unit(now, title, level=level)
            known = known and now is not None and (past is not None or here)
        return False if known else None

    def plan_unread(self) -> bool:
        """The base has a plan this run could not read (or git cannot tell)."""
        if self.base is None:
            return False
        out = self._run(
            "ls-tree", "--name-only", self.base, "--", _harness.FEATURES_FILE.as_posix()
        )
        return out is None or bool(out.strip())

    def abreast(self) -> bool:
        """This checkout holds all of the base's work, and the base is origin's tip."""
        if self._abreast is None:
            args = ("merge-base", "--is-ancestor", self.base_sha, "HEAD")
            merged = bool(self.base_sha) and self._run(*args) is not None
            self._abreast = merged and self.base_current()
        return self._abreast

    def whole(self) -> bool:
        """The clone has its full history (not a shallow one); False if git cannot tell."""
        return (self._run("rev-parse", "--is-shallow-repository") or "").strip() == "false"

    def had_unit(self, task: str, title: str, rev: str, level: str = SUBTASK) -> bool:
        """The plan had, at some commit of <rev>, a subtask <title> under a task titled
        <task>, or a task <title> (its id may have changed since). False also when git
        cannot tell."""
        if not task or not title:
            return False
        hits = self._title_commits(title, rev) or []
        return any(has_unit(units, title, task, level) for units in self._plans(hits))

    def dropped_on(self, branch: str, task: str, title: str, level: str = SUBTASK) -> bool | None:
        """origin's <branch> had, under <task>, a subtask <title> (or, with that level, a
        task <title>) and has it no more; None:
        git cannot tell (origin does not answer, has commits not fetched here, or no
        longer has a branch this clone knew: merged there, its history out of reach)."""
        tip = self.origin_tip(branch) if branch and self.has_origin() is not False else ""
        if not tip:
            return None if tip is None or self._was_pushed(branch) else False
        units = self.plan_at(tip)
        if units is None:
            return None
        if has_unit(units, title, level=level):
            return False
        return self.ever(task, title, tip, level)

    def never_committed(self, title: str) -> bool:
        """No commit this clone knows (every ref, and where they were) has the title in
        the plan. False when git cannot tell."""
        return self._title_commits(title, "--all", "--reflog") == []

    def _title_commits(self, title: str, *where: str) -> list[str] | None:
        """The latest commits of <where> that changed this title's text in the plan
        (`git log -S`); None when git fails."""
        # <title> is as a card shows it (one_line): one space for any run, one after an @
        shown = json.dumps(title.replace("\u2060", ""), ensure_ascii=False)[1:-1]
        words = [RE_ERE.sub(r"\\\g<0>", word) for word in shown.split()]
        text = "".join(f"{w}{BLANK}{'*' if w.endswith('@') else '+'}" for w in words[:-1])
        text += words[-1] if words else ""
        end = "" if len(title) >= TITLE_CUT else '[[:space:]]*"'
        needle = f'"title": "[[:space:]]*{text}{end}'
        args = ("-n", str(HISTORY_MAX), "--format=%H", "--pickaxe-regex", f"-S{needle}", *where)
        out = self._run("log", *args, "--", f"./{_harness.FEATURES_FILE.as_posix()}")
        return None if out is None else out.split()

    def first_with(self, level: str, plan_id: str, title: str) -> str | None:
        """When (`YYYY-MM-DD HH:MM`, the committer's clock) the first commit was, on any
        branch, whose plan has that unit under that number and title; None: git shows none."""
        path = f"./{_harness.FEATURES_FILE.as_posix()}"
        rows = self._lines("log", "--all", CLOCK, "--format=%cd%x00%H", "--", path)
        dated = sorted((when, sha) for when, _, sha in (row.partition("\0") for row in rows))
        unit = (level, plan_id, title)
        return next((when for when, sha in dated if unit in (self.plan_at(sha) or ())), None)

    def _plans(self, commits: Iterable[str]) -> Iterator[set[PlanRow]]:
        """The plan's units at each commit and at its parent (what it changed)."""
        for rev in (r for commit in commits for r in (commit, f"{commit}^1")):
            if units := self.plan_at(rev):
                yield units

    def plan_at(self, rev: str) -> set[PlanRow] | None:
        """The plan's units at a commit; None: no plan there, or not one to trust."""
        if rev not in self.plans:
            text = self._run("show", f"{rev}:./{_harness.FEATURES_FILE.as_posix()}")
            units = plan_units(text) if text is not None else None
            if units is None:
                return None  # maybe a failure: asked again
            self.plans[rev] = units
        return self.plans[rev]

    def last_touch(self, path: Path) -> str | None:
        out = self._run("log", "-1", "--format=%cs", "--branches", "--remotes", "--", str(path))
        date = (out or "").strip()
        return date if RE_DATE.match(date) else None


@dataclass(frozen=True)
class TaskFacts:
    status: str
    started: str | None
    finished: str | None
    known: bool = True  # False: the status hangs on a PR gh could not list
    merged: bool = False  # Closed with a positive proof of its merge into the base
    starts: dict[str, str | None] = field(default_factory=dict)  # subtask -> its first day


@dataclass(frozen=True)
class Extra:
    """The optional fields. releases: {phase: its release} (None: no approved release
    plan, no Release field); changelog: the tasks with a changelog fragment (None: the
    changelog is not activated, no Changelog field)."""

    releases: dict[str, str] | None = None
    changelog: set[str] | None = None
    viewer: str | None = None  # the login gh runs as (None: unknown, or a bot)
    branch: str | None = None  # the branch the run is on: its task is the run's own
    solo: bool = True  # not in a git repository: one person, every unit is its own


class PlanReader:
    """The plan (feature_list.json, progress/, git) as Units. Runs from the project root."""

    def __init__(
        self,
        data: dict[str, Any],
        cfg: _config.Config,
        git: GitFacts,
        prs: dict[str, PullRequest] | None,
        extra: Extra | None = None,
    ) -> None:
        self.data, self.cfg, self.git, self.prs = data, cfg, git, prs
        self.releases = extra.releases if extra else None
        self.changelog = extra.changelog if extra else None
        self.viewer = extra.viewer if extra else None
        self.branch = extra.branch if extra else None
        self.solo = extra.solo if extra else True
        self.areas = plan_status.plan_areas(data, cfg.areas)
        self.facts: dict[str, TaskFacts] = {}
        self.writer = _project_card.Writer(Path(), data, cfg, _project_card.Web(git))

    def units(self) -> list[Unit]:
        out: list[Unit] = []
        for phase in self.data.get("phases", []):
            pid = str(phase["id"])
            tasks = [t for t in self.data.get("features", []) if str(t["phase"]) == pid]
            task_units = [unit for t in tasks for unit in self._task(t, pid)]
            out.append(self._phase(phase, pid, tasks))
            out += task_units
        return out

    # tasks
    def _branch(self, tid: str) -> str:
        try:
            return _harness.task_branch(tid, self.cfg)
        except ValueError:
            return ""

    def _pr(self, branch: str) -> tuple[bool, PullRequest | None]:
        """(known, the PR): known is False when gh could not list the PRs and git has
        no merge either, so the PR field is left as it is."""
        merge = self.git.merge(branch) if branch else None
        found = self.prs.get(branch) if self.prs is not None and branch else None
        if found is None and merge and merge[1] is not None:
            found = PullRequest(merge[1], "MERGED")
        return (self.prs is not None or found is not None), found

    def _task(self, task: dict[str, Any], pid: str) -> list[Unit]:
        """The task's unit, then one per subtask (in the plan's order)."""
        tid = str(task["id"])
        subs = [_leaf(s, pid) for s in task.get("subtasks") or []]
        branch = self._branch(tid)
        known, pr = self._pr(branch)
        facts = self._task_facts(tid, pid, subs, branch, pr)
        self.facts[tid] = facts
        own = self.solo or (bool(branch) and branch == self.branch)
        done = sum(_harness.complete(s) for s in subs)
        values: dict[str, Value] = {
            "Status": facts.status,  # dropped below when unknown: left as it is
            "Level": TASK,
            "Phase": pid,
            "Subtasks": f"{done}/{len(subs)}" if subs else None,
            **_gate_values(history_rounds([tid, *(str(s["id"]) for s in subs)])),
            "Started": facts.started,
            "Finished": facts.finished,
            "Plan ID": tid,
        }
        if known:
            values["PR"] = f"#{pr.number}" if pr else None
        if not facts.known:
            del values["Status"]
        if self.cfg.areas:
            values["Area"] = self.areas.get(tid, _config.GENERAL)
        self._extra(values, pid, tid)
        title = one_line(str(task.get("title", "")))
        lines = [checklist_row(_harness.complete(s), s["id"], s["name"]) for s in subs]
        raw = task.get("subtasks") or []
        works = [(s, self._work(s, tid, facts.merged, pr)) for s in raw]
        story = self.writer.task(task, _project_card.Work(pr=pr.number if pr else None), works)
        lines = [*story, *(["**Checklist**", *lines] if lines else [])]
        body = _body(f"Task {tid} of phase {pid}.", lines, TASK, tid, branch)
        unit = Unit(
            TASK,
            tid,
            title,
            item_title(TASK, tid, title),
            body,
            branch,
            pr.number if pr else None,
            values,
            self._assignee(facts.status, pr, own),
            own,
            facts.merged,
        )
        return [unit, *(self._subtask(w, unit, facts, pr, known) for w in works)]

    def _work(
        self, raw: dict[str, Any], tid: str, merged: bool, pr: PullRequest | None
    ) -> _project_card.Work:
        """What git says of a subtask's work (a baseline one has no close commit)."""
        done = raw.get("status") == "done"
        sha = self.git.close_commit(str(raw["id"]), merged, _harness.task_close(tid))
        return _project_card.Work(sha if done else "", pr.number if pr else None)

    def _subtask(
        self,
        work_of: tuple[dict[str, Any], _project_card.Work],
        task: Unit,
        facts: TaskFacts,
        pr: PullRequest | None,
        known: bool,
    ) -> Unit:
        """A subtask's row: its task's branch, PR, owner and licence; the fields that
        mean nothing on a subtask (Subtasks, Changelog) stay empty."""
        raw, work = work_of
        pid = str(task.values["Phase"])
        sub = _leaf(raw, pid)
        sid = str(sub["id"])
        status = _subtask_status(sub, facts)
        closes = self.git.own_close_dates(sid) if _harness.complete(sub) else []
        values: dict[str, Value] = {
            "Status": status,
            "Level": SUBTASK,
            "Phase": pid,
            "Subtasks": None,
            **_gate_values(history_rounds([sid])),
            "Started": facts.starts.get(sid),
            "Finished": closes[-1] if closes else None,  # the latest: an id can be reused
            "Plan ID": sid,
        }
        if known:
            values["PR"] = task.values.get("PR")
        if status is None:
            del values["Status"]
        if self.cfg.areas:
            files = [str(f) for f in raw.get("files") or []]
            values["Area"] = plan_status.task_area(files, self.cfg.areas) or _config.GENERAL
        self._extra(values, pid, None)
        title = one_line(str(sub["name"]))
        story = self.writer.subtask(raw, work)
        body = _body(f"Subtask {sid} of task {task.plan_id}.", story, SUBTASK, sid, task.branch)
        return Unit(
            SUBTASK,
            sid,
            title,
            item_title(SUBTASK, sid, title),
            body,
            task.branch,
            task.pr,
            values,
            self._assignee(status or "", pr, task.own),
            task.own,
            task.merged,
            task.plan_id,
        )

    def _assignee(self, status: str, pr: PullRequest | None, own: bool) -> str | None:
        """Its PR's author; with no PR (and the PRs listed: one could hide otherwise)
        and the task under way on the run's own branch, the login gh runs as; else
        nobody (another person's task is never given to whoever runs the sync)."""
        if pr is not None:
            return pr.author
        if self.prs is None or status not in ASSIGNABLE or not own:
            return None
        return self.viewer

    def _task_facts(
        self, tid: str, pid: str, subs: list[dict[str, Any]], branch: str, pr: PullRequest | None
    ) -> TaskFacts:
        closes = [d for s in subs for d in self.git.own_close_dates(str(s["id"]))]
        first = self.git.first_commit(branch)
        days = {str(s["id"]): self._first_day(s) for s in subs}
        started = min((d for d in [first, *days.values()] if d), default=None)
        starts = {str(s["id"]): days[str(s["id"])] for s in subs if _progress([s]) != PLANNED}
        proof = self._merge_proof(branch, pr)
        merged = proof if proof is not None else pr is None or pr.state != "OPEN"
        status = _task_status(subs, tid, pid, merged, pr)
        if status not in (DONE, CLOSED):
            return TaskFacts(status, started, None, starts=starts)
        # Without the PR list, an open PR could still make it In review: only git's proof
        # of the merge decides then.
        known = self.prs is not None or proof is True
        merge = self.git.merge(branch) if branch and status == CLOSED else None
        finished = (
            (merge[0] if merge else None)
            or self.git.last_touch(_harness.task_close(tid))
            or max(closes, default=None)
        )
        # A licence to rewrite another person's card: this checkout's close record of
        # the task is in the base (never a merge of an older task's same branch name).
        merged = status == CLOSED and proof is True and self.git.in_base(_harness.task_close(tid))
        return TaskFacts(status, started, finished, known, merged, starts)

    def _first_day(self, sub: dict[str, Any]) -> str | None:
        """When a subtask's work began (a planned one: only what a commit shows)."""
        planned = _progress([sub]) == PLANNED
        sid, title = str(sub["id"]), plan_unit(SUBTASK, {**sub, "title": sub["name"]})[2]
        rounds = [] if planned else history_rounds([sid])
        return self.git.first_day(sid, title, _stamps(rounds))

    def _merge_proof(self, branch: str, pr: PullRequest | None) -> bool | None:
        """Did the task's work reach the base? None when neither GitHub nor git can tell
        (no branch left: deleted after its merge, or never pushed)."""
        merged_pr = pr is not None and pr.state == "MERGED"
        if merged_pr and pr is not None and self.git.is_base(pr.base):
            return True
        if branch and self.git.merge(branch):
            return True
        merged = self.git.merged(branch)
        if merged is None and merged_pr:
            return False  # merged into another branch (staging...), not the base
        return merged

    def _extra(self, values: dict[str, Value], pid: str, tid: str | None) -> None:
        """Release (the phase's, from the approved release plan) and Changelog (a task
        whose fragment exists in changelog.d/ or was consolidated into CHANGELOG.md)."""
        if self.releases is not None:
            values[RELEASE] = self.releases.get(pid)
        if self.changelog is not None:
            values[CHANGELOG] = None if tid is None else YES if tid in self.changelog else NO

    # phases
    def _phase(self, phase: dict[str, Any], pid: str, tasks: list[dict[str, Any]]) -> Unit:
        subs = [_leaf(s, pid) for t in tasks for s in t.get("subtasks") or []]
        facts = [self.facts[str(t["id"])] for t in tasks if str(t["id"]) in self.facts]
        status = _phase_status(pid, subs, [f.status for f in facts])
        known = status not in (DONE, CLOSED) or all(f.known for f in facts)
        started = min((f.started for f in facts if f.started), default=None)
        finished = None
        if status in (DONE, CLOSED):
            finished = self.git.last_touch(_harness.phase_close(pid)) or max(
                (f.finished for f in facts if f.finished), default=None
            )
        done = sum(_harness.complete(s) for s in subs)
        rounds = [replace(r, fid=pid) for r in history_rounds([f"phase-{pid}", pid])]
        values: dict[str, Value] = {
            "Status": status,
            "Level": PHASE,
            "Phase": pid,
            "Subtasks": f"{done}/{len(subs)}" if subs else None,
            **_gate_values(rounds),
            "PR": None,
            "Started": started,
            "Finished": finished,
            "Plan ID": pid,
        }
        if not known:
            del values["Status"]
        if self.cfg.areas:
            values["Area"] = None
        self._extra(values, pid, None)
        title = one_line(str(phase.get("title", "")))
        lines = [checklist_row(_task_complete(t, pid), t["id"], t.get("title", "")) for t in tasks]
        body = _body(f"Phase {pid}.", lines, PHASE, pid)
        shown = item_title(PHASE, pid, title)
        checks = tuple(
            (line[CHECK_PREFIX:], sum(_harness.complete(_leaf(s, pid)) for s in own), len(own))
            for line, own in zip(lines, (t.get("subtasks") or [] for t in tasks), strict=True)
        )
        return Unit(PHASE, pid, title, shown, body, values=values, own=self.solo, checks=checks)


def _leaf(sub: dict[str, Any], pid: str) -> dict[str, Any]:
    return {
        "id": sub["id"],
        "status": sub.get("status", "pending"),
        "phase": pid,
        "issue": "",
        "name": str(sub.get("title", "")),
    }


def _subtask_status(sub: dict[str, Any], task: TaskFacts) -> str | None:
    """Planned / In progress like a task; complete: Done, Closed once its task is.
    None (left as it is) when the task's own status hangs on a PR gh could not list."""
    early = _progress([sub])
    if early:
        return early
    if not task.known and task.status in (DONE, CLOSED):
        return None
    return CLOSED if task.status == CLOSED else DONE


def checklist_row(done: bool, ident: object, title: object) -> str:
    """A checklist line; the plan's title is literal text, never Markdown."""
    label = _project_card.literal(str(title))
    return f"- [{'x' if done else ' '}] {one_line(str(ident), 40)} {label}"


def _task_complete(task: dict[str, Any], pid: str) -> bool:
    subs = [_leaf(s, pid) for s in task.get("subtasks") or []]
    return bool(subs) and all(_harness.complete(s) for s in subs)


def keep_advance(unit: Unit, card: Card, item: Item | None) -> tuple[Unit, bool]:
    """A phase with what other checkouts put on its card: a task ticked there of which
    this one sees nothing done stays ticked and counted, the count never goes down and
    the earlier start stays. Also whether this checkout ticks a task the card lacks, or
    counts more than it: if the card is further on in status, only its checklist and count
    are its to change."""
    if item is None:
        return unit, False
    ticked = {row[CHECK_PREFIX:] for row in item.body.splitlines() if row.startswith("- [x] ")}
    added = any(t and done == t and line not in ticked for line, done, t in unit.checks)
    total = sum(t for _, _, t in unit.checks)
    kept = [(line, t) for line, done, t in unit.checks if not done and line in ticked]
    body = unit.body
    for line, _ in kept:
        body = body.replace(f"- [ ] {line}\n", f"- [x] {line}\n")
    values = dict(unit.values)
    if total:
        count = sum(done for _, done, _ in unit.checks) + sum(t for _, t in kept)
        # a count the card is behind: a run that ticked but could not write it
        added = added or 0 <= card.done < count
        count = max(count, card.done)
        values["Subtasks"] = f"{count}/{max(total, count)}"
    started = [d for d in (values.get("Started"), item.values.get("started")) if d]
    if started:
        values["Started"] = min(str(d) for d in started)
    mine = values.get("Status")
    mine = mine if isinstance(mine, str) else None
    if added and _progress_index(mine) < _progress_index(card.status):
        values = {k: v for k, v in values.items() if k == "Subtasks"}
    return replace(unit, body=body, values=values), added


def item_title(level: str, plan_id: str, title: str) -> str:
    """The item's title for a plan unit: `1.2 <title>`, `1.2.3 <title>` or `Phase 01 —
    <title>`."""
    head = f"Phase {plan_id} — " if level == PHASE else f"{plan_id} "
    return one_line(f"{head}{one_line(title)}")


def bare_title(level: str, plan_id: str, shown: str) -> str:
    """An item's title without its id prefix: what pairs by title (one normalization,
    the item's own, on both sides: a long or odd title compares equal to itself)."""
    head = f"Phase {plan_id} — " if level == PHASE else f"{plan_id} "
    return shown.removeprefix(head)


def marker(level: str, plan_id: str, branch: str = "", parent: str = "") -> str:
    """The unit's identity in its item's body (an HTML comment, not rendered): how any
    clone finds the card again, with no map. A task's carries its branch (a pairing
    key that survives a renumbering), a subtask's its task's branch (its owner), when
    the branch name is plain enough, and its task's card (the item id: a subtask pairs
    only under its own task's card)."""
    plain = level in (TASK, SUBTASK) and RE_PLAIN_BRANCH.fullmatch(branch)
    where = f" branch={branch}" if plain else ""
    if level == SUBTASK and RE_NODE_ID.fullmatch(parent):
        where += f" parent={parent}"
    return f"<!-- project-sync: {level} {one_line(plan_id, 40)}{where} -->"


def with_parent(unit: Unit, parent: str) -> Unit:
    """A subtask's unit whose body names its task's card (known once paired or made)."""
    if unit.level != SUBTASK or not parent:
        return unit
    plain = marker(unit.level, unit.plan_id, unit.branch)
    body = unit.body.removesuffix(plain) + marker(unit.level, unit.plan_id, unit.branch, parent)
    return replace(unit, body=body) if unit.body.endswith(plain) else unit


def _body(head: str, lines: list[str], level: str, plan_id: str, branch: str = "") -> str:
    while lines and not lines[-1]:
        lines = lines[:-1]
    parts = [head, "", *lines, ""] if lines else [head, ""]
    return "\n".join([*parts, f"_{NOTICE}_", marker(level, plan_id, branch)])


def _progress(subs: list[dict[str, Any]]) -> str | None:
    """Planned / In progress while not every subtask is complete, else None."""
    if subs and all(_harness.complete(s) for s in subs):
        return None
    started = any(s["status"] in ("in_progress", "done") or _harness.complete(s) for s in subs)
    return IN_PROGRESS if started else PLANNED


def _task_status(
    subs: list[dict[str, Any]], tid: str, pid: str, merged: bool, pr: PullRequest | None
) -> str:
    early = _progress(subs)
    if early:
        return early
    if not _harness.task_closed(tid, pid) or (pr is not None and pr.state == "OPEN"):
        return IN_REVIEW
    return CLOSED if merged else DONE


def _phase_status(pid: str, subs: list[dict[str, Any]], tasks: list[str]) -> str:
    early = _progress(subs)
    if early:
        return early
    if not _harness.phase_closed(pid):
        return IN_REVIEW
    return CLOSED if all(t == CLOSED for t in tasks) else DONE


# ── the release plan and the changelog ───────────────────────────────────────


@dataclass(frozen=True)
class ReleasePlan:
    """The approved, sealed release plan: its releases and {phase: its release}."""

    releases: tuple[_release_table.Release, ...]
    phases: dict[str, str]


def release_plan(root: Path, phases: Sequence[str]) -> ReleasePlan | None:
    """The release plan when it is approved and sealed with `applies: yes`; else None,
    with a line saying why (none at all without docs/releases.md). Its rows off the
    grammar and its phases in no release only warn."""
    doc = _releases.DOC
    text = _approved_text(root)
    if text is None:
        return None
    applies = _release_table.applies(text)
    if applies is False:
        say("SKIP", f"project-sync: releases do not apply ({doc}): no Release field, no milestones")
        return None
    if applies is None:
        say("WARN", f"project-sync: {doc} has no `- applies:` yes|no: no milestones", sys.stderr)
        return None
    table = _release_table.parse(text)
    owners, coverage = _release_table.phase_releases(table, phases)
    for warning in [*table.warnings, *coverage]:
        say("WARN", f"project-sync: {doc}: {one_line(warning, ERR_MAX)}", sys.stderr)
    return ReleasePlan(table.releases, owners)


def _approved_text(root: Path) -> str | None:
    """docs/releases.md when it is approved and sealed (the very text the seal was
    checked against), else None with a line saying why (none without the file)."""
    doc = _releases.DOC
    before = _read(root / doc)
    state = _releases.state(root)
    if state == _releases.MISSING:
        return None
    if state == _releases.CHANGED:
        say(
            "WARN",
            f"project-sync: {doc} changed since it was approved: the Release field and the "
            "milestones are left as they are until the releases gate approves it again",
            sys.stderr,
        )
        return None
    if state != _releases.OK_STATE:
        say(
            "SKIP",
            f"project-sync: the release plan ({doc}) is not approved and sealed "
            f"({_releases.LABELS[state]}): no Release field nor milestones yet",
        )
        return None
    text = _read(root / doc)
    if text != before:
        say("WARN", f"project-sync: {doc} changed while it was read: run again", sys.stderr)
        return None
    return text


def changelog_tasks(root: Path) -> set[str] | None:
    """The tasks whose changelog fragment exists (changelog.d/<N.M>.md, or already
    consolidated into CHANGELOG.md); None when the changelog is not activated."""
    if not _changelog.activated(root):
        return None
    return {p.stem for p in _changelog.fragment_paths(root)} | _changelog.consolidated(root)


# ── the map item -> plan unit (in git) ───────────────────────────────────────


@dataclass(frozen=True)
class Entry:
    project: str
    item: str
    level: str
    plan_id: str
    title: str
    branch: str = ""
    pr: int | None = None
    superseded: bool = False
    # Proofs a deletion asks for, absent from an entry without them (as before them):
    digest: str = ""  # fingerprint of what the sync last left on the card
    planned: bool = False  # Superseded by this clone while nobody had started it

    def as_json(self) -> str:
        data = {"schema": MAP_SCHEMA, **self.__dict__}
        data = {k: v for k, v in data.items() if v or k not in OPTIONAL_KEYS}
        return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


OPTIONAL_KEYS = ("digest", "planned")
STARTED = "started"  # in place of a fingerprint, for good: this clone saw its work begun


def fingerprint(title: str, body: str, values: Mapping[str, Value]) -> str:
    """A card's title, text (line ends and margins aside) and field values, its Status
    aside (it changes from Planned to Superseded)."""
    aside = ("title", "status")
    kept = {k.casefold(): str(v) for k, v in values.items() if v not in (None, "")}
    rows = sorted([k, v] for k, v in kept.items() if k not in aside)
    return hashlib.sha256(json.dumps([title, _normal(body), rows]).encode()).hexdigest()


def _digest(unit: Unit) -> str:
    """The fingerprint a deletion asks for: only of a task or subtask nobody has started
    (STARTED: somebody has; a phase, never deleted, has none)."""
    if unit.level not in DELETABLE:
        return ""
    if unit.values.get("Status") != PLANNED:
        return STARTED
    return fingerprint(unit.item_title, unit.body, unit.values)


def read_entry(path: Path) -> Entry:
    """One map file as an Entry, or SyncError (also the close manifest's test of a map
    file, _close_scope)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        raise SyncError(f"{path}: unreadable map entry ({exc}); fix or remove it") from exc
    return parse_entry(text, path.stem, str(path))


def parse_entry(text: str, stem: str, where: str) -> Entry:
    """A map entry's text as an Entry, or SyncError: the shape the sync writes, exactly,
    for the file named <stem>.json."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise SyncError(f"{where}: unreadable map entry ({exc}); fix or remove it") from exc
    keys = {"schema", "project", "item", "level", "plan_id", "title", "branch", "pr", "superseded"}
    ok = (
        isinstance(data, dict)
        and set(data) - set(OPTIONAL_KEYS) == keys
        and isinstance(data.get("digest", ""), str)
        and isinstance(data.get("planned", False), bool)
        and data["schema"] == MAP_SCHEMA
        and all(
            isinstance(data[k], str)
            for k in ("project", "item", "level", "plan_id", "title", "branch")
        )
        and (
            data["pr"] is None or (isinstance(data["pr"], int) and not isinstance(data["pr"], bool))
        )
        and isinstance(data["superseded"], bool)
        and data["item"] == stem
        and data["level"] in LEVELS
    )
    if not ok:
        raise SyncError(f"{where}: invalid map entry; fix or remove it")
    data.pop("schema")
    return Entry(**data)


def map_dir(root: Path) -> Path:
    """progress/project_items/, never through a symbolic link: a link could send the
    map's writes and deletions out of the checkout."""
    for path in (root / "progress", root / MAP_DIR):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise SyncError(f"{path} is not a plain directory: the map must live in one")
    return root / MAP_DIR


def load_map(root: Path) -> list[Entry]:
    folder = map_dir(root)
    if not folder.is_dir():
        return []
    # iterdir, not glob: an unreadable directory raises instead of reading as empty
    paths = sorted(p for p in folder.iterdir() if p.suffix == ".json")
    links = [p.name for p in paths if p.is_symlink() or not p.is_file()]
    if links:
        raise SyncError(f"{folder}: {', '.join(links)} not a regular file; fix or remove it")
    return [read_entry(p) for p in paths]


def write_entry(root: Path, entry: Entry) -> None:
    """Atomic: a crash leaves the old file or the new one, never half of one. The
    temporary file is created exclusively in the map directory (no link followed)."""
    if not RE_NODE_ID.fullmatch(entry.item):
        raise SyncError(f"refusing a map entry for item id {entry.item!r}")
    folder = map_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    ignore_itself(folder)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=f"{TMP_PREFIX}{entry.item}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(entry.as_json())
        os.replace(tmp, folder / f"{entry.item}.json")
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def ignore_itself(folder: Path) -> None:
    """The map is each clone's own memory, never shared: its directory ignores itself
    in git (a `.gitignore` of `*`, itself included), with no edit to the project's own
    .gitignore. Anything else there (empty, other rules, a link) is replaced
    atomically; a directory there is a failure. Entries a project committed before
    stay tracked (git keeps them)."""
    path = folder / ".gitignore"
    if path.is_dir() and not path.is_symlink():
        raise SyncError(f"{path} is a directory: remove it (the map's own ignore file)")
    if path.is_file() and not path.is_symlink() and _read(path) == IGNORE_ALL:
        return
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=f"{TMP_PREFIX}gitignore.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(IGNORE_ALL)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)  # a link there is replaced, never followed
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def remove_entry(root: Path, entry: Entry) -> None:
    (map_dir(root) / f"{entry.item}.json").unlink(missing_ok=True)


def sweep_temporary(root: Path) -> None:
    """Remove the temporary map files of a killed run (their exact mkstemp shape,
    untracked regular files only): left there, the close would see them as foreign."""
    folder = map_dir(root)
    tracked = _tracked_names(root)
    if not folder.is_dir() or tracked is None:
        return
    for path in folder.iterdir():
        if path.name in tracked or not RE_MAP_TMP.fullmatch(path.name):
            continue
        if path.is_file() and not path.is_symlink():
            LOG.info("event=sweep path=%s", path.name)
            path.unlink(missing_ok=True)


def _tracked_names(root: Path) -> set[str] | None:
    """Names under the map in the index or in HEAD; empty outside a git repository;
    None when git cannot tell (then nothing is swept)."""
    if _git_path(root, LOCK_NAME) is None:
        return set()
    names: set[str] = set()
    for args in (
        ("ls-files", "-z", "--", MAP_DIR.as_posix()),
        ("ls-tree", "-r", "-z", "--name-only", "HEAD", "--", MAP_DIR.as_posix()),
    ):
        res = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
        unborn = args[0] == "ls-tree" and not _has_head(root)
        if res.returncode != 0 and not unborn:
            return None
        names |= {Path(p).name for p in res.stdout.split("\0") if p}
    return names


def _has_head(root: Path) -> bool:
    res = subprocess.run(
        ["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=root, capture_output=True, check=False
    )
    return res.returncode == 0


@dataclass(frozen=True)
class Card:
    """A Project item the mirror made, as the Project shows it: its identity comes from
    the item alone (the body's marker, else its Level and Plan ID fields), never from a
    clone's map."""

    item: str
    level: str
    plan_id: str
    title: str  # the plan title (the item's title without its id prefix)
    branch: str = ""
    pr: int | None = None
    superseded: bool = False
    status: str | None = None
    done: int = -1  # its Subtasks' done count (-1: none)
    started: bool = False  # its Started field is set (someone's work began)
    names: tuple[tuple[str, str, str, str], ...] = ()  # (level, id, branch, parent) per marker
    parent: str = ""  # a subtask's: its task's card (the item id in its marker)

    @property
    def conflict(self) -> bool:
        """Its body names several units (a marker pasted by hand): never touched."""
        return len(set(self.names)) > 1

    @property
    def begun(self) -> bool:
        """The card shows somebody's work: a Status past Planned, a Started, a PR or a
        subtask done."""
        shown = self.started or self.pr is not None or self.done > 0
        return shown or _progress_index(self.status) > 0


def card_of(item: Item) -> Card | None:
    """The mirror's card in a Project item, or None (an item the mirror never made)."""
    found = list(RE_MARKER.finditer(item.body))
    level_value, plan_value = item.values.get("level"), item.values.get("plan id")
    if found:
        level, plan_id, branch = found[-1][1], found[-1][2], found[-1][3] or ""
    elif isinstance(level_value, str) and isinstance(plan_value, str):
        level = next((lv for lv in LEVELS if lv.casefold() == level_value.casefold()), "")
        plan_id, branch = plan_value, ""
    else:
        return None
    if not level or not RE_PLAN_ID.fullmatch(plan_id) or not RE_NODE_ID.fullmatch(item.id):
        return None
    title = bare_title(level, plan_id, item.title)
    status = item.values.get("status")
    status = status if isinstance(status, str) and status else None
    return Card(
        item.id,
        level,
        plan_id,
        title,
        branch,
        _pr_number(item.values.get("pr")),
        status is not None and status.casefold() == SUPERSEDED.casefold(),
        status,
        _done(item.values.get("subtasks")),
        item.values.get("started") not in (None, ""),
        tuple((m[1], m[2], m[3] or "", m[4] or "") for m in found),
        (found[-1][4] or "") if found else "",
    )


def cards_under(
    task: Card, items: Iterable[Item], known: Mapping[str, Entry], gone: Iterable[str] = ()
) -> list[str]:
    """The items (but <gone>) that are, or could be, subtask cards of <task>: any of their
    markers names its card, a subtask card is of the task's branch, or one without its marker
    has an id of the task's. One nobody can read any more: what its title, or this clone's
    map (<known>, by item), says."""
    aside, out = {*gone, task.item}, []
    for item in (i for i in items if i.id not in aside):
        found = card_of(item)
        named = any(m[4] == task.item for m in RE_MARKER.finditer(item.body))
        sub = found is not None and found.level == SUBTASK
        lost = found is None and _was_of(item, known.get(item.id), task)
        if named or lost or (sub and found is not None and _could_be_of(found, task)):
            out.append(item.id)
    return out


def _was_of(item: Item, entry: Entry | None, task: Card) -> bool:
    """An item that is no card any more has the number of a subtask of <task>, or this
    clone paired it with one."""
    if re.match(rf"{re.escape(task.plan_id)}\.\d+(?!\S)", item.title):
        return True
    if entry is None or entry.level != SUBTASK:
        return False
    same = bool(entry.branch) and entry.branch == task.branch
    return same or entry.plan_id.rpartition(".")[0] == task.plan_id


def _could_be_of(sub: Card, task: Card) -> bool:
    """A subtask card whose marker does not name <task>'s card may still be its own."""
    if sub.branch and sub.branch == task.branch:
        return True
    return not sub.parent and sub.plan_id.rpartition(".")[0] == task.plan_id


def _pr_number(value: Value) -> int | None:
    found = RE_PR_VALUE.match(value) if isinstance(value, str) else None
    return int(found[1]) if found else None


def _done(value: Value) -> int:
    found = RE_SUBTASKS.match(value) if isinstance(value, str) else None
    return int(found[1]) if found else -1


PlanRow = tuple[str, str, str]  # (level, plan id, title): a unit as plans compare


def plan_rows(text: str) -> list[PlanRow] | None:
    """A feature_list.json's units in the order PlanReader.units gives them (each
    phase, its tasks, under each task its subtasks), or None when it is no plan."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    phases = data.get("phases") if isinstance(data, dict) else None
    tasks = data.get("features") if isinstance(data, dict) else None
    if not isinstance(phases, list) or not isinstance(tasks, list):
        return None
    rows = [r for r in [*phases, *tasks] if isinstance(r, dict) and "id" in r]
    if len(rows) != len(phases) + len(tasks):
        return None
    out: list[PlanRow] = []
    for phase in phases:
        out.append(plan_unit(PHASE, phase))
        for task in (t for t in tasks if str(t.get("phase")) == str(phase["id"])):
            out.append(plan_unit(TASK, task))
            subs = task.get("subtasks") or []
            if not isinstance(subs, list) or not all(
                isinstance(s, dict) and "id" in s for s in subs
            ):
                return None
            out += [plan_unit(SUBTASK, sub) for sub in subs]
    return out


def plan_units(text: str) -> set[PlanRow] | None:
    """(level, plan id, title) of a feature_list.json's phases, tasks and subtasks, or
    None: a plan git cannot read whole is an unknown plan."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    phases, tasks = (_dig(data, key) for key in ("phases", "features"))
    # a task without the key has no subtasks; any other shape is unknown
    owners = [t for t in tasks if isinstance(t, dict)] if isinstance(tasks, list) else []
    subs = [t.get("subtasks", []) for t in owners]
    out: set[PlanRow] = set()
    for level, rows in ((PHASE, phases), (TASK, tasks), *((SUBTASK, s) for s in subs)):
        if not isinstance(rows, list) or not all(_named(row) for row in rows):
            return None
        out |= {plan_unit(level, row) for row in rows}
    return out


def _named(row: object) -> bool:
    """A plan row that says which unit it is: without its title nobody can tell."""
    title = _dig(row, "title")
    return isinstance(row, dict) and "id" in row and isinstance(title, str) and bool(title.strip())


def plan_unit(level: str, row: dict[str, Any]) -> tuple[str, str, str]:
    pid = str(row["id"])
    shown = item_title(level, pid, str(row.get("title", "")))
    return level, pid, bare_title(level, pid, shown)


def has_unit(
    units: Iterable[PlanRow], title: str, task: str | None = None, level: str = SUBTASK
) -> bool:
    """A subtask (or a task) <title>, whatever its id; with <task>, a subtask under a task
    of that title."""
    rows = list(units)
    if level == TASK:
        return any(lv == TASK and t == title for lv, _, t in rows)
    owners = {i for lv, i, t in rows if lv == TASK and t == task}
    found = [i.rpartition(".")[0] for lv, i, t in rows if lv == SUBTASK and t == title]
    return bool(found) if task is None else bool(owners & set(found))


@dataclass(frozen=True)
class Pairing:
    paired: dict[int, Card]  # plan unit (by index) -> its card
    ambiguous: dict[int, list[str]]  # plan unit -> the cards it cannot choose among
    left: list[Card]  # the cards no unit took


def _title(unit: Unit) -> str:
    return bare_title(unit.level, unit.plan_id, unit.item_title)


Matcher = Callable[[Unit, Card], bool]
MATCHERS: tuple[Matcher, ...] = (
    # 1) the task's PR: its work
    lambda u, c: u.level == TASK == c.level and u.pr is not None and c.pr == u.pr,
    # 2) the title at the same level (a Plan ID alone, with another title, never pairs)
    lambda u, c: u.level == c.level and bool(c.title) and _title(u) == c.title,
    # 3) the task's branch (a renamed task with a stable branch, `feat/{ticket}`): after
    # the title, so a branch name a renumbering reuses (`feat/{task}`) never wins
    lambda u, c: u.level == TASK == c.level and bool(u.branch) and c.branch == u.branch,
    # 4) a card whose title the Project does not show: its Plan ID field
    lambda u, c: u.level == c.level and not c.title and c.plan_id == u.plan_id,
)


def _ids(card: Card) -> set[tuple[str, str]]:
    return {(level, plan_id) for level, plan_id, *_ in card.names}


def _without_conflicts(units: Sequence[Unit], found: Pairing) -> Pairing:
    """A card whose body names several units (a marker pasted by hand) is never
    touched: every unit it names, or that paired with it, is ambiguous (WARN: never
    a new card for it either), and the card is never superseded."""
    conflicts = [c for c in [*found.paired.values(), *found.left] if c.conflict]
    paired = {i: c for i, c in found.paired.items() if not c.conflict}
    ambiguous = dict(found.ambiguous)
    for i, unit in enumerate(units):
        named = [c.item for c in conflicts if (unit.level, unit.plan_id) in _ids(c)]
        claimed = [c.item for c in conflicts if found.paired.get(i) == c]
        if i not in paired and (named or claimed):
            ambiguous.setdefault(i, sorted({*named, *claimed}))
    return Pairing(paired, ambiguous, [c for c in found.left if not c.conflict])


def _rank(unit: Unit, card: Card) -> tuple[bool, bool, bool, bool]:
    """Lower is closer: a live card, (a subtask) its task card's branch, the same plan
    id, the same title. Subtasks of two tasks often share a title ("Tests")."""
    other = unit.level == SUBTASK and card.branch != unit.branch
    return (card.superseded, other, card.plan_id != unit.plan_id, card.title != _title(unit))


def pair_plan(units: Sequence[Unit], cards: Sequence[Card]) -> Pairing:
    """pair(), phases and tasks first, then the subtasks: a subtask pairs only with a
    card under its own task's card (the parent in its marker), ranking closest the
    cards of the branch that task card carries (two tasks' subtasks often share a
    title, and a renumbering can hand one task's subtask id to the other). A subtask
    of a task with a new card takes no card. The subtasks of an ambiguous task are
    ambiguous too, and the cards under its candidate cards are held (never paired nor
    superseded). A subtask card that names no task card (its marker lost: a draft
    turned into an issue) is never touched, and a unit it could be is ambiguous. Pure."""
    upper = [i for i, u in enumerate(units) if u.level != SUBTASK]
    tops = [units[i] for i in upper]
    # a card with several markers goes to the first pass whatever its last marker says:
    # a task it names is ambiguous there, and the cards under it are held
    above = [c for c in cards if c.level != SUBTASK or c.conflict]
    first = _disputed(tops, _without_conflicts(tops, pair(tops, above)), cards)
    tasks = {units[i].plan_id: k for k, i in enumerate(upper) if units[i].level == TASK}
    unsure = {item for found in first.ambiguous.values() for item in found}  # task cards
    unsure |= {c.item for c in cards if c.conflict}  # whatever its markers say
    subs = [c for c in cards if c.level == SUBTASK and not c.conflict]
    held = [c for c in subs if c.parent in unsure]
    orphans = [c for c in subs if not c.parent]
    ambiguous = {upper[j]: found for j, found in first.ambiguous.items()}
    lower: list[int] = []
    for i, unit in enumerate(units):
        k = tasks.get(unit.parent) if unit.level == SUBTASK else None
        if k is not None and k in first.ambiguous:
            under = [c.item for c in held if c.parent in first.ambiguous[k]]
            ambiguous[i] = sorted(under or first.ambiguous[k])
        elif unit.level == SUBTASK:
            lower.append(i)
    free = [c for c in subs if c.parent and c.parent not in unsure]
    second = pair([_view(units[i], tasks, first) for i in lower], free)
    paired = {upper[j]: c for j, c in first.paired.items()}
    paired.update({lower[j]: c for j, c in second.paired.items()})
    ambiguous.update({lower[j]: found for j, found in second.ambiguous.items()})
    conflicts = [c for c in cards if c.conflict]
    for i in (i for i in lower if i not in paired and i not in ambiguous):
        named = [c.item for c in conflicts if (SUBTASK, units[i].plan_id) in _ids(c)]
        could = [c.item for c in orphans if _could_be(units[i], c)]
        if named or could:
            ambiguous[i] = sorted({*named, *could})  # its card may be one: no second card
    left = sorted([*first.left, *second.left], key=lambda c: c.item)
    return Pairing(paired, ambiguous, left)


def _disputed(tops: Sequence[Unit], first: Pairing, cards: Sequence[Card]) -> Pairing:
    """A task that a card with several markers names is ambiguous even when a clean
    card took it: which card its subtasks live under is in dispute (both held)."""
    conflicts = [c for c in cards if c.conflict]
    paired, ambiguous = dict(first.paired), dict(first.ambiguous)
    for j, unit in enumerate(tops):
        named = [c.item for c in conflicts if (unit.level, unit.plan_id) in _ids(c)]
        if unit.level == TASK and named and j in paired:
            ambiguous[j] = sorted({paired.pop(j).item, *named})
    return Pairing(paired, ambiguous, first.left)


def _could_be(unit: Unit, card: Card) -> bool:
    """A card without its identity could be the unit's: the same Plan ID or title."""
    return card.plan_id == unit.plan_id or (bool(card.title) and card.title == _title(unit))


def _view(unit: Unit, tasks: dict[str, int], first: Pairing) -> Unit:
    """A subtask as it pairs: its task's card (id and branch) when that task paired,
    else NO_CARD (its task gets a new card)."""
    k = tasks.get(unit.parent)
    card = first.paired.get(k) if k is not None else None
    if card is not None:
        return replace(unit, branch=card.branch or unit.branch, parent_card=card.item)
    return replace(unit, parent_card=NO_CARD)


def _compatible(unit: Unit, card: Card) -> bool:
    """A subtask's card is under its task's card (a subtask of a new task: none is)."""
    if unit.level != SUBTASK or not unit.parent_card:
        return True
    return unit.parent_card != NO_CARD and card.parent == unit.parent_card


def pair(units: Sequence[Unit], cards: Sequence[Card]) -> Pairing:
    """Plan units (by index) -> their cards. Key by key (PR, title, branch, Plan ID),
    over the whole plan at once and closest match first (a live card, then the same
    plan id, then the same title): a unit with two equally close cards, or a card two
    units claim equally, is ambiguous: those units and cards are left alone. A card
    whose title is another unit's exact title pairs with that unit only (a PR or a
    branch a renumbering passed on never takes it). Pure."""
    free = {c.item: c for c in cards}
    paired: dict[int, Card] = {}
    ambiguous: dict[int, list[str]] = {}
    keys = [(u.level, _title(u)) for u in units]
    titled = {key: i for i, key in enumerate(keys) if keys.count(key) == 1}
    for matches in MATCHERS:
        edges = [
            (i, c, _rank(u, c))
            for i, u in enumerate(units)
            if i not in paired and i not in ambiguous
            for c in free.values()
            if matches(u, c) and titled.get((c.level, c.title), i) == i and _compatible(u, c)
        ]
        for key in sorted({rank for _, _, rank in edges}):
            level = [(i, c) for i, c, rank in edges if rank == key and c.item in free]
            level = [(i, c) for i, c in level if i not in paired and i not in ambiguous]
            _settle(level, paired, ambiguous, free)
    return Pairing(paired, ambiguous, sorted(free.values(), key=lambda c: c.item))


def _settle(
    level: list[tuple[int, Card]],
    paired: dict[int, Card],
    ambiguous: dict[int, list[str]],
    free: dict[str, Card],
) -> None:
    """One closeness level: a unit and a card that only have each other pair; the rest
    of the level is ambiguous. Every card of the level is taken either way."""
    by_unit: dict[int, list[Card]] = {}
    claims: dict[str, int] = {}
    for i, card in level:
        by_unit.setdefault(i, []).append(card)
        claims[card.item] = claims.get(card.item, 0) + 1
    for i, found in by_unit.items():
        if len(found) == 1 and claims[found[0].item] == 1:
            paired[i] = found[0]
        else:
            ambiguous[i] = sorted(c.item for c in found)
        for card in found:
            free.pop(card.item, None)


# ── GitHub (gh), behind an injected runner ───────────────────────────────────


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str
    stderr: str


def subprocess_runner(argv: Sequence[str], timeout: float) -> Result:
    """Runs gh: an argument list, no shell, no stdin. Raises OSError, TimeoutExpired."""
    res = subprocess.run(
        list(argv),
        text=True,
        capture_output=True,
        check=False,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    return Result(res.returncode, res.stdout, res.stderr)


@dataclass(frozen=True)
class Field:
    id: str
    name: str
    kind: str
    options: dict[str, str]  # casefolded option name -> option id


@dataclass(frozen=True)
class Item:
    id: str
    content_id: str | None  # the draft issue (None: not a draft, title/body left alone)
    title: str
    body: str
    values: dict[str, Value]  # casefolded field name -> value
    assignees: int | None = None  # the draft's assignees (None: not a draft, or unknown)
    others: int = 0  # values of kinds the mirror never writes (an iteration...): the human's
    archived: bool = False  # someone put it away in the web


@dataclass(frozen=True)
class Milestone:
    number: int
    title: str
    state: str  # open | closed


@dataclass(frozen=True)
class ProjectState:
    id: str
    fields: dict[str, Field]  # casefolded name -> field
    items: dict[str, Item]
    viewer: str | None = None  # the login gh runs as (None: unknown, or a bot)


def _dig(data: object, *keys: str) -> object:
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data


def _field(node: object) -> Field | None:
    fid, name, kind = (_dig(node, k) for k in ("id", "name", "dataType"))
    if not (isinstance(fid, str) and isinstance(name, str) and isinstance(kind, str)):
        return None
    raw = _dig(node, "options")
    options = {
        str(o["name"]).casefold(): str(o["id"])
        for o in (raw if isinstance(raw, list) else [])
        if isinstance(o, dict) and isinstance(o.get("name"), str) and isinstance(o.get("id"), str)
    }
    return Field(fid, name, kind, options)


def _value(node: object) -> tuple[str, Value] | None:
    name = _dig(node, "field", "name")
    if not isinstance(name, str):
        return None
    for key in ("text", "date", "name"):
        value = _dig(node, key)
        if isinstance(value, str):
            return name.casefold(), value
    number = _dig(node, "number")
    if isinstance(number, int | float) and not isinstance(number, bool):
        return name.casefold(), float(number)
    return None


def _item(node: object) -> Item:
    iid = _dig(node, "id")
    values = _dig(node, "fieldValues", "nodes")
    if not isinstance(iid, str) or not isinstance(values, list):
        raise SyncError("unexpected answer (an item without id or field values)")
    if _dig(node, "fieldValues", "pageInfo", "hasNextPage") is not False:
        raise SyncError(f"item {one_line(iid, 100)}: its field values did not fit in one page")
    draft = _dig(node, "content", "__typename") == "DraftIssue"
    content_id = _dig(node, "content", "id")
    pairs = [_value(v) for v in values]
    count = _dig(node, "content", "assignees", "totalCount")
    known = draft and isinstance(count, int) and not isinstance(count, bool) and count >= 0
    return Item(
        iid,
        content_id if draft and isinstance(content_id, str) else None,
        str(_dig(node, "content", "title") or ""),
        str(_dig(node, "content", "body") or ""),
        dict(p for p in pairs if p is not None),
        count if known and isinstance(count, int) else None,
        pairs.count(None),
        _dig(node, "isArchived") is not False,
    )


def person(login: object) -> str | None:
    """An untrusted login as a person's login, or None (a bot, or not a login)."""
    if isinstance(login, str) and RE_PERSON.fullmatch(login):
        return login
    return None


class GitHub:
    """`gh` for one Project. Every call: a list of arguments, values as `--flag=value`
    (a value can never be read as a flag), the configured timeout."""

    def __init__(
        self,
        cfg: _config.ProjectConfig,
        runner: Runner,
        timeout: float,
        deadline: float | None = None,
    ) -> None:
        self.cfg, self.runner, self.timeout = cfg, runner, timeout
        self.deadline = deadline  # monotonic() time the whole run must end by (--budget)
        self.key = f"{cfg.owner}/{cfg.number}"
        self.host, self.repo = "", ""  # resolve_repository(): the milestones' repository

    def resolve_repository(self) -> None:
        """The repository of the current directory, as `gh pr list` resolves it, pinned
        once (host and owner/name) for every milestone call: `gh api` alone would take
        gh's default host, maybe another one."""
        answer = self._json("repo", "view", "--json=nameWithOwner,url")
        slug, url = _dig(answer, "nameWithOwner"), _dig(answer, "url")
        host = urlsplit(url).netloc if isinstance(url, str) else ""
        if not (isinstance(slug, str) and RE_SLUG.fullmatch(slug) and RE_HOST.fullmatch(host)):
            raise SyncError("gh repo view: unexpected answer (no repository and host)")
        self.host, self.repo = host, slug

    def _rest(self, method: str, path: str, *fields: str) -> object:
        if not self.repo:
            raise SyncError("the milestones' repository is not resolved")
        endpoint = f"repos/{self.repo}/{path}"
        return self._json("api", f"--method={method}", f"--hostname={self.host}", endpoint, *fields)

    def owns(self, entry: Entry) -> bool:
        """The entry belongs to this Project (GitHub logins ignore case)."""
        return entry.project.casefold() == self.key.casefold()

    def _limit(self, verb: str) -> float:
        """This call's timeout: the configured one, cut to what is left of the budget."""
        if self.deadline is None:
            return self.timeout
        left = self.deadline - monotonic()
        if left <= 0:
            raise BudgetError(
                f"time budget used up before gh {verb}: the next run finishes it "
                "(it resumes without duplicates)"
            )
        return min(self.timeout, left)

    def check_budget(self, what: str) -> None:
        """BudgetError once the deadline passed: no more local changes either."""
        if self.deadline is not None and self.deadline - monotonic() <= 0:
            raise BudgetError(f"time budget used up before {what}")

    def _call(self, *args: str) -> str:
        verb = " ".join(args[:2])
        limit = self._limit(verb)
        try:
            res = self.runner([self.cfg.gh, *args], limit)
        except subprocess.TimeoutExpired as exc:
            if limit < self.timeout:  # cut by the budget: the budget is what ran out
                raise BudgetError(f"time budget used up during gh {verb}") from exc
            raise SyncError(f"gh {verb} timed out after {limit:g}s") from exc
        except OSError as exc:
            raise SyncError(f"gh cannot run ({self.cfg.gh}): {exc}") from exc
        if res.returncode != 0:
            raise SyncError(f"gh {verb} failed (exit {res.returncode}): {_clean(res.stderr)}")
        LOG.info("event=gh_call verb=%s", verb.replace(" ", "_"))
        return res.stdout

    def _json(self, *args: str) -> object:
        out = self._call(*args)
        try:
            return json.loads(out)
        except ValueError as exc:
            raise SyncError(f"gh {' '.join(args[:2])}: unexpected answer (not JSON)") from exc

    # reads
    def read(self) -> ProjectState:
        """The whole Project, every page, or SyncError: a partial read never passes for
        a complete one (it would forget items and create them again)."""
        fields: dict[str, Field] = {}
        items: dict[str, Item] = {}
        cursor: str | None = None
        seen: set[str] = set()
        viewer: str | None = None
        for _ in range(MAX_PAGES):
            project, viewer = self._page(cursor)
            for node in _nodes(project, "fields", f"Project {self.key}"):
                if (found := _field(node)) is not None:
                    fields[found.name.casefold()] = found
            for node in _nodes(project, "items", f"Project {self.key}"):
                got = _item(node)
                items[got.id] = got
            more = _dig(project, "items", "pageInfo", "hasNextPage")
            if not isinstance(more, bool):
                raise SyncError(f"Project {self.key}: unexpected answer (no page info)")
            if not more:
                return ProjectState(str(project["id"]), fields, items, viewer)
            cursor = _cursor(project, seen, self.key)
        raise SyncError(f"Project {self.key}: more than {MAX_PAGES * 100} items")

    def _page(self, cursor: str | None) -> tuple[dict[str, Any], str | None]:
        args = ["api", "graphql", "-f", f"query={QUERY}", "-f", f"owner={self.cfg.owner}"]
        args += ["-F", f"number={self.cfg.number}"]
        args += ["-f", f"cursor={cursor}"] if cursor else []
        answer = self._json(*args)
        errors = _dig(answer, "errors")
        if errors:
            first = _dig(errors[0], "message") if isinstance(errors, list) and errors else None
            raise SyncError(f"Project {self.key}: GitHub answered with errors: {_clean(first)}")
        project = _dig(answer, "data", "repositoryOwner", "projectV2")
        if not isinstance(project, dict) or not isinstance(project.get("id"), str):
            raise SyncError(
                f"Project {self.key} not found or not readable: check [project] in "
                f"{_config.CONFIG_FILE} and that gh has the project scope "
                "(gh auth refresh -s project)"
            )
        if _dig(project, "fields", "pageInfo", "hasNextPage") is not False:
            raise SyncError(f"Project {self.key}: unexpected answer (fields not in one page)")
        return project, person(_dig(answer, "data", "viewer", "login"))

    def pull_requests(self, branches: Sequence[str]) -> Pulls:
        """The PRs of each branch from this repository (a fork's PR with the same
        branch name never counts). When the list is truncated, the branches it missed
        are asked one by one."""
        listed = self._prs("--state=all", "--limit=1000")
        truncated = len(listed) >= 1000
        if truncated:
            seen = _latest(listed)
            for branch in (b for b in dict.fromkeys(branches) if b and b not in seen):
                listed += self._prs("--state=all", "--limit=100", f"--head={branch}")
        return Pulls(_latest(listed), _latest(listed, ELIGIBLE), truncated)

    def eligible_prs(self, branches: Sequence[str], pulls: Pulls) -> Pulls:
        """After a truncated list: the open and merged PRs of the branches with none
        found yet, asked apart, so a pile of closed PRs never hides them (milestones)."""
        found = dict(pulls.eligible or {})
        for branch in (b for b in dict.fromkeys(branches) if b and b not in found):
            head = f"--head={branch}"
            for state in ("--state=open", "--state=merged"):
                for name, pr in _latest(self._prs(state, "--limit=100", head), ELIGIBLE).items():
                    if name not in found or found[name].number < pr.number:
                        found[name] = pr
        return replace(pulls, eligible=found)

    def _prs(self, state: str, *args: str) -> list[object]:
        fields = "--json=number,headRefName,baseRefName,state,isCrossRepository,milestone,author"
        found = self._json("pr", "list", state, *args, fields)
        if not isinstance(found, list):
            raise SyncError("gh pr list: unexpected answer (not a list)")
        return found

    def milestones(self) -> list[Milestone]:
        """Every milestone of the repository (open and closed), every page, or
        SyncError: a partial list would create a milestone twice."""
        found: list[Milestone] = []
        for page in range(1, MAX_PAGES + 1):
            query = f"state=all&per_page={PAGE}&page={page}"
            answer = self._rest("GET", f"milestones?{query}")
            if not isinstance(answer, list):
                raise SyncError("gh api milestones: unexpected answer (not a list)")
            found += [_milestone(node) for node in answer]
            if len(answer) < PAGE:
                return found
        raise SyncError(f"gh api milestones: more than {MAX_PAGES * PAGE} milestones")

    # writes
    def create_field(self, spec: FieldSpec) -> None:
        args = ["project", "field-create", str(self.cfg.number), f"--owner={self.cfg.owner}"]
        args += [f"--name={spec.name}", f"--data-type={spec.kind}"]
        args += [f"--single-select-options={o}" for o in spec.options]
        self._call(*args, "--format=json")

    def create_item(self, title: str, body: str) -> str:
        args = ["project", "item-create", str(self.cfg.number), f"--owner={self.cfg.owner}"]
        out = self._call(*args, f"--title={title}", f"--body={body}", "--format=json", "--jq=.id")
        item = out.strip()
        if not RE_NODE_ID.fullmatch(item):
            raise SyncError("gh project item-create: unexpected answer (no item id)")
        return item

    def delete_item(self, seen: Item) -> bool:
        """The item leaves the Project, only while it is still exactly as <seen>: read
        again right before (a deletion cannot be undone); False when it changed."""
        node = _dig(self._graphql(ITEM_QUERY, f"item={seen.id}"), "data", "node")
        if node is None or _item(node) != seen:
            return False
        args = ["project", "item-delete", str(self.cfg.number), f"--owner={self.cfg.owner}"]
        self._call(*args, f"--id={seen.id}", "--format=json", "--jq=.id")
        return True

    def edit_draft(self, content_id: str, title: str, body: str) -> None:
        self._call(
            "project", "item-edit", f"--id={content_id}", f"--title={title}", f"--body={body}"
        )

    def create_milestone(self, title: str) -> Milestone:
        return _milestone(self._rest("POST", "milestones", f"--raw-field=title={title}"))

    def rename_milestone(self, number: int, title: str) -> None:
        self._rest("PATCH", f"milestones/{number}", f"--raw-field=title={title}")

    def close_milestone(self, number: int) -> None:
        self._rest("PATCH", f"milestones/{number}", "--raw-field=state=closed")

    def assign_milestone(self, pr: int, number: int) -> None:
        """A PR is an issue for the REST API: its milestone, by number. GitHub answers
        200 and drops the milestone without push access: the answer is checked."""
        answer = self._rest("PATCH", f"issues/{pr}", f"--field=milestone={number}")
        if _dig(answer, "milestone", "number") != number:
            raise SyncError(
                f"PR #{pr}: GitHub did not set its milestone (does gh have push access to "
                "the repository?)"
            )

    def assign_draft(self, item: str, login: str) -> bool:
        """The item's draft gets [login] as its assignees, only while it has none: read
        again right before the write (with the user's id, one call), so an assignee set
        since the Project was read stays (False). GitHub may answer without assigning
        (no access to the Project): checked."""
        answer = self._graphql(TARGET_QUERY, f"login={login}", f"item={item}")
        uid = _dig(answer, "data", "user", "id")
        if not isinstance(uid, str) or not RE_NODE_ID.fullmatch(uid):
            raise SyncError(f"no GitHub user {login}")
        content = _dig(answer, "data", "node", "content")
        draft, count = _dig(content, "id"), _dig(content, "assignees", "totalCount")
        if _dig(content, "__typename") != "DraftIssue":
            return False  # not a draft (any more): never touched
        if not isinstance(draft, str) or not RE_NODE_ID.fullmatch(draft):
            raise SyncError(f"item {item}: unexpected answer (a draft without id)")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise SyncError(f"item {item}: unexpected answer (no assignee count)")
        if count:
            return False  # assigned since the Project was read: it stays
        answer = self._graphql(ASSIGN_MUTATION, f"draft={draft}", f"assignee={uid}")
        nodes = _dig(answer, "data", "updateProjectV2DraftIssue", "draftIssue", "assignees")
        found = _dig(nodes, "nodes")
        logins = [_dig(n, "login") for n in found] if isinstance(found, list) else []
        if login.casefold() not in {str(n).casefold() for n in logins}:
            raise SyncError(f"GitHub did not assign {login} (has {login} access to the Project?)")
        return True

    def _graphql(self, query: str, *variables: str) -> object:
        """One GraphQL call: variables as `-f name=value` (never part of the query)."""
        args = ["api", "graphql", "-f", f"query={query}"]
        for variable in variables:
            args += ["-f", variable]
        answer = self._json(*args)
        errors = _dig(answer, "errors")
        if errors:
            first = _dig(errors[0], "message") if isinstance(errors, list) and errors else None
            raise SyncError(f"GitHub answered with errors: {_clean(first)}")
        return answer

    def move(self, project_id: str, item: str, after: str | None) -> None:
        """The item right after <after> in the Project's order (first without it)."""
        variables = [f"project={project_id}", f"item={item}"]
        self._graphql(MOVE_MUTATION, *variables, *([f"after={after}"] if after else []))

    def set_value(self, project_id: str, item: str, spec: Field, value: tuple[str, str]) -> None:
        """value: (kind, text); kind "clear" removes the value."""
        kind, text = value
        args = ["project", "item-edit", f"--id={item}", f"--project-id={project_id}"]
        args.append(f"--field-id={spec.id}")
        flag = {
            TEXT: "--text",
            NUMBER: "--number",
            DATE: "--date",
            SINGLE_SELECT: "--single-select-option-id",
        }
        self._call(*args, "--clear" if kind == "clear" else f"{flag[kind]}={text}")


def increasing(values: Sequence[int]) -> set[int]:
    """The indices of a longest strictly increasing subsequence of <values> (the cards
    already in order: they stay where they are). Pure."""
    tails: list[int] = []  # tails[n]: index of the smallest tail of a run of n + 1
    back: list[int] = [-1] * len(values)
    for k, value in enumerate(values):
        lo, hi = 0, len(tails)
        while lo < hi:
            mid = (lo + hi) // 2
            if values[tails[mid]] < value:
                lo = mid + 1
            else:
                hi = mid
        back[k] = tails[lo - 1] if lo else -1
        tails[lo : lo + 1] = [k]
    out: set[int] = set()
    k = tails[-1] if tails else -1
    while k >= 0:
        out.add(k)
        k = back[k]
    return out


def _right_after(order: list[str], item: str, after: str | None) -> bool:
    """<item> is right after <after> in <order> (first, for None)."""
    at = order.index(item)
    return at == 0 if after is None else at > 0 and order[at - 1] == after


def _top(order: list[str], first: str) -> str | None:
    """What a card placed before <first> goes after: the item before it, or the top."""
    at = order.index(first)
    return order[at - 1] if at else None


def _milestone(node: object) -> Milestone:
    number, title, state = (_dig(node, k) for k in ("number", "title", "state"))
    if (
        not isinstance(number, int)
        or isinstance(number, bool)
        or not isinstance(title, str)
        or state not in ("open", "closed")
    ):
        raise SyncError("gh api milestones: unexpected answer (a milestone without number)")
    return Milestone(number, title, str(state))


def _nodes(project: dict[str, Any], key: str, where: str) -> list[object]:
    nodes = _dig(project, key, "nodes")
    if not isinstance(nodes, list):
        raise SyncError(f"{where}: unexpected answer (no {key})")
    return nodes


def _cursor(project: dict[str, Any], seen: set[str], key: str) -> str:
    cursor = _dig(project, "items", "pageInfo", "endCursor")
    if not isinstance(cursor, str) or not cursor or cursor in seen:
        raise SyncError(f"Project {key}: unexpected answer (bad page cursor)")
    seen.add(cursor)
    return cursor


def _latest(prs: list[object], states: tuple[str, ...] = ()) -> dict[str, PullRequest]:
    """Branch -> its PR with the highest number (among `states`, when given)."""
    out: dict[str, PullRequest] = {}
    for pr in prs:
        head, number, state = (_dig(pr, k) for k in ("headRefName", "number", "state"))
        base = _dig(pr, "baseRefName")
        if _dig(pr, "isCrossRepository") is not False:
            continue
        if not (isinstance(head, str) and isinstance(number, int) and isinstance(state, str)):
            continue
        if states and state.upper() not in states:
            continue
        if head not in out or out[head].number < number:
            base = base if isinstance(base, str) else ""
            author = _pr_author(pr)
            out[head] = PullRequest(number, state.upper(), base, _pr_milestone(pr), author)
    return out


def _pr_author(pr: object) -> str | None:
    """Its author's login when gh shows a person (never a bot)."""
    if _dig(pr, "author", "is_bot") is not False:
        return None
    return person(_dig(pr, "author", "login"))


def _pr_milestone(pr: object) -> str | None:
    """Its milestone's title; one gh shows oddly counts as set (never overwritten)."""
    milestone = _dig(pr, "milestone")
    if milestone is None:
        return None
    title = _dig(milestone, "title")
    if title == "":  # an empty object: no milestone
        return None
    return title if isinstance(title, str) else "?"


def _clean(text: object) -> str:
    """gh's own words, one line, short, with anything shaped like a token redacted."""
    return one_line(RE_SECRET.sub("[redacted]", str(text or "")), ERR_MAX) or "no message"


# ── the sync ─────────────────────────────────────────────────────────────────


def _same_value(current: Value, wanted: Value, kind: str) -> bool:
    if wanted is None or wanted == "":
        return current is None or current == ""
    if kind == NUMBER:
        return isinstance(current, float) and isinstance(wanted, float) and current == wanted
    if kind == SINGLE_SELECT:
        return isinstance(current, str) and current.casefold() == str(wanted).casefold()
    return current == wanted


def _number(value: float) -> str:
    return str(int(value)) if value.is_integer() else repr(value)


@dataclass(frozen=True)
class Scope:
    """Who the run is: solo (not in a git repository: every unit is its own), the
    branch it is on, the base's plan units and their order (None: unknown) and what
    git and GitHub say:
    the base had a unit once, this checkout carries a branch, a branch saw work (a PR,
    or a pushed or local ref; True when the PR list could not be read)."""

    solo: bool = True
    branch: str | None = None
    base_plan: set[tuple[str, str, str]] | None = None
    base_order: list[PlanRow] | None = None  # the base's units in order (None: unknown)
    base_had: Callable[[str, str], bool] = lambda level, title: False  # noqa: ARG005
    carries: Callable[[str], bool] = lambda branch: True  # noqa: ARG005
    worked: Callable[[str], bool] = lambda branch: False  # noqa: ARG005
    current: Callable[[], bool] = lambda: True  # the base read is origin's tip right now
    asked: Callable[[str], bool] = lambda branch: False  # noqa: ARG005  # it had a PR
    abreast: Callable[[], bool] = lambda: True  # the checkout holds the base's latest work
    whole: Callable[[], bool] = lambda: True  # the clone has its full history
    # a card may be deleted: (card, its live task's id, its task's card; a task: None, itself)
    dropped: Callable[[Card, str | None, Card], bool] = lambda *_: False
    # a missing task or subtask card is not made: this plan may be behind the one that dropped it
    outdated: Callable[[Unit], bool] = lambda unit: False  # noqa: ARG005


@dataclass(frozen=True)
class PastUnit:
    """A task or subtask as one plan of the history had it."""

    level: str
    plan_id: str
    title: str
    task: str  # a subtask's task (its title)
    files: tuple[str, ...] = ()  # its `files:` (a task: every subtask's)
    rows: tuple[str, ...] = ()  # a task's checklist, nothing ticked
    subs: tuple[str, ...] = ()  # a task's subtasks (their plan ids)
    begun: bool = False  # it (a task: one of its subtasks) was no longer pending


@dataclass(frozen=True)
class History:
    """Every plan this clone has (any branch, and where they were), and every commit's
    subject."""

    units: frozenset[PastUnit]
    plans: tuple[frozenset[PastUnit], ...]  # the same, plan by plan
    unread: tuple[str, ...]  # the letters of the plans that cannot be parsed
    subjects: tuple[tuple[str, str], ...]  # (commit, subject)

    def may_have(self, title: str) -> bool:
        """A plan that cannot be parsed has that title somewhere (its letters, however JSON
        writes the rest)."""
        return any(_letters(title) in text for text in self.unread)


def _letters(text: str) -> str:
    """Only the letters and digits of a text, JSON's escapes undone."""
    plain = RE_JSON_CHAR.sub(lambda m: chr(int(m[1], 16)), text)
    return re.sub(r"\\[bfnrt]|[\W_]+", "", plain)


def past_units(text: str) -> set[PastUnit] | None:
    """The tasks and subtasks of a feature_list.json; None when it is not a whole plan."""
    if plan_units(text) is None:
        return None
    out: set[PastUnit] = set()
    for task in json.loads(text)["features"]:
        _, tid, title = plan_unit(TASK, task)
        subs = task.get("subtasks") or []
        rows = tuple(checklist_row(False, s["id"], s.get("title", "")) for s in subs)
        ids = tuple(str(s["id"]) for s in subs)
        begun = [str(s.get("status", "pending")) != "pending" for s in subs]
        files = [[str(f) for f in s.get("files") or []] for s in subs]
        every = tuple(f for listed in files for f in listed)
        out.add(PastUnit(TASK, tid, title, "", every, rows, ids, any(begun)))
        for sub, started, listed in zip(subs, begun, files, strict=True):
            _, sid, name = plan_unit(SUBTASK, sub)
            out.add(PastUnit(SUBTASK, sid, name, title, tuple(listed), begun=started))
    return out


def read_history(git: GitFacts) -> History | None:
    """None: git cannot tell (a failure is never read as `it was not there`)."""
    plan = f"./{_harness.FEATURES_FILE.as_posix()}"
    commits = git.query("log", "--all", "--reflog", "--full-history", "--format=%H", "--", plan)
    subjects = git.query("log", "--all", "--reflog", "--format=%H%x00%s")
    if commits is None or subjects is None:
        return None
    plans: set[frozenset[PastUnit]] = set()
    unread: list[str] = []
    for commit in commits.split():
        there = git.query("ls-tree", "--name-only", commit, "--", plan)
        text = git.query("show", f"{commit}:{plan}") if there else ""
        if there is None or text is None:
            return None
        found = past_units(text) if text else set()
        if found is None:
            unread.append(_letters(text))
        else:
            plans.add(frozenset(found))
    rows = (line.partition("\0") for line in subjects.splitlines())
    units = frozenset(unit for plan in plans for unit in plan)
    told = tuple((sha, said) for sha, _, said in rows)
    return History(units, tuple(plans), tuple(unread), told)


def _read_or_none(path: Path) -> str | None:
    """A file's text, "" without one; None when it cannot be read."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError):
        return None


@dataclass
class Traces:
    """What git and progress/ show of the work on a dropped task or subtask, whatever its
    card says (a sync may have failed). A failed read is a trace: never a proof of none."""

    root: Path
    git: GitFacts
    plan: set[PlanRow] | None  # the plan here
    _history: History | None = None

    @property
    def history(self) -> History | None:
        """Read once (every plan git has); None when git cannot tell (asked again)."""
        if self._history is None:
            self._history = read_history(self.git)
        return self._history

    def of(self, card: Card, above: Card) -> list[str]:
        """Each trace of work on the card's unit; <above>: its task's card (or itself)."""
        named = self._named(card, above)
        if named is None or any(u.begun for u in named):
            return ["git has a plan where it was started, or one that cannot be read"]
        numbers = sorted({card.plan_id, *(u.plan_id for u in named)})
        subs = sorted({i for u in named for i in u.subs})
        why = []
        if (commit := self._commit(card, numbers)) is not None:
            why.append(f"commit {commit[:7]} names it")
        return why + [
            f"progress/review_history/{number}.md has gate rounds that may be its own, "
            "or cannot be read"
            for number in [*numbers, *subs]
            if self._reviewed(card, number)
        ]

    def _named(self, card: Card, above: Card) -> list[PastUnit] | None:
        """The card's unit in every plan that had it, by title, whatever its number and its
        task were then: a subtask of that title is another one only when some plan has both.
        None: a plan is unreadable."""
        history = self.history
        if history is None or history.may_have(card.title):
            return None
        named = [u for u in history.units if u.level == card.level and u.title == card.title]
        if card.level != SUBTASK or above is card:
            return named
        sure = {u for u in named if u.plan_id == card.plan_id or u.task == above.title}
        beside = [plan & set(named) for plan in history.plans if plan & sure]
        others = {(u.plan_id, u.task) for both in beside for u in both - sure}
        return [u for u in named if u in sure or (u.plan_id, u.task) not in others]

    def _commit(self, card: Card, numbers: Sequence[str]) -> str | None:
        """A commit of one of its numbers ([1.2.1]; a task: of any of its subtasks), but one
        whose plan gives that number to another unit."""
        subs = r"(?:\.\d+)?" if card.level == TASK else ""
        tag = re.compile(rf"\[({'|'.join(map(re.escape, numbers))}){subs}\]")
        history = self.history
        for sha, said in history.subjects if history else ():
            if any(self._is_own(sha, card, m[1]) for m in tag.finditer(said)):
                return sha
        return None

    def _is_own(self, sha: str, card: Card, number: str) -> bool:
        """The plan at <sha> does not give <number> to another unit than the card's."""
        named = {t for lv, i, t in self.git.plan_at(sha) or () if (lv, i) == (card.level, number)}
        return not named or card.title in named

    def _reviewed(self, card: Card, number: str) -> bool:
        """Gate rounds under <number> (a task's: also of a subtask's), here or in any commit,
        unless they are another unit's: the plan here has one with it, every round is from
        after git first had it, and no commit with them still had the card's."""
        path = Path("progress/review_history") / f"{number}.md"
        here, versions = _read_or_none(self.root / path), self._versions(path)
        if here is None or versions is None:
            return True
        stamps = [m[3] for text in [here, *versions.values()] for m in RE_ROUND.finditer(text)]
        level = SUBTASK if number.count(".") > 1 else TASK
        now = [t for lv, i, t in self.plan or () if (lv, i) == (level, number)]
        if not stamps or not now:
            return bool(stamps)
        since = self.git.first_with(level, number, now[0])
        if since is None or min(stamps) <= since:
            return True
        mine = number if level == card.level else number.rpartition(".")[0]
        told = [sha for sha, text in versions.items() if RE_ROUND.search(text)]
        return any(self._is_own(sha, card, mine) for sha in told)

    def _versions(self, path: Path) -> dict[str, str] | None:
        """The file at each commit that changed it; None: one of them cannot be read."""
        args = ("--all", "--reflog", "--full-history", "--format=%H", "--", path.as_posix())
        commits = self.git.query("log", *args)
        if commits is None:
            return None
        out: dict[str, str] = {}
        for sha in commits.split():
            there = self.git.query("ls-tree", "--name-only", sha, "--", path.as_posix())
            text = self.git.query("show", f"{sha}:./{path.as_posix()}") if there else there
            if text is None:
                return None
            out[sha] = text
        return out


@dataclass(frozen=True)
class Drops:
    """The proof a deletion needs: the approved plan here, up to date with origin, no
    longer has the task or subtask that git (or, a subtask, only this clone, before any
    commit) once had, and no other clone can still plan it. A git failure is never a proof."""

    root: Path
    git: GitFacts
    data: dict[str, Any]
    scope: Scope
    behind: dict[str, bool | None] = field(default_factory=dict)  # outdated(): asked once
    traces: Traces = field(init=False)

    def __post_init__(self) -> None:
        plan = plan_units(json.dumps(self.data))
        object.__setattr__(self, "traces", Traces(self.root, self.git, plan))

    def dropped(self, card: Card, task: str | None, above: Card) -> bool:
        """<task>: the plan's task that has the card's task card, <above> (None: that
        task left the plan too). A task's own card is its <above>."""
        return self._dropped(card, task, above) and not self.traces.of(card, above)

    def _dropped(self, card: Card, task: str | None, above: Card) -> bool:
        base, level = self.scope.base_plan, card.level
        if base is None or not card.title or has_unit(base, card.title, level=level):
            return False  # while the base has it, the clones on its plan would remake it
        sure = self.git.refs_known and self.git.whole() and self.scope.current()
        # and its branch, on origin, does not plan it (again)
        if not sure or not self.git.published_without(card.branch, card.title, level):
            return False
        if not self.approved(task, above):
            return False
        # a task's own branch exists: somebody began it (_unattended)
        if level == SUBTASK and card.branch and card.branch == self.scope.branch:
            if self.git.branch_behind(card.branch) is not False:
                return False
            here = self.git.had_unit(above.title, card.title, "HEAD")
            # known only to other commits: an older checkout, nothing was dropped here
            return here or self.git.never_committed(card.title)
        return self._unattended(card, above) and self.git.had_unit(
            above.title, card.title, str(self.git.base), level
        )

    def _unattended(self, card: Card, above: Card) -> bool:
        """Nobody can be working on its task: it is Closed, or not started at all."""
        status = (above.status or PLANNED).casefold()
        if status == CLOSED.casefold():
            return True
        idle = status in (PLANNED.casefold(), SUPERSEDED.casefold())
        return idle and bool(card.branch) and not self.scope.worked(card.branch)

    def approved(self, task: str | None, above: Card) -> bool:
        """The plan on disk is, seal by seal, the one Codex approved (never one half
        written, unreadable or emptied), the task's own breakdown included."""
        if not self.data["phases"] or not _plan_seal.roadmap_manifest(self.root).is_file():
            return False
        phases = [str(p["id"]) for p in self.data["phases"] if p.get("tasks")]
        former = above.plan_id.partition(".")[0].zfill(2)
        if former not in phases and former in {str(p["id"]) for p in self.data["phases"]}:
            return False  # emptied: no seal of its breakdown says that was approved
        manifests = [_plan_seal.phase_manifest(self.root, pid) for pid in phases]
        if not manifests or not all(m.is_file() for m in manifests):
            return False
        own = task is None or _plan_seal.task_manifest(self.root, task).is_file()
        whole = task is not None and _harness.sealed_specs(
            _plan_seal.phase_manifest(self.root, f"{int(task.partition('.')[0]):02d}")
        )
        try:
            # a warning counts too: the spec whose gate is open, a level not sealed
            return (own or whole) and not any(_plan_seal.verify(self.root))
        except (OSError, ValueError):
            return False

    def outdated(self, unit: Unit) -> bool:
        """<unit>'s card is missing though its task (a task: its phase) has one: this
        checkout may be behind the plan that dropped it. Its task's own branch asks
        whether origin has newer work of that branch (and of the base, for a unit the base
        lists); any other run, whether its base is origin's tip. And neither the base nor the
        task's branch once had the unit and dropped it."""
        base, title = self.scope.base_plan, _title(unit)
        if unit.merged or self.git.base is None:
            return False
        if base is None and not self.git.plan_unread():
            # nothing is deleted while the base has no plan: this one, or origin's newer
            return self._late("") is not False
        listed = base is not None and has_unit(base, title, level=unit.level)
        late = (listed or not unit.own) and self._late("")
        late = late is not False or (unit.own and self._late(unit.branch) is not False)
        if late or base is None or listed:
            return late or base is None
        rows = (plan_unit(TASK, t) for t in self.data["features"] if str(t["id"]) == unit.parent)
        task = next((name for _, _, name in rows), "")
        # a shallow history may start after the plan that dropped it
        ever = self.git.ever(task, title, str(self.git.base), unit.level)
        if ever is not False or not self.git.whole():
            return True
        if self.scope.asked(unit.branch) and not self.git.origin_tip(unit.branch):
            return True  # it had a PR and is gone (squashed: git shows no trace of the drop)
        # its own branch may bring a unit back
        gone = None if unit.own else self.git.dropped_on(unit.branch, task, title, unit.level)
        return not unit.own and gone is not False

    def _late(self, branch: str) -> bool | None:
        """origin has newer work of <branch> ("": of the base); None: cannot tell."""
        if branch not in self.behind:
            ask = self.git.branch_behind
            self.behind[branch] = ask(branch) if branch else self.git.base_behind()
        return self.behind[branch]


def _bare_body(body: str, unit: Unit) -> bool:
    """The body is the one the releases before the cards' text wrote, and only that: its
    first line, a task's checklist, the notice and the marker."""
    rows = [row.rstrip() for row in body.rstrip().splitlines() if row.strip()]
    if len(rows) < 3 or rows[-2] != f"_{NOTICE}_" or not RE_MARKER.fullmatch(rows[-1]):
        return False
    head = unit.body.partition("\n")[0]
    listed = unit.body.partition("**Checklist**\n")[2].partition("\n\n")[0].splitlines()
    return rows[0] == head and rows[1:-2] == listed  # the lines are the same now


def _untouched(item: Item, entry: Entry, specs: Iterable[FieldSpec]) -> bool:
    """A task's or subtask's draft exactly as the mirror last left it and nobody started:
    Planned (or already Superseded), no work on it (a task: no subtask done, no changelog
    fragment), not archived, no assignee, no value in a field this project's mirror
    (<specs>) does not write there."""
    never = {*WORK_FIELDS}  # empty on a planned unit
    if entry.level == SUBTASK:
        never |= {"subtasks", CHANGELOG.casefold()}
    elif _done(item.values.get("subtasks")) > 0 or item.values.get(CHANGELOG.casefold()) == YES:
        return False
    written = {"title", *(s.name.casefold() for s in specs)} - never
    status = item.values.get("status") or PLANNED
    idle = isinstance(status, str) and status.casefold() in (
        PLANNED.casefold(),
        SUPERSEDED.casefold(),
    )
    filled = {name for name, value in item.values.items() if value not in (None, "")}
    ours = filled <= written and not item.others
    draft = item.content_id is not None and item.assignees == 0 and not item.archived
    return (
        idle and ours and draft and entry.digest == fingerprint(item.title, item.body, item.values)
    )


def _seen_started(units: list[Unit], cards: list[Card], known: Mapping[str, Entry]) -> list[str]:
    """The <known> tasks' and subtasks' cards whose work the Project or the plan here shows
    begun, also those the run then leaves alone (ambiguous, renamed, another branch's, or
    subtasks while the Project has no such rows)."""
    found = _without_conflicts(units, pair_plan(units, cards))
    begun = {i: u for i, u in enumerate(units) if _digest(u) == STARTED}
    items = {c.item for c in cards if c.begun}
    items |= {c.item for i, c in found.paired.items() if i in begun}
    items |= {item for i, several in found.ambiguous.items() if i in begun for item in several}
    names = {(u.level, u.plan_id, u.title) for u in begun.values()}
    return [
        item
        for item, e in known.items()
        if e.level in DELETABLE and (item in items or (e.level, e.plan_id, e.title) in names)
    ]


def _progress_index(status: str | None) -> int:
    """A status's place on the way to Closed; -1 for none (or Superseded, or unknown)."""
    folded = status.casefold() if status else ""
    return next((i for i, s in enumerate(PROGRESS) if s.casefold() == folded), -1)


def may_rewrite(
    unit: Unit, card: Card, carries: Callable[[str], bool], added: bool = False
) -> bool:
    """The run rewrites the card: its own unit (solo, or its branch's task, when the
    card has no other branch or this checkout carries that branch's work), a task
    Closed in its checkout with its close record in the base (the card still that
    task: same plan id and branch), or a phase it sees
    further along (status, then done subtasks; Closed included) or with a task the card
    does not tick (<added>: `keep_advance` left nothing that goes back). Anything else: only
    the empty fields. A Superseded card: only its owner's plan revives it."""
    own = unit.own and (not card.branch or card.branch == unit.branch or carries(card.branch))
    if card.superseded:
        return own
    same = card.plan_id == unit.plan_id and card.branch in ("", unit.branch)
    if own or (unit.merged and same):  # a merge never takes back a card moved elsewhere
        return True
    status = unit.values.get("Status")
    if added:  # only a phase (keep_advance), with or without a status to write
        return True
    if unit.level != PHASE or not isinstance(status, str):
        return False
    mine = (_progress_index(status), _done(unit.values.get("Subtasks")))
    theirs = (_progress_index(card.status), card.done)
    return mine > theirs


@dataclass
class Sync:
    """One run: the schema first, then every item. `dry` prints instead of writing."""

    gh: GitHub
    root: Path
    specs: list[FieldSpec]
    dry: bool
    say_line: Callable[[str], None]
    scope: Scope = field(default_factory=lambda: Scope())
    state: ProjectState = field(init=False)
    changes: int = 0
    told: set[str] = field(default_factory=set)  # cards with this run's very text
    gone: set[str] = field(default_factory=set)  # cards this run deleted (a dry one: would)
    known: dict[str, Entry] = field(default_factory=dict)  # this clone's map, by item
    mirrored: bool = False  # the Project had cards before this run
    starts: dict[str, str] = field(default_factory=dict)  # task card -> Started, moved back
    rows: bool = True  # subtasks are rows (False: the Project's Level lacks Subtask)

    # schema
    def schema(self, state: ProjectState) -> ProjectState:
        missing = [s for s in self.specs if s.name.casefold() not in state.fields]
        problems = [p for s in self.specs if (p := self._schema_problem(s, state))]
        problems += [
            f'field "{s.name}": cannot create its options with gh (a name with , or ")'
            for s in missing
            if any("," in o or '"' in o for o in s.options)
        ]
        if problems:
            raise SyncError("the Project cannot hold the mirror yet: " + "; ".join(problems))
        self.rows = self._subtask_rows(state)
        for spec in missing:
            self._change(f"create field {spec.name} ({spec.kind})")
            if not self.dry:
                self.gh.create_field(spec)
        if not missing or self.dry:
            return state
        fresh = self.gh.read()
        still = [s.name for s in self.specs if s.name.casefold() not in fresh.fields]
        still += [p for s in self.specs if (p := self._schema_problem(s, fresh))]
        if still:
            raise SyncError(
                "the Project does not show the fields just created: " + "; ".join(still)
            )
        return fresh

    @staticmethod
    def _subtask_rows(state: ProjectState) -> bool:
        """A Level field from before subtasks were rows (Phase | Task): phases and tasks
        stay in sync, subtasks get no row until the human adds the option (a field's
        options are replaced whole through the API: the sync never rewrites them)."""
        found = state.fields.get("level")
        if found is None or SUBTASK.casefold() in found.options:
            return True
        say(
            "WARN",
            f'project-sync: field "{one_line(found.name, 60)}" lacks the option {SUBTASK}: '
            "subtasks are not mirrored as rows until you add it in the web: open the Project, "
            f"⋯ (top right) > Settings > {one_line(found.name, 60)} > Add option > "
            f"{SUBTASK} > Save options (keep Phase and Task as they are), then run "
            "make project-sync; phases and tasks are synced meanwhile",
            sys.stderr,
        )
        return False

    @staticmethod
    def _schema_problem(spec: FieldSpec, state: ProjectState) -> str | None:
        found = state.fields.get(spec.name.casefold())
        if found is None:
            return None
        if found.kind != spec.kind:
            return f'field "{found.name}" is {found.kind}, the mirror needs {spec.kind}: rename it'
        optional = (SUBTASK,) if spec.name == "Level" else ()  # see _subtask_rows
        lacks = [o for o in spec.options if o.casefold() not in found.options and o not in optional]
        if lacks:
            return (
                f'field "{found.name}" lacks the option(s) {", ".join(lacks)}: add them in the '
                "Project (the field's settings in the web), then run again"
            )
        return None

    def _change(self, line: str) -> None:
        self.changes += 1
        self.say_line(f"{'would ' if self.dry else ''}{line}")
        LOG.info("event=change dry_run=%s what=%s", self.dry, json.dumps(line))

    # items
    def run(self, units: list[Unit], entries: list[Entry]) -> None:
        """Every plan unit against the Project's own cards: the identity comes from the
        Project, never from the map (this clone's memory of what it paired, used only
        to supersede what this clone had)."""
        mine = [e for e in entries if self.gh.owns(e)]
        for gone in [e for e in mine if e.item not in self.state.items]:
            self._change(f"forget item {gone.item} (no longer in the Project)")
            if not self.dry:
                self.gh.check_budget("a map change")
                remove_entry(self.root, gone)
        memory = {e.item: e for e in mine if e.item in self.state.items}
        cards = [c for i in self.state.items.values() if (c := card_of(i)) is not None]
        self.known = memory
        self.mirrored = bool(cards)
        self._mark_all(_seen_started(units, cards, memory))
        # no Subtask option: no subtask row, and theirs left alone
        units = [u for u in units if self.rows or u.level != SUBTASK]
        cards = [c for c in cards if self.rows or c.level != SUBTASK]
        for lost in (c for c in cards if c.level == SUBTASK and not c.parent):
            say(
                "WARN",
                f"project-sync: item {lost.item} is a subtask card without its marker (a "
                "draft turned into an issue?): left untouched; delete it or make it a draft "
                "again",
                sys.stderr,
            )
        for twice in (c for c in cards if c.conflict):
            say(
                "WARN",
                f"project-sync: item {twice.item} carries several markers: left untouched; "
                "keep only the last one in its body",
                sys.stderr,
            )
        found = _without_conflicts(units, pair_plan(units, cards))
        for index, items in found.ambiguous.items():
            unit = units[index]
            say(
                "WARN",
                f"project-sync: {unit.level} {unit.plan_id} matches several cards "
                f"({', '.join(items)}): all left untouched; delete or fix the extra ones in "
                "the Project",
                sys.stderr,
            )
        live = {c.item: units[i].plan_id for i, c in found.paired.items()}
        # a task's subtasks first: one that stays keeps its task's card
        for left in sorted(found.left, key=lambda c: c.level != SUBTASK):
            entry = memory.get(left.item)
            if entry is not None and self._may_delete(left, live.get(left.parent), entry):
                self._delete(left, entry)
            else:
                self._supersede(left, entry)
        placed, created = self._units(units, found, memory)
        if self._orders(units):
            self._order(placed, self._positions(created))

    def _units(
        self, units: list[Unit], found: Pairing, memory: dict[str, Entry]
    ) -> tuple[list[tuple[str, str]], bool]:
        """Every unit's card made or brought up to date: (item, plan id) of the cards
        the run places, in the plan's order, and whether it created any."""
        placed: list[tuple[str, str]] = []
        created = False
        task_cards: dict[str, str] = {}  # task plan id -> its card (paired or made)
        waiting: set[str] = set()  # tasks whose card this run leaves (someone's Superseded)
        for i, plain in enumerate(units):
            if i in found.ambiguous or plain.parent in waiting:
                continue  # a subtask of a waiting task: left as it is, never moved
            card = found.paired.get(i)
            parent = task_cards.get(plain.parent) or (card.parent if card else "")
            if plain.level == SUBTASK and card is None and not parent:
                LOG.info("event=subtask_waits plan_id=%s reason=task_without_card", plain.plan_id)
                continue  # never a subtask draft without its task's card (someone's Superseded)
            if card is None and self._outdated(plain, found, units):
                self._change_nothing(plain)
                waiting.add(plain.plan_id)  # a task: its subtasks get none either
                continue
            unit = self._in_step(with_parent(plain, parent), parent)
            item = self._unit(unit, card, memory.get(card.item) if card else None)
            created = created or card is None
            if item is None and card is None and self.dry:
                item = f"{NEW}{unit.plan_id}"  # a dry run's draft: where it would go
            if unit.level == TASK and item:
                task_cards[unit.plan_id] = item
            elif unit.level == TASK:
                waiting.add(unit.plan_id)
            placed += [(item, unit.plan_id)] if item else []
        return placed, created

    def _outdated(self, unit: Unit, found: Pairing, units: list[Unit]) -> bool:
        """A subtask with no card under a task that already had one here (or a task of a plan
        already mirrored): dropped by a newer plan than this checkout's? (A new task's
        subtasks are just new, and so is everything in a first sync.)"""
        if self.scope.solo or unit.level not in DELETABLE:
            return False
        had = self.mirrored
        if unit.level == SUBTASK:
            tasks = [units[i].plan_id for i in found.paired if units[i].level == TASK]
            had = unit.parent in tasks
        return had and self.scope.outdated(unit)

    @staticmethod
    def _change_nothing(unit: Unit) -> None:
        say(
            "SKIP",
            f"project-sync: {unit.plan_id} has no card and gets none from here: this checkout's "
            "plan is behind origin's, or origin does not answer (git fetch, merge; in a shallow "
            "clone, git fetch --unshallow)",
        )

    def _positions(self, created: bool) -> list[str]:
        """The Project's items in its order: read again once the run created drafts
        (GitHub says nothing about where a new draft lands)."""
        if not created or self.dry:
            return list(self.state.items)
        return list(self.gh.read().items)

    def _orders(self, units: list[Unit]) -> bool:
        """The run places the cards only when its plan is the base's (the same units in
        the same order; status aside), or it is one person's: every clone that places
        them then agrees on the order. A branch whose plan differs (a re-plan) leaves
        the order to the base until it merges: two plans never move cards back and
        forth."""
        if self.scope.solo:
            return True
        base = self.scope.base_order
        if base is not None and not self.rows:
            base = [row for row in base if row[0] != SUBTASK]
        mine = [(u.level, u.plan_id, _title(u)) for u in units]
        if base != mine:
            LOG.info("event=order_skipped reason=plan_differs_from_base")
            return False
        return True

    def _order(self, placed: list[tuple[str, str]], current: list[str]) -> None:
        """The cards in the plan's order (phase, its tasks, under each task its
        subtasks), with the fewest moves: the longest run already in order stays, every
        other card goes right after the one before it. Items the mirror does not place
        (Superseded, ambiguous, not its) keep their place. In order: no write."""
        order = [*current, *(i for i, _ in placed if i not in current)]  # dry run's drafts last
        where = {item: k for k, item in enumerate(order)}
        keep = increasing([where[i] for i, _ in placed])
        label = dict(placed)
        before: str | None = None
        checked = False
        for k, (item, plan_id) in enumerate(placed):
            if k in keep:
                before = item
                continue
            after = before if before is not None else _top(order, placed[min(keep)][0])
            before = item
            if after == item or _right_after(order, item, after):
                continue  # already right there
            if not checked and not self.scope.solo and not self.scope.current():
                LOG.info("event=order_skipped reason=base_not_origin_tip")
                return  # a stale clone never imposes an older plan's order
            checked = True
            where_to = "the top" if after is None else label.get(after, f"item {after}")
            self._change(f"move item {plan_id} after {where_to}")
            order.remove(item)
            order.insert(order.index(after) + 1 if after is not None else 0, item)
            if not self.dry:
                self.gh.move(self.state.id, item, after)

    def _may_delete(self, card: Card, task: str | None, entry: Entry) -> bool:
        """A planned task's or subtask's card that no unit took leaves the Project when
        nobody worked on it, nobody touched it by hand and git proves the drop (Drops). A
        task's, only once none of its subtasks' cards is left."""
        item = self.state.items.get(card.item)
        if self.scope.solo or card.level not in DELETABLE or item is None:
            return False
        if card.superseded and not entry.planned:
            return False  # nobody can tell any more whether it was started
        if entry.level != card.level or not _untouched(item, entry, self.specs):
            return False
        if card.level == TASK:
            alone = not cards_under(card, self.state.items.values(), self.known, self.gone)
            return alone and self.scope.dropped(card, None, card)
        above = self.state.items.get(card.parent)
        parent = card_of(above) if above else None
        return parent is not None and self.scope.dropped(card, task, parent)

    def _delete(self, card: Card, entry: Entry) -> None:
        """A refusal by GitHub only warns, and a card that changed since it was read
        stays: the next run looks at it again."""
        line = f"delete item {card.item} (was {card.level} {card.plan_id}: no longer in the plan)"
        if self.dry:
            self._change(line)
            self.gone.add(card.item)
            return
        if not self._deleted(card):
            return
        self._change(line)
        self.gone.add(card.item)
        del self.state.items[card.item]
        self.gh.check_budget("a map change")
        remove_entry(self.root, entry)

    def _deleted(self, card: Card) -> bool:
        try:
            return self.gh.delete_item(self.state.items[card.item])
        except BudgetError:
            raise
        except SyncError as exc:
            say("WARN", f"project-sync: card {card.plan_id} not deleted: {exc}", sys.stderr)
            return False

    def _supersede(self, card: Card, entry: Entry | None) -> None:
        """A card no unit took becomes Superseded only when this clone had it (its map)
        and either it is the run's own (solo, or its branch's task) or the base's plan no
        longer has it and nobody started it. Anyone else's card is left alone."""
        if card.superseded or entry is None or not self._may_supersede(card, entry):
            return
        self._change(f"supersede item {card.item} (was {card.level} {card.plan_id})")
        planned = False
        if not self.dry:
            self.gh.check_budget("a map change")
            item = self.state.items[card.item]
            planned = card.level in DELETABLE and _untouched(item, entry, self.specs)
            entry = replace(entry, superseded=True, planned=False)
            write_entry(self.root, entry)
        self._values(card.item, f"{card.plan_id} (superseded)", {"Status": SUPERSEDED})
        if not self.dry and planned:  # only now is that Status surely this clone's
            write_entry(self.root, replace(entry, planned=True))

    def _may_supersede(self, card: Card, entry: Entry) -> bool:
        """`entry` only proves this clone knew the card; its identity is the card's."""
        scope = self.scope
        if scope.solo or (bool(card.branch) and card.branch == scope.branch):
            return True
        started = card.begun or (bool(card.branch) and scope.worked(card.branch))
        if scope.base_plan is None or started:
            return False
        gone = not any(
            level == card.level and title == card.title for level, _, title in scope.base_plan
        )
        return gone and scope.base_had(card.level, card.title)

    def _unit(self, unit: Unit, card: Card | None, entry: Entry | None) -> str | None:
        """Its card made or brought up to date; the card's item, None when the run does
        not place it (not created: a dry run; someone's Superseded card)."""
        if card is None:
            created = self._create(unit)
            item = created.item if created else None
            self._values(item, unit.plan_id, unit.values)
            self._assignee(unit, item, new=True)
            return item
        if unit.level in DELETABLE and (card.begun or _digest(unit) == STARTED):
            entry = self._mark(entry or self._entry(unit, card))
        added = False
        if unit.level == PHASE and not self.scope.solo:
            unit, added = keep_advance(unit, card, self.state.items.get(card.item))
        full = may_rewrite(unit, card, self.scope.carries, added)
        if not full and card.superseded:  # someone's Superseded stays so
            self._remember(unit, card, entry)
            return None
        if full:
            self._draft(unit, self.state.items.get(card.item))
            self._values(card.item, unit.plan_id, self._dated(card.item, unit))
        else:
            values = {**self._empty(card.item, unit.values), **self._earlier(card.item, unit)}
            self._values(card.item, unit.plan_id, values)
            self._tell(unit, card)
        self._remember(unit, card, entry)
        self._assignee(unit, card.item, new=False)
        return card.item

    def _mark_all(self, items: Iterable[str]) -> None:
        """Before the run writes anything on a card."""
        for item in items:
            self.known[item] = self._mark(self.known[item])

    def _mark(self, entry: Entry) -> Entry:
        """The map says that this clone saw the card's work begun (on the card or in the plan
        here) before any write can take that off the card. It is never unsaid."""
        if entry.digest == STARTED:
            return entry
        entry = replace(entry, digest=STARTED)
        if not self.dry:
            self.gh.check_budget("a map change")
            write_entry(self.root, entry)
        return entry

    def _entry(self, unit: Unit, card: Card) -> Entry:
        return Entry(
            self.gh.key, card.item, unit.level, unit.plan_id, unit.title, unit.branch, unit.pr
        )

    def _tell(self, unit: Unit, card: Card) -> None:
        """A planned card from before cards had a text gets it, like an empty field,
        from any clone (started, it is its owner's)."""
        item = self.state.items.get(card.item)
        if item is None or unit.level == PHASE:
            return
        planned = _progress_index(card.status) <= 0 and unit.values.get("Status") == PLANNED
        same = item.title == unit.item_title and card.branch in ("", unit.branch)
        if planned and same and _bare_body(item.body, unit):
            self._draft(unit, item)
        elif same and same_text(item.body, unit.body):
            self.told.add(item.id)

    def _empty(self, item_id: str, values: dict[str, Value]) -> dict[str, Value]:
        """The values for the card's empty fields only (another person's card)."""
        current = self.state.items[item_id].values if item_id in self.state.items else {}
        empty = (None, "")
        return {
            name: wanted
            for name, wanted in values.items()
            if wanted not in empty and current.get(name.casefold()) in empty
        }

    def _in_step(self, unit: Unit, parent: str) -> Unit:
        """Another person's subtask leaves its Started to them while it would come before
        its task's, which only they may move back (a finished one's: _earlier)."""
        if unit.level != SUBTASK or unit.own or unit.merged:
            return unit
        above, mine = self.state.items.get(parent), unit.values.get("Started")
        shown = self.starts.get(parent) or (above.values.get("started") if above else None)
        if not (isinstance(mine, str) and isinstance(shown, str) and mine < shown):
            return unit
        return replace(unit, values={k: v for k, v in unit.values.items() if k != "Started"})

    def _dated(self, item_id: str, unit: Unit) -> dict[str, Value]:
        """A unit's values (a planned task has a date too, its branch's), less a Started that
        would clear the card's or move it forward from a shallow clone: its history may lack
        the first commits."""
        item, mine = self.state.items.get(item_id), unit.values.get("Started")
        shown = item.values.get("started") if item is not None else None
        later = isinstance(shown, str) and bool(shown)
        later = later and (not mine or str(mine) > str(shown))
        if not later or self.scope.whole():
            return unit.values
        return {k: v for k, v in unit.values.items() if k != "Started"}

    def _earlier(self, item_id: str, unit: Unit) -> dict[str, Value]:
        """A finished task's Started when the card has a later one: its subtasks' dates,
        filled by this run, would come before it."""
        item, mine = self.state.items.get(item_id), unit.values.get("Started")
        shown = item.values.get("started") if item is not None else None
        finished = unit.level == TASK and unit.values.get("Status") in (DONE, CLOSED)
        if not (finished and isinstance(mine, str) and isinstance(shown, str) and mine < shown):
            return {}
        self.starts[item_id] = mine
        return {"Started": mine}

    def _remember(self, unit: Unit, card: Card, old: Entry | None) -> None:
        """This clone's map: what it paired (local, ignored by git)."""
        entry = self._entry(unit, card)
        if old is not None and old.digest == STARTED:  # before the text: it is for good
            entry = replace(entry, digest=STARTED)
        elif card.item in self.told:
            entry = replace(entry, digest=_digest(unit))
        elif old is not None and _digest(unit) and self._as_left(card.item, old):
            entry = replace(entry, digest=old.digest)  # an older text, still the mirror's own
        if old is not None and replace(old, project=entry.project) == entry:
            return
        if not self.dry:
            self.gh.check_budget("a map change")
            write_entry(self.root, entry)

    def _as_left(self, item_id: str, entry: Entry) -> bool:
        """The card is still exactly as this clone's sync last left it."""
        item = self.state.items.get(item_id)
        now = fingerprint(item.title, item.body, item.values) if item is not None else ""
        return bool(now) and entry.digest == now

    def _assignee(self, unit: Unit, item_id: str | None, new: bool) -> None:
        """Assignees: only a draft with none (one just created, or read so), never a
        value already there."""
        login = unit.assignee
        item = self.state.items.get(item_id) if item_id else None
        empty = item is not None and item.content_id is not None and item.assignees == 0
        if login is None or not (new or empty):
            return
        line = f"assign {unit.plan_id} to {login}"
        if self.dry or (item_id is not None and self._assigned(item_id, login, unit.plan_id)):
            self._change(line)

    def _assigned(self, item: str, login: str, plan_id: str) -> bool:
        """A failure (no access, no such user, gh) only warns: the sync goes on."""
        try:
            return self.gh.assign_draft(item, login)
        except BudgetError:
            raise
        except SyncError as exc:
            say("WARN", f"project-sync: {plan_id} not assigned to {login}: {exc}", sys.stderr)
            return False

    def _create(self, unit: Unit) -> Entry | None:
        self._change(f"create item {unit.plan_id} ({unit.level}): {unit.item_title}")
        if self.dry:
            return None
        item = self.gh.create_item(unit.item_title, unit.body)
        entry = Entry(self.gh.key, item, unit.level, unit.plan_id, unit.title, unit.branch, unit.pr)
        entry = replace(entry, digest=_digest(unit))
        write_entry(self.root, entry)  # before anything else can fail (even the budget)
        return entry

    def _draft(self, unit: Unit, item: Item | None) -> None:
        if item is None or item.content_id is None:
            return
        same = same_text(item.body, unit.body)
        if unit.level in DELETABLE and item.title == unit.item_title and same:
            self.told.add(item.id)
        # another person's finished card: two plans may see different work ahead of it
        same = same or (not unit.own and _project_card.same_story(item.body, unit.body))
        if item.title == unit.item_title and same:
            return
        if unit.merged and not unit.own and not self.scope.abreast():
            return  # a clone behind the base never takes back what another one wrote
        if unit.level != PHASE and "PR" not in unit.values:
            return  # the PRs could not be listed: the text would lose its link
        self._change(f"edit item {unit.plan_id}: title/body")
        if not self.dry:
            self.gh.edit_draft(item.content_id, unit.item_title, unit.body)
            if unit.level in DELETABLE:
                self.told.add(item.id)

    def _values(self, item_id: str | None, label: str, values: dict[str, Value]) -> None:
        """Subtasks, then Status, last: a run cut short leaves the card's Status as it
        was, so the next run still sees itself further along and finishes the rewrite."""
        current = self.state.items[item_id].values if item_id in self.state.items else {}
        kinds = {s.name: s.kind for s in self.specs}
        for name, wanted in sorted(values.items(), key=lambda kv: RANK_FIELDS.get(kv[0], 0)):
            got = current.get(name.casefold())
            if _same_value(got, wanted, kinds[name]):
                continue
            self._change(f"set {label} {name}: {got!r} -> {wanted!r}")
            if not self.dry and item_id is not None:
                self._set(item_id, name, wanted, kinds[name])

    def _set(self, item_id: str, name: str, wanted: Value, kind: str) -> None:
        spec = self.state.fields[name.casefold()]
        if wanted is None or wanted == "":
            kind, value = "clear", ""
        elif kind == SINGLE_SELECT:
            value = spec.options[str(wanted).casefold()]
        elif kind == NUMBER and isinstance(wanted, float):
            value = _number(wanted)
        else:
            value = str(wanted)
        self.gh.set_value(self.state.id, item_id, spec, (kind, value))

    # milestones: one per release of the approved release plan
    def milestones(
        self,
        plan: ReleasePlan,
        units: list[Unit],
        existing: list[Milestone],
        prs: dict[str, PullRequest] | None,
    ) -> None:
        """Adopt (same title, even closed), rename (same `<release> — ` prefix) or create
        each release's milestone; close it once all its phases are Closed (never
        reopen, never delete); give it to its tasks' PRs that have none."""
        claimed: dict[str, Milestone] = {}
        for release in plan.releases:
            found = self._milestone(release, existing)
            if found is not None:
                claimed[release.name] = found
        self._strays(existing, {r.name for r in plan.releases})
        phase_status = {u.plan_id: u.values.get("Status") for u in units if u.level == PHASE}
        for release in plan.releases:
            found = claimed.get(release.name)
            done = all(phase_status.get(p) == CLOSED for p in release.phases)
            if found is not None and found.state == "open" and done:
                self._change(f"close milestone {one_line(found.title)} (every phase Closed)")
                if not self.dry:
                    self.gh.close_milestone(found.number)
        if prs is not None:
            self._assign(plan, units, prs, claimed)

    def _milestone(
        self, release: _release_table.Release, existing: list[Milestone]
    ) -> Milestone | None:
        """Its milestone: the only one titled `<release> — …` (adopted as it is, or
        renamed to the current goal), else a new one. Several: the human picks."""
        prefix = f"{release.name}{_release_table.SEPARATOR}"
        found = [m for m in existing if m.title.startswith(prefix)]
        if len(found) > 1:
            numbers = ", ".join(f"#{m.number}" for m in found)
            say(
                "WARN",
                f"project-sync: milestones {numbers} all start with {one_line(prefix)!r}: "
                f"release {release.name} left alone (rename the extra ones out of that prefix)",
                sys.stderr,
            )
            return None
        if found and found[0].title == release.title:
            return found[0]
        if found:
            old = found[0]
            self._change(
                f"rename milestone #{old.number}: {one_line(old.title)} -> {release.title}"
            )
            if not self.dry:
                self.gh.rename_milestone(old.number, release.title)
            return replace(old, title=release.title)
        self._change(f"create milestone {release.title}")
        if self.dry:
            return Milestone(0, release.title, "open")
        return self.gh.create_milestone(release.title)

    @staticmethod
    def _strays(existing: list[Milestone], names: set[str]) -> None:
        """A milestone shaped `<release> — <goal>` that no release claims: its release
        left the table. Never closed nor deleted here: the human decides."""
        for found in existing:
            name = found.title.partition(_release_table.SEPARATOR)
            if not name[1]:
                continue
            if name[0] and " " not in name[0] and name[0] not in names:
                say(
                    "WARN",
                    f"project-sync: milestone #{found.number} {one_line(found.title)!r} "
                    f"({found.state}) matches no release of {_releases.DOC} (removed from "
                    "the table?): left as it is",
                    sys.stderr,
                )

    def _assign(
        self,
        plan: ReleasePlan,
        units: list[Unit],
        prs: dict[str, PullRequest],
        claimed: dict[str, Milestone],
    ) -> None:
        """Each task's PR (open or merged, from this repository) without a milestone
        gets its phase's release milestone. A milestone already set stays."""
        for unit in units:
            pr = prs.get(unit.branch) if unit.level == TASK and unit.branch else None
            if pr is None or pr.milestone is not None:
                continue
            release = plan.phases.get(str(unit.values.get("Phase")))
            found = claimed.get(release) if release else None
            if found is None:
                continue
            self._change(f"assign PR #{pr.number} to milestone {one_line(found.title)}")
            if not self.dry:
                self.gh.assign_milestone(pr.number, found.number)


# ── entry point ──────────────────────────────────────────────────────────────


def _args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="project_sync.py", description="make project-sync")
    ap.add_argument("--dry-run", action="store_true", help="print the changes, write nothing")
    ap.add_argument("--timeout", type=int, help="seconds per gh call (default: [project] timeout)")
    ap.add_argument("--budget", type=int, help="seconds for the whole run (a gate passes 120)")
    ap.add_argument(
        "--gate",
        action="store_true",
        help="run by a gate: silent without [project], WARN on failure",
    )
    ap.add_argument("-v", "--verbose", action="store_true", help="log every gh call and change")
    ap.add_argument(
        "--busy", action="store_true", help="exit 0 when a project-sync runs in this checkout"
    )
    ap.add_argument(
        "--configured", action="store_true", help="exit 1 only when harness.toml has no [project]"
    )
    return ap.parse_args(argv)


def set_logging(verbose: bool) -> None:
    if LOG.handlers:
        LOG.setLevel(logging.INFO if verbose else logging.WARNING)
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("project-sync level=%(levelname)s %(message)s"))
    LOG.addHandler(handler)
    LOG.setLevel(logging.INFO if verbose else logging.WARNING)
    LOG.propagate = False


def read_plan(root: Path) -> dict[str, Any]:
    if not (root / _harness.FEATURES_FILE).is_file():
        raise SyncError("no feature_list.json: run make plan first")
    if _resume.index_stale():
        raise SyncError("feature_list.json is stale vs docs/plan/: run make plan first")
    data = _harness.plan_data()
    data.setdefault("phases", [])
    data.setdefault("features", [])
    return data


def plan_branches(
    data: dict[str, Any], cfg: _config.Config, phases: dict[str, str] | None = None
) -> list[str]:
    """The task branches (only of the tasks in `phases`, when given)."""
    out = []
    for task in data.get("features", []):
        if phases is not None and str(task.get("phase")) not in phases:
            continue
        try:
            out.append(_harness.task_branch(str(task["id"]), cfg))
        except ValueError:
            continue
    return out


def _eligible(gh: GitHub, branches: list[str], pulls: Pulls) -> Pulls:
    """The PRs that can get a milestone after a truncated list; a failure only warns
    (no PR gets a milestone this run), the rest of the sync goes on."""
    try:
        return gh.eligible_prs(branches, pulls)
    except BudgetError:
        raise
    except SyncError as exc:
        say("WARN", f"project-sync: {exc}; no PR gets a milestone this run", sys.stderr)
        return replace(pulls, eligible=None)


def list_pulls(gh: GitHub, branches: list[str]) -> Pulls | None:
    try:
        return gh.pull_requests(branches)
    except BudgetError:
        raise
    except SyncError as exc:
        say("WARN", f"project-sync: {exc}; the PR field is left as it is", sys.stderr)
        return None


def sync(  # noqa: PLR0913
    root: Path,
    pcfg: _config.ProjectConfig,
    runner: Runner,
    dry: bool,
    timeout: float,
    *,
    deadline: float | None = None,
    gate_pid: int | None = None,
) -> int:
    cfg = _config.load(root)
    data = read_plan(root)
    if not dry:
        no_gate_running(root, gate_pid)
        no_pending_repair(root)
        sweep_temporary(root)
        if map_dir(root).is_dir():
            ignore_itself(map_dir(root))  # a map from an earlier release: local from now on
    entries = load_map(root)
    plan = release_plan(root, [str(p["id"]) for p in data["phases"]])
    fragments = changelog_tasks(root)
    gh = GitHub(pcfg, runner, timeout, deadline)
    specs = field_specs(cfg.areas, plan is not None, fragments is not None)
    run = Sync(gh, root, specs, dry, print)
    project = gh.read()
    if plan is not None:
        gh.resolve_repository()
    existing = gh.milestones() if plan is not None else []  # every read before any write
    run.state = run.schema(project)
    branches = plan_branches(data, cfg)
    cards = [c for i in run.state.items.values() if (c := card_of(i)) is not None]
    idle = [c.branch for c in cards if _progress_index(c.status) <= 0]  # one could be deleted
    pulls = list_pulls(gh, [*branches, *idle])
    if plan is not None and pulls is not None and pulls.truncated:
        pulls = _eligible(gh, plan_branches(data, cfg, plan.phases), pulls)
    facts = GitFacts(deadline)
    solo = is_solo(root, facts)
    releases = plan.phases if plan is not None else None
    extra = Extra(releases, fragments, run.state.viewer, facts.head, solo)
    run.scope = scope_of(facts, pulls, solo)
    if not solo:
        proof = Drops(root, facts, data, run.scope)
        run.scope = replace(run.scope, dropped=proof.dropped, outdated=proof.outdated)
    units = PlanReader(data, cfg, facts, pulls.latest if pulls else None, extra).units()
    run.run(units, entries)
    if plan is not None:
        run.milestones(plan, units, existing, pulls.eligible if pulls else None)
    if dry:
        print(f"project-sync: dry run, nothing written ({run.changes} change(s) to {gh.key})")
    elif run.changes:
        print(f"project-sync: {run.changes} change(s) written to Project {gh.key}")
    else:
        print(f"project-sync: Project {gh.key} is up to date")
    return 0


def scope_of(facts: GitFacts, pulls: Pulls | None, solo: bool) -> Scope:
    """Who the run is and what git and GitHub say, but the proofs of a drop (Drops)."""
    heads = set(pulls.latest) if pulls is not None else None

    def asked(branch: str) -> bool:
        return heads is None or branch in heads

    base = None if solo else facts.base_plan()
    return Scope(
        solo=solo,
        branch=facts.head,
        base_plan=base[0] if base else None,
        base_order=base[1] if base else None,
        base_had=facts.base_had,
        carries=(lambda branch: True) if solo else facts.carries,
        worked=lambda b: asked(b) or facts.ref(b) is not None or facts.pushed(b),
        asked=asked,
        current=facts.base_current,
        abreast=facts.abreast,
        whole=facts.whole,
    )


def is_solo(root: Path, facts: GitFacts) -> bool:
    """Outside a git repository, and surely so: one person, every card is its own."""
    if not facts.repository and _git_path(root, "HEAD") is not None:
        raise SyncError("git cannot read this repository: run it again")
    return not facts.repository


def _git_path(root: Path, name: str) -> Path | None:
    """<name> in the checkout's git dir (a linked worktree has its own); None outside a
    git repository. Any other git failure is a SyncError (fail closed)."""
    res = subprocess.run(
        ["git", "rev-parse", "--git-path", name],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    rel = res.stdout.strip()
    if res.returncode == 0 and rel:
        return root / rel
    if "not a git repository" in res.stderr:
        return None
    raise SyncError(f"cannot find the git dir: {_clean(res.stderr)}")


def no_gate_running(root: Path, own: int | None) -> None:
    """No map write while another gate run of this project is alive (its close, PR or
    repair would see the map change under it). <own>: the gate that launched us."""
    runs = _git_path(root, "harness-gate-runs")
    marks = sorted(runs.glob("run_*")) if runs is not None and runs.is_dir() else []
    for mark in marks:
        pid = mark.name.removeprefix("run_")
        if pid != str(own) and live_run(pid):
            raise SyncError(
                f"a gate of this project is running (pid {pid}): run make project-sync after it"
            )


def no_pending_repair(root: Path) -> None:
    """A close repair snapshots the tree (review_with_codex.sh doc_repair_tree) and
    refuses the close if anything else changes: no map write until that close."""
    lock = _git_path(root, LOCK_NAME)
    pending = sorted(lock.parent.glob(REPAIR_GLOB)) if lock is not None else []
    if pending:
        raise SyncError(
            f"a close repair is pending ({pending[0].name}): the map waits until that close "
            "commits; run make project-sync after it"
        )


def _terminated(signum: int, frame: object) -> None:
    raise StoppedError("stopped by a signal (the running gh call was stopped too)")


@contextmanager
def terminable() -> Iterator[None]:
    """SIGTERM ends the run like any failure: the gh call in flight is killed and reaped
    (subprocess.run does it on an exception) before the lock is released."""
    previous = signal.signal(signal.SIGTERM, _terminated)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _expired(signum: int, frame: object) -> None:
    raise BudgetError("the run passed its time budget (stopped by the watchdog)")


@contextmanager
def watchdog(budget: int | None) -> Iterator[None]:
    """A portable outer bound (SIGALRM, main thread only): a stall the cooperative
    budget cannot see (git, the disk) still ends the run soon after --budget."""
    usable = budget is not None and hasattr(signal, "SIGALRM")
    if not usable or budget is None:
        yield
        return
    previous = signal.signal(signal.SIGALRM, _expired)
    signal.alarm(budget + WATCHDOG_GRACE)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@contextmanager
def one_run(root: Path) -> Iterator[None]:
    """One sync at a time per checkout: a second one (a gate's and the human's) would
    create the same items twice. Never waits: the later run stops and says why."""
    path = _git_path(root, LOCK_NAME)
    if path is None:
        yield
        return
    with os.fdopen(_open_lock(path), "a", encoding="utf-8") as handle:
        if not _flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB):
            raise SyncError("another project-sync is running in this checkout")
        yield


def _open_lock(path: Path) -> int:
    """The lock file, opened without following a link; a regular file or SyncError."""
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise SyncError(f"{path} is not a regular file: remove it")
    return fd


def _flock(fd: int, how: int) -> bool:
    """flock(); False only when another process holds it (other errors raise)."""
    try:
        fcntl.flock(fd, how)
    except BlockingIOError:
        return False
    return True


def busy(root: Path) -> bool:
    """A project-sync is running in this checkout (the close and the PR wait for it)."""
    path = _git_path(root, LOCK_NAME)
    if path is None or not path.is_file() or path.is_symlink():
        return False
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "r", encoding="utf-8"):
        return not _flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)


def _guarded(root: Path, args: argparse.Namespace, runner: Runner) -> int:
    deadline = monotonic() + args.budget if args.budget else None
    with watchdog(args.budget), terminable():
        return _bounded(root, args, runner, deadline)


def _bounded(root: Path, args: argparse.Namespace, runner: Runner, deadline: float | None) -> int:
    try:
        pcfg = _config.load_project(root)
        if pcfg is None:
            if not args.gate:  # a gate says nothing: the mirror is opt-in
                print(
                    f"project-sync: no [project] in {_config.CONFIG_FILE}: nothing to do (opt-in)"
                )
            return 0
        timeout = float(args.timeout or pcfg.timeout)
        with one_run(root):
            gate_pid = os.getppid() if args.gate else None
            return sync(
                root, pcfg, runner, args.dry_run, timeout, deadline=deadline, gate_pid=gate_pid
            )
    except (_config.ConfigError, SyncError, OSError) as exc:
        if args.gate:
            say("WARN", f"project-sync: {exc} — {GATE_ADVICE}", sys.stderr)
            return GATE_WARNED
        say("FAIL", f"project-sync: {exc}", sys.stderr)
        return 1


def main(argv: list[str], runner: Runner | None = None) -> int:
    args = _args(argv)
    top = _config.PROJECT_TIMEOUT_MAX
    for flag, value in (("--timeout", args.timeout), ("--budget", args.budget)):
        if value is not None and not 1 <= value <= top:
            say("FAIL", f"{flag} must be 1-{top} seconds", sys.stderr)
            return 2
    set_logging(args.verbose)
    if args.busy:
        return _busy_exit(Path.cwd())
    if args.configured:
        return _configured_exit(Path.cwd())
    return _guarded(Path.cwd(), args, runner or subprocess_runner)


def _configured_exit(root: Path) -> int:
    """--configured: 1 without [project]; 0 with it, also an invalid one (the gate's
    sync then warns about it)."""
    try:
        return 0 if _config.load_project(root) is not None else 1
    except (_config.ConfigError, OSError):
        return 0


def _busy_exit(root: Path) -> int:
    """--busy: 0 a sync holds the lock, 1 none, 2 cannot tell (the caller decides)."""
    try:
        return 0 if busy(root) else 1
    except (SyncError, OSError):
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
