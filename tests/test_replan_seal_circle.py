"""The re-plan seal circle (fly-in 2.3.1, session fly-in-90).

Round A of a re-plan: the sealed oracle has a defect (`ruff format --check` fails on it);
the reviewer rewrites it but, the supplied check being red, requests changes. Round B:
the oracle in the tree no longer matches its seal, so `make check` fails integrity; the
reviewer may not approve on a red check, and only an approval re-seals: no way out.

The fix: the plan gate of a re-plan whose oracle drifted from its seal runs the check a
second time assuming only that seal matching (HARNESS_ASSUME_APPROVED=oracle:<id>), and a
third time without the subtask's own oracle tests if that run is red. An approval stands
only when one of the runs is green and the verdict's `## Oracle changes` names every test
that differs from the verified copy of the sealed oracle (formatting aside); anything
else is refused before the verdict counts (fail closed).
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
from conftest import SHORT_LIST, TOOLKIT, Plan, Project, bash_payload
from i0_projects import Installed
from test_regate_coupled_125 import _config_plan, _guard, _write_oracle
from test_regate_deadlock import (
    COUNTERFACTUAL,
    _check,
    _commit,
    _gate_env,
    _phase_project,
    _prompt,
    _run_env,
    _seal,
    _verdict,
    _write,
)
from test_regate_inflight import THIRD

LEAF = "1.1.1"
ORACLE_111 = f"tests/acceptance/test_{LEAF}.py"
SEAL_MISMATCH = "no longer matches its seal"


# ── the check: HARNESS_ASSUME_APPROVED=oracle:<id> covers that one seal only ──


def _integrity(plan: Plan, assume: str | None = None) -> str:
    env = {k: v for k, v in os.environ.items() if k != "HARNESS_ASSUME_APPROVED"}
    if assume is not None:
        env["HARNESS_ASSUME_APPROVED"] = assume
    res = subprocess.run(
        ["python3", str(TOOLKIT / "lib" / "_guard.py"), "integrity"],
        cwd=plan.root, env=env, text=True, capture_output=True, check=False,
    )  # fmt: skip
    return res.stdout + res.stderr


def _sealed(plan: Plan) -> Plan:
    _config_plan(plan, "  - src/app/m111.py\n")
    _write_oracle(plan.root, LEAF, "def test_ac1_works() -> None:\n    assert 1\n")
    assert _guard(plan, "seal", LEAF).returncode == 0
    return plan


def _mismatch_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if SEAL_MISMATCH in line]


def test_a_drifted_oracle_fails_its_seal(plan: Plan) -> None:
    _sealed(plan)
    _write_oracle(plan.root, LEAF, "def test_ac1_works() -> None:\n    assert 2\n")
    assert any(ORACLE_111 in line for line in _mismatch_lines(_integrity(plan)))


def test_assuming_the_oracle_seal_passes_only_that_seal(plan: Plan) -> None:
    _sealed(plan)
    _write_oracle(plan.root, LEAF, "def test_ac1_works() -> None:\n    assert 2\n")
    out = _integrity(plan, f"oracle:{LEAF}")
    assert _mismatch_lines(out) == [], out
    assert f"oracle:{LEAF}" in out  # the run says what it assumed


def test_assuming_another_oracle_leaves_this_seal_checked(plan: Plan) -> None:
    _sealed(plan)
    _write_oracle(plan.root, LEAF, "def test_ac1_works() -> None:\n    assert 2\n")
    for assume in ("oracle:1.1.2", "task:1.1", f"plan:{LEAF}", f"oracle:{LEAF}x"):
        out = _integrity(plan, assume)
        assert any(ORACLE_111 in line for line in _mismatch_lines(out)), (assume, out)


def test_a_missing_oracle_file_still_fails_under_the_assumption(plan: Plan) -> None:
    _sealed(plan)
    (plan.root / ORACLE_111).unlink()
    out = _integrity(plan, f"oracle:{LEAF}")
    assert any(ORACLE_111 in line for line in _mismatch_lines(out)), out


def test_another_seal_still_fails_under_the_assumption(plan: Plan) -> None:
    _sealed(plan)
    other = "tests/acceptance/test_1.1.2.py"
    _write_oracle(plan.root, "1.1.2", "def test_ac1_x() -> None:\n    assert 1\n")
    plan.verdict("plan_review_1.1.2.md", "PLAN_APPROVED")
    assert _guard(plan, "seal", "1.1.2").returncode == 0
    _write_oracle(plan.root, "1.1.2", "def test_ac1_x() -> None:\n    pass\n")
    out = _integrity(plan, f"oracle:{LEAF}")
    assert any(other in line for line in _mismatch_lines(out)), out


def test_a_linked_oracle_directory_is_never_assumed(plan: Plan, tmp_path: Path) -> None:
    _sealed(plan)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / f"test_{LEAF}.py").write_text("def test_ac1_works() -> None:\n    pass\n")
    acceptance = plan.root / "tests" / "acceptance"
    (acceptance / f"test_{LEAF}.py").unlink()
    acceptance.rmdir()
    acceptance.symlink_to(elsewhere, target_is_directory=True)
    out = _integrity(plan, f"oracle:{LEAF}")
    assert any(ORACLE_111 in line for line in _mismatch_lines(out)), out


@pytest.mark.parametrize(
    "cmd",
    [
        f"bash harness/run_check.sh --assume oracle:{LEAF}",
        f"harness/run_check.sh --log /tmp/x --assume oracle:{LEAF}",
    ],
)
def test_the_agent_cannot_ask_the_launcher_for_an_assumption(project: Project, cmd: str) -> None:
    res = project.run("guard_bash.sh", bash_payload(cmd))
    assert res.returncode == 2, (cmd, res.stdout, res.stderr)
    assert "HARNESS_ASSUME_APPROVED" in res.stderr


def test_the_agent_still_runs_the_launcher(project: Project) -> None:
    res = project.run("guard_bash.sh", bash_payload("bash harness/run_check.sh --log /tmp/x"))
    assert res.returncode == 0, res.stdout + res.stderr


# ── drift: the oracle no longer matches its seal ─────────────────────────────


def test_drift_is_reported_only_when_the_oracle_differs(plan: Plan) -> None:
    _sealed(plan)
    assert plan.run_py("_oracle.py", "replan-drift", LEAF).returncode == 1
    _write_oracle(plan.root, LEAF, "def test_ac1_works() -> None:\n    assert 2\n")
    assert plan.run_py("_oracle.py", "replan-drift", LEAF).returncode == 0


def test_drift_without_a_seal_is_no_drift(plan: Plan) -> None:
    _config_plan(plan, "  - src/app/m111.py\n")
    assert plan.run_py("_oracle.py", "replan-drift", LEAF).returncode != 0


def test_the_digest_follows_the_oracle(plan: Plan) -> None:
    _sealed(plan)
    first = plan.run_py("_oracle.py", "replan-digest", LEAF).stdout.strip()
    assert re.fullmatch(r"[0-9a-f]{64}", first)
    _write_oracle(plan.root, LEAF, "def test_ac1_works() -> None:\n    assert 2\n")
    assert plan.run_py("_oracle.py", "replan-digest", LEAF).stdout.strip() != first


# ── T of the plan gate's third run: the subtask's own oracle ─────────────────


def test_own_t_is_the_subtasks_oracle(plan: Plan) -> None:
    _sealed(plan)
    res = plan.run_py("_expect_red.py", "own", LEAF)
    assert res.returncode == 0, res.stdout + res.stderr
    assert res.stdout.split() == [ORACLE_111]


# ── the accounting: every changed test is named in `## Oracle changes` ───────

OLD = '''"""Oracle of 1.1.1."""

import json

LIMIT = 3


def _helper(x: int) -> int:
    return x + 1


def test_ac1_works() -> None:
    """AC1: works."""
    assert _helper(1) == 2


def test_ac2_other(
    a: int = 1, b: int = 2,
) -> None:
    """AC2: other."""
    assert json.dumps([a, b]) == "[1, 2]"
'''
FORMATTED = OLD.replace("    a: int = 1, b: int = 2,\n", "    a: int = 1,\n    b: int = 2,\n")


def _replan(plan: Plan, new: str) -> Path:
    _sealed(plan)
    _write_oracle(plan.root, LEAF, OLD)
    assert _guard(plan, "seal", LEAF).returncode == 0
    res = plan.run_py("_oracle.py", "replan-snapshot", LEAF)
    assert res.returncode == 0, res.stdout + res.stderr
    _write_oracle(plan.root, LEAF, new)
    return Path(res.stdout.strip())


def _accounted(plan: Plan, snap: Path, changes: str, token: str = "PLAN_APPROVED") -> str:
    body = f"# Plan review\n\n**Verdict:** {token}\n\n## Summary\n- s.\n"
    if changes:
        body += f"\n## Oracle changes\n{changes}\n## Finding → fix\n- none.\n"
    (plan.root / f"progress/plan_review_{LEAF}.md").write_text(body)
    res = plan.run_py(
        "_oracle.py", "replan-accounted", LEAF, str(snap), f"progress/plan_review_{LEAF}.md"
    )
    return f"rc={res.returncode}\n{res.stdout}{res.stderr}"


def test_a_formatting_only_rewrite_needs_no_accounting(plan: Plan) -> None:
    snap = _replan(plan, FORMATTED)
    assert _accounted(plan, snap, "").startswith("rc=0"), _accounted(plan, snap, "")


def test_a_changed_test_not_named_is_refused(plan: Plan) -> None:
    snap = _replan(plan, OLD.replace("assert _helper(1) == 2", "assert True"))
    out = _accounted(plan, snap, "- test_ac2_other: unchanged.\n")
    assert out.startswith("rc=1"), out
    assert "test_ac1_works" in out


def test_a_changed_test_named_in_the_section_passes(plan: Plan) -> None:
    snap = _replan(plan, OLD.replace("assert _helper(1) == 2", "assert _helper(2) == 3"))
    out = _accounted(plan, snap, "- `test_ac1_works`: defect at copy:13 → still proves AC1.\n")
    assert out.startswith("rc=0"), out


def test_a_name_outside_the_section_does_not_count(plan: Plan) -> None:
    snap = _replan(plan, OLD.replace("assert _helper(1) == 2", "assert True"))
    out = _accounted(plan, snap, "- nothing.\n")
    assert out.startswith("rc=1"), out  # the Summary and Finding sections do not count


def test_an_added_and_a_removed_test_must_be_named(plan: Plan) -> None:
    new = OLD.replace("def test_ac2_other(", "def test_ac3_new(")
    snap = _replan(plan, new)
    out = _accounted(plan, snap, "- test_ac3_new: criterion added.\n")
    assert out.startswith("rc=1") and "test_ac2_other" in out, out
    out = _accounted(plan, snap, "- test_ac3_new: added.\n- test_ac2_other: removed.\n")
    assert out.startswith("rc=0"), out


def test_a_changed_helper_or_constant_must_be_named(plan: Plan) -> None:
    snap = _replan(plan, OLD.replace("return x + 1", "return x + 2").replace("= 3", "= 4"))
    out = _accounted(plan, snap, "- _helper: defect.\n")
    assert out.startswith("rc=1") and "LIMIT" in out, out
    assert _accounted(plan, snap, "- _helper, LIMIT: defect.\n").startswith("rc=0")


def test_a_changed_import_must_be_named(plan: Plan) -> None:
    snap = _replan(plan, OLD.replace("import json\n", "import json as json\n"))
    out = _accounted(plan, snap, "- nothing.\n")
    assert out.startswith("rc=1") and "json" in out, out


def test_an_unparsable_oracle_needs_every_test_named(plan: Plan) -> None:
    snap = _replan(plan, OLD + "\ndef broken(:\n")
    out = _accounted(plan, snap, "- test_ac1_works: x.\n")
    assert out.startswith("rc=1") and "test_ac2_other" in out, out


def test_a_name_after_the_colon_does_not_count(plan: Plan) -> None:
    snap = _replan(plan, OLD.replace("assert _helper(1) == 2", "assert True"))
    out = _accounted(plan, snap, "- formatting only: test_ac1_works is unchanged.\n")
    assert out.startswith("rc=1"), out


def test_a_moved_assignment_must_be_named(plan: Plan) -> None:
    """Moved across a definition, an assignment changes what the definition reads."""
    old = "X = 1\n\n\ndef test_ac1_works(a: int = X) -> None:\n    assert a\n\n\nX = 0\n"
    new = "X = 1\n\nX = 0\n\n\ndef test_ac1_works(a: int = X) -> None:\n    assert a\n"
    _sealed(plan)
    _write_oracle(plan.root, LEAF, old)
    assert _guard(plan, "seal", LEAF).returncode == 0
    snap = Path(plan.run_py("_oracle.py", "replan-snapshot", LEAF).stdout.strip())
    _write_oracle(plan.root, LEAF, new)
    out = _accounted(plan, snap, "- nothing: x.\n")
    assert out.startswith("rc=1"), out


def _rewritten(plan: Plan, old: str, new: str) -> Path:
    _sealed(plan)
    _write_oracle(plan.root, LEAF, old)
    assert _guard(plan, "seal", LEAF).returncode == 0
    snap = Path(plan.run_py("_oracle.py", "replan-snapshot", LEAF).stdout.strip())
    _write_oracle(plan.root, LEAF, new)
    return snap


def test_a_changed_test_method_must_be_named(plan: Plan) -> None:
    old = "class TestA:\n    def test_x(self) -> None:\n        assert 1\n"
    snap = _rewritten(plan, old, old.replace("assert 1", "assert 2"))
    assert _accounted(plan, snap, "- TestA: x.\n").startswith("rc=1")
    for lead in ("TestA.test_x", "test_1.1.1.py::TestA::test_x", "`test_x` (TestA)"):
        assert _accounted(plan, snap, f"- {lead}: x.\n").startswith("rc=0"), lead


def test_a_test_inside_a_conditional_must_be_named(plan: Plan) -> None:
    old = "import sys\n\nif sys:\n\n    def test_y() -> None:\n        assert 1\n"
    snap = _rewritten(plan, old, old.replace("assert 1", "assert 2"))
    out = _accounted(plan, snap, "- test_1.1.1.py: x.\n")
    assert out.startswith("rc=1") and "test_y" in out, out


def test_an_entry_in_a_code_block_does_not_count(plan: Plan) -> None:
    snap = _replan(plan, OLD.replace("assert _helper(1) == 2", "assert True"))
    out = _accounted(plan, snap, "```\n- test_ac1_works: example.\n```\n")
    assert out.startswith("rc=1"), out


def test_a_new_oracle_file_is_drift(plan: Plan) -> None:
    _sealed(plan)
    (plan.root / "tests/acceptance" / f"test_{LEAF}.c").write_text("int test_ac9(void);\n")
    assert plan.run_py("_oracle.py", "replan-drift", LEAF).returncode == 0


def test_a_link_to_the_same_bytes_changes_the_digest(plan: Plan, tmp_path: Path) -> None:
    _sealed(plan)
    first = plan.run_py("_oracle.py", "replan-digest", LEAF).stdout.strip()
    copy = tmp_path / "copy.py"
    copy.write_bytes((plan.root / ORACLE_111).read_bytes())
    (plan.root / ORACLE_111).unlink()
    (plan.root / ORACLE_111).symlink_to(copy)
    assert plan.run_py("_oracle.py", "replan-digest", LEAF).stdout.strip() != first


def test_an_undecodable_verdict_is_refused(plan: Plan) -> None:
    snap = _replan(plan, FORMATTED)
    (plan.root / f"progress/plan_review_{LEAF}.md").write_bytes(
        b"# Plan review\n\n**Verdict:** PLAN_APPROVED\n\xff\xfe\n"
    )
    res = plan.run_py(
        "_oracle.py", "replan-accounted", LEAF, str(snap), f"progress/plan_review_{LEAF}.md"
    )
    assert res.returncode == 1, res.stdout + res.stderr


def test_a_rejection_needs_no_accounting(plan: Plan) -> None:
    snap = _replan(plan, OLD.replace("assert _helper(1) == 2", "assert True"))
    assert _accounted(plan, snap, "", token="CHANGES_REQUESTED").startswith("rc=0")


def test_a_foreign_snapshot_is_refused(plan: Plan, tmp_path: Path) -> None:
    _replan(plan, FORMATTED)
    forged = tmp_path / "forged"
    (forged / "oracle/tests/acceptance").mkdir(parents=True)
    (forged / "oracle" / ORACLE_111).write_text(FORMATTED)
    assert _accounted(plan, forged, "").startswith("rc=1")


# ── the roles and the workflow define it ─────────────────────────────────────


def _flat(rel: str) -> str:
    return " ".join((TOOLKIT / rel).read_text(encoding="utf-8").split())


def test_reviewer_hard_rule_names_the_replan_exception() -> None:
    text = _flat("codex/reviewer.md")
    assert "its re-plan exception (see `plan-mode.md`)" in text


def test_plan_mode_defines_the_two_round_replan() -> None:
    text = _flat("codex/plan-mode.md")
    assert "Counterfactual run (re-plan)" in text
    assert "HARNESS_ASSUME_APPROVED=oracle:<id>" in text
    assert "## Oracle changes" in text
    assert "request changes" in text


def test_workflow_documents_the_replan_counterfactual_run() -> None:
    assert "HARNESS_ASSUME_APPROVED=oracle:<id>" in _flat("lib/WORKFLOW.md")


# ── e2e: the fly-in 2.3.1 sequence in a throwaway project ────────────────────

SID = "1.1.2"
ORACLE = f"tests/acceptance/test_{SID}.py"
# Sealed with a formatting defect: `ruff format --check` fails on it.
DEFECTIVE = 'def test_ac1() -> None:\n    """AC1: works."""\n    assert  True\n'
REFORMATTED = 'def test_ac1() -> None:\n    """AC1: works."""\n    assert True\n'
WEAKENED = 'def test_ac1() -> None:\n    """AC1: works."""\n    assert 1\n'
STRICTER = 'def test_ac1() -> None:\n    """AC1: works."""\n    assert 1 == 2\n'
FAKE = """#!/usr/bin/env bash
cat > "$PROMPT_OUT"
printf '%s' "$FAKE_VERDICT" > progress/plan_review_1.1.2.md
"""
ACCOUNTED = (
    "# Plan review — subtask 1.1.2\n\n**Verdict:** PLAN_APPROVED\n\n## Summary\n- ok.\n\n"
    "## Oracle changes\n- test_ac1: defect at copy:3 (format) → still proves AC1.\n\n"
) + SHORT_LIST
SILENT = (
    "# Plan review — subtask 1.1.2\n\n**Verdict:** PLAN_APPROVED\n\n## Summary\n- ok.\n\n"
    + SHORT_LIST
)


def _round_a(tmp: Path, rewrite: str) -> Installed:
    """1.1.2 in progress, its oracle sealed with a format defect (committed, check red);
    round A of the re-plan rewrote the oracle and requested changes."""
    project = _phase_project(tmp)
    _write(project, ORACLE, DEFECTIVE)
    _seal(project, SID)
    _commit(project, "the sealed oracle has a format defect")
    red = _check(project)
    assert red.returncode != 0 and "format" in red.stdout + red.stderr
    assert "Re-plan (issue #125)" in _prompt(project, tmp, "plan", SID)  # round A
    _write(project, ORACLE, rewrite)
    _verdict(project, f"plan_review_{SID}.md", "CHANGES_REQUESTED")
    return project


def _round_b(
    project: Installed, tmp: Path, verdict: str, script: str = FAKE
) -> tuple[int, str, str]:
    """Round B in auto mode with a fake reviewer: (rc, output, prompt)."""
    bin_dir = tmp / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "codex").write_text(script)
    (bin_dir / "codex").chmod(0o755)
    prompt = tmp / "prompt.txt"
    env = _gate_env(
        project, tmp, HARNESS_CODEX_MODE="auto", FAKE_VERDICT=verdict,
        PROMPT_OUT=str(prompt), PATH=f"{bin_dir}:{project.env['PATH']}",
    )  # fmt: skip
    res = _run_env(project, env, "bash", "harness/review_with_codex.sh", "plan", SID)
    return res.returncode, res.stdout + res.stderr, prompt.read_text() if prompt.exists() else ""


def _seal_text(project: Installed) -> str:
    return (project.root / f"progress/acceptance_{SID}.sha256").read_text()


def _counterfactual(prompt: str) -> tuple[str, int, str]:
    match = COUNTERFACTUAL.search(prompt)
    assert match is not None, f"no counterfactual run in the prompt:\n{prompt}"
    return match["target"].rstrip(":,"), int(match["rc"]), Path(match["log"]).read_text()


@pytest.mark.e2e
def test_round_a_has_no_counterfactual_run(tmp_path: Path) -> None:
    project = _phase_project(tmp_path)
    _write(project, ORACLE, DEFECTIVE)
    _seal(project, SID)
    _commit(project, "the sealed oracle has a format defect")
    prompt = _prompt(project, tmp_path, "plan", SID)
    assert "Re-plan (issue #125)" in prompt
    assert COUNTERFACTUAL.search(prompt) is None, prompt


@pytest.mark.e2e
def test_round_b_runs_the_counterfactual_and_the_approval_reseals(tmp_path: Path) -> None:
    project = _round_a(tmp_path, REFORMATTED)
    sealed = _seal_text(project)
    rc, out, prompt = _round_b(project, tmp_path, ACCOUNTED)
    assert rc == 0, out
    target, cf_rc, log = _counterfactual(prompt)
    assert target == f"oracle:{SID}"
    assert cf_rc == 0, log
    assert "Counterfactual run (re-plan)" in prompt
    assert _seal_text(project) != sealed  # re-sealed
    history = (project.root / f"progress/review_history/{SID}.md").read_text()
    assert "## Superseded oracle (re-plan, issue #125)" in history
    assert "-    assert  True" in history
    res = _check(project)
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.e2e
def test_an_oracle_changed_after_the_green_run_is_refused(tmp_path: Path) -> None:
    """Round B's reviewer rewrites the oracle again: no run checked that version."""
    project = _round_a(tmp_path, REFORMATTED)
    sealed = _seal_text(project)
    again = REFORMATTED.replace("assert True", "assert  1 == 1")  # unchecked, unformatted
    fake = tmp_path / "again.py"
    fake.write_text(again)
    script = FAKE.replace('cat > "$PROMPT_OUT"\n', f'cat > "$PROMPT_OUT"\ncp {fake} {ORACLE}\n')
    rc, out, prompt = _round_b(project, tmp_path, ACCOUNTED, script)
    assert _counterfactual(prompt)[1] == 0
    assert rc != 0, out
    assert "no counterfactual or third run was green on the oracle now under approval" in out
    assert _seal_text(project) == sealed


