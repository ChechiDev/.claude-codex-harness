"""The re-plan seal circle of a MIGRATED oracle (fly-in 2.7.3).

Round 1 of a plan gate rewrites an oracle listed in the subtask's `migrates:` and requests
changes (no run has checked the rewrite yet). Round 2 used to stop at once: the migrated
oracle "no longer matches its seal", and only an approval re-seals it. No way out.

The fix mirrors the subtask's own oracle (test_replan_seal_circle.py): every plan gate keeps
a verified copy of each declared oracle before the reviewer runs; a drifted one is let
through only with such a copy (or, when an older toolkit kept none, with the committed
version the migration record names, after a rejected round); the check runs again assuming
only those seals (HARNESS_ASSUME_APPROVED=migrates:<id>); and an approval stands only with
a green run on those very files and every difference named in `## Oracle changes`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import _verdict
import pytest
from conftest import TOOLKIT, Plan, Project, bash_payload, with_short_list
from i0_cycle import gate, git, hook
from i0_projects import Installed
from test_regate_deadlock import COUNTERFACTUAL
from test_regate_inflight import THIRD
from test_task_migrates_149 import ORACLE, OTHER, OWN, OWNER, RECORD, _declare, _sha, _task
from test_task_migrates_e2e import CODE, ORACLE2, SNAPSHOT, SPEC2, _code, _committed, _ok, _oracle
from test_task_migrates_e2e import _setup as _migrating_project

LEAF = "2.1.1"
NAME = Path(ORACLE).name
MISMATCH = "no longer matches its seal"
VERDICT = f"progress/plan_review_{LEAF}.md"
STORE = f".git/harness-replan/{LEAF}/migrated"
BEFORE = "def test_ac1_works(): assert stub()\n"  # what _task seals
REWRITTEN = "def test_ac1_works(): assert real()\n"


def _cmd(plan: Plan, *args: str) -> subprocess.CompletedProcess[str]:
    return plan.run_py("_migrate_replan.py", *args)


def _text(res: subprocess.CompletedProcess[str]) -> str:
    return res.stdout + res.stderr


def _git_plan(plan: Plan) -> Plan:
    """The fly-in shape: the owner's oracle and its seal are committed."""
    _task(plan)
    for args in (
        ("init", "-q", "-b", "main"),
        ("add", "-A"),
        ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "sealed"),
    ):
        subprocess.run(["git", *args], cwd=plan.root, check=True, capture_output=True)
    return plan


def _rejected(plan: Plan, text: str = REWRITTEN) -> Plan:
    """A plan gate took its copies; its reviewer rewrote the oracle and requested changes."""
    _git_plan(plan)
    _ok(_cmd(plan, "ready", LEAF), "ready, round 1")
    (plan.root / ORACLE).write_text(text)
    plan.verdict(f"plan_review_{LEAF}.md", "CHANGES_REQUESTED")
    return plan


def _approve(plan: Plan, changes: str) -> subprocess.CompletedProcess[str]:
    (plan.root / VERDICT).write_text(
        f"# Plan review\n\n**Verdict:** PLAN_APPROVED\n\n## Oracle changes\n{changes}\n"
    )
    return _cmd(plan, "accounted", LEAF, VERDICT)


# ── the precondition: a drift is let through only with a verified copy ───────


def test_the_next_round_tolerates_an_oracle_a_rejected_round_rewrote(plan: Plan) -> None:
    _rejected(plan)
    _ok(_cmd(plan, "ready", LEAF), "ready, round 2")
    assert _cmd(plan, "drift", LEAF).returncode == 0


def test_an_untouched_oracle_is_no_drift(plan: Plan) -> None:
    _git_plan(plan)
    _ok(_cmd(plan, "ready", LEAF), "ready")
    assert _cmd(plan, "drift", LEAF).returncode == 1


def test_a_drift_no_round_explains_is_refused(plan: Plan) -> None:
    """Never gated before and no rejected verdict: somebody else changed it."""
    _git_plan(plan)
    (plan.root / ORACLE).write_text(REWRITTEN)
    res = _cmd(plan, "ready", LEAF)
    assert res.returncode == 1
    assert f"{ORACLE} {MISMATCH}" in _text(res)


