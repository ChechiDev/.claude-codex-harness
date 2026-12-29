"""The end of a task, once the user gave the OK: task-close, PR, green CI, merge, cleaning.

Every step looks first at what is there, so the same command goes on after a crash. The
gates are the ones of the harness (`review_with_codex.sh`), whose output goes to a log. The
merge needs the OK of the user for exactly what is merged, and a CI that was green twice.
"""

from __future__ import annotations

import subprocess
from datetime import timedelta
from pathlib import Path
from typing import Final

import _harness
import _orchestrate_github as github
import _parallel_publish
import _resume
from _orchestrate_base import (
    BASE,
    GATES,
    Clock,
    Halt,
    base_branch,
    clean_env,
    fetch_base,
    git,
    one_line,
    pid_of,
)
from _orchestrate_clean import clean, is_inside, task_branches
from _orchestrate_github import Ci, PullRequest
from _orchestrate_herdr import Panes
from _orchestrate_plan import Stage, covers, in_main, next_step
from _orchestrate_quota import find_quota, pause
from _orchestrate_store import Entry, Journal, Kind, alone, folder

__all__ = ["finish", "run_gate"]

QUOTA_TRIES: Final = 3
CI_POLL: Final = 60.0
CI_LIMIT: Final = timedelta(hours=3)
GRACE: Final = timedelta(minutes=10)  # for GitHub to show the checks, or a new run of them
GITHUB_FAILURES: Final = 5  # in a row
BASE_TRIES: Final = 3
BASE_POLL: Final = 10.0
GREENS: Final = 2  # in a row: a workflow may show up after another one is green
LOG_LINES: Final = 6
WAITS: Final = frozenset({"UNKNOWN", "UNSTABLE", "BLOCKED"})  # they may settle by themselves
STOPS: Final = frozenset({"DIRTY", "BEHIND", "DRAFT"})


# ── the gates ────────────────────────────────────────────────────────────────


def run_gate(args: tuple[str, str], log: Path) -> int:
    """Run a gate of the harness, with its output in a file.

    Args:
        args: the gate and its task.
        log: the file.
    Returns:
        Its exit code.
    """
    with log.open("w", encoding="utf-8") as out:
        res = subprocess.run(
            [GATES, *args], stdin=subprocess.DEVNULL, stdout=out, stderr=out,
            env=clean_env(), check=False,
        )  # fmt: skip
    return res.returncode


def _gate(name: str, tid: str, clock: Clock) -> None:
    """A gate that ran to its end; a quota with its hour is waited for."""
    log = folder() / f"{name}-{tid}.log"
    text = ""
    for _ in range(QUOTA_TRIES):
        if run_gate((name, tid), log) == 0:
            return
        text = log.read_text(encoding="utf-8", errors="replace")
        quota = find_quota(text)
        if not quota or not pause(quota, clock):
            break
    said = one_line(" ".join(text.splitlines()[-LOG_LINES:]))
    raise Halt(f"{GATES} {name} {tid} failed: {said}", f"read {log}")


def _judge(tid: str, journal: Journal, clock: Clock) -> None:
    """The task-close of what the user approved, once; gaps go back to the plan."""
    if _harness.task_exempt(tid, pid_of(tid)):
        return
    if not (_harness.task_closed(tid, pid_of(tid)) and covers(tid, journal.last(Kind.JUDGED))):
        head = git("rev-parse", "HEAD")
        _gate("task-close", tid, clock)
        if not _harness.task_closed(tid, pid_of(tid)):
            journal.add(Entry(Kind.GAPS, tid, sha=head))
            raise Halt(
                f"the task-close of {tid} found gaps ({_harness.task_close(tid)})",
                "launch the next step, which plans them; the user looks at the task again after",
            )
        journal.add(Entry(Kind.JUDGED, tid, sha=head))
    _parallel_publish.commit_close(tid, git("branch", "--show-current"))


def _approved_head(tid: str, journal: Journal) -> str:
    """The one commit that may be merged, now that its close is made. What the branch gets
    from here on may reach the PR, and then nothing is merged (_Checks)."""
    head = git("rev-parse", "HEAD")
    if not covers(tid, journal.last(Kind.APPROVED), head):
        raise Halt(f"{tid} has commits made after the user's OK", "show it to the user again")
    return head


# ── the PR ───────────────────────────────────────────────────────────────────


def _pull(tid: str, branch: str, head: str, clock: Clock) -> PullRequest:
    """The PR of the branch. The PR step runs for an open one too: its safeguards (branch,
    clean tree, green check) are of the commit that is here now."""
    found = github.view(branch)
    if found and found.state == "CLOSED":
        raise Halt(f"PR #{found.number} is CLOSED", "the user decides: reopen it, or drop the task")
    if found and found.state == "MERGED" and found.head == head:
        return found
    _gate("pr", tid, clock)
    if tid in _resume.failed_prs():  # it may end with 0 and nothing done: a busy project-sync
        why = _resume.last_failure_reason("pr", tid) or f"read the log in {folder()}"
        raise Halt(f"the PR step of {tid} did not go through: {one_line(why)}", "run it again")
    after = github.view(branch)
    if after is None:
        raise Halt(f"{tid} has no PR after its PR step", f"read the log in {folder()}")
    if found and found.state == "OPEN":
        _require_same(after, found.number)
    return after


def _require_same(pr: PullRequest, number: int) -> None:
    if pr.number != number:
        raise Halt(f"PR #{pr.number} is there in the place of #{number}", f"look at {pr.url}")


