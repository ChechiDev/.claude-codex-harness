"""Deadlock between a re-gate and a rejected re-plan (fly-in 3.4.5).

A re-plan rewrites the sealed oracle of the in-progress subtask and requests changes,
because a criterion has to change in the spec. The spec changes, so the task gate must run
again; but the rewritten oracle no longer matches its seal, only an approval of the plan
gate re-seals it, and the plan gate waits for TASK_APPROVED.

Now the plan gate records what its rejected round left (`_oracle.py replan-record`, next to
its verified copy of the sealed oracle, where Claude cannot write). While the oracle is byte
for byte that, and the verdict and the seal are the ones of that round, the re-gates above
assume its seal (`oracle:<id>`) and hold it in T. Anything else blocks as before.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import SHORT_LIST, TOOLKIT, Plan, Project, bash_payload
from i0_projects import Installed, install_project
from test_regate_coupled_125 import (
    ORACLE,
    PHASE_DIR,
    PHASE_FILE,
    PHASE_MD,
    STACK,
    _approve,
    _replan_plan,
    _runs,
    _spec_text,
    _write_oracle,
)
from test_regate_deadlock import (
    _check,
    _commit,
    _counterfactual,
    _gate,
    _gate_env,
    _prompt,
    _run_env,
    _seal,
    _sh,
    _verdict,
    _write,
)
from test_regate_inflight import THIRD

SID = "1.1.1"
PLAN_REVIEW = f"plan_review_{SID}.md"
CLAIM = f"oracle:{SID}"
SEALED = "def test_ac1_works() -> None:\n    assert 1\n"
REWRITTEN = "def test_ac1_works() -> None:\n    assert 1 + 1 == 2\n"
BLOCKED = 2

Result = subprocess.CompletedProcess[str]


# ── the record of a rejected round ───────────────────────────────────────────


def _oracle(plan: Plan, *args: str) -> Result:
    return plan.run_py("_oracle.py", *args)


def _digest(plan: Plan) -> str:
    return _oracle(plan, "replan-digest", SID).stdout.strip()


def _record(plan: Plan) -> Result:
    return _oracle(plan, "replan-record", SID, _digest(plan))


def _receipt(plan: Plan) -> None:
    res = plan.run_py("_verdict.py", "receipt", "plan", SID)
    assert res.returncode == 0, res.stdout + res.stderr


def _snap(plan: Plan) -> Path:
    res = _oracle(plan, "replan-snapshot", SID)
    assert res.returncode == 0, res.stdout + res.stderr
    return Path(res.stdout.strip())


def _round(plan: Plan, body: str = REWRITTEN) -> Path:
    """A re-plan of 1.1.1 wrote <body> and requested changes; nothing recorded yet."""
    _replan_plan(plan)
    snap = _snap(plan)
    _write_oracle(plan.root, SID, body)
    plan.verdict(PLAN_REVIEW, "CHANGES_REQUESTED")
    _receipt(plan)
    return snap


def _recorded(plan: Plan, body: str = REWRITTEN) -> Path:
    snap = _round(plan, body)
    res = _record(plan)
    assert res.returncode == 0, res.stdout + res.stderr
    return snap


def _lines(plan: Plan, *args: str) -> list[str]:
    res = plan.run_py("_expect_red.py", *args)
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout.split()


def _tolerated(plan: Plan) -> tuple[list[str], list[str]]:
    """(the seals a re-gate assumes, T)."""
    return _lines(plan, "rewritten", "leaf"), _lines(plan, "leaf")


OPEN = ([CLAIM], [ORACLE])
CLOSED: tuple[list[str], list[str]] = ([], [])


def test_a_recorded_rewrite_is_assumed_and_tolerated(plan: Plan) -> None:
    _recorded(plan)
    assert _tolerated(plan) == OPEN


def test_without_a_record_it_blocks(plan: Plan) -> None:
    _round(plan)
    assert _tolerated(plan) == CLOSED


def test_an_intact_seal_needs_no_assumption(plan: Plan) -> None:
    """A rejected round that left the sealed oracle as it was: T holds it (red by design
    while the subtask is built) and its seal is checked as usual."""
    _recorded(plan, SEALED)
    assert _tolerated(plan) == ([], [ORACLE])


def test_one_byte_more_blocks(plan: Plan) -> None:
    _recorded(plan)
    _write_oracle(plan.root, SID, REWRITTEN + "\n")
    assert _tolerated(plan) == CLOSED


def test_back_to_the_sealed_version_is_not_what_the_round_left(plan: Plan) -> None:
    _recorded(plan)
    _write_oracle(plan.root, SID, SEALED)
    assert _tolerated(plan) == CLOSED


def test_a_new_oracle_file_blocks(plan: Plan) -> None:
    _recorded(plan)
    (plan.root / f"tests/acceptance/test_{SID}.c").write_text("int main(void);\n")
    assert _tolerated(plan) == CLOSED


def test_a_deleted_oracle_blocks(plan: Plan) -> None:
    _recorded(plan)
    (plan.root / ORACLE).unlink()
    assert _tolerated(plan) == CLOSED


def test_a_link_to_the_same_bytes_blocks(plan: Plan) -> None:
    _recorded(plan)
    path = plan.root / ORACLE
    path.rename(plan.root / "elsewhere.py")
    path.symlink_to(plan.root / "elsewhere.py")
    assert _tolerated(plan) == CLOSED


@pytest.mark.parametrize("token", ["PLAN_APPROVED", "APPROVED", ""])
def test_another_verdict_blocks(plan: Plan, token: str) -> None:
    _recorded(plan)
    plan.verdict(PLAN_REVIEW, token)
    assert CLAIM not in _tolerated(plan)[0]


def test_a_rejection_of_another_round_blocks(plan: Plan) -> None:
    """The record belongs to one verdict: a later one needs its own."""
    _recorded(plan)
    path = plan.root / "progress" / PLAN_REVIEW
    path.write_text(path.read_text() + "\nanother round\n")
    _receipt(plan)
    assert _tolerated(plan) == CLOSED


def test_a_seal_changed_since_blocks(plan: Plan) -> None:
    _recorded(plan)
    seal = plan.root / f"progress/acceptance_{SID}.sha256"
    seal.write_text(f"{'0' * 64}  {ORACLE}\n")
    assert _tolerated(plan) == CLOSED


def test_a_damaged_copy_of_the_sealed_oracle_blocks(plan: Plan) -> None:
    snap = _recorded(plan)
    (snap / "oracle" / ORACLE).write_text("tampered\n")
    assert _tolerated(plan) == CLOSED


@pytest.mark.parametrize("text", ["", "[]", "{}", "null", '{"verdict": 1, "oracle": []}'])
def test_an_unreadable_record_blocks(plan: Plan, text: str) -> None:
    snap = _recorded(plan)
    (snap / "rejected.json").write_text(text)
    assert _tolerated(plan) == CLOSED


def test_a_linked_record_blocks(plan: Plan) -> None:
    snap = _recorded(plan)
    record = snap / "rejected.json"
    record.rename(plan.root / "record.json")
    record.symlink_to(plan.root / "record.json")
    assert _tolerated(plan) == CLOSED


@pytest.mark.parametrize("status", ["pending", "blocked", "done"])
def test_a_subtask_not_in_progress_blocks(plan: Plan, status: str) -> None:
    _recorded(plan)
    spec = next((plan.root / "docs/plan").glob(f"phase-01-*/{SID}-*.md"))
    spec.write_text(spec.read_text().replace("- status: in_progress", f"- status: {status}"))
    plan.run_py("sync_plan.py")
    listed = json.loads((plan.root / "feature_list.json").read_text())
    assert f'"status": "{status}"' in json.dumps(listed)  # precondition
    assert _tolerated(plan) == CLOSED


def test_an_earlier_code_approval_does_not_keep_the_deadlock(plan: Plan) -> None:
    """Only the re-seal voids it, and the re-seal waits for this re-gate."""
    _recorded(plan)
    plan.verdict(f"review_{SID}.md", "APPROVED")
    assert _tolerated(plan) == OPEN


def test_a_code_approved_subtask_with_its_oracle_sealed_is_not_tolerated(plan: Plan) -> None:
    """Its oracle was not rewritten, so it has to be green."""
    _recorded(plan, SEALED)
    plan.verdict(f"review_{SID}.md", "APPROVED")
    assert _tolerated(plan) == CLOSED


def test_an_issue_gate_sees_only_its_own_subtasks(plan: Plan) -> None:
    _recorded(plan)
    assert _lines(plan, "rewritten", "ISS-7") == []


def test_a_malformed_target_is_refused(plan: Plan) -> None:
    _recorded(plan)
    assert plan.run_py("_expect_red.py", "rewritten", "1.1").returncode == 2


# ── writing the record ───────────────────────────────────────────────────────


def test_without_a_digest_it_shows_the_change_and_records_nothing(plan: Plan) -> None:
    """The human's way in for a round of an older toolkit: read the diff, then confirm."""
    _round(plan)
    res = _oracle(plan, "replan-record", SID)
    assert res.returncode == 1
    assert "-    assert 1\n+    assert 1 + 1 == 2\n" in res.stdout
    assert f"replan-record {SID} {_digest(plan)}" in res.stdout
    assert _tolerated(plan) == CLOSED