def test_a_missing_oracle_is_refused_even_with_a_copy(plan: Plan) -> None:
    _rejected(plan)
    (plan.root / ORACLE).unlink()
    res = _cmd(plan, "ready", LEAF)
    assert res.returncode == 1
    assert f"{ORACLE} does not exist" in _text(res)


def test_a_linked_oracle_is_refused(plan: Plan, tmp_path: Path) -> None:
    _rejected(plan)
    elsewhere = tmp_path / "elsewhere.py"
    elsewhere.write_text(REWRITTEN)
    (plan.root / ORACLE).unlink()
    (plan.root / ORACLE).symlink_to(elsewhere)
    assert _cmd(plan, "ready", LEAF).returncode == 1


def test_a_tampered_copy_is_never_used(plan: Plan) -> None:
    _rejected(plan)
    copies = [p for p in (plan.root / STORE).rglob(NAME) if p.is_file()]
    assert copies
    for copy in copies:
        copy.write_text("def test_ac1_works(): pass\n")
    plan.verdict(f"plan_review_{LEAF}.md", "PLAN_APPROVED")
    assert _cmd(plan, "ready", LEAF).returncode == 1


def _resealed(plan: Plan) -> Plan:
    """2.7.3 as found: an approved plan gate migrated the oracle (uncommitted), then an
    older toolkit's round rewrote it again and kept no copy of the sealed version."""
    _rejected(plan)
    (plan.root / OWN).write_text("def test_ac1_own(): ...\n")
    plan.verdict(f"plan_review_{LEAF}.md", "PLAN_APPROVED")
    _ok(plan.run_py("_guard.py", "seal", LEAF), "seal")
    shutil.rmtree(plan.root / STORE, ignore_errors=True)
    (plan.root / ORACLE).write_text("def test_ac1_works(): assert real() == 1\n")
    return plan


def test_without_a_copy_the_committed_version_of_the_record_is_used(plan: Plan) -> None:
    _resealed(plan)
    plan.verdict(f"plan_review_{LEAF}.md", "CHANGES_REQUESTED")
    _ok(_cmd(plan, "ready", LEAF), "ready")
    out = _cmd(plan, "describe", LEAF).stdout
    assert "last committed version" in out
    copy = re.search(rf"copy (\S+{re.escape(NAME)})", out)
    assert copy is not None and Path(copy[1]).read_text() == BEFORE


def test_the_committed_version_needs_a_rejected_round(plan: Plan) -> None:
    _resealed(plan)
    res = _cmd(plan, "ready", LEAF)
    assert res.returncode == 1
    assert f"{ORACLE} {MISMATCH}" in _text(res)


def test_an_interrupted_round_keeps_the_committed_version_usable(plan: Plan) -> None:
    """The gate sets the rejected verdict aside while its reviewer runs; killed there, the
    copy it took still explains the drift."""
    _resealed(plan)
    plan.verdict(f"plan_review_{LEAF}.md", "CHANGES_REQUESTED")
    _ok(_cmd(plan, "ready", LEAF), "ready")
    (plan.root / VERDICT).unlink()
    _ok(_cmd(plan, "ready", LEAF), "ready after the interruption")
    assert "last committed version" in _cmd(plan, "describe", LEAF).stdout


def test_the_committed_version_must_be_the_one_the_record_names(plan: Plan) -> None:
    _resealed(plan)
    plan.verdict(f"plan_review_{LEAF}.md", "CHANGES_REQUESTED")
    record = json.loads((plan.root / RECORD).read_text())
    record["paths"][ORACLE]["old"] = "0" * 64
    (plan.root / RECORD).write_text(json.dumps(record))
    assert _cmd(plan, "ready", LEAF).returncode == 1


# ── the check: HARNESS_ASSUME_APPROVED=migrates:<id> covers only those seals ──


def _mismatches(plan: Plan, assume: str) -> list[str]:
    res = subprocess.run(
        ["python3", str(TOOLKIT / "lib" / "_guard.py"), "integrity"],
        cwd=plan.root, text=True, capture_output=True, check=False,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(plan.root),
             "HARNESS_ASSUME_APPROVED": assume},
    )  # fmt: skip
    return [line for line in _text(res).splitlines() if MISMATCH in line]


