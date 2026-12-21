"""Deadlock between the task gate and the plan gate (fly-in 3.1.1 and 3.1.14).

The first plan gate of an in-progress subtask requests changes: the reviewer has already
written its oracle, red and unsealed. The specs are corrected, so the task gate must run
again, but that oracle keeps `make check` red, no third run tolerated it (T held only
oracles of PLAN_APPROVED subtasks) and the plan gate, the only one that rewrites it, waits
for TASK_APPROVED.

Now T also holds the oracle of a subtask that is in progress, whose last plan gate said
CHANGES_REQUESTED and whose oracle was never sealed. Nothing else is tolerated: a sealed
oracle, another subtask's test, a missing verdict or a changed test configuration block
exactly as before.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest
from conftest import TOOLKIT, Plan
from i0_projects import Installed, install_project
from test_regate_coupled_125 import (
    ORACLE,
    PHASE_DIR,
    PHASE_FILE,
    PHASE_MD,
    STACK,
    _approve,
    _runs,
    _spec_text,
)
from test_regate_deadlock import _check, _commit, _gate, _prompt, _seal, _sh, _verdict, _write
from test_regate_inflight import THIRD

SID = "1.1.1"
OTHER = "tests/acceptance/test_1.1.2.py"
MANIFEST = f"progress/acceptance_{SID}.sha256"
FOREIGN = "progress/acceptance_1.1.2.sha256"
PLAN_REVIEW = f"plan_review_{SID}.md"
RED = 'def test_ac1() -> None:\n    """AC1: works."""\n    raise AssertionError("to build")\n'


# ── T of a rejected first plan gate ──────────────────────────────────────────


def _git(root: Path, *args: str) -> None:
    ident = ("-c", "user.name=t", "-c", "user.email=t@t")
    subprocess.run(["git", *ident, *args], cwd=root, check=True, capture_output=True, text=True)


def _put(plan: Plan, rel: str, text: str = RED) -> Path:
    path = plan.root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _seal_file(plan: Plan, rel: str, manifest: str) -> Path:
    digest = hashlib.sha256((plan.root / rel).read_bytes()).hexdigest()
    return _put(plan, manifest, f"{digest}  {rel}\n")


def _base(plan: Plan, status: str = "in_progress") -> Plan:
    """Task 1.1 broken down and committed, 1.1.1 in progress, no oracle written yet."""
    plan.phase("01", "1.1").sub(SID, status).sub("1.1.2", "pending", SID)
    plan.approve_roadmap().approve_phase("01").sync()
    _git(plan.root, "init", "-q")
    _git(plan.root, "add", "-A")
    _git(plan.root, "commit", "-qm", "base")
    return plan


def _rejected(plan: Plan, status: str = "in_progress") -> Plan:
    """The first plan gate of 1.1.1 wrote its oracle and requested changes."""
    _base(plan, status)
    _put(plan, ORACLE)
    return plan.verdict(PLAN_REVIEW, "CHANGES_REQUESTED")


def _record_plan_round(plan: Plan, verdict: str) -> None:
    plan.verdict(PLAN_REVIEW, verdict)
    res = plan.run_py("_pr.py", "record", "plan", SID, f"progress/{PLAN_REVIEW}")
    assert res.returncode == 0, res.stdout + res.stderr


def _t(plan: Plan, target: str = "leaf") -> list[str]:
    res = plan.run_py("_expect_red.py", target)
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout.split()


def test_the_unsealed_oracle_of_a_rejected_plan_gate_is_tolerated(plan: Plan) -> None:
    _rejected(plan)
    assert _t(plan) == [ORACLE]


def test_an_issue_subtask_has_the_same_way_out(plan: Plan) -> None:
    _base(plan)
    plan.issue(7).isub("ISS-7.1", "in_progress").sync()
    _put(plan, "tests/acceptance/test_ISS-7.1.py")
    plan.verdict("plan_review_ISS-7.1.md", "CHANGES_REQUESTED")
    assert _t(plan, "ISS-7") == ["tests/acceptance/test_ISS-7.1.py"]


def test_a_sealed_oracle_of_a_rejected_plan_gate_still_blocks(plan: Plan) -> None:
    _rejected(plan)
    _seal_file(plan, ORACLE, MANIFEST)
    assert _t(plan) == []


@pytest.mark.parametrize("owner", [MANIFEST, FOREIGN])
@pytest.mark.parametrize("committed", [False, True], ids=["deleted", "deletion-committed"])
def test_a_removed_seal_does_not_make_the_oracle_unsealed(
    plan: Plan, committed: bool, owner: str
) -> None:
    _rejected(plan)
    _seal_file(plan, ORACLE, owner)
    _git(plan.root, "add", "-A")
    _git(plan.root, "commit", "-qm", "sealed")
    (plan.root / owner).unlink()
    if committed:
        _git(plan.root, "commit", "-qam", "seal removed")
    assert _t(plan) == []


@pytest.mark.parametrize("owner", [MANIFEST, FOREIGN])
def test_a_seal_removed_after_staging_still_blocks(plan: Plan, owner: str) -> None:
    _rejected(plan)
    _seal_file(plan, ORACLE, owner)
    _git(plan.root, "add", owner)
    (plan.root / owner).unlink()
    assert _t(plan) == []


def test_a_replaced_git_history_still_blocks(plan: Plan) -> None:
    """`git replace` cannot hide the commit that held the seal."""
    _rejected(plan)
    _seal_file(plan, ORACLE, MANIFEST)
    _git(plan.root, "add", "-A")
    _git(plan.root, "commit", "-qm", "sealed")
    (plan.root / MANIFEST).unlink()
    _git(plan.root, "commit", "-qam", "seal removed")
    _git(plan.root, "replace", "--graft", "HEAD")
    assert _t(plan) == []


@pytest.mark.parametrize(
    "line", ["0  tests/acceptance/./test_1.1.1.py\n", "tests/acceptance/test_1.1.1.py\n"],
    ids=["other-spelling", "malformed"],
)  # fmt: skip
def test_a_seal_that_names_the_oracle_in_any_form_still_blocks(plan: Plan, line: str) -> None:
    _rejected(plan)
    _put(plan, FOREIGN, line)
    assert _t(plan) == []


def test_an_earlier_plan_approval_in_the_history_still_blocks(plan: Plan) -> None:
    """A seal needs a plan approval: a recorded one means the oracle was sealed."""
    _rejected(plan)
    _record_plan_round(plan, "CHANGES_REQUESTED")
    assert _t(plan) == [ORACLE]
    _record_plan_round(plan, "PLAN_APPROVED")
    _record_plan_round(plan, "CHANGES_REQUESTED")
    assert _t(plan) == []


def test_a_cut_git_history_still_blocks(plan: Plan) -> None:
    _rejected(plan)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=plan.root, check=True, capture_output=True, text=True
    )
    (plan.root / ".git" / "shallow").write_text(head.stdout)
    assert _t(plan) == []


@pytest.mark.parametrize("linked", [ORACLE, f"progress/{PLAN_REVIEW}"])
def test_a_link_never_stands_in_for_the_oracle_or_its_verdict(plan: Plan, linked: str) -> None:
    _rejected(plan)
    path = plan.root / linked
    target = path.with_name("elsewhere.txt")
    path.rename(target)
    path.symlink_to(target)
    assert _t(plan) == []


def test_an_oracle_another_seal_lists_still_blocks(plan: Plan) -> None:
    _rejected(plan)
    _seal_file(plan, ORACLE, FOREIGN)
    assert _t(plan) == []


def test_a_seal_that_git_cannot_rule_out_still_blocks(plan: Plan) -> None:
    _rejected(plan)
    (plan.root / ".git" / "HEAD").write_text("broken\n")
    assert _t(plan) == []


@pytest.mark.parametrize("verdict", [None, "", "APPROVED", "PLAN_REJECTED"])
def test_without_a_changes_requested_verdict_it_still_blocks(
    plan: Plan, verdict: str | None
) -> None:
    _rejected(plan)
    (plan.root / "progress" / PLAN_REVIEW).unlink()
    if verdict is not None:
        plan.verdict(PLAN_REVIEW, verdict)
    assert _t(plan) == []


@pytest.mark.parametrize("status", ["pending", "blocked", "done"])
def test_a_subtask_not_in_progress_still_blocks(plan: Plan, status: str) -> None:
    _rejected(plan, status)
    assert _t(plan) == []


def test_a_code_approved_subtask_still_blocks(plan: Plan) -> None:
    _rejected(plan).verdict(f"review_{SID}.md", "APPROVED")
    assert _t(plan) == []


def test_only_the_subtasks_own_oracle_is_tolerated(plan: Plan) -> None:
    """Neither another subtask's test nor an eligible `migrates:` entry, which T would
    hold with the plan approved."""
    own = "tests/acceptance/test_ISS-7.1.py"
    _base(plan)
    plan.issue(7).isub("ISS-7.1", "in_progress").sync()
    _put(plan, own)
    _put(plan, ORACLE)
    _seal_file(plan, ORACLE, MANIFEST)
    spec = next((plan.root / "docs/plan/issues").glob("ISS-7*/ISS-7.1-*.md"))
    migrates = f"- migrates:\n  - {ORACLE}\n- acceptance:"
    spec.write_text(spec.read_text().replace("- acceptance:", migrates))
    assert plan.run_py("sync_plan.py").returncode == 0
    plan.verdict("plan_review_ISS-7.1.md", "PLAN_APPROVED")
    assert _t(plan, "ISS-7") == [ORACLE, own]
    plan.verdict("plan_review_ISS-7.1.md", "CHANGES_REQUESTED")
    assert _t(plan, "ISS-7") == [own]


def test_a_changed_configuration_still_needs_a_plan_approval(plan: Plan) -> None:
    """The `files:` of a rejected subtask authorize no changed test configuration."""
    _rejected(plan)
    spec = plan.root / "docs/plan/phase-01-p01/1.1.1-s.md"
    spec.write_text(spec.read_text().replace("  - src/app/m111.py\n", "  - pyproject.toml\n"))
    assert plan.run_py("sync_plan.py").returncode == 0
    _put(plan, "pyproject.toml", "[project]\nname = 'x'\n")
    res = plan.run_py("_expect_red.py", "config-ok")
    assert res.returncode == 1, res.stdout + res.stderr
    assert "pyproject.toml" in res.stdout


# ── the reviewer's rule covers it ────────────────────────────────────────────


def _flat(rel: str) -> str:
    return " ".join((TOOLKIT / rel).read_text(encoding="utf-8").split())


def test_the_regate_rule_names_the_unsealed_oracle() -> None:
    text = _flat("codex/regate-rules.md")
    assert "only when its last plan gate requested changes before any seal" in text


def test_both_prompt_reasons_name_only_that_case() -> None:
    text = _flat("lib/review_with_codex.sh")
    case = "unsealed oracle, only when its last plan gate requested changes before any seal"
    assert text.count("unsealed oracle") == text.count(case) == 2


def test_the_workflow_documents_the_case() -> None:
    text = _flat("lib/WORKFLOW.md")
    assert "A first plan gate that requests changes" in text


# ── e2e: the reported sequence in a throwaway project ────────────────────────


def _stuck(tmp: Path) -> Installed:
    """1.1.1 in progress, its first plan gate rejected with a red unsealed oracle; the
    specs corrected and the task gate rejected once: the reported state."""
    project = install_project(tmp, "python")
    _write(project, "docs/stack.md", STACK)
    _approve(project, "stack_review.md", "STACK_APPROVED", "stack")
    _write(project, "docs/plan/PLAN.md", "# Project plan\n\n## Vision\nA demo.\n")
    _write(project, PHASE_FILE, PHASE_MD)
    _sh(project, "make", "-s", "plan")
    _approve(project, "roadmap_review.md", "ROADMAP_APPROVED", "roadmap")
    _approve(project, "phase_review_01.md", "PHASE_APPROVED", "phase", "01")
    first = _spec_text(SID, "in_progress", "none", "works", "")
    _write(project, f"{PHASE_DIR}/1.1.1-a.md", first)
    _write(project, f"{PHASE_DIR}/1.1.2-b.md", _spec_text("1.1.2", "pending", SID, "make", ""))
    _sh(project, "make", "-s", "plan")
    _approve(project, "task_review_1.1.md", "TASK_APPROVED", "task", "1.1")
    _sh(project, "git", "checkout", "-qb", "feat/1.1")
    _commit(project, "task approved, 1.1.1 in progress")
    res = _check(project)
    assert res.returncode == 0, res.stdout + res.stderr
    _write(project, ORACLE, RED)
    _verdict(project, PLAN_REVIEW, "CHANGES_REQUESTED")
    fixed = _spec_text(SID, "in_progress", "none", "works as specified", "")
    _write(project, f"{PHASE_DIR}/1.1.1-a.md", fixed)
    _sh(project, "make", "-s", "plan")
    _verdict(project, "task_review_1.1.md", "CHANGES_REQUESTED")
    return project


@pytest.mark.e2e
def test_the_task_gate_gets_its_third_run_and_the_plan_gate_starts(tmp_path: Path) -> None:
    project = _stuck(tmp_path)
    refused = _gate(project, tmp_path, "plan", SID)
    assert refused.returncode != 0
    assert "TASK_APPROVED" in refused.stdout + refused.stderr

    prompt = _prompt(project, tmp_path, "task", "1.1")
    target, fails, tolerated, rc3, log3 = _runs(prompt)
    assert target == "task:1.1"
    assert len(fails) == 1 and fails[0].startswith(f"FAILED {ORACLE}::test_ac1"), fails
    assert tolerated == {ORACLE}
    assert rc3 == 0, log3
    assert "its last plan gate requested changes before any seal" in " ".join(prompt.split())
    assert (project.root / ORACLE).read_text() == RED  # never moved nor edited
    assert not (project.root / MANIFEST).exists()

    _approve(project, "task_review_1.1.md", "TASK_APPROVED", "task", "1.1")
    assert ORACLE in _check(project).stdout  # the plain check stays red on it
    started = _prompt(project, tmp_path, "plan", SID)
    assert "Re-plan" not in started


@pytest.mark.e2e
def test_any_other_red_test_still_blocks_the_task_gate(tmp_path: Path) -> None:
    project = _stuck(tmp_path)
    _write(project, OTHER, RED)  # another subtask's test
    _, _, tolerated, rc3, log3 = _runs(_prompt(project, tmp_path, "task", "1.1"))
    assert tolerated == {ORACLE}
    assert rc3 != 0 and OTHER in log3, log3
    (project.root / OTHER).unlink()

    (project.root / "progress" / PLAN_REVIEW).unlink()  # no verdict
    assert THIRD.search(_prompt(project, tmp_path, "task", "1.1")) is None

    _verdict(project, PLAN_REVIEW, "PLAN_APPROVED")
    _seal(project, SID)
    _verdict(project, PLAN_REVIEW, "CHANGES_REQUESTED")  # sealed
    assert THIRD.search(_prompt(project, tmp_path, "task", "1.1")) is None