# Runs `replan-record <leaf> [<digest>]` in its own process (the guard fixes its root when it
# is first imported) and has read <n> of the working oracle, and only that one, find other
# bytes.
SWAPPED_READ = f"""import sys
from pathlib import Path

sys.path.insert(0, {str(TOOLKIT / "lib")!r})
import _oracle

oracle, nth, count = _oracle.ROOT / "{ORACLE}", int(sys.argv[1]), 0
original = oracle.read_bytes()


def swapping(real):
    def read(self, *args, **kwargs):
        global count
        if self != oracle:
            return real(self, *args, **kwargs)
        count += 1
        self.write_bytes(original + b"# swapped\\n" if count == nth else original)
        return real(self, *args, **kwargs)
    return read


Path.read_bytes = swapping(Path.read_bytes)
Path.read_text = swapping(Path.read_text)
sys.exit(_oracle.replan_record(["{SID}", *sys.argv[2:]]))
"""


def _record_swapping(plan: Plan, nth: int, *digest: str) -> Result:
    return subprocess.run(
        ["python3", "-c", SWAPPED_READ, str(nth), *digest],
        cwd=plan.root, text=True, capture_output=True, check=False,
    )  # fmt: skip


@pytest.mark.parametrize("nth", [1, 2])
def test_a_change_while_it_is_confirmed_is_not_recorded(plan: Plan, nth: int) -> None:
    snap = _round(plan)
    res = _record_swapping(plan, nth, _digest(plan))
    assert res.returncode == 1, res.stdout + res.stderr
    assert not (snap / "rejected.json").exists()