def test_assuming_the_migrated_seals_passes_only_them(plan: Plan) -> None:
    _rejected(plan)
    assert any(ORACLE in line for line in _mismatches(plan, f"oracle:{LEAF}"))
    assert _mismatches(plan, f"migrates:{LEAF}") == []
    (plan.root / OTHER).write_text("def test_ac1_works(): assert other()\n")
    left = _mismatches(plan, f"migrates:{LEAF}")
    assert len(left) == 1 and OTHER in left[0], left


def test_the_assumption_of_another_subtask_covers_nothing(plan: Plan) -> None:
    _rejected(plan)
    for assume in ("migrates:2.1.2", "migrates:2.1", "migrates", f"migrates:{LEAF}x"):
        assert any(ORACLE in line for line in _mismatches(plan, assume)), assume


def test_a_list_not_approved_is_never_assumed(plan: Plan) -> None:
    _rejected(plan)
    _declare(plan, [ORACLE, OTHER])
    (plan.root / OTHER).write_text("def test_ac1_works(): assert other()\n")
    left = _mismatches(plan, f"migrates:{LEAF}")
    assert any(ORACLE in x for x in left) and any(OTHER in x for x in left), left


# ── T of the third run: the own oracle and the approved migrated ones ────────


def test_t_holds_the_own_and_the_migrated_oracles(plan: Plan) -> None:
    _rejected(plan)
    (plan.root / OWN).write_text("def test_ac1_own(): ...\n")
    res = plan.run_py("_expect_red.py", "own", LEAF)
    _ok(res, "own")
    assert res.stdout.split() == [ORACLE, OWN]


def test_t_is_refused_for_a_list_not_approved(plan: Plan) -> None:
    _rejected(plan)
    _declare(plan, [ORACLE, OTHER])
    assert plan.run_py("_expect_red.py", "own", LEAF).returncode == 3


# ── the digest and the accounting ────────────────────────────────────────────


def test_the_digest_follows_the_migrated_oracles(plan: Plan) -> None:
    _git_plan(plan)
    first = _cmd(plan, "digest", LEAF).stdout.strip()
    assert re.fullmatch(r"[0-9a-f]{64}", first)
    (plan.root / ORACLE).write_text(REWRITTEN)
    assert _cmd(plan, "digest", LEAF).stdout.strip() != first


def test_every_difference_is_named_with_its_file(plan: Plan) -> None:
    _rejected(plan, "import os\n\n\n" + REWRITTEN)
    res = _approve(plan, f"- {NAME}::test_ac1_works: criterion changed → proves AC1.")
    assert res.returncode == 1 and "os" in _text(res)
    res = _approve(plan, f"- {NAME} (test_ac1_works, os): criterion changed → proves AC1.")
    _ok(res, "accounted")


def test_a_name_without_its_file_does_not_count(plan: Plan) -> None:
    """The own oracle and a migrated one often hold a test of the same name."""
    _rejected(plan)
    res = _approve(plan, "- test_ac1_works: criterion changed → proves AC1.")
    assert res.returncode == 1
    assert ORACLE in _text(res) and "test_ac1_works" in _text(res)


def test_a_formatting_only_rewrite_of_a_migrated_oracle_needs_no_entry(plan: Plan) -> None:
    _rejected(plan, "def test_ac1_works():\n    assert stub()\n")
    _ok(_approve(plan, "- none."), "accounted")


def test_a_rejection_needs_no_accounting(plan: Plan) -> None:
    _rejected(plan)
    _ok(_cmd(plan, "accounted", LEAF, VERDICT), "accounted")


def test_an_undecodable_verdict_is_refused(plan: Plan) -> None:
    _rejected(plan)
    (plan.root / VERDICT).write_bytes(b"**Verdict:** PLAN_APPROVED\n\xff\xfe\n")
    assert _cmd(plan, "accounted", LEAF, VERDICT).returncode == 1