@pytest.mark.e2e
def test_an_undeclared_assertion_change_is_refused(tmp_path: Path) -> None:
    project = _round_a(tmp_path, WEAKENED)
    sealed = _seal_text(project)
    rc, out, prompt = _round_b(project, tmp_path, SILENT)
    assert _counterfactual(prompt)[1] == 0
    assert rc != 0, out
    assert "test_ac1" in out
    assert _seal_text(project) == sealed
    verdict = (project.root / f"progress/plan_review_{SID}.md").read_text()
    assert "CHANGES_REQUESTED" in verdict  # the previous verdict is restored


@pytest.mark.e2e
def test_another_changed_seal_keeps_the_approval_out(tmp_path: Path) -> None:
    project = _round_a(tmp_path, REFORMATTED)
    _write(project, "tests/acceptance/test_1.1.1.py", REFORMATTED.replace("True", "1"))
    sealed = _seal_text(project)
    rc, out, prompt = _round_b(project, tmp_path, ACCOUNTED)
    _, cf_rc, log = _counterfactual(prompt)
    assert cf_rc != 0 and "test_1.1.1.py no longer matches its seal" in log
    third = THIRD.search(prompt)
    assert third is None or int(third["rc"]) != 0, prompt
    assert rc != 0, out
    assert _seal_text(project) == sealed