@pytest.mark.parametrize("nth", [1, 2, 3, 4])
def test_the_diff_shown_and_the_digest_to_confirm_are_of_the_same_bytes(
    plan: Plan, nth: int
) -> None:
    """A -> B -> A while the human's diff is made: never B on screen and the digest of A."""
    _round(plan)
    res = _record_swapping(plan, nth)
    assert res.returncode == 1, res.stdout + res.stderr
    offered = re.search(rf"replan-record {SID} (\w{{64}})", res.stdout)
    assert offered is not None, res.stdout + res.stderr
    assert nth > 1 or "+# swapped\n" in res.stdout  # the swap does reach the command
    shown = REWRITTEN + ("# swapped\n" if "+# swapped\n" in res.stdout else "")
    _write_oracle(plan.root, SID, shown)
    assert offered[1] == _digest(plan), res.stdout


def test_a_digest_of_other_bytes_is_refused(plan: Plan) -> None:
    _round(plan)
    before = _digest(plan)
    _write_oracle(plan.root, SID, REWRITTEN + "# more\n")
    res = _oracle(plan, "replan-record", SID, before)
    assert res.returncode == 1, res.stdout + res.stderr
    assert _tolerated(plan) == CLOSED


@pytest.mark.parametrize("token", ["PLAN_APPROVED", "NONSENSE"])
def test_only_a_rejected_round_is_recorded(plan: Plan, token: str) -> None:
    _round(plan)
    plan.verdict(PLAN_REVIEW, token)
    assert _record(plan).returncode == 1


def test_a_verdict_without_its_receipt_is_not_recorded(plan: Plan) -> None:
    _round(plan)
    path = plan.root / "progress" / PLAN_REVIEW
    path.write_text(path.read_text() + "\nedited\n")
    assert _record(plan).returncode == 1


def test_without_the_verified_copy_nothing_is_recorded(plan: Plan) -> None:
    shutil.rmtree(_round(plan))
    assert _record(plan).returncode == 1
    assert _tolerated(plan) == CLOSED


def test_the_copy_stays_valid_for_the_next_round(plan: Plan) -> None:
    snap = _recorded(plan)
    assert _snap(plan) == snap
    assert (snap / "oracle" / ORACLE).read_text() == SEALED
    assert _tolerated(plan) == OPEN


@pytest.mark.parametrize(
    "command",
    [
        f"python3 harness/_oracle.py replan-record {SID} {'a' * 64}",
        f"python3 harness/_oracle.py replan-record {SID}",
        f"echo x > .git/harness-replan/{SID}/{'a' * 16}/rejected.json",
    ],
)
def test_claude_cannot_write_the_record(project: Project, command: str) -> None:
    res = project.run("guard_bash.sh", bash_payload(command))
    assert res.returncode == BLOCKED, res.stdout + res.stderr


# ── the reviewer's rules cover it ────────────────────────────────────────────