def test_an_entry_of_a_migrated_oracle_does_not_cover_the_own_one(plan: Plan) -> None:
    _git_plan(plan)
    (plan.root / OWN).write_text("def test_ac1_works(): assert 1\n")
    (plan.root / ORACLE).write_text(REWRITTEN)
    plan.verdict(f"plan_review_{LEAF}.md", "PLAN_APPROVED")
    _ok(plan.run_py("_guard.py", "seal", LEAF), "seal")
    snap = plan.run_py("_oracle.py", "replan-snapshot", LEAF).stdout.strip()
    (plan.root / OWN).write_text("def test_ac1_works(): assert 2\n")
    for lead, rc in ((f"{NAME}::test_ac1_works", 1), ("test_ac1_works", 0)):
        _approve(plan, f"- {lead}: defect → proves AC1.")
        res = plan.run_py("_oracle.py", "replan-accounted", LEAF, snap, VERDICT)
        assert res.returncode == rc, (lead, _text(res))


def test_an_approval_with_another_changed_seal_is_refused(plan: Plan) -> None:
    _rejected(plan)
    (plan.root / OTHER).write_text("def test_ac1_works(): assert other()\n")
    res = _approve(plan, f"- {NAME}::test_ac1_works: criterion changed → proves AC1.")
    assert res.returncode == 1
    assert OTHER in _text(res)


def test_an_approval_with_a_list_not_approved_is_refused(plan: Plan) -> None:
    _rejected(plan)
    (plan.root / SNAPSHOT).write_text(json.dumps({LEAF: [ORACLE, OTHER]}))
    res = _approve(plan, f"- {NAME}::test_ac1_works: criterion changed → proves AC1.")
    assert res.returncode == 1
    assert "does not match its seal" in _text(res)


def test_only_ready_takes_copies(plan: Plan) -> None:
    """Otherwise a command run by hand would explain a drift no round left."""
    _resealed(plan)
    assert _cmd(plan, "describe", LEAF).returncode != 0
    assert _approve(plan, f"- {NAME}::test_ac1_works: x.").returncode == 1
    assert not (plan.root / STORE).exists()


def test_an_approval_that_drops_the_declaration_is_refused(plan: Plan) -> None:
    _rejected(plan)
    _declare(plan, [])
    res = _approve(plan, "- none.")
    assert res.returncode == 1
    assert "differs from the list approved at its task gate" in _text(res)


def test_a_first_approval_that_left_a_declared_oracle_unchanged_is_refused(plan: Plan) -> None:
    _git_plan(plan)
    _ok(_cmd(plan, "ready", LEAF), "ready")
    res = _approve(plan, "- none.")
    assert res.returncode == 1
    assert f"{ORACLE} is in migrates: but was not changed" in _text(res)


def test_a_link_inside_the_store_is_never_written_through(plan: Plan, tmp_path: Path) -> None:
    _git_plan(plan)
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / NAME).write_text("mine\n")
    folder = plan.root / STORE / NAME / _sha(plan.root / ORACLE) / "tests"
    folder.mkdir(parents=True)
    (folder / "acceptance").symlink_to(victim, target_is_directory=True)
    _ok(_cmd(plan, "ready", LEAF), "ready")
    assert (victim / NAME).read_text() == "mine\n"


def test_two_oracles_with_the_same_bytes_keep_a_copy_each(plan: Plan) -> None:
    _task(plan, [ORACLE, OTHER])
    (plan.root / OTHER).write_text(BEFORE)
    (plan.root / "progress/acceptance_1.1.2.sha256").write_text(
        f"{_sha(plan.root / OTHER)}  {OTHER}\n"
    )
    _ok(_cmd(plan, "ready", LEAF), "ready")
    for rel in (ORACLE, OTHER):
        (plan.root / rel).write_text(REWRITTEN)
    _ok(_cmd(plan, "ready", LEAF), "ready, round 2")
    out = _cmd(plan, "describe", LEAF)
    _ok(out, "describe")
    assert out.stdout.count("differs now in: test_ac1_works") == 2


def test_an_approval_back_to_the_unmigrated_bytes_is_refused(plan: Plan) -> None:
    """The seal refuses it: the oracle is no migration any more."""
    _rejected(plan)
    (plan.root / OWN).write_text("def test_ac1_own(): ...\n")
    plan.verdict(f"plan_review_{LEAF}.md", "PLAN_APPROVED")
    _ok(plan.run_py("_guard.py", "seal", LEAF), "seal")
    _ok(_cmd(plan, "ready", LEAF), "ready, re-plan")
    (plan.root / ORACLE).write_text(BEFORE)
    res = _approve(plan, f"- {NAME}::test_ac1_works: x → proves AC1.")
    assert res.returncode == 1
    assert "is back to its sealed bytes" in _text(res)