class _Checks:
    """The wait for the CI of one commit in one PR."""

    def __init__(self, tid: str, head: str, journal: Journal, clock: Clock) -> None:
        self.tid = tid
        self.head = head
        self.journal = journal
        self.clock = clock
        self.base = base_branch()
        self.limit = clock.now() + CI_LIMIT
        self.patience = clock.now() + GRACE
        self.greens = 0
        self.failures = 0

    def _patient(self) -> bool:
        return self.clock.now() < self.patience

    def _look(self, number: int) -> PullRequest | None:
        """That PR now; None when GitHub did not answer, a few times."""
        try:
            found = github.view(str(number))
        except Halt:
            self.failures += 1
            if self.failures >= GITHUB_FAILURES:
                raise
            found = None
        self.failures = self.failures if found is None else 0
        self.greens = self.greens if found else 0
        return found

    def _red(self, pr: PullRequest) -> None:
        """Failed jobs run again once per commit: it may be an unstable test."""
        names = ", ".join(check.name for check in pr.failed)
        last = self.journal.last(Kind.RERUN)
        if last is None or last.sha != self.head:
            self.journal.add(Entry(Kind.RERUN, self.tid, names, sha=self.head))
            if github.rerun(pr):
                text = f"the CI failed in {names} and its failed jobs ran again: unstable?"
                self.journal.add(Entry(Kind.DOUBT, self.tid, text))
                self.patience = self.clock.now() + GRACE
                return
        elif self._patient():  # GitHub still shows the result of before
            return
        raise Halt(f"the CI is red in {names}: {pr.url}", "the user decides how it is repaired")

    def _green(self, pr: PullRequest) -> bool:
        if pr.merge_state in WAITS and self.greens >= GREENS and not self._patient():
            raise Halt(f"GitHub does not let PR #{pr.number} in: {pr.merge_state}", pr.url)
        self.greens += 1
        return self.greens >= GREENS and pr.merge_state not in WAITS

    def _ci(self, pr: PullRequest) -> bool:
        if pr.ci is Ci.GREEN:
            return self._green(pr)
        self.greens = 0
        if pr.ci is Ci.RED:
            self._red(pr)
        elif pr.ci is Ci.NONE and not self._patient():
            raise Halt(f"PR #{pr.number} has no CI, so nothing says it is green", pr.url)
        return False

    def _is_ours(self, pr: PullRequest) -> bool:
        """Whether GitHub has exactly our commit in it; it may be late, but not for long."""
        if pr.base != self.base:
            raise Halt(f"PR #{pr.number} goes to {pr.base}", f"it has to go to {self.base}")
        if pr.head == self.head:
            return True
        self.greens = 0
        if pr.state == "OPEN" and self._patient():
            return False
        raise Halt(f"PR #{pr.number} ({pr.state}) has other commits than this branch", pr.url)

    def _ready(self, pr: PullRequest) -> bool:
        """Whether it can be merged now, or already is."""
        if not self._is_ours(pr):
            return False
        if pr.state == "MERGED":
            return True
        if pr.state != "OPEN" or pr.merge_state in STOPS:
            raise Halt(f"PR #{pr.number} is {pr.state}, {pr.merge_state}", f"look at {pr.url}")
        return self._ci(pr)

    def wait(self, pr: PullRequest) -> PullRequest:
        """Wait until the PR can be merged.

        Args:
            pr: the PR as it was found.
        Returns:
            The PR as it is then: green twice in a row, or merged by somebody else.
        """
        now: PullRequest | None = pr
        while now is None or not self._ready(now):
            if self.clock.now() > self.limit:
                raise Halt(f"PR #{pr.number} is not ready after {CI_LIMIT}", f"look at {pr.url}")
            self.clock.sleep(CI_POLL)
            now = self._look(pr.number)
            if now:
                _require_same(now, pr.number)
        return now


def _require_in_base(tid: str, pr: PullRequest, clock: Clock) -> None:
    """Only what the base branch of origin has is merged, whatever GitHub says: our commit,
    or the task when a person merged this very PR in another way (squash)."""
    base = f"{BASE}/{base_branch()}"
    for _ in range(BASE_TRIES):
        there = fetch_base()
        if in_main(tid) and (pr.state == "MERGED" or is_inside(pr.head, there)):
            return
        clock.sleep(BASE_POLL)
    raise Halt(
        f"{base} does not have {tid} yet (PR #{pr.number})",
        f"look at {pr.url}, and run it again",
    )


def _merge(tid: str, head: str, journal: Journal, clock: Clock) -> None:
    pr = _pull(tid, git("branch", "--show-current"), head, clock)
    pr = _Checks(tid, head, journal, clock).wait(pr)
    if pr.state != "MERGED":
        github.merge(pr)
    _require_in_base(tid, pr, clock)
    journal.add(Entry(Kind.MERGED, tid, pr.url, sha=head))


# ── the whole end ────────────────────────────────────────────────────────────


def _take_to_base(tid: str, journal: Journal, clock: Clock) -> None:
    branch = git("branch", "--show-current")
    if branch not in task_branches(tid):
        raise Halt(f"this is {branch or 'no branch'}, not the branch of {tid}", "switch to it")
    _judge(tid, journal, clock)
    _merge(tid, _approved_head(tid, journal), journal, clock)


def finish(tid: str, journal: Journal, panes: Panes, clock: Clock) -> str:
    """Take an approved task to the base branch.

    Args:
        tid: the task, N.M.
        journal: its journal.
        panes: the terminal.
        clock: the time.
    Returns:
        What was done.
    """
    with alone("finish"):
        step = next_step(tid, journal)
        if step.stage not in (Stage.FINISH, Stage.DONE):
            raise Halt(f"{tid} is not ready to finish: {step.text}", "it needs the user's OK first")
        if step.stage is Stage.FINISH:
            _take_to_base(tid, journal, clock)
        return clean(tid, Path.cwd(), journal, panes)
