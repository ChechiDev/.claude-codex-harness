"""Issue #149: `migrates:` in the task lane (fly-in phase 02).

A subtask of a later task (2.1.1) rewrites the sealed oracle of a done subtask of an
earlier phase (1.1.1). Its task gate freezes the `migrates:` lists of its specs in
progress/task_migrations_<N.M>.json, listed in the task seal; its plan gate may then
rewrite exactly those files and the seal re-seals them (lib/_migrate.py); its close
admits exactly those paths. Stale, ineligible or undeclared entries fail closed.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import _close_scope as cs
import pytest
from conftest import Plan

ORACLE = "tests/acceptance/test_1.1.1.py"
OTHER = "tests/acceptance/test_1.1.2.py"
OWN = "tests/acceptance/test_2.1.1.py"
SPEC = "docs/plan/phase-02-p02/2.1.1-s.md"
SNAPSHOT = "progress/task_migrations_2.1.json"
TASK_SEAL = "progress/plan_task_2.1.sha256"
OWNER = "progress/acceptance_1.1.1.sha256"
RECORD = "progress/oracle_migrations/2.1.1.json"


def _guard(plan: Plan, *args: str) -> subprocess.CompletedProcess[str]:
    return plan.run_py("_guard.py", *args)


def _ok(res: subprocess.CompletedProcess[str]) -> None:
    assert res.returncode == 0, res.stdout + res.stderr


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _seal_oracle(plan: Plan, rel: str, leaf: str, text: str) -> None:
    path = plan.root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    (plan.root / f"progress/acceptance_{leaf}.sha256").write_text(f"{_sha(path)}  {rel}\n")


def _declare(plan: Plan, migrates: list[str], spec: str = SPEC) -> None:
    """Set the `migrates:` of `spec` (none when empty) and sync the plan."""
    lines = "".join(f"  - {rel}\n" for rel in migrates)
    path = plan.root / spec
    text = re.sub(r"- migrates:\n(?:  - .*\n)*", "", path.read_text())
    if migrates:
        text = text.replace("- acceptance:", f"- migrates:\n{lines}- acceptance:")
    path.write_text(text)
    _ok(plan.run_py("sync_plan.py"))


def _task(plan: Plan, migrates: list[str] | None = None, status: str = "in_progress") -> Plan:
    """Phase 01 done with sealed oracles; task 2.1 approved and sealed, its subtask
    2.1.1 declaring `migrates:` (default [ORACLE])."""
    plan.phase("01", "1.1").sub("1.1.1", "done").sub("1.1.2", "done")
    plan.phase("02", "2.1").sub("2.1.1", status).sub("2.1.2", "pending", "2.1.1")
    plan.approve_roadmap().approve_phase("01").approve_phase("02").sync()
    _seal_oracle(plan, ORACLE, "1.1.1", "def test_ac1_works(): assert stub()\n")
    _seal_oracle(plan, OTHER, "1.1.2", "def test_ac1_works(): ...\n")
    _declare(plan, [ORACLE] if migrates is None else migrates)
    plan.verdict("task_review_2.1.md", "TASK_APPROVED")
    _ok(_guard(plan, "seal", "task", "2.1"))
    return plan


def _codex_plan_gate(plan: Plan, new: str = "def test_ac1_works(): assert real()\n") -> None:
    """What Codex does at the plan gate: write its oracle, migrate the declared one."""
    (plan.root / OWN).write_text("def test_ac1_works(): ...\n")
    (plan.root / ORACLE).write_text(new)
    plan.verdict("plan_review_2.1.1.md", "PLAN_APPROVED")


def _out(res: subprocess.CompletedProcess[str]) -> str:
    return res.stdout + res.stderr


# ── the task gate freezes the lists ──────────────────────────────────────────


def test_task_seal_freezes_the_migration_snapshot(plan: Plan) -> None:
    _task(plan)
    assert json.loads((plan.root / SNAPSHOT).read_text()) == {"2.1.1": [ORACLE]}
    assert SNAPSHOT in (plan.root / TASK_SEAL).read_text()


def test_a_task_without_migrates_writes_no_snapshot(plan: Plan) -> None:
    plan.phase("01", "1.1").sub("1.1.1", "done").phase("02", "2.1").sub("2.1.1")
    plan.approve_roadmap().approve_phase("02").sync()
    plan.verdict("task_review_2.1.md", "TASK_APPROVED")
    _ok(_guard(plan, "seal", "task", "2.1"))
    assert not (plan.root / SNAPSHOT).exists()
    assert "task_migrations" not in (plan.root / TASK_SEAL).read_text()


def test_editing_the_snapshot_breaks_the_task_seal(plan: Plan) -> None:
    _task(plan)
    (plan.root / SNAPSHOT).write_text(json.dumps({"2.1.1": [ORACLE, OTHER]}))
    res = _guard(plan, "integrity")
    assert res.returncode == 1
    assert "task 2.1" in _out(res)


# ── plan gate precondition (migrates-ready) ──────────────────────────────────


def test_migrates_ready_passes_for_a_task_subtask(plan: Plan) -> None:
    _ok(_task(plan).run_py("_migrate_replan.py", "ready", "2.1.1"))


def test_migrates_ready_refuses_a_list_not_approved_by_the_task_gate(plan: Plan) -> None:
    _task(plan)
    _declare(plan, [ORACLE, OTHER])
    res = plan.run_py("_migrate_replan.py", "ready", "2.1.1")
    assert res.returncode == 1
    assert "2.1.1: migrates: differs from the list approved at its task gate" in _out(res)


def test_migrates_ready_refuses_migrates_without_a_task_gate_snapshot(plan: Plan) -> None:
    _task(plan, migrates=[])
    _declare(plan, [ORACLE])
    res = plan.run_py("_migrate_replan.py", "ready", "2.1.1")
    assert res.returncode == 1
    assert "2.1.1: migrates: without a list approved at its task gate" in _out(res)


def test_migrates_ready_refuses_a_stale_entry(plan: Plan) -> None:
    _task(plan)
    (plan.root / ORACLE).write_text("tampered\n")
    res = plan.run_py("_migrate_replan.py", "ready", "2.1.1")
    assert res.returncode == 1
    assert f"{ORACLE} no longer matches its seal" in _out(res)


def test_migrates_ready_refuses_an_ineligible_entry(plan: Plan) -> None:
    rel = "tests/acceptance/test_1.9.9.py"
    _task(plan, migrates=[rel])
    (plan.root / rel).write_text("def test_x(): ...\n")
    res = plan.run_py("_migrate_replan.py", "ready", "2.1.1")
    assert res.returncode == 1
    assert f"{rel} is not sealed by any acceptance manifest" in _out(res)


# ── the plan gate's seal ─────────────────────────────────────────────────────


def test_plan_gate_seal_reseals_the_done_subtasks_oracle(plan: Plan) -> None:
    _task(plan)
    old = _sha(plan.root / ORACLE)
    _codex_plan_gate(plan)
    assert _guard(plan, "integrity").returncode == 1  # before the seal
    _ok(_guard(plan, "seal", "2.1.1"))
    new = _sha(plan.root / ORACLE)
    assert (plan.root / OWNER).read_text() == f"{new}  {ORACLE}\n"
    record = json.loads((plan.root / RECORD).read_text())
    assert record["paths"] == {ORACLE: {"old": old, "new": new, "owners": [OWNER]}}
    _ok(_guard(plan, "integrity"))


def test_plan_gate_seal_refuses_an_undeclared_sealed_change(plan: Plan) -> None:
    _task(plan)
    _codex_plan_gate(plan)
    (plan.root / OTHER).write_text("def test_ac1_works(): assert other()\n")
    res = _guard(plan, "seal", "2.1.1")
    assert res.returncode == 1
    assert f"{OTHER} changed but is not in the approved migrates: of 2.1.1" in _out(res)
    assert not (plan.root / RECORD).exists()


def test_plan_gate_seal_refuses_a_list_changed_after_the_task_gate(plan: Plan) -> None:
    _task(plan)
    _declare(plan, [ORACLE, OTHER])
    _codex_plan_gate(plan)
    (plan.root / OTHER).write_text("def test_ac1_works(): assert other()\n")
    res = _guard(plan, "seal", "2.1.1")
    assert res.returncode == 1
    assert "differs from the list approved at its task gate" in _out(res)


def test_a_task_regate_that_contradicts_a_migration_record_fails_closed(plan: Plan) -> None:
    _task(plan)
    _codex_plan_gate(plan)
    _ok(_guard(plan, "seal", "2.1.1"))
    manifest = (plan.root / TASK_SEAL).read_text()
    _declare(plan, [OTHER])
    res = _guard(plan, "seal", "task", "2.1")
    assert res.returncode == 1
    assert "2.1.1: its migration record does not match the list approved now" in _out(res)
    assert (plan.root / TASK_SEAL).read_text() == manifest
    assert json.loads((plan.root / SNAPSHOT).read_text()) == {"2.1.1": [ORACLE]}


# ── the known gap: a done subtask's oracle is never re-sealed by hand ────────


def test_seal_refuses_a_changed_oracle_of_a_done_subtask(plan: Plan) -> None:
    _task(plan)
    plan.verdict("plan_review_1.1.1.md", "PLAN_APPROVED")
    before = (plan.root / OWNER).read_text()
    (plan.root / ORACLE).write_text("def test_ac1_works(): assert rewritten()\n")
    res = _guard(plan, "seal", "1.1.1")
    assert res.returncode == 1
    assert "1.1.1 is done" in _out(res) and "migrates:" in _out(res)
    assert (plan.root / OWNER).read_text() == before


def test_seal_of_an_unchanged_done_subtask_is_still_allowed(plan: Plan) -> None:
    _task(plan)
    plan.verdict("plan_review_1.1.1.md", "PLAN_APPROVED")
    before = (plan.root / OWNER).read_text()
    _ok(_guard(plan, "seal", "1.1.1"))
    assert (plan.root / OWNER).read_text() == before


# ── tolerated tests of a re-gate (_expect_red.py leaf) ───────────────────────


def test_regate_tolerates_the_migrated_oracles_of_the_open_task_subtask(plan: Plan) -> None:
    _task(plan)
    _codex_plan_gate(plan)
    _ok(_guard(plan, "seal", "2.1.1"))
    res = plan.run_py("_expect_red.py", "leaf")
    _ok(res)
    assert res.stdout.split() == [ORACLE, OWN]


# ── the close admits exactly the migrated paths ──────────────────────────────


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)


def _committed(plan: Plan) -> None:
    _git(plan.root, "init", "-q", "-b", "main")
    _git(plan.root, "config", "user.email", "t@example.com")
    _git(plan.root, "config", "user.name", "t")
    _git(plan.root, "add", "-A")
    _git(plan.root, "commit", "-qm", "base")


def _leaf(plan: Plan) -> dict[str, Any]:
    data = json.loads((plan.root / "feature_list.json").read_text())
    task = next(t for t in data["features"] if t["id"] == "2.1")
    leaf: dict[str, Any] = next(s for s in task["subtasks"] if s["id"] == "2.1.1")
    return {**leaf, "phase": "02"}


def test_close_admits_exactly_the_migrated_paths(plan: Plan) -> None:
    _task(plan)
    _committed(plan)
    _codex_plan_gate(plan)
    _ok(_guard(plan, "seal", "2.1.1"))
    report = cs.check(plan.root, "2.1.1", _leaf(plan))
    assert report.ok, report.explain()
    assert {ORACLE, OWNER, RECORD} <= set(report.allowed)
    (plan.root / OTHER).write_text("def test_ac1_works(): assert other()\n")
    assert cs.check(plan.root, "2.1.1", _leaf(plan)).disallowed == (OTHER,)


def test_close_admits_the_task_snapshot_with_the_task_gate(plan: Plan) -> None:
    _task(plan, migrates=[])
    _committed(plan)
    _declare(plan, [ORACLE])
    plan.verdict("task_review_2.1.md", "TASK_APPROVED")
    _ok(_guard(plan, "seal", "task", "2.1"))
    report = cs.check(plan.root, "2.1.1", _leaf(plan))
    assert report.ok, report.explain()
    assert SNAPSHOT in report.allowed


@pytest.mark.parametrize("damage", ["no-snapshot", "edited-snapshot", "other-list"])
def test_close_without_an_approved_task_list_admits_nothing(plan: Plan, damage: str) -> None:
    _task(plan)
    _committed(plan)
    _codex_plan_gate(plan)
    _ok(_guard(plan, "seal", "2.1.1"))
    snapshot = plan.root / SNAPSHOT
    if damage == "no-snapshot":
        snapshot.unlink()
    elif damage == "edited-snapshot":
        snapshot.write_text(json.dumps({"2.1.1": [ORACLE]}, indent=1))
    else:
        text = json.dumps({"2.1.1": [OTHER]}, indent=2, sort_keys=True) + "\n"
        snapshot.write_text(text)
        seal = plan.root / TASK_SEAL
        digest = hashlib.sha256(text.encode()).hexdigest()
        lines = [ln for ln in seal.read_text().splitlines() if SNAPSHOT not in ln]
        seal.write_text("\n".join([*lines, f"{digest}  {SNAPSHOT}"]) + "\n")
    disallowed = cs.check(plan.root, "2.1.1", _leaf(plan)).disallowed
    assert ORACLE in disallowed and OWNER in disallowed


# ── Codex review of #149 ─────────────────────────────────────────────────────


def test_a_snapshot_that_does_not_match_the_task_seal_authorizes_nothing(plan: Plan) -> None:
    """M2: the snapshot counts only as its task seal lists it (readiness and seal)."""
    _task(plan, migrates=[])
    _declare(plan, [ORACLE])
    (plan.root / SNAPSHOT).write_text(json.dumps({"2.1.1": [ORACLE]}))
    res = plan.run_py("_migrate_replan.py", "ready", "2.1.1")
    assert res.returncode == 1
    assert f"{SNAPSHOT} does not match its seal" in _out(res)
    _codex_plan_gate(plan)
    before = (plan.root / OWNER).read_text()
    assert _guard(plan, "seal", "2.1.1").returncode == 1
    assert (plan.root / OWNER).read_text() == before
    assert ORACLE not in plan.run_py("_expect_red.py", "leaf").stdout.split()


def test_a_task_subtask_migrates_only_oracles_of_done_subtasks(plan: Plan) -> None:
    """M3: an oracle whose owner is not done changes through its own re-plan."""
    _task(plan, migrates=[OTHER])
    spec = plan.root / "docs/plan/phase-01-p01/1.1.2-s.md"
    spec.write_text(spec.read_text().replace("- status: done", "- status: pending"))
    _ok(plan.run_py("sync_plan.py"))
    res = plan.run_py("_migrate_replan.py", "ready", "2.1.1")
    assert res.returncode == 1
    assert f"2.1.1: {OTHER} is sealed by 1.1.2, which is not done" in _out(res)


def test_seal_refuses_a_done_subtask_whose_committed_manifest_is_gone(plan: Plan) -> None:
    """M5: deleting the manifest of a done subtask does not reopen its oracle."""
    _task(plan)
    plan.verdict("plan_review_1.1.1.md", "PLAN_APPROVED")
    _committed(plan)
    (plan.root / OWNER).unlink()
    (plan.root / ORACLE).write_text("def test_ac1_works(): assert rewritten()\n")
    res = _guard(plan, "seal", "1.1.1")
    assert res.returncode == 1
    assert "1.1.1 is done" in _out(res)
    assert not (plan.root / OWNER).exists()