# ── the history of a re-plan ─────────────────────────────────────────────────


def test_the_history_keeps_the_superseded_version_and_drops_the_copies(plan: Plan) -> None:
    _rejected(plan)
    (plan.root / OWN).write_text("def test_ac1_own(): ...\n")
    assert _cmd(plan, "history", LEAF).returncode == 1  # not approved yet
    plan.verdict(f"plan_review_{LEAF}.md", "PLAN_APPROVED")
    assert _cmd(plan, "history", LEAF).returncode == 1  # not re-sealed yet
    _ok(plan.run_py("_guard.py", "seal", LEAF), "seal")
    _ok(_cmd(plan, "history", LEAF), "history")
    text = (plan.root / f"progress/review_history/{LEAF}.md").read_text()
    assert "-def test_ac1_works(): assert stub()" in text
    assert "+def test_ac1_works(): assert real()" in text
    assert not (plan.root / STORE).exists()


@pytest.mark.parametrize("refused", [True, False])
def test_an_approval_the_harness_refused_puts_the_sealed_version_back(
    plan: Plan, refused: bool
) -> None:
    """Only that one: what a rejection of the reviewer left is where the next round starts."""
    _rejected(plan)
    path = plan.root / VERDICT
    if refused:
        path.write_text(_verdict.LISTLESS.format(problem="no list", id=LEAF, below=""))
    _ok(plan.run_py("_verdict.py", "receipt", "plan", LEAF), "receipt")
    _ok(_cmd(plan, "put-back", LEAF), "put-back")
    assert (plan.root / ORACLE).read_text() == (BEFORE if refused else REWRITTEN)
    kept = list((plan.root / f".git/harness-replan/{LEAF}/refused").rglob(NAME))
    assert [found.read_text() for found in kept] == ([REWRITTEN] if refused else [])


def test_claude_cannot_put_an_oracle_back(project: Project) -> None:
    command = f"python3 harness/_migrate_replan.py put-back {LEAF}"
    res = project.run("guard_bash.sh", bash_payload(command))
    assert res.returncode == 2, res.stdout + res.stderr


# ── the roles and the workflow define it ─────────────────────────────────────


@pytest.mark.parametrize("rel", ["codex/plan-mode.md", "lib/WORKFLOW.md"])
def test_the_docs_define_the_migrated_assumption(rel: str) -> None:
    assert "HARNESS_ASSUME_APPROVED=migrates:<id>" in (TOOLKIT / rel).read_text()


def test_reviewer_hard_rule_names_the_migrated_oracles() -> None:
    text = " ".join((TOOLKIT / "codex/reviewer.md").read_text().split())
    assert "its re-plan exception (see `plan-mode.md`)" in text
    assert "migrated" in text


# ── e2e: the fly-in 2.7.3 sequence in a throwaway project ────────────────────

# The migrated oracle as the first plan gate sealed it: it contradicts the new behaviour.
WRONG = _oracle("1.1.1", "Howdy")
RIGHT = _oracle("1.1.1", "Hi")
UNFORMATTED = RIGHT.replace("assert greet", "assert  greet")
ACCOUNTED = f"- {NAME}::test_ac1_greets: criterion changed → proves AC1.\n"
# Rewrites what the test asks, then writes the verdict (the gate's id is 2.1.1).
PLAN_CODEX = with_short_list(f"""#!/usr/bin/env bash
cat > "$PROMPT_OUT"
[ -z "${{R_OWN:-}}" ] || printf '%s' "$R_OWN" > {ORACLE2}
[ -z "${{R_MIGRATED:-}}" ] || printf '%s' "$R_MIGRATED" > {ORACLE}
printf '# Plan review\\n\\n**Verdict:** %s\\n\\n## Oracle changes\\n%s\\n' \\
  "$R_VERDICT" "${{R_CHANGES:-}}" > {VERDICT}
add_list "$R_VERDICT" {VERDICT}
""")


