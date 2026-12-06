"""The close of a subtask after coupled re-gates (session closeman, from fly-in).

fly-in: after #150 the coupled re-gates ran top down (stack, roadmap, phase 01, task
1.3, task 1.5, plan 1.5.4), all approved and sealed; 1.5.4 was implemented and its code
gate approved. `doc 1.5.4` then failed before the commit: the re-gate of the sibling
task 1.3 (a done task: its verdict, receipt, seal, review history and two of its specs)
and CLAUDE.md (claude-planner's `## Project context`) are outside the close manifest of
1.5.4, which admits only the bookkeeping of its own chain (stack -> roadmap -> phase ->
task 1.5 -> leaf). No close of task 1.3 will ever run again, so nothing commits them.

Reproduced here on the sibling project of test_regate_siblings: task 1.1 done, task 1.2
in progress (1.2.1), both re-gated, approved and sealed.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest
from i0_projects import Installed
from test_regate_deadlock import _commit, _seal, _sh, _write
from test_regate_siblings import PHASE_DIR, _siblings, _spec

SIBLING = {
    "progress/plan_task_1.1.sha256",
    "progress/task_review_1.1.md",
    "progress/verdict_task_review_1.1.md.sha256",
    "progress/review_history/1.1.md",
    f"{PHASE_DIR}/1.1.1-s.md",
}


def _scope(project: Installed, sid: str = "1.2.1") -> subprocess.CompletedProcess[str]:
    return project.run("python3", "harness/_close_scope.py", "check", sid)


def _regated(tmp: Path) -> Installed:
    """Both sibling tasks re-gated (approved and sealed), CLAUDE.md revised by the
    planner, and the in-progress subtask's work in the tree."""
    project = _siblings(tmp)
    for tid in ("1.1", "1.2"):
        _regate_verdict(project, tid, "TASK_APPROVED")
        _seal(project, "task", tid)
        _write(project, f"progress/review_history/{tid}.md", f"# {tid}\n\nround 2\n")
    claude = project.root / "CLAUDE.md"
    claude.write_text(claude.read_text(encoding="utf-8") + "\nProject context: revised.\n")
    return project


def _regate_verdict(project: Installed, tid: str, verdict: str) -> None:
    """A new task verdict (round 2) and the receipt the gate writes for it."""
    rel = f"progress/task_review_{tid}.md"
    _write(project, rel, f"# Review\n\n**Verdict:** {verdict}\n\nRound 2 (re-gate).\n")
    digest = hashlib.sha256((project.root / rel).read_bytes()).hexdigest()
    _write(project, f"progress/verdict_task_review_{tid}.md.sha256", f"{digest}  {rel}  task\n")


def _blocked(res: subprocess.CompletedProcess[str]) -> set[str]:
    out = res.stdout + res.stderr
    return {
        line.split("'", 2)[1] for line in out.splitlines() if "outside the close manifest" in line
    }


@pytest.mark.e2e
def test_repro_regated_sibling_and_claude_md_block_the_close(tmp_path: Path) -> None:
    """Today: the sibling task's re-gate and CLAUDE.md block the close of 1.2.1."""
    project = _regated(tmp_path)
    res = _scope(project)
    assert res.returncode == 1, res.stdout + res.stderr
    assert _blocked(res) == SIBLING | {"CLAUDE.md"}


@pytest.mark.e2e
def test_a_plan_commit_by_the_human_unblocks_the_close(tmp_path: Path) -> None:
    """The route open today: the human commits exactly the blocked paths (no seal,
    verdict or spec edited); the close manifest is then clean."""
    project = _regated(tmp_path)
    _sh(project, "git", "add", "--", *sorted(SIBLING | {"CLAUDE.md"}))
    _sh(project, "git", "commit", "-qm", "docs(plan): re-gate task 1.1")
    res = _scope(project)
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.e2e
def test_a_sibling_spec_changed_after_its_seal_still_blocks(tmp_path: Path) -> None:
    project = _regated(tmp_path)
    _write(project, f"{PHASE_DIR}/1.1.1-s.md", _spec("1.1.1", "done", ac="works better"))
    assert _blocked(_scope(project)) >= SIBLING


@pytest.mark.e2e
def test_a_sibling_regate_not_approved_still_blocks(tmp_path: Path) -> None:
    project = _regated(tmp_path)
    _regate_verdict(project, "1.1", "TASK_REJECTED")
    assert _blocked(_scope(project)) >= SIBLING


@pytest.mark.e2e
def test_an_unchanged_sibling_admits_nothing_new(tmp_path: Path) -> None:
    """Only a re-gate (a seal differing from HEAD) is carried: a sibling spec edit
    with its old seal is foreign."""
    project = _siblings(tmp_path)
    _commit(project, "the re-gate inputs, not re-gated")
    _write(project, f"{PHASE_DIR}/1.1.1-s.md", _spec("1.1.1", "done", ac="works again"))
    assert f"{PHASE_DIR}/1.1.1-s.md" in _blocked(_scope(project))