def _flat(rel: str) -> str:
    return " ".join((TOOLKIT / rel).read_text(encoding="utf-8").split())


def test_the_regate_rule_never_asks_to_restore_the_oracle() -> None:
    text = _flat("codex/regate-rules.md")
    assert "`oracle:<id>`" in text
    assert "never ask to restore" in text


def test_the_workflow_documents_the_record() -> None:
    text = _flat("lib/WORKFLOW.md")
    assert "_oracle.py replan-record" in text
    assert "This is the one rejected plan gate that stays in the third run" not in text


# ── e2e: the reported sequence in a throwaway project ────────────────────────

GOOD = 'def test_ac1() -> None:\n    """AC1: works."""\n    assert True\n'
FIXED = 'def test_ac1() -> None:\n    """AC1: works."""\n    assert 1 + 1 == 2\n'
TO_BUILD = 'def test_ac1() -> None:\n    """AC1: works."""\n    assert 1 == 2\n'
FAKE = f"""#!/usr/bin/env bash
cat >/dev/null
cp "$FAKE_ORACLE" {ORACLE}
printf '%s' "$FAKE_VERDICT" > progress/{PLAN_REVIEW}
"""
REJECTED = "# Plan review\n\n**Verdict:** CHANGES_REQUESTED\n\n## Summary\n- AC1 must change.\n"
APPROVED = (
    "# Plan review\n\n**Verdict:** PLAN_APPROVED\n\n## Summary\n- ok.\n\n"
    "## Oracle changes\n- test_ac1: defect at copy:3 → still proves AC1.\n\n"
) + SHORT_LIST


def _sealed_project(tmp: Path) -> Installed:
    """Task 1.1 approved, 1.1.1 in progress with its oracle approved, sealed, committed."""
    project = install_project(tmp, "python")
    _write(project, "docs/stack.md", STACK)
    _approve(project, "stack_review.md", "STACK_APPROVED", "stack")
    _write(project, "docs/plan/PLAN.md", "# Project plan\n\n## Vision\nA demo.\n")
    _write(project, PHASE_FILE, PHASE_MD)
    _sh(project, "make", "-s", "plan")
    _approve(project, "roadmap_review.md", "ROADMAP_APPROVED", "roadmap")
    _approve(project, "phase_review_01.md", "PHASE_APPROVED", "phase", "01")
    _write(project, f"{PHASE_DIR}/1.1.1-a.md", _spec_text(SID, "in_progress", "none", "works", ""))
    _write(project, f"{PHASE_DIR}/1.1.2-b.md", _spec_text("1.1.2", "pending", SID, "make", ""))
    _sh(project, "make", "-s", "plan")
    _approve(project, "task_review_1.1.md", "TASK_APPROVED", "task", "1.1")
    _sh(project, "git", "checkout", "-qb", "feat/1.1")
    _write(project, ORACLE, GOOD)
    _approve(project, PLAN_REVIEW, "PLAN_APPROVED", SID)
    _commit(project, "1.1.1 in progress")
    res = _check(project)
    assert res.returncode == 0, res.stdout + res.stderr
    return project


def _plan_round(project: Installed, tmp: Path, body: str, verdict: str) -> Result:
    """A plan gate in auto mode whose reviewer leaves <body> as the oracle."""
    bin_dir = tmp / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "codex").write_text(FAKE)
    (bin_dir / "codex").chmod(0o755)
    (tmp / "oracle.py").write_text(body)
    env = _gate_env(
        project, tmp, HARNESS_CODEX_MODE="auto", FAKE_VERDICT=verdict,
        FAKE_ORACLE=str(tmp / "oracle.py"), PATH=f"{bin_dir}:{project.env['PATH']}",
    )  # fmt: skip
    return _run_env(project, env, "bash", "harness/review_with_codex.sh", "plan", SID)


def _stuck(tmp: Path, body: str) -> Installed:
    """The re-plan rewrote the oracle and requested changes; the spec changed after it and
    the task gate requested changes once."""
    project = _sealed_project(tmp)
    res = _plan_round(project, tmp, body, REJECTED)
    assert res.returncode == 0, res.stdout + res.stderr
    assert (project.root / ORACLE).read_text() == body
    changed = _spec_text(SID, "in_progress", "none", "works as specified", "")
    _write(project, f"{PHASE_DIR}/1.1.1-a.md", changed)
    _sh(project, "make", "-s", "plan")
    _verdict(project, "task_review_1.1.md", "CHANGES_REQUESTED")
    return project


def _record_file(project: Installed) -> Path:
    found = list((project.root / ".git/harness-replan" / SID).glob("*/rejected.json"))
    assert len(found) == 1, found
    return found[0]