class Flow:
    """Task 2.1 gated; 2.1.1 in progress with `migrates: [test_1.1.1.py]`."""

    def __init__(self, tmp: Path) -> None:
        self.project, self.env = _migrating_project(tmp)
        self.root = self.project.root
        self.prompt_file = tmp / "plan-prompt.txt"
        self.codex = tmp / "fakebin" / "codex"
        self.full_codex = self.codex.read_text()

    def round(
        self, verdict: str, changes: str = "", migrated: str = "", own: str = ""
    ) -> subprocess.CompletedProcess[str]:
        self.codex.write_text(PLAN_CODEX)
        env = {**self.env, "PROMPT_OUT": str(self.prompt_file), "R_VERDICT": verdict,
               "R_CHANGES": changes, "R_MIGRATED": migrated, "R_OWN": own}  # fmt: skip
        res = gate(self.project, env, "plan", LEAF)
        self.codex.write_text(self.full_codex)
        return res

    @property
    def prompt(self) -> str:
        return self.prompt_file.read_text()

    def counterfactual(self) -> tuple[str, int, str]:
        match = COUNTERFACTUAL.search(self.prompt)
        assert match is not None, self.prompt
        return match["target"].rstrip(":,"), int(match["rc"]), Path(match["log"]).read_text()

    def seals(self) -> str:
        return (self.root / OWNER).read_text()

    def rejected_replan(self, rewrite: str = RIGHT) -> str:
        """2.7.3 up to its round 1; returns the owner's seal, which must not move."""
        _ok(self.round("PLAN_APPROVED", migrated=WRONG, own=_oracle(LEAF, "Hi")), "plan gate")
        (self.root / CODE).write_text(_code("Hi"))
        sealed = self.seals()
        assert _sha(self.root / ORACLE) in sealed
        _ok(self.round("CHANGES_REQUESTED", ACCOUNTED, migrated=rewrite), "round 1")
        assert "Re-plan (issue #125)" in self.prompt
        assert COUNTERFACTUAL.search(self.prompt) is None
        assert self.seals() == sealed
        return sealed


@pytest.mark.e2e
def test_a_rejected_migrated_rewrite_is_approved_and_resealed_next_round(tmp_path: Path) -> None:
    flow = Flow(tmp_path)
    original = json.loads((flow.root / SNAPSHOT).read_text())
    before = git(flow.project, "show", f"HEAD:{OWNER}").split()[0]
    sealed = flow.rejected_replan()
    _ok(flow.round("PLAN_APPROVED", ACCOUNTED), "round 2")
    target, rc, log = flow.counterfactual()
    assert target == f"migrates:{LEAF}"
    assert rc == 0, log
    assert f"{NAME}" in flow.prompt and "test_ac1_greets" in flow.prompt
    assert flow.seals() != sealed and _sha(flow.root / ORACLE) in flow.seals()
    entry = json.loads((flow.root / RECORD).read_text())["paths"][ORACLE]
    assert entry["old"] == before and entry["new"] == _sha(flow.root / ORACLE)
    history = (flow.root / f"progress/review_history/{LEAF}.md").read_text()
    assert '-    assert greet("Ana") == "Howdy, Ana!"' in history
    assert json.loads((flow.root / SNAPSHOT).read_text()) == original
    _ok(flow.project.make("check"), "make check")
    _close(flow.project, flow.env)


def _close(project: Installed, env: dict[str, str]) -> None:
    """The code gate and the close still take the migration as one commit."""
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(project.root / CODE)}}
    assert hook(project, "guard_write.sh", json.dumps(payload)).returncode == 0
    _ok(gate(project, env, "code", LEAF), "code gate")
    _ok(gate(project, env, "doc", LEAF), "close")
    assert {ORACLE, OWNER, RECORD, ORACLE2, SPEC2, CODE} <= _committed(project)
    assert git(project, "status", "--porcelain") == ""


@pytest.mark.e2e
def test_a_round_of_an_older_toolkit_left_no_copy(tmp_path: Path) -> None:
    """fly-in as it stands: the sealed bytes are gone; the committed ones are the base."""
    flow = Flow(tmp_path)
    flow.rejected_replan()
    shutil.rmtree(flow.root / STORE)
    _ok(flow.round("PLAN_APPROVED", ACCOUNTED), "round 2")
    assert "last committed version" in flow.prompt
    assert flow.counterfactual()[1] == 0
    _ok(flow.project.make("check"), "make check")


