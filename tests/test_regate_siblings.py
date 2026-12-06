"""Re-gates that block each other or reach a done subtask (session rega, from fly-in).

P1 (decision B): two sibling tasks of one phase, both approved and sealed, both
changed while a subtask of the second one is in progress. Each task gate's
counterfactual run assumed only the re-gates *below* its target, so each one stayed
red on the other's seal and no order of the two gates could approve. Now a gate
assumes every other pending re-gate except one above it.

P2 (decision C): the plan gate of a done subtask ran as a re-plan of its sealed
oracle, with no close that could ever commit the rewrite. Now it is refused, and
the only rewrite of another subtask's oracle is a later subtask's `migrates:`
(issue or task lane, issue #149).

P3: the third run's accounting rule names a test of the in-progress oracle that its
re-plan must fix, remove or move to another subtask.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import TOOLKIT, Plan
from i0_projects import Installed, install_project
from test_regate_deadlock import (
    COUNTERFACTUAL,
    PLAN_MD,
    REFERENCE,
    _check,
    _commit,
    _gate,
    _green,
    _prompt,
    _seal,
    _sh,
    _verdict,
    _write,
)
from test_regate_inflight import THIRD

PHASE_FILE = "docs/plan/phase-01-greetings.md"
PHASE_DIR = "docs/plan/phase-01-greetings"
PHASE_MD = (
    "# Phase 01 — Greetings\n- goal: say hello.\n\n"
    "## 1.1 Greeting\n- layer: domain\n- goal: a greet function.\n\n"
    "## 1.2 Farewell\n- layer: domain\n- goal: a farewell function.\n"
)
SPEC = (
    "# {sid} Sub {sid}\n- status: {status}\n- layer: domain\n- depends: {depends}\n"
    "- files:\n  - src/demo/m{slug}.py\n{extra}"
    "- acceptance:\n  - AC1 | {ac} | tests/acceptance/test_{sid}.py::test_ac1\n"
)
GREEN_ORACLE = 'def test_ac1() -> None:\n    """AC1: works."""\n    assert True\n'
# The in-progress oracle: green until the subtask's work in progress creates its file.
OPEN_ORACLE = (
    "from pathlib import Path\n\n\n"
    "def test_ac1() -> None:\n"
    '    """AC1: works."""\n'
    '    assert not Path("src/demo/m121.py").exists()\n'
)
MATRIX_OK = (
    "## Traceability\n\n| Point | Test | Status |\n|---|---|---|\n"
    "| goal: g. | tests/acceptance/test_1.1.1.py::test_ac1 | met |\n"
)


def _spec(sid: str, status: str, depends: str = "none", ac: str = "works", extra: str = "") -> str:
    slug = sid.replace(".", "")
    return SPEC.format(sid=sid, status=status, depends=depends, slug=slug, ac=ac, extra=extra)


def _siblings(tmp: Path) -> Installed:
    """Task flow: task 1.1 approved, sealed and closed (1.1.1 done); task 1.2 approved
    and sealed, 1.2.1 in progress with its oracle sealed, 1.2.2 pending. Green. Then
    one decision changes a done spec of 1.1 and a pending spec of 1.2 (fly-in: the
    phase gate's new `depends` in 1.3.1, the revised 1.5.x specs), and the work in
    progress turns 1.2.1's own oracle red."""
    project = install_project(tmp, "python")
    _sh(project, "git", "checkout", "-qb", "feat/1.2")
    _write(project, "docs/plan/PLAN.md", PLAN_MD)
    _write(project, PHASE_FILE, PHASE_MD)
    _sh(project, "make", "-s", "plan")
    _verdict(project, "roadmap_review.md", "ROADMAP_APPROVED")
    _seal(project, "roadmap")
    _verdict(project, "phase_review_01.md", "PHASE_APPROVED")
    _seal(project, "phase", "01")
    _write(project, f"{PHASE_DIR}/1.1.1-s.md", _spec("1.1.1", "done"))
    _sh(project, "make", "-s", "plan")
    _verdict(project, "task_review_1.1.md", "TASK_APPROVED")
    _seal(project, "task", "1.1")
    _write(project, "tests/acceptance/test_1.1.1.py", GREEN_ORACLE)
    _verdict(project, "plan_review_1.1.1.md", "PLAN_APPROVED")
    _verdict(project, "review_1.1.1.md", "APPROVED")
    _write(project, "docs/reference/1.1.1-s.md", REFERENCE.format(sid="1.1.1"))
    _seal(project, "1.1.1")
    _write(
        project,
        "progress/task_close_1.1.md",
        f"# Task close\n\n**Verdict:** TASK_CLOSE_APPROVED\n\n{MATRIX_OK}",
    )
    _write(project, f"{PHASE_DIR}/1.2.1-s.md", _spec("1.2.1", "in_progress"))
    _write(project, f"{PHASE_DIR}/1.2.2-s.md", _spec("1.2.2", "pending", "1.2.1"))
    _sh(project, "make", "-s", "plan")
    _verdict(project, "task_review_1.2.md", "TASK_APPROVED")
    _seal(project, "task", "1.2")
    _write(project, "tests/acceptance/test_1.2.1.py", OPEN_ORACLE)
    _verdict(project, "plan_review_1.2.1.md", "PLAN_APPROVED")
    _seal(project, "1.2.1")
    _commit(project, "approved and sealed")
    _green(project)
    _write(project, f"{PHASE_DIR}/1.1.1-s.md", _spec("1.1.1", "done", ac="works well"))
    _write(project, f"{PHASE_DIR}/1.2.2-s.md", _spec("1.2.2", "pending", "1.2.1", "says bye"))
    _sh(project, "make", "-s", "plan")
    _write(project, "src/demo/m121.py", "")
    return project


def _runs(prompt: str) -> tuple[str, int, str, str, int, str]:
    """(assumed targets, counterfactual rc and log, T, third rc and log)."""
    cf = COUNTERFACTUAL.search(prompt)
    assert cf is not None, prompt
    third = THIRD.search(prompt)
    assert third is not None, f"no third run in the prompt:\n{prompt}"
    return (
        cf["target"].rstrip(":,"),
        int(cf["rc"]),
        Path(cf["log"]).read_text(),
        third["t"],
        int(third["rc"]),
        Path(third["log"]).read_text(),
    )


# ── P1 ────────────────────────────────────────────────────────────────────────


@pytest.mark.e2e
@pytest.mark.parametrize(("first", "other"), [("1.1", "1.2"), ("1.2", "1.1")])
def test_sibling_task_regates_unlock_in_either_order(
    tmp_path: Path, first: str, other: str
) -> None:
    """Each counterfactual run stays red only on the in-progress oracle, and each
    third run (that oracle left out) is green: the first gate assumes its pending
    sibling, the second one (the first approved and sealed) assumes nothing more."""
    project = _siblings(tmp_path)
    progress = project.root / "progress"
    kept = {p: p.read_text() for p in (progress / f"task_review_{other}.md",
                                       progress / f"plan_task_{other}.sha256")}  # fmt: skip
    target, cf_rc, _, t, rc3, log3 = _runs(_prompt(project, tmp_path, "task", first))
    assert target == f"task:{first},task:{other}"
    assert cf_rc != 0
    assert t == "tests/acceptance/test_1.2.1.py"
    assert rc3 == 0, log3
    assert {p: p.read_text() for p in kept} == kept  # the gate never touches the sibling
    _verdict(project, f"task_review_{first}.md", "TASK_APPROVED")
    _seal(project, "task", first)
    # The sibling stays pending: the real check still reports its seal.
    res = _check(project)
    assert res.returncode != 0
    assert f"changed after task {other} was approved" in res.stdout + res.stderr

    target, cf_rc, cf_log, t, rc3, log3 = _runs(_prompt(project, tmp_path, "task", other))
    assert target == f"task:{other}"
    assert "changed after task" not in cf_log, cf_log
    assert t == "tests/acceptance/test_1.2.1.py"
    assert rc3 == 0, log3


# ── P2 ────────────────────────────────────────────────────────────────────────


def test_a_done_subtask_is_not_ready_for_its_plan_gate(plan: Plan) -> None:
    plan.phase("01", "1.1").approve_roadmap().approve_phase("01")
    plan.sub("1.1.1", "done").sub("1.1.2", "in_progress", "1.1.1").sync()
    res = plan.run_py("_harness.py", "subtask-ready", "1.1.1")
    assert res.returncode == 1
    assert "1.1.1 is done" in res.stdout + res.stderr
    assert plan.run_py("_harness.py", "subtask-ready", "1.1.2").returncode == 0


@pytest.mark.e2e
def test_the_plan_gate_of_a_done_subtask_is_refused(tmp_path: Path) -> None:
    project = _siblings(tmp_path)
    _verdict(project, "task_review_1.1.md", "TASK_APPROVED")
    _seal(project, "task", "1.1")
    manifest = project.root / "progress/acceptance_1.1.1.sha256"
    before = manifest.read_text()
    oracle_dir = Path(_sh(project, "git", "rev-parse", "--absolute-git-dir").strip())
    red = oracle_dir / "harness-oracle" / "red_1.1.1.json"
    red.parent.mkdir(parents=True, exist_ok=True)
    red.write_text("{}")
    res = _gate(project, tmp_path, "plan", "1.1.1")
    out = res.stdout + res.stderr
    assert res.returncode != 0, out
    assert "1.1.1 is done" in out
    assert "migrates:" in out
    assert "Re-plan (issue #125)" not in out
    assert manifest.read_text() == before
    assert red.read_text() == "{}"  # refused before the red record is dropped
    assert not (red.parent / "regated_1.1.1").exists()


@pytest.mark.e2e
def test_a_phase_subtask_cannot_migrate_an_oracle_its_task_gate_did_not_freeze(
    tmp_path: Path,
) -> None:
    """Issue #149: a task subtask migrates only what its task gate froze."""
    project = _siblings(tmp_path)
    _write(
        project,
        f"{PHASE_DIR}/1.2.1-s.md",
        _spec("1.2.1", "in_progress", extra="- migrates:\n  - tests/acceptance/test_1.1.1.py\n"),
    )
    _sh(project, "make", "-s", "plan")
    res = project.run("python3", "harness/_guard.py", "migrates-ready", "1.2.1")
    assert res.returncode == 1
    assert "migrates: without a list approved at its task gate" in res.stdout + res.stderr


# ── P3 ────────────────────────────────────────────────────────────────────────


@pytest.mark.e2e
def test_the_third_run_names_a_test_the_replan_moves(tmp_path: Path) -> None:
    project = _siblings(tmp_path)
    prompt = " ".join(_prompt(project, tmp_path, "task", "1.2").split())
    third = prompt.split("Third run", 1)[1]
    assert "its re-plan must fix (a defect of the test) or remove or move to another subtask" in (
        third
    ), third


def test_the_regate_rules_count_a_test_the_replan_moves() -> None:
    text = " ".join((TOOLKIT / "codex" / "regate-rules.md").read_text(encoding="utf-8").split())
    assert "its re-plan must fix (a defect of the test) or remove or move to another subtask" in (
        text
    )