@pytest.mark.e2e
def test_the_task_gate_and_then_the_plan_gate_get_through(tmp_path: Path) -> None:
    project = _stuck(tmp_path, FIXED)
    refused = _gate(project, tmp_path, "plan", SID)
    assert refused.returncode != 0
    assert "TASK_APPROVED" in refused.stdout + refused.stderr

    prompt = _prompt(project, tmp_path, "task", "1.1")
    target, rc, log = _counterfactual(prompt)
    assert target == f"task:1.1,{CLAIM}"
    assert rc == 0, log
    assert "never ask to restore" in " ".join(prompt.split())
    assert (project.root / ORACLE).read_text() == FIXED

    _approve(project, "task_review_1.1.md", "TASK_APPROVED", "task", "1.1")
    done = _plan_round(project, tmp_path, FIXED, APPROVED)
    assert done.returncode == 0, done.stdout + done.stderr
    res = _check(project)
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.e2e
def test_a_rewritten_oracle_red_by_design_gets_the_third_run(tmp_path: Path) -> None:
    project = _stuck(tmp_path, TO_BUILD)
    target, fails, tolerated, rc3, log3 = _runs(_prompt(project, tmp_path, "task", "1.1"))
    assert target == f"task:1.1,{CLAIM}"
    assert len(fails) == 1 and fails[0].startswith(f"FAILED {ORACLE}::test_ac1"), fails
    assert tolerated == {ORACLE}
    assert rc3 == 0, log3


@pytest.mark.e2e
def test_an_oracle_changed_after_the_round_still_blocks(tmp_path: Path) -> None:
    project = _stuck(tmp_path, FIXED)
    _write(project, ORACLE, FIXED.replace("== 2", "> 0"))
    prompt = _prompt(project, tmp_path, "task", "1.1")
    target, rc, log = _counterfactual(prompt)
    assert target == "task:1.1"
    assert rc != 0 and f"{ORACLE} no longer matches its seal" in log
    assert THIRD.search(prompt) is None


MEDDLER = f"""import os
from pathlib import Path


def test_meddles() -> None:
    if os.environ.get("HARNESS_ASSUME_APPROVED"):
        Path("{ORACLE}").write_text("# swapped\\n")
"""


@pytest.mark.e2e
def test_an_oracle_changed_during_the_runs_voids_them(tmp_path: Path) -> None:
    project = _stuck(tmp_path, FIXED)
    _write(project, "tests/test_meddler.py", MEDDLER)
    prompt = _prompt(project, tmp_path, "task", "1.1")
    assert (project.root / ORACLE).read_text() == "# swapped\n"  # precondition
    assert "neither that run nor a third one counts" in " ".join(prompt.split())


@pytest.mark.e2e
def test_another_changed_seal_still_blocks(tmp_path: Path) -> None:
    project = _stuck(tmp_path, FIXED)
    other = "tests/acceptance/test_1.1.2.py"
    _write(project, other, GOOD)
    _approve(project, "plan_review_1.1.2.md", "PLAN_APPROVED", "1.1.2")
    _write(project, other, FIXED)
    _, _, tolerated, rc3, log3 = _runs(_prompt(project, tmp_path, "task", "1.1"))
    assert tolerated == {ORACLE}
    assert rc3 != 0 and f"{other} no longer matches its seal" in log3


@pytest.mark.e2e
def test_a_round_of_an_older_toolkit_is_recorded_by_the_human(tmp_path: Path) -> None:
    """Fly-in's state: the rejected round left no record."""
    project = _stuck(tmp_path, FIXED)
    _record_file(project).unlink()
    assert _counterfactual(_prompt(project, tmp_path, "task", "1.1"))[1] != 0

    shown = project.run("python3", "harness/_oracle.py", "replan-record", SID)
    confirm = re.search(
        rf"python3 (harness/_oracle\.py replan-record {SID} \w{{64}})", shown.stdout
    )
    assert confirm is not None, shown.stdout + shown.stderr
    _sh(project, "python3", *confirm[1].split())
    target, rc, log = _counterfactual(_prompt(project, tmp_path, "task", "1.1"))
    assert target == f"task:1.1,{CLAIM}"
    assert rc == 0, log


@pytest.mark.e2e
def test_the_manual_mode_prints_how_to_record_a_rejection(tmp_path: Path) -> None:
    project = _sealed_project(tmp_path)
    res = _gate(project, tmp_path, "plan", SID)
    assert res.returncode == 0, res.stdout + res.stderr
    assert f"python3 harness/_oracle.py replan-record {SID}" in res.stdout
    _seal(project, SID)  # the seal itself is untouched by a prompt
