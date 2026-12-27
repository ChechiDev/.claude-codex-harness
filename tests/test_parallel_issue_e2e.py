"""A task and an issue at the same time, end to end (step 13a/13b of the parallel design).

The lab of test_parallel_real_e2e.py: a project installed with the real install.sh, a bare
origin, and fakes for Codex, `gh` (with the issue) and herdr. The rest is real: make, the
gates, the guards, check.sh and git. 1.1 runs in the main checkout, `make parallel-start
T=ISS-14` claims the issue in a second worktree, and both go to the end in either order: the
second one through `make parallel-update`, with one open PR at a time; then the release.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import _parallel_ledger as ledger
import pytest
from test_parallel_issue import IN_PROGRESS, ISSUE_GH
from test_parallel_real_e2e import CODEX, FIRST, REF, Lab, Task, build, kickoff, make_lab

pytestmark = pytest.mark.e2e  # real install.sh / make check

IID = "ISS-14"
SLUG = f"{IID}-fix-thing"
CLAIM = f"refs/tags/claim/{IID}"
SPEC_OF_CODEX = 'spec="$(ls docs/plan/phase-01-*/"$id"-*.md)"'


@dataclass(frozen=True)
class IssueTask(Task):
    @property
    def spec(self) -> str:
        return f"docs/plan/issues/{SLUG}/{self.sid}-{self.name}.md"


ISSUE = IssueTask(IID, "wave")


def git_out(lab: Lab, ref: str) -> str:
    return lab.git(lab.tmp, "--git-dir", str(lab.origin), "rev-parse", ref)


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    found = make_lab(tmp_path)
    bin_dir = tmp_path / "fakebin"
    assert SPEC_OF_CODEX in CODEX
    anywhere = (
        'spec="$(ls docs/plan/phase-01-*/"$id"-*.md docs/plan/issues/*/"$id"-*.md | head -1)"'
    )
    issue_gate = '  issue)   verdict "progress/issue_review_$id.md" ISSUE_APPROVED ;;\n  plan) '
    codex = CODEX.replace(SPEC_OF_CODEX, anywhere).replace("  plan) ", issue_gate, 1)
    (bin_dir / "codex").write_text(codex)
    (bin_dir / "gh").rename(bin_dir / "gh-pr")
    (bin_dir / "gh-issue").write_text(ISSUE_GH)
    (bin_dir / "gh").write_text(
        '#!/bin/sh\ncase "$1" in issue|label) exec gh-issue "$@" ;; esac\nexec gh-pr "$@"\n'
    )
    for name in ("gh", "gh-issue"):
        (bin_dir / name).chmod(0o755)
    (found.fake / f"test_{ISSUE.sid}.py").write_text(ISSUE.test_text())
    state = json.loads((tmp_path / "gh.json").read_text())
    state["issue"] = {"state": "OPEN", "labels": ["bug", "priority:next"], "assignees": []}
    (tmp_path / "gh.json").write_text(json.dumps(state))
    return found


def issue_of(lab: Lab) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((lab.tmp / "gh.json").read_text())["issue"]
    return found


def open_prs(lab: Lab) -> list[object]:
    return [p["headRefName"] for p in lab.pulls() if p["state"] == "OPEN"]


def in_progress(lab: Lab, where: Path) -> str:
    return lab.ok(where, "python3", "harness/_harness.py", "in-progress-id").strip()


def start_the_pair(lab: Lab, branches: dict[Task, str]) -> Path:
    """1.1 is kicked off in the main checkout, and the issue is started beside it."""
    root = lab.main
    lab.git(root, "switch", "-qc", branches[FIRST])
    kickoff(lab, root, FIRST)
    lab.make(root, "parallel-start", f"T={IID}")
    second = root.with_name(f"{root.name}-{IID}")
    assert lab.git(second, "branch", "--show-current") == branches[ISSUE]
    assert lab.git(second, "status", "--porcelain", "-uall") == f"?? docs/plan/issues/{SLUG}.md"
    assert lab.claims() == {"refs/tags/claim/task-1.1", CLAIM} and REF in lab.refs()
    assert issue_of(lab) == {
        "state": "OPEN",
        "labels": ["bug", IN_PROGRESS],
        "assignees": ["ana"],
    }
    herdr = (lab.fake / "herdr.log").read_text().splitlines()
    assert herdr[0].startswith(f"tab create --cwd {second} --label {IID} "), herdr
    assert f"Work on issue {IID}: Fix thing" in herdr[1], herdr
    return second


def code_the_issue(lab: Lab, where: Path) -> None:
    """Breakdown, issue gate, plan gate, code and code gate: all but the last close."""
    lab.write(where, ISSUE.spec, ISSUE.spec_text("pending"))
    lab.make(where, "plan")
    lab.gate(where, "issue", IID)
    lab.write(where, ISSUE.spec, ISSUE.spec_text("in_progress"))
    lab.make(where, "plan")
    lab.gate(where, "plan", ISSUE.sid)
    assert lab.guard_write(where, ISSUE.code) == 0
    assert lab.guard_write(where, FIRST.code) == 2  # it is of the other line
    lab.write(where, ISSUE.code, ISSUE.code_text())
    lab.write(where, "progress/current.md", f"# Current\n\n{ISSUE.sid} in progress.\n")
    with (where / "progress/history.md").open("a") as history:
        history.write(f"\n## {ISSUE.sid}\n\nDone.\n")
    lab.gate(where, "code", ISSUE.sid)


def verify_the_end(lab: Lab, branches: dict[Task, str], second: Path) -> None:
    """No pair and no claim in origin, both lines in main, and three green trees."""
    root = lab.main
    assert lab.refs() == {"refs/heads/main", *(f"refs/heads/{b}" for b in branches.values())}
    assert "TASK_CLOSE_APPROVED" in lab.in_main(f"progress/task_close_{FIRST.tid}.md")
    for task in (FIRST, ISSUE):
        assert lab.in_main(task.code) == task.code_text().strip()
        assert "- status: done" in lab.in_main(task.spec)
        assert f"## {task.sid}" in lab.in_main("progress/history.md")
    records = ledger.parse(lab.in_main(ledger.PATH.as_posix()))
    assert sorted((r.line, r.other, r.branch, r.skipped) for r in records) == [
        (FIRST.tid, IID, branches[FIRST], ()),
        (IID, FIRST.tid, branches[ISSUE], ()),
    ]
    for where, task in ((root, FIRST), (second, ISSUE)):
        assert lab.git(where, "branch", "--show-current") == branches[task]
        assert lab.git(where, "status", "--porcelain") == ""
        lab.make(where, "check")
    lab.git(root, "switch", "-q", "main")
    lab.git(root, "pull", "-q", "--ff-only", "origin", "main")
    lab.make(root, "check")


@pytest.mark.parametrize("first", ["issue", "task"])
def test_a_task_and_an_issue_go_to_the_end_on_one_machine(lab: Lab, first: str) -> None:
    root = lab.main
    name = lab.ok(root, "python3", "harness/_harness.py", "branch", FIRST.tid).strip()
    branches = {FIRST: name, ISSUE: f"fix/{SLUG}"}
    second = start_the_pair(lab, branches)

    # Each worktree has its own leaf in progress, at the same time.
    code_the_issue(lab, second)
    assert in_progress(lab, second) == ISSUE.sid
    build(lab, root, FIRST)
    assert in_progress(lab, second) == ISSUE.sid

    if first == "issue":
        # The last close of the issue opens the only PR, and its claim goes.
        lab.gate(second, "doc", ISSUE.sid)
        assert open_prs(lab) == [branches[ISSUE]]
        assert lab.claims() == {"refs/tags/claim/task-1.1"}
        # The task closes, but its PR waits for the merge of that one.
        res = lab.run(root, "bash", "harness/review_with_codex.sh", "task-close", FIRST.tid)
        assert f"{IID} (ana) has the open PR of the pair" in res.stdout + res.stderr
        assert open_prs(lab) == [branches[ISSUE]]
        assert branches[FIRST] not in {r.removeprefix("refs/heads/") for r in lab.refs()}
        lab.merge_pr(branches[ISSUE])
        lab.make(root, "parallel-update")
        lab.gate(root, "pr", FIRST.tid)
        assert open_prs(lab) == [branches[FIRST]]
        last = FIRST
    else:
        lab.gate(root, "task-close", FIRST.tid)
        assert open_prs(lab) == [branches[FIRST]]
        # The issue closes its last subtask, but its PR waits and its claim stays.
        res = lab.run(second, "bash", "harness/review_with_codex.sh", "doc", ISSUE.sid)
        assert f"{FIRST.tid} (ana) has the open PR of the pair" in res.stdout + res.stderr
        assert lab.git(second, "log", "-1", "--format=%s") == f"feat(domain): it works [{IID}.1]"
        assert open_prs(lab) == [branches[FIRST]] and lab.claims() == {CLAIM}
        lab.merge_pr(branches[FIRST])
        lab.make(second, "parallel-update")
        lab.gate(second, "pr", IID)
        assert open_prs(lab) == [branches[ISSUE]]
        last = ISSUE

    assert lab.claims() == set()
    where = root if last == FIRST else second
    assert git_out(lab, branches[last]) == lab.git(where, "rev-parse", "HEAD")
    lab.merge_pr(branches[last])
    lab.make(where, "parallel-release")
    verify_the_end(lab, branches, second)


def test_an_issue_that_is_given_up_leaves_the_task_alone(lab: Lab) -> None:
    root = lab.main
    name = lab.ok(root, "python3", "harness/_harness.py", "branch", FIRST.tid).strip()
    branches = {FIRST: name, ISSUE: f"fix/{SLUG}"}
    second = start_the_pair(lab, branches)
    res = lab.run(second, "bash", "harness/issue.sh", "release", "14")
    assert res.returncode != 0 and f"ABANDON={IID}" in res.stdout + res.stderr
    lab.git(root, "worktree", "remove", "--force", str(second))
    lab.git(root, "branch", "-D", branches[ISSUE])
    lab.make(root, "parallel-release", f"ABANDON={IID}")
    assert lab.claims() == {"refs/tags/claim/task-1.1"}
    assert issue_of(lab) == {"state": "OPEN", "labels": ["bug", "priority:next"], "assignees": []}
    build(lab, root, FIRST)
    lab.gate(root, "task-close", FIRST.tid)
    assert open_prs(lab) == [branches[FIRST]]
    lab.merge_pr(branches[FIRST])
    lab.make(root, "parallel-release")
    assert lab.refs() == {"refs/heads/main", f"refs/heads/{branches[FIRST]}"}
