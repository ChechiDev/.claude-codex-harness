"""Two tasks in parallel and a `now` issue that interrupts one, end to end (step 13c).

The lab of test_parallel_real_e2e.py (installed project, bare origin, fakes for Codex, `gh`
and herdr; make, gates, guards, check.sh and git are real). 1.1 and 1.3 run in two worktrees
of one machine. Between two steps of 1.1, `make issue-start` puts #14 in its place: the
issue goes from its breakdown to its PR while 1.3 keeps working, 1.1 goes on after the merge,
and the pair ends as any other.
"""

from __future__ import annotations

from pathlib import Path

import _parallel_ledger as ledger
import pytest
from test_parallel_issue_e2e import (
    CLAIM,
    IID,
    ISSUE,
    SLUG,
    code_the_issue,
    in_progress,
    issue_of,
    lab,
    open_prs,
)
from test_parallel_real_e2e import FIRST, REF, SECOND, Lab, Task, build, kickoff, start_the_pair

__all__ = ["lab"]  # the fixture with the issue in GitHub

pytestmark = pytest.mark.e2e  # real install.sh / make check

TASKS = {"refs/tags/claim/task-1.1", "refs/tags/claim/task-1.3"}


def refused(lab: Lab, where: Path, why: str, *argv: str) -> None:
    """The command says <why> in one line, and changes nothing in origin, Codex or HEAD."""
    before = lab.refs(), lab.codex_runs(), lab.git(where, "rev-parse", "HEAD"), open_prs(lab)
    res = lab.run(where, *argv)
    out = res.stdout + res.stderr
    assert res.returncode != 0 and "[FAIL]" in out and "parallel: " in out and why in out, out
    assert before == (
        *(lab.refs(), lab.codex_runs(), lab.git(where, "rev-parse", "HEAD")),
        open_prs(lab),
    )


def now(lab: Lab) -> None:
    lab.ok(lab.main, "bash", "harness/issue.sh", "queue", "14", "now")


def paired(lab: Lab) -> tuple[dict[Task, str], Path]:
    """1.1 has its specs approved and nothing in progress; 1.3 is in the middle of its leaf."""
    root = lab.main
    branches = {
        t: lab.ok(root, "python3", "harness/_harness.py", "branch", t.tid).strip()
        for t in (FIRST, SECOND)
    }
    branches[ISSUE] = f"fix/{SLUG}"
    second = start_the_pair(lab, branches)
    lab.git(root, "add", "-A")
    lab.git(root, "commit", "-qm", "docs(plan): specs of 1.1")
    kickoff(lab, second, SECOND)
    lab.write(second, SECOND.spec, SECOND.spec_text("in_progress"))
    lab.make(second, "plan")
    lab.git(second, "add", "-A")
    lab.git(second, "commit", "-qm", "docs(plan): specs of 1.3")
    return branches, second


def test_a_now_issue_interrupts_a_task_of_the_pair(lab: Lab) -> None:
    root = lab.main
    branches, second = paired(lab)

    # Only a `now` issue, and only from the worktree of a task that has nothing in progress.
    refused(lab, root, "third line", "make", "issue-start", "N=14")
    now(lab)
    refused(lab, second, f"{SECOND.sid}", "make", "issue-start", "N=14")
    lab.make(root, "issue-start", "N=14")
    assert lab.git(root, "branch", "--show-current") == branches[ISSUE]
    assert lab.claims() == {*TASKS, CLAIM} and REF in lab.refs()
    assert issue_of(lab)["assignees"] == ["ana"]
    header = (root / f"docs/plan/issues/{SLUG}.md").read_text()
    assert f"- interrupts: {branches[FIRST]}\n" in header
    gates = ("bash", "harness/review_with_codex.sh")
    refused(lab, root, f"{FIRST.tid} is paused by {IID}", *gates, "task", FIRST.tid)

    # The issue is broken down and coded in that worktree, and 1.3 is closed meanwhile.
    code_the_issue(lab, root)
    assert in_progress(lab, root) == ISSUE.sid and in_progress(lab, second) == SECOND.sid
    build(lab, second, SECOND)

    # Its last close opens the PR of the pair. The task still waits for the merge.
    lab.gate(root, "doc", ISSUE.sid)
    assert open_prs(lab) == [branches[ISSUE]] and lab.claims() == TASKS
    refused(lab, root, f"{IID} is not closed in origin/main", "bash", "harness/issue.sh", "resume")
    lab.merge_pr(branches[ISSUE])
    refused(lab, root, "issue.sh resume", "make", "parallel-update")

    # 1.1 goes on where it was, with the issue in it, and closes first.
    lab.ok(root, "bash", "harness/issue.sh", "resume")
    assert lab.git(root, "branch", "--show-current") == branches[FIRST]
    lab.make(root, "parallel-update")
    assert (root / ISSUE.code).is_file()
    build(lab, root, FIRST)
    lab.refused_close(second, SECOND.tid, "is not TASK_CLOSE_APPROVED in origin/main")
    lab.gate(root, "task-close", FIRST.tid)
    assert open_prs(lab) == [branches[FIRST]]
    lab.merge_pr(branches[FIRST])
    lab.make(second, "parallel-update")
    lab.gate(second, "task-close", SECOND.tid)
    assert open_prs(lab) == [branches[SECOND]]
    lab.merge_pr(branches[SECOND])
    lab.make(second, "parallel-release")

    # Origin: no pair and no claim, and the three codes in main; both worktrees green.
    assert lab.refs() == {"refs/heads/main", *(f"refs/heads/{b}" for b in branches.values())}
    for task in (FIRST, SECOND, ISSUE):
        assert lab.in_main(task.code) == task.code_text().strip()
        assert "- status: done" in lab.in_main(task.spec)
        assert f"## {task.sid}" in lab.in_main("progress/history.md")
    records = ledger.parse(lab.in_main(ledger.PATH.as_posix()))
    assert [(r.line, r.other) for r in records] == [("1.1", "1.3"), ("1.3", "1.1")]
    for where, task in ((root, FIRST), (second, SECOND)):
        assert lab.git(where, "branch", "--show-current") == branches[task]
        assert lab.git(where, "status", "--porcelain") == ""
        lab.make(where, "check")


def test_a_now_issue_that_is_given_back_leaves_the_pair_as_it_was(lab: Lab) -> None:
    root = lab.main
    branches, second = paired(lab)
    before = lab.git(root, "rev-parse", "HEAD"), lab.git(second, "rev-parse", "HEAD")
    now(lab)
    lab.make(root, "issue-start", "N=14")
    lab.ok(root, "bash", "harness/issue.sh", "release", "14")
    assert issue_of(lab) == {"state": "OPEN", "labels": ["bug", "priority:now"], "assignees": []}
    assert lab.claims() == TASKS and open_prs(lab) == []
    assert lab.git(root, "branch", "--show-current") == branches[FIRST]
    assert before == (lab.git(root, "rev-parse", "HEAD"), lab.git(second, "rev-parse", "HEAD"))
    build(lab, root, FIRST)
    lab.gate(root, "task-close", FIRST.tid)
    assert open_prs(lab) == [branches[FIRST]]
