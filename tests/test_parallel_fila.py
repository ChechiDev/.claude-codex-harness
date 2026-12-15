"""Characterization tests: the single-line ("fila") flow as it works today.

The parallel work (steps 5-13 of design-parallel.md) must not change what happens
when only one task or issue is in flight. These tests pin that behaviour:

* kickoff (`task-ready`) admits a task only when the previous task of the phase is
  TASK_CLOSE_APPROVED (so a closed 1.1 does not admit 1.3 over a pending 1.2),
  and `validate` enforces the same order;
* `task-close-ready` looks at its own task only and takes no lock from another one;
* `pr_due` is per task: it fires when all the leaves of that task are complete, whatever
  the other tasks are doing, and `harness.toml` `[git] auto_pr = false` turns it off;
* `issue-start` of a `next` issue waits for an open task branch, a `now` issue
  interrupts it from that branch, a second issue cannot start on top of the first,
  and none of it writes a parallel registry in origin.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from conftest import TOOLKIT, Plan

SPEC_DIR = "docs/plan/phase-01-p01"
MATRIX_OK = (
    "## Traceability\n\n| Point | Test | Status |\n|---|---|---|\n"
    "| goal: g. | tests/acceptance/test_1.1.1.py::test_ac1_works | met |\n"
)
FAKE_GH = Path(__file__).resolve().parent / "fake_gh.py"
TASK_BRANCH = "feat/1.1-task-1-1"

# ── plan helpers (a phase sealed without specs: the task flow) ───────────────


def _out(res: subprocess.CompletedProcess[str]) -> str:
    return res.stdout + res.stderr


def _task_flow(plan: Plan, *tasks: str) -> Plan:
    plan.phase("01", *tasks).phase("02").approve_roadmap().sync()
    assert plan.run_py("_guard.py", "seal", "roadmap").returncode == 0
    plan.approve_phase("01")
    res = plan.run_py("_guard.py", "seal", "phase", "01")
    assert res.returncode == 0, _out(res)
    return plan


def _spec(plan: Plan, sid: str, status: str = "pending") -> None:
    plan.sub(sid, status).sync()


def _approve_task(plan: Plan, tid: str) -> None:
    plan.verdict(f"task_review_{tid}.md", "TASK_APPROVED")
    res = plan.run_py("_guard.py", "seal", "task", tid)
    assert res.returncode == 0, _out(res)


def _close_task(plan: Plan, tid: str) -> None:
    (plan.root / "progress" / f"task_close_{tid}.md").write_text(
        f"# Task close\n\n**Verdict:** TASK_CLOSE_APPROVED\n\n{MATRIX_OK}"
    )


def _finished_task(plan: Plan, tid: str) -> None:
    """Task `tid` kicked off, its only leaf done, approved and closed."""
    _spec(plan, f"{tid}.1", "done")
    _approve_task(plan, tid)
    _close_task(plan, tid)


# ── kickoff: task-ready ──────────────────────────────────────────────────────


@pytest.mark.e2e
def test_kickoff_needs_the_previous_task_closed_so_no_gaps(plan: Plan) -> None:
    _task_flow(plan, "1.1", "1.2", "1.3")
    _finished_task(plan, "1.1")
    _spec(plan, "1.3.1")
    res = plan.run_py("_harness.py", "task-ready", "1.3")
    assert res.returncode == 1
    assert "task 1.2 is not TASK_CLOSE_APPROVED" in res.stdout  # 1.1 closed is not enough
    _spec(plan, "1.2.1", "done")
    _approve_task(plan, "1.2")
    _close_task(plan, "1.2")
    assert plan.run_py("_harness.py", "task-ready", "1.3").returncode == 0


@pytest.mark.e2e
def test_kickoff_of_the_first_task_needs_no_predecessor(plan: Plan) -> None:
    _task_flow(plan, "1.1", "1.2")
    _spec(plan, "1.1.1")
    assert plan.run_py("_harness.py", "task-ready", "1.1").returncode == 0


@pytest.mark.e2e
def test_validate_rejects_a_task_started_out_of_order(plan: Plan) -> None:
    _task_flow(plan, "1.1", "1.2", "1.3")
    _finished_task(plan, "1.1")
    _spec(plan, "1.3.1", "in_progress")
    plan.verdict("task_review_1.3.md", "TASK_APPROVED")
    res = plan.validate()
    assert res.returncode == 1
    assert "task 1.3 started but task 1.2 is not TASK_CLOSE_APPROVED" in res.stdout


@pytest.mark.e2e
def test_validate_rejects_specs_written_before_the_previous_task_closes(plan: Plan) -> None:
    _task_flow(plan, "1.1", "1.2")
    _spec(plan, "1.1.1", "in_progress")
    plan.verdict("task_review_1.1.md", "TASK_APPROVED")
    _spec(plan, "1.2.1")
    res = plan.validate()
    assert res.returncode == 1
    assert "task 1.2 has subtask specs before its kickoff" in res.stdout


@pytest.mark.e2e
def test_task_ready_does_not_touch_any_parallel_state(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _spec(plan, "1.1.1")
    before = sorted(p.relative_to(plan.root).as_posix() for p in plan.root.rglob("*"))
    assert plan.run_py("_harness.py", "task-ready", "1.1").returncode == 0
    after = sorted(p.relative_to(plan.root).as_posix() for p in plan.root.rglob("*"))
    assert after == before  # read-only: no registry, ledger or token written
    assert not (plan.root / "progress/parallel.json").exists()


# ── task close ───────────────────────────────────────────────────────────────


@pytest.mark.e2e
def test_task_close_ready_looks_only_at_its_own_task(plan: Plan) -> None:
    _task_flow(plan, "1.1", "1.2")
    _spec(plan, "1.1.1", "done")
    _approve_task(plan, "1.1")
    assert plan.run_py("_harness.py", "task-close-ready", "1.1").returncode == 0
    _spec(plan, "1.2.1")  # the next task already has a spec: 1.1 can still close
    assert plan.run_py("_harness.py", "task-close-ready", "1.1").returncode == 0


@pytest.mark.e2e
def test_task_close_ready_waits_for_an_unfinished_leaf(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _spec(plan, "1.1.1", "done")
    _spec(plan, "1.1.2", "in_progress")
    _approve_task(plan, "1.1")
    res = plan.run_py("_harness.py", "task-close-ready", "1.1")
    assert res.returncode == 1
    assert "1.1.2" in res.stdout


# ── pr_due ───────────────────────────────────────────────────────────────────


def test_pr_due_is_per_task_and_ignores_the_other_tasks(plan: Plan) -> None:
    plan.phase("01", "1.1", "1.2").sub("1.1.1", "done").sub("1.2.1", "in_progress")
    plan.approve_roadmap().approve_phase("01").sync()
    res = plan.run_py("_pr.py", "pr-due", "1.1.1")
    assert res.returncode == 0  # 1.1 is complete although 1.2 is still running
    assert res.stdout.strip() == "1.1"
    assert plan.run_py("_pr.py", "pr-due", "1.2.1").returncode == 1


def test_pr_due_waits_for_the_last_leaf_of_its_task(plan: Plan) -> None:
    plan.phase("01", "1.1").sub("1.1.1", "done").sub("1.1.2", "in_progress")
    plan.approve_roadmap().approve_phase("01").sync()
    assert plan.run_py("_pr.py", "pr-due", "1.1.1").returncode == 1
    assert plan.run_py("_pr.py", "pr-due", "1.1.2").returncode == 1


def test_pr_due_is_off_with_auto_pr_false_even_when_complete(plan: Plan) -> None:
    plan.phase("01", "1.1").sub("1.1.1", "done").approve_roadmap().approve_phase("01")
    plan.config("[git]\nauto_pr = false\n").sync()
    assert plan.run_py("_pr.py", "pr-due", "1.1.1").returncode == 1


def test_pr_due_prints_the_task_id_only(plan: Plan) -> None:
    plan.phase("01", "1.1").sub("1.1.1", "done").approve_roadmap().approve_phase("01").sync()
    res = plan.run_py("_pr.py", "pr-due", "1.1.1")
    assert (res.returncode, res.stdout, res.stderr) == (0, "1.1\n", "")


# ── issue-start ──────────────────────────────────────────────────────────────


def _plan_json() -> str:
    sub = {"id": "1.1.1", "title": "s", "status": "done", "depends": [], "files": []}
    task = {"id": "1.1", "title": "Task 1.1", "phase": "01", "subtasks": [sub]}
    data: dict[str, Any] = {"phases": [{"id": "01", "tasks": ["1.1"]}], "features": [task]}
    return json.dumps(data)


@dataclass
class Repo:
    root: Path
    state: Path
    env: dict[str, str]

    def git(self, *args: str) -> str:
        res = subprocess.run(
            ["git", *args], cwd=self.root, text=True, capture_output=True, env=self.env
        )
        assert res.returncode == 0, res.stderr
        return res.stdout.strip()

    def issue(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["python3", str(TOOLKIT / "lib/_issue.py"), *args],
            cwd=self.root,
            text=True,
            capture_output=True,
            env=self.env,
            check=False,
        )

    def set_priority(self, number: str, priority: str) -> None:
        data = json.loads(self.state.read_text())
        data["issues"][number]["labels"] = ["refactor", f"priority:{priority}"]
        self.state.write_text(json.dumps(data))

    def open_task(self) -> None:
        self.git("switch", "-q", "-c", TASK_BRANCH)
        (self.root / "src").mkdir(exist_ok=True)
        (self.root / "src/a.py").write_text("a = 1\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "wip")
        self.git("push", "-q", "origin", TASK_BRANCH)

    def remote_refs(self) -> str:
        return self.git("ls-remote", "origin")


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    FAKE_GH.chmod(0o755)
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    state = tmp_path / "gh.json"
    issue = {"labels": ["refactor", "priority:next"], "assignees": [], "body": "## Problem\nx\n"}
    state.write_text(
        json.dumps(
            {
                "me": "alice",
                "next": 16,
                "issues": {
                    "14": {"title": "Replace the mask", **issue},
                    "15": {"title": "Rename the tag", **issue},
                },
            }
        )
    )
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GIT_AUTHOR_NAME": "alice",
        "GIT_AUTHOR_EMAIL": "alice@x",
        "GIT_COMMITTER_NAME": "alice",
        "GIT_COMMITTER_EMAIL": "alice@x",
        "HARNESS_GH": str(FAKE_GH),
        "FAKE_GH_STATE": str(state),
    }
    root = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(origin), str(root)], check=True, env=env)
    work = Repo(root, state, env)
    (root / "feature_list.json").write_text(_plan_json())
    work.git("add", "-A")
    work.git("commit", "-qm", "init")
    work.git("push", "-q", "origin", "HEAD:main")
    work.git("fetch", "-q", "origin")
    return work


def test_next_issue_waits_for_an_open_task_and_writes_nothing(repo: Repo) -> None:
    repo.open_task()
    before = repo.remote_refs()
    res = repo.issue("start", "14")
    assert res.returncode == 1
    assert f"a task is open ({TASK_BRANCH})" in _out(res)
    assert repo.remote_refs() == before  # no claim, no registry


@pytest.mark.e2e
def test_next_issue_starts_with_no_task_open_and_only_a_claim_in_origin(repo: Repo) -> None:
    before = set(repo.remote_refs().splitlines())
    res = repo.issue("start", "14")
    assert res.returncode == 0, _out(res)
    new = set(repo.remote_refs().splitlines()) - before
    names = {line.split()[1].removesuffix("^{}") for line in new}  # peeled tag lines
    assert names == {"refs/tags/claim/ISS-14"}  # and no registry


@pytest.mark.e2e
def test_now_issue_interrupts_only_from_the_open_task_branch(repo: Repo) -> None:
    repo.open_task()
    repo.set_priority("14", "now")
    repo.git("switch", "-q", "main")
    res = repo.issue("start", "14")
    assert res.returncode == 1
    assert f"run it from the open task branch it interrupts ({TASK_BRANCH})" in _out(res)
    repo.git("switch", "-q", TASK_BRANCH)
    res = repo.issue("start", "14")
    assert res.returncode == 0, _out(res)
    assert "harness/parallel" not in repo.remote_refs()
    header = next((repo.root / "docs/plan/issues").glob("ISS-14-*.md")).read_text()
    assert f"- interrupts: {TASK_BRANCH}" in header


@pytest.mark.e2e
def test_a_second_issue_is_refused_while_the_first_header_is_uncommitted(repo: Repo) -> None:
    # What stops it today is the dirty-tree rule (the generated header is untracked).
    assert repo.issue("start", "14").returncode == 0
    res = repo.issue("start", "15")
    assert res.returncode == 1
    assert "uncommitted changes" in _out(res)
    assert "refs/tags/claim/ISS-15" not in repo.remote_refs()
