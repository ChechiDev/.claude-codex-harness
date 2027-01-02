"""A task re-gate with the repairs of its IN-PROGRESS subtask (fly-in 3.5.7).

3.5.7 was approved and its code written, not committed. That code broke an assertion of the
sealed oracle of 3.5.6 (done), and the oracle of 3.5.8 (done) runs it in a child process. The
spec then declared them in `migrates:` and `reruns:`. The plan gate of 3.5.7, which rewrites
the first, needs TASK_APPROVED before, and the task re-gate stayed red because of those two
files: only the lists of PENDING subtasks were left out of its third run.

Now the in-progress subtask of the task under review counts too, with the same checks
(test_regate_pending_migrates.py), and its own uncommitted work is no foreign change: its
`files:`, tests/unit/, its oracle and its `migrates:`.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest
from conftest import Plan, with_short_list
from i0_cycle import fake_tools, gate, git, stack_step
from i0_projects import install_project
from test_regate_coupled_125 import PHASE_DIR, PHASE_FILE, PHASE_MD, _approve
from test_regate_deadlock import COUNTERFACTUAL, _sh, _verdict, _write
from test_regate_inflight import _third
from test_regate_pending_migrates import (
    BODY,
    BROKEN,
    OTHER,
    REFERENCE,
    SPECS,
    _declare,
    _drifted,
    _flat,
    _ignoring,
    _m,
    _new,
    _ok,
    _oracle,
    _pending,
    _save,
    _stuck_plan,
)
from test_task_migrates_e2e import MIGRATING_CODEX, _committed, _no_open_prs

LEAF = "1.1.3"
OWN = f"tests/acceptance/test_{LEAF}.py"
CODE = "src/app/m113.py"
UNIT = "tests/unit/test_m113.py"


# ── which files the re-gate may leave out (_expect_red.py pending) ───────────


def _started(plan: Plan, sid: str = LEAF) -> Plan:
    """<sid> in progress with its plan approved, its oracle sealed and its code written."""
    spec = plan.root / SPECS / f"{sid}-s.md"
    spec.write_text(spec.read_text().replace("status: pending", "status: in_progress"))
    _ok(plan.run_py("sync_plan.py"))
    _oracle(plan, sid)
    plan.verdict(f"plan_review_{sid}.md", "PLAN_APPROVED")
    slug = sid.replace(".", "")
    _new(plan, f"src/app/m{slug}.py")
    _new(plan, f"tests/unit/test_m{slug}.py")
    return plan


def test_the_repairs_of_the_subtask_in_progress_are_left_out(plan: Plan) -> None:
    _ok(_declare(_stuck_plan(plan), LEAF, OTHER, key="reruns"))
    assert _pending(_started(plan)) == [f"migrates:{BROKEN}", f"reruns:{OTHER}"]


@pytest.mark.parametrize("rel", [UNIT, "tests/unit/app/greet_test.py", "tests/unit/test_x.c"])
def test_a_committed_unit_test_it_edits_is_its_work(plan: Plan, rel: str) -> None:
    """Both names that pytest collects (_test_select.py), and a C test."""
    _new(plan, rel)
    _started(_stuck_plan(plan))
    (plan.root / rel).write_text("x = 1\n")
    assert _pending(plan) == _m(BROKEN)


def test_the_subtask_in_progress_of_another_task_adds_nothing(plan: Plan) -> None:
    _stuck_plan(plan)
    spec = plan.root / SPECS / f"{LEAF}-s.md"
    spec.write_text(spec.read_text().replace(f"- migrates:\n  - {BROKEN}\n", ""))
    _ok(_declare(plan, "1.2.1", BROKEN))
    _started(plan, "1.2.1")
    assert _pending(plan, "1.1") == []
    assert _pending(plan, "1.2") == _m(BROKEN)


@pytest.mark.parametrize("sealed", [True, False])
def test_the_migrated_oracle_of_another_task_counts_only_as_sealed(
    plan: Plan, sealed: bool
) -> None:
    """1.1 has a repair to do while 1.2.1 is in progress and its plan gate migrated OTHER."""
    _ok(_declare(_stuck_plan(plan), "1.2.1", OTHER))
    _started(plan, "1.2.1")
    (plan.root / OTHER).write_text(BODY + "# migrated\n")
    if sealed:
        digest = hashlib.sha256((plan.root / OTHER).read_bytes()).hexdigest()
        (plan.root / "progress/acceptance_1.1.2.sha256").write_text(f"{digest}  {OTHER}\n")
        assert _pending(plan) == _m(BROKEN)
        elsewhere = plan.root / "docs/same.md"  # the same bytes, behind a link
        (plan.root / OTHER).rename(elsewhere)
        (plan.root / OTHER).symlink_to(elsewhere)
    _drifted(plan, OTHER)


def test_what_its_files_declare_is_its_work_wherever_it_is(plan: Plan) -> None:
    helper, old = "tests/support/helper.py", "tests/unit/test_old.py"
    for rel in (helper, old):
        _new(plan, rel)
    _stuck_plan(plan)
    spec = plan.root / SPECS / f"{LEAF}-s.md"
    listed = f"- files:\n  - {helper}\n  - {old}\n"
    spec.write_text(spec.read_text().replace("- files:\n", listed))
    _started(plan)
    (plan.root / helper).write_text("x = 1\n")
    (plan.root / old).unlink()
    assert _pending(plan) == _m(BROKEN)


def test_an_approved_code_gate_ends_the_exception(plan: Plan) -> None:
    """Its code gate ran those files: red again, they have another cause."""
    _started(_stuck_plan(plan))
    plan.verdict(f"review_{LEAF}.md", "APPROVED")
    assert _pending(plan) == []


def test_a_rejected_replan_keeps_the_exception(plan: Plan) -> None:
    """Its plan gate may ask for a change of the spec: the same re-gate again, with the code
    already in the tree."""
    _started(_stuck_plan(plan))
    plan.verdict(f"plan_review_{LEAF}.md", "CHANGES_REQUESTED")
    assert _pending(plan) == _m(BROKEN)


def test_the_binary_of_its_sealed_c_oracle_does_not_undo_the_approval(plan: Plan) -> None:
    """A C build leaves test_<id>.bin, ignored, next to the oracle; no seal names it."""
    _started(_ignoring(plan))
    _new(plan, f"tests/acceptance/test_{LEAF}.bin")
    plan.verdict(f"plan_review_{LEAF}.md", "CHANGES_REQUESTED")
    assert _pending(plan) == _m(BROKEN)


@pytest.mark.parametrize("seal", [None, ""])
def test_code_written_before_any_approved_plan_is_not_its_work(
    plan: Plan, seal: str | None
) -> None:
    """A first plan gate that requested changes: only the oracle it wrote is its work. A seal
    that does not name that oracle is no approval."""
    _started(_stuck_plan(plan))
    path = plan.root / f"progress/acceptance_{LEAF}.sha256"
    path.unlink()
    if seal is not None:
        path.write_text(seal)
    plan.verdict(f"plan_review_{LEAF}.md", "CHANGES_REQUESTED")
    (plan.root / UNIT).unlink()
    _drifted(plan, CODE)
    (plan.root / CODE).unlink()
    assert _pending(plan) == _m(BROKEN)
    _new(plan, UNIT)
    _drifted(plan, UNIT)


@pytest.mark.parametrize(
    "rel",
    ["src/app/m111.py", "src/app/new.py", "tests/acceptance/test_9.9.9.py",
     "tests/integration/test_x.py", "tests/test_x.py", "tests/unit/helper.py",
     "tests/unit/support/test_x.py", "tests/unit/test_helpers.h", "tests/unit/test_cases.inc",
     "notes.txt"],
)  # fmt: skip
def test_a_foreign_change_leaves_nothing_out(plan: Plan, rel: str) -> None:
    """What its close would refuse, or what can change which tests run."""
    _started(_stuck_plan(plan))
    assert _pending(plan) == _m(BROKEN)
    (plan.root / rel).parent.mkdir(parents=True, exist_ok=True)
    (plan.root / rel).write_text("x = 1\n")
    _drifted(plan, rel)


@pytest.mark.parametrize("rel", ["tests/unit/test_x.py", CODE, OWN])
def test_a_link_is_never_its_work(plan: Plan, rel: str) -> None:
    """git says nothing of a change behind it."""
    _started(_stuck_plan(plan))
    elsewhere = plan.root / "docs/elsewhere.md"  # itself no change that counts
    elsewhere.write_text(BODY)
    (plan.root / rel).unlink(missing_ok=True)
    (plan.root / rel).symlink_to(elsewhere)
    _drifted(plan, rel)


def test_a_deleted_unit_test_leaves_nothing_out(plan: Plan) -> None:
    _new(plan, "tests/unit/test_old.py")
    _started(_stuck_plan(plan))
    (plan.root / "tests/unit/test_old.py").unlink()
    _drifted(plan, "tests/unit/test_old.py")


def test_a_test_configuration_it_declares_leaves_nothing_out(plan: Plan) -> None:
    _stuck_plan(plan)
    spec = plan.root / SPECS / f"{LEAF}-s.md"
    spec.write_text(spec.read_text().replace("- files:\n", "- files:\n  - pyproject.toml\n"))
    _started(plan)
    (plan.root / "pyproject.toml").write_text("# changed\n")
    _drifted(plan, "pyproject.toml")


@pytest.mark.parametrize("rel", ["src/local.c", "include/local.h", "tests/.venv/test_x.c"])
def test_an_ignored_source_leaves_nothing_out(plan: Plan, rel: str) -> None:
    """As with a pending subtask (#219)."""
    _started(_ignoring(plan))
    assert _pending(plan) == _m(BROKEN)
    _new(plan, rel)
    _drifted(plan, rel)


def test_an_ignored_link_leaves_nothing_out(plan: Plan) -> None:
    _started(_ignoring(plan))
    (plan.root / "local").symlink_to(plan.root / "docs")
    _drifted(plan, "local")


def test_an_oracle_changed_since_its_seal_stays_in(plan: Plan) -> None:
    _started(_stuck_plan(plan, BROKEN, OTHER))
    (plan.root / BROKEN).write_text(BODY + "# one byte more\n")
    _drifted(plan, BROKEN)
    _save(plan)
    res = _ok(plan.run_py("_expect_red.py", "pending", "1.1"))
    assert res.stdout.split() == _m(OTHER)
    assert f"{BROKEN} no longer matches its seal" in res.stderr


def test_an_oracle_of_a_subtask_that_is_not_done_stays_in(plan: Plan) -> None:
    own = "tests/acceptance/test_1.2.1.py"
    _stuck_plan(plan, BROKEN, own)
    _oracle(plan, "1.2.1")
    _save(plan)
    res = _ok(_started(plan).run_py("_expect_red.py", "pending", "1.1"))
    assert res.stdout.split() == _m(BROKEN)
    assert f"{own} is sealed by 1.2.1, which is not done" in res.stderr


def test_an_oracle_its_plan_gate_migrated_is_its_work(plan: Plan) -> None:
    """Approved and re-sealed, not committed: the file differs from HEAD and matches its seal."""
    _started(_stuck_plan(plan))
    plan.verdict("task_review_1.1.md", "TASK_APPROVED")
    _ok(plan.run_py("_guard.py", "seal", "task", "1.1"))
    (plan.root / BROKEN).write_text(BODY + "# migrated\n")
    _ok(plan.run_py("_guard.py", "seal", LEAF))
    assert _pending(plan) == _m(BROKEN)


# ── the rule the reviewer and the leader read ────────────────────────────────


@pytest.mark.parametrize(
    "rel", ["codex/regate-rules.md", "lib/WORKFLOW.md", "docs/architecture.md", "docs/usage.md"]
)
def test_the_docs_name_the_subtask_in_progress(rel: str) -> None:
    assert "pending or in-progress" in _flat(rel).replace("*", "")


# ── e2e: fly-in 3.5.7 on an installed throwaway project, to its close ────────

GREET = "src/demo/greet.py"
GREET_UNIT = "tests/unit/test_greet.py"
SPEC = f"{PHASE_DIR}/{LEAF}-greet.md"
OWNER = "progress/acceptance_1.1.1.sha256"
RECORD = f"progress/oracle_migrations/{LEAF}.json"
PLAN_VERDICT = f"progress/plan_review_{LEAF}.md"


def _test(assertion: str) -> str:
    return (
        "from demo.greet import greetings\n\n\ndef test_ac1() -> None:\n"
        f'    """AC1: works."""\n    assert {assertion}\n'
    )


def _greet(*words: str) -> str:
    listed = ", ".join(f'"{w}"' for w in words)
    return (
        '"""Greetings."""\n\n\ndef greetings() -> list[str]:\n'
        f'    """Every greeting."""\n    return [{listed}]\n'
    )


# As test_ac2_in_the_window of 3.5.6: it counts what the window builds.
COUNTS = _test('greetings() == ["hi"]')
MIGRATED = _test('"hi" in greetings()')
# As AC5 of 3.5.7: the sealed oracle of the subtask has a defect of its own.
DEFECT = _test('greetings() == ["hello"]')
FIXED = _test('"hello" in greetings()')
# As 3.5.8: it runs the first one in a child process, without the options of its parent.
RUNS_IT = (
    "import os\nimport subprocess\nimport sys\n\n\ndef test_ac1() -> None:\n"
    '    """AC1: works."""\n'
    '    env = {k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"}\n'
    f'    cmd = [sys.executable, "-m", "pytest", "-q", "{BROKEN}"]\n'
    "    res = subprocess.run(cmd, env=env, check=False)  # noqa: S603\n"
    "    assert res.returncode == 0\n"
)
LISTS = f"- migrates:\n  - {BROKEN}\n- reruns:\n  - {OTHER}\n"
CHANGES = (
    "- test_1.1.1.py::test_ac1: criterion kept, it counted every greeting → proves AC1.\n"
    "- test_ac1: defect, it left no room for the others → proves AC1.\n"
)
# Writes what the test asks as the reviewer of the plan gate of 1.1.3.
PLAN_CODEX = with_short_list(f"""#!/usr/bin/env bash
cat > "$I0_LOG.prompt.plan"
[ -z "${{R_OWN:-}}" ] || printf '%s' "$R_OWN" > {OWN}
[ -z "${{R_MIGRATED:-}}" ] || printf '%s' "$R_MIGRATED" > {BROKEN}
printf '# Plan review\\n\\n**Verdict:** %s\\n\\n## Oracle changes\\n%s\\n' \\
  "$R_VERDICT" "${{R_CHANGES:-}}" > {PLAN_VERDICT}
add_list "$R_VERDICT" {PLAN_VERDICT}
""")


def _spec(sid: str, status: str, depends: str, lists: str = "") -> str:
    return (
        f"# {sid} Sub {sid}\n- status: {status}\n- layer: domain\n- depends: {depends}\n"
        f"- files:\n  - {GREET}\n{lists}"
        f"- acceptance:\n  - AC1 | works | tests/acceptance/test_{sid}.py::test_ac1\n"
    )


class FlyIn:
    """1.1.1 and 1.1.2 done; 1.1.3 approved, its code written and not committed, and that code
    breaks the sealed oracle of 1.1.1, which the one of 1.1.2 runs."""

    def __init__(self, tmp: Path) -> None:
        self.project = install_project(tmp, "python")
        self.root = self.project.root
        self.env = fake_tools(self.project, tmp, OWN, DEFECT, SPEC)
        self.env["I0_PR_OWNER"] = "1.1"
        self.codex = tmp / "fakebin" / "codex"
        self.codex.write_text(MIGRATING_CODEX)
        _no_open_prs(tmp / "fakebin" / "gh")
        stack_step(self.project, self.env)
        self._done()
        self._in_progress()

    def _done(self) -> None:
        project = self.project
        _write(project, "docs/plan/PLAN.md", "# Project plan\n\n## Vision\nA demo.\n")
        _write(project, PHASE_FILE, PHASE_MD)
        _sh(project, "make", "-s", "plan")
        _approve(project, "roadmap_review.md", "ROADMAP_APPROVED", "roadmap")
        _approve(project, "phase_review_01.md", "PHASE_APPROVED", "phase", "01")
        _write(project, f"{PHASE_DIR}/1.1.1-a.md", _spec("1.1.1", "done", "none"))
        _write(project, f"{PHASE_DIR}/1.1.2-b.md", _spec("1.1.2", "done", "1.1.1"))
        _sh(project, "make", "-s", "plan")
        _approve(project, "task_review_1.1.md", "TASK_APPROVED", "task", "1.1")
        _write(project, GREET, _greet("hi"))
        _write(project, GREET_UNIT, self._unit("hi"))
        _write(project, BROKEN, COUNTS)
        _write(project, OTHER, RUNS_IT)
        for sid in ("1.1.1", "1.1.2"):
            _verdict(project, f"review_{sid}.md", "APPROVED")
            _write(project, f"docs/reference/{sid}-s.md", REFERENCE.format(sid=sid))
            _approve(project, f"plan_review_{sid}.md", "PLAN_APPROVED", sid)
        git(project, "add", "-A")
        git(project, "commit", "-qm", "1.1.2 done")
        _sh(project, "make", "check")
        git(project, "push", "-q", "origin", "main")
        branch = project.run("python3", "harness/_harness.py", "branch", "1.1").stdout.strip()
        git(project, "switch", "-qc", branch)

    def _in_progress(self) -> None:
        self.write_spec("pending")
        self.gate("task", "1.1")
        self.write_spec("in_progress")
        self.plan_round("PLAN_APPROVED", own=DEFECT)
        _write(self.project, GREET, _greet("hi", "hello"))
        _write(self.project, GREET_UNIT, self._unit("hi", "hello"))
        self.write_spec("in_progress", LISTS)

    @staticmethod
    def _unit(*words: str) -> str:
        listed = ", ".join(f'"{w}"' for w in words)
        return _test(f"greetings() == [{listed}]").replace("ac1", "unit")

    def write_spec(self, status: str, lists: str = "") -> None:
        _write(self.project, SPEC, _spec(LEAF, status, "1.1.2", lists))
        _sh(self.project, "make", "-s", "plan")

    def gate(self, *args: str) -> str:
        """Runs the gate, which must succeed: the prompt its reviewer got."""
        _ok(gate(self.project, self.env, *args))
        return Path(f"{self.env['I0_LOG']}.prompt.{args[0]}").read_text()

    def plan_round(self, verdict: str, changes: str = "", own: str = "", migrated: str = "") -> str:
        full = self.codex.read_text()
        self.codex.write_text(PLAN_CODEX)
        env = {**self.env, "R_VERDICT": verdict, "R_CHANGES": changes, "R_OWN": own,
               "R_MIGRATED": migrated}  # fmt: skip
        _ok(gate(self.project, env, "plan", LEAF))
        self.codex.write_text(full)
        return Path(f"{self.env['I0_LOG']}.prompt.plan").read_text()

    def check(self) -> subprocess.CompletedProcess[str]:
        return self.project.make("check")


def _second(prompt: str) -> tuple[str, int, str]:
    match = COUNTERFACTUAL.search(prompt)
    assert match is not None, prompt
    return match["target"].rstrip(":,"), int(match["rc"]), Path(match["log"]).read_text()


@pytest.mark.e2e
def test_fly_in_3_5_7_reaches_its_close(tmp_path: Path) -> None:
    flow = FlyIn(tmp_path)
    prompt = flow.gate("task", "1.1")
    _, rc2, log2 = _second(prompt)
    assert rc2 != 0, log2
    for rel in (BROKEN, OTHER, OWN):
        assert f"FAILED {rel}::test_ac1" in log2, log2
    tolerated, rc3, log3 = _third(prompt)
    assert tolerated == {BROKEN, OTHER, OWN}
    assert rc3 == 0, log3
    flat = " ".join(prompt.split())
    assert f"pending `migrates:` of task 1.1: {BROKEN}" in flat
    assert f"pending `reruns:`: {OTHER}" in flat
    assert "the plan gate of one in progress runs after this one" in flat
    assert "every changed, new or deleted file of tests/ outside T" in flat

    # The plan gate rewrites both oracles, with the code already in the tree: in two rounds, as
    # no run has checked the rewrite in the first one (codex/plan-mode.md).
    old = (flow.root / OWNER).read_text()
    flow.plan_round("CHANGES_REQUESTED", CHANGES, own=FIXED, migrated=MIGRATED)
    assert (flow.root / OWNER).read_text() == old
    target, rc, log = _second(flow.plan_round("PLAN_APPROVED", CHANGES))
    assert target == f"oracle:{LEAF},migrates:{LEAF}"
    assert rc == 0, log
    assert (flow.root / OWNER).read_text() != old
    assert list(json.loads((flow.root / RECORD).read_text())["paths"]) == [BROKEN]
    _ok(flow.check())

    flow.gate("code", LEAF)
    flow.gate("doc", LEAF)
    assert {BROKEN, OWNER, RECORD, OWN, SPEC, GREET, GREET_UNIT} <= _committed(flow.project)
    assert OTHER not in _committed(flow.project)
    assert git(flow.project, "status", "--porcelain") == ""
    _ok(flow.check())


@pytest.mark.e2e
def test_a_rejected_round_that_rewrote_them_needs_the_sealed_version_back(tmp_path: Path) -> None:
    """Its plan gate rewrote the migrated oracle and asked for a change of the spec: that file
    matches no seal, so the next task re-gate blocks. The human restores the sealed version
    (the committed one), and the cycle goes on; the next plan gate writes it again."""
    flow = FlyIn(tmp_path)
    flow.gate("task", "1.1")
    flow.plan_round("CHANGES_REQUESTED", CHANGES, own=FIXED, migrated=MIGRATED)
    _write(flow.project, SPEC, (flow.root / SPEC).read_text() + "\n## Description\nClearer.\n")
    _sh(flow.project, "make", "-s", "plan")
    prompt = flow.gate("task", "1.1")
    assert _third(prompt)[1] != 0
    assert f"{BROKEN}: differs from the last commit" in prompt

    git(flow.project, "restore", BROKEN)
    tolerated, rc3, log3 = _third(flow.gate("task", "1.1"))
    assert tolerated == {BROKEN, OTHER, OWN}
    assert rc3 == 0, log3
    flow.plan_round("CHANGES_REQUESTED", CHANGES, migrated=MIGRATED)
    _, rc, log = _second(flow.plan_round("PLAN_APPROVED", CHANGES))
    assert rc == 0, log
    _ok(flow.check())


@pytest.mark.e2e
def test_any_other_test_its_code_breaks_keeps_the_third_run_red(tmp_path: Path) -> None:
    """Without the `reruns:`, the sealed oracle that runs the broken one is not declared."""
    flow = FlyIn(tmp_path)
    flow.write_spec("in_progress", f"- migrates:\n  - {BROKEN}\n")
    tolerated, rc3, log3 = _third(flow.gate("task", "1.1"))
    assert tolerated == {BROKEN, OWN}
    assert rc3 != 0 and f"FAILED {OTHER}::test_ac1" in log3, log3


@pytest.mark.e2e
def test_a_foreign_change_gets_no_repair_left_out(tmp_path: Path) -> None:
    flow = FlyIn(tmp_path)
    _write(flow.project, "src/demo/other.py", '"""Not of 1.1.3."""\n')
    prompt = flow.gate("task", "1.1")
    tolerated, rc3, log3 = _third(prompt)
    assert tolerated == {OWN}
    assert rc3 != 0, log3
    assert re.search(r"src/demo/other\.py: differs from the last commit", prompt)