@pytest.mark.e2e
def test_an_unaccounted_migrated_change_is_refused(tmp_path: Path) -> None:
    flow = Flow(tmp_path)
    sealed = flow.rejected_replan()
    res = flow.round("PLAN_APPROVED", "- test_ac1_greets: no file named.\n")
    assert flow.counterfactual()[1] == 0
    assert res.returncode != 0, _text(res)
    assert ORACLE in _text(res) and "test_ac1_greets" in _text(res)
    assert flow.seals() == sealed
    assert "CHANGES_REQUESTED" in (flow.root / VERDICT).read_text()  # restored


@pytest.mark.e2e
def test_a_migrated_oracle_changed_after_the_green_run_is_refused(tmp_path: Path) -> None:
    flow = Flow(tmp_path)
    sealed = flow.rejected_replan()
    again = RIGHT.replace("greets by name", "greets")
    res = flow.round("PLAN_APPROVED", ACCOUNTED, migrated=again)
    assert flow.counterfactual()[1] == 0
    assert res.returncode != 0
    assert "no counterfactual or third run was green" in _text(res)
    assert flow.seals() == sealed


@pytest.mark.e2e
def test_a_first_plans_own_oracle_changed_after_the_green_run_is_refused(tmp_path: Path) -> None:
    flow = Flow(tmp_path)
    sealed = flow.seals()
    own = _oracle(LEAF, "Hi")
    _ok(flow.round("CHANGES_REQUESTED", migrated=RIGHT, own=own), "round 1")
    res = flow.round("PLAN_APPROVED", ACCOUNTED, own=own.replace("greets by name", "greets"))
    assert res.returncode != 0
    assert "no counterfactual or third run was green" in _text(res)
    assert flow.seals() == sealed


@pytest.mark.e2e
def test_another_changed_seal_keeps_the_approval_out(tmp_path: Path) -> None:
    flow = Flow(tmp_path)
    sealed = flow.rejected_replan()
    with (flow.root / OTHER).open("a") as fh:
        fh.write("\n\nX = 1\n")
    res = flow.round("PLAN_APPROVED", ACCOUNTED)
    _, rc, log = flow.counterfactual()
    assert rc != 0 and f"{OTHER} {MISMATCH}" in log
    third = THIRD.search(flow.prompt)
    assert third is None or int(third["rc"]) != 0
    assert res.returncode != 0, _text(res)
    assert flow.seals() == sealed


@pytest.mark.e2e
def test_a_red_run_keeps_the_approval_out(tmp_path: Path) -> None:
    flow = Flow(tmp_path)
    sealed = flow.rejected_replan(UNFORMATTED)
    res = flow.round("PLAN_APPROVED", ACCOUNTED)
    assert flow.counterfactual()[1] != 0
    third = THIRD.search(flow.prompt)
    assert third is None or int(third["rc"]) != 0
    assert res.returncode != 0, _text(res)
    assert flow.seals() == sealed


@pytest.mark.e2e
def test_a_first_plan_gate_rejected_after_migrating_gets_its_second_round(tmp_path: Path) -> None:
    """Nothing sealed for 2.1.1 yet and nothing built: both oracles are red by design."""
    flow = Flow(tmp_path)
    sealed = flow.seals()
    own = _oracle(LEAF, "Hi")
    _ok(flow.round("CHANGES_REQUESTED", migrated=RIGHT, own=own), "round 1")
    _ok(flow.round("PLAN_APPROVED", ACCOUNTED), "round 2")
    assert "Re-plan (issue #125)" not in flow.prompt
    assert flow.counterfactual()[1] != 0
    third = THIRD.search(flow.prompt)
    assert third is not None, flow.prompt
    assert set(third["t"].rstrip(".,:;").split(",")) == {ORACLE, ORACLE2}
    assert int(third["rc"]) == 0, Path(third["log"]).read_text()
    assert flow.seals() != sealed
    assert not (flow.root / STORE).exists()
    (flow.root / CODE).write_text(_code("Hi"))
    _ok(flow.project.make("check"), "make check")