@pytest.mark.e2e
def test_a_red_counterfactual_run_keeps_the_approval_out(tmp_path: Path) -> None:
    project = _round_a(tmp_path, DEFECTIVE.replace("True", "1"))  # still unformatted
    sealed = _seal_text(project)
    rc, out, prompt = _round_b(project, tmp_path, ACCOUNTED.replace("test_ac1:", "test_ac1 x:"))
    _, cf_rc, _ = _counterfactual(prompt)
    assert cf_rc != 0
    third = THIRD.search(prompt)
    assert third is None or int(third["rc"]) != 0, prompt
    assert rc != 0, out
    assert _seal_text(project) == sealed


@pytest.mark.e2e
def test_a_red_oracle_test_alone_is_the_third_runs_to_tolerate(tmp_path: Path) -> None:
    """A stricter test the work in progress does not meet yet: red by design."""
    project = _round_a(tmp_path, STRICTER)
    rc, out, prompt = _round_b(project, tmp_path, ACCOUNTED)
    _, cf_rc, _ = _counterfactual(prompt)
    assert cf_rc != 0
    third = THIRD.search(prompt)
    assert third is not None, prompt
    assert third["t"].rstrip(".,:;") == ORACLE
    assert int(third["rc"]) == 0, Path(third["log"]).read_text()
    assert rc == 0, out
    assert re.search(rf"^[0-9a-f]{{64}}  {re.escape(ORACLE)}$", _seal_text(project), re.M)
