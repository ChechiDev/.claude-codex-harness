"""What comes next for a task: only git, the plan and the journal say it."""

from __future__ import annotations

import subprocess

import _harness
import pytest
from _orchestrate_base import Halt
from _orchestrate_plan import Stage, is_approved, is_over, next_step, require_unit
from _orchestrate_store import Entry, Kind
from orchestrate_world import BRANCH, TID, Lab, git, lab, lab_template

__all__ = ["lab", "lab_template"]


def _next(lab: Lab, tid: str = TID) -> tuple[Stage, str]:
    from_plan = next_step(tid, lab.journal)
    return from_plan.stage, from_plan.unit


def _approve(lab: Lab) -> None:
    lab.journal.add(Entry(Kind.APPROVED, TID, sha=lab.head()))


def test_the_subtasks_go_in_the_order_of_their_dependencies(lab: Lab) -> None:
    lab.plan.sub("1.2.1", depends="1.2.2").sub("1.2.2").sync()
    assert _next(lab) == (Stage.SUBTASK, "1.2.2")
    lab.close("1.2.2")
    assert _next(lab) == (Stage.SUBTASK, "1.2.1")


def test_a_subtask_half_way_goes_on(lab: Lab) -> None:
    lab.close("1.2.1")
    lab.status("1.2.2", "in_progress")
    assert _next(lab) == (Stage.SUBTASK, "1.2.2")


def test_done_without_its_close_commit_is_not_over(lab: Lab) -> None:
    lab.status("1.2.1", "done")
    assert _next(lab) == (Stage.SUBTASK, "1.2.1")
    assert not is_over(Stage.SUBTASK, "1.2.1", TID)
    lab.save("feat(x): work [1.2.1]")
    assert is_over(Stage.SUBTASK, "1.2.1", TID)


def test_a_task_without_subtasks_is_kicked_off(lab: Lab) -> None:
    lab.plan.verdict("task_close_1.2.md", "TASK_CLOSE_APPROVED")
    assert _next(lab, "1.3") == (Stage.KICKOFF, "1.3")


def test_a_kickoff_is_over_with_its_approval(lab: Lab) -> None:
    assert is_over(Stage.KICKOFF, TID, TID)
    lab.plan.verdict("task_review_1.2.md", "CHANGES_REQUESTED")
    assert _next(lab) == (Stage.KICKOFF, TID)
    assert not is_over(Stage.KICKOFF, TID, TID)


def test_a_task_waits_for_the_one_before(lab: Lab) -> None:
    step = next_step("1.3", lab.journal)
    assert step.stage is Stage.BLOCKED
    assert "1.2" in step.text


def test_a_finished_task_waits_for_the_user(lab: Lab) -> None:
    lab.finish_subtasks()
    assert _next(lab) == (Stage.READY, TID)
    _approve(lab)
    assert _next(lab) == (Stage.FINISH, TID)


def test_the_ok_is_of_what_the_user_saw(lab: Lab) -> None:
    lab.finish_subtasks()
    _approve(lab)
    (lab.root / "late.py").write_text("x = 1\n")
    lab.save("late change")
    assert not is_approved(TID, lab.journal)
    assert _next(lab) == (Stage.READY, TID)


def test_the_commit_of_the_task_close_keeps_the_ok(lab: Lab) -> None:
    lab.finish_subtasks()
    _approve(lab)
    lab.judge()
    lab.save("chore: close")
    assert is_approved(TID, lab.journal)


def test_the_gaps_of_the_task_close_are_planned_and_then_the_user_is_asked_again(lab: Lab) -> None:
    lab.finish_subtasks()
    _approve(lab)
    lab.journal.add(Entry(Kind.GAPS, TID, sha=lab.head()))
    assert _next(lab) == (Stage.GAPS, TID)
    assert not is_over(Stage.GAPS, TID, TID)
    lab.plan.sub("1.2.3").sync()
    assert _next(lab) == (Stage.GAPS, TID)  # written, and its gate has not sealed it
    assert not is_over(Stage.GAPS, TID, TID)
    lab.seal_task()
    assert is_over(Stage.GAPS, TID, TID)
    assert _next(lab) == (Stage.SUBTASK, "1.2.3")
    lab.close("1.2.3")
    assert _next(lab) == (Stage.READY, TID)


def test_a_merged_task_is_done(lab: Lab) -> None:
    lab.finish_subtasks()
    lab.judge()
    lab.save("chore: close")
    git(lab.root, "push", "-q", "origin", f"{BRANCH}:main")
    git(lab.root, "fetch", "-q")
    assert _next(lab) == (Stage.DONE, TID)


def test_a_cap_waits_for_the_human(lab: Lab) -> None:
    lab.status("1.2.1", "in_progress")
    history = lab.root / "progress/review_history/1.2.1.md"
    history.parent.mkdir(exist_ok=True)
    history.write_text(
        "".join(f"## Round {n}: plan gate, CHANGES_REQUESTED (x)\n\nno\n\n" for n in (1, 2, 3))
    )
    step = next_step(TID, lab.journal)
    assert step.stage is Stage.BLOCKED
    assert "needs human" in step.text


def test_the_trouble_of_another_task_is_not_ours(lab: Lab) -> None:
    lab.plan.sub("1.1.1", "done").sync()
    runs = lab.root / ".git/harness-gate-runs"
    runs.mkdir(exist_ok=True)
    (runs / "attempts_close_1.1.1.json").write_text("broken")
    assert _next(lab) == (Stage.SUBTASK, "1.2.1")


def test_a_stale_index_is_not_read(lab: Lab) -> None:
    lab.plan.sub("1.2.1", "in_progress")
    spec = next(lab.root.glob("docs/plan/phase-01-*/1.2.1-*.md"))
    spec.write_text(spec.read_text().replace("status: pending", "status: in_progress"))
    step = next_step(TID, lab.journal)
    assert (step.stage, "make plan" in step.text) == (Stage.BLOCKED, True)


def test_a_gate_at_work_is_not_disturbed(lab: Lab) -> None:
    runs = lab.root / ".git/harness-gate-runs"
    runs.mkdir(exist_ok=True)
    script = ["bash", "-c", "read -r _", "review_with_codex.sh"]
    with subprocess.Popen(script, stdin=subprocess.PIPE) as gate:
        (runs / f"run_{gate.pid}").touch()
        assert _next(lab)[0] is Stage.RUNNING
        gate.communicate(b"\n")


def test_a_unit_can_be_chosen_only_when_it_can_start(lab: Lab) -> None:
    require_unit(TID, "1.2.1")
    with pytest.raises(Halt, match="waits for 1.2.1"):
        require_unit(TID, "1.2.2")
    with pytest.raises(Halt, match="not a subtask of 1.2"):
        require_unit(TID, "1.1.1")
    lab.close("1.2.1")
    with pytest.raises(Halt, match="is closed"):
        require_unit(TID, "1.2.1")


def test_something_that_is_no_task_is_refused(lab: Lab) -> None:
    for wrong in ("9.9", "1.2.1", "ISS-1", "../x"):
        with pytest.raises(Halt, match="is not a task"):
            next_step(wrong, lab.journal)


@pytest.mark.parametrize("kind", ["empty", "reverted", "same-files", "bad-close"])
def test_no_other_commit_hides_behind_the_ok(lab: Lab, kind: str) -> None:
    lab.finish_subtasks()
    _approve(lab)
    if kind == "empty":
        git(lab.root, "commit", "-q", "--allow-empty", "-m", "nothing")
    elif kind == "reverted":
        (lab.root / "late.py").write_text("x = 1\n")
        lab.save("late")
        git(lab.root, "revert", "--no-edit", "HEAD")
    elif kind == "bad-close":
        lab.judge("CHANGES_REQUESTED")
        lab.save("chore: close")
    else:
        lab.judge()
        lab.save("chore: close")
        lab.judge()
        lab.save("chore: close again")
    assert not is_approved(TID, lab.journal)


def test_an_approval_without_its_seal_is_no_kickoff(lab: Lab) -> None:
    (lab.root / "progress/plan_task_1.2.sha256").unlink()
    assert _next(lab) == (Stage.KICKOFF, TID)
    assert not is_over(Stage.KICKOFF, TID, TID)


@pytest.mark.parametrize("flow", ["legacy", "unsealed"])
def test_a_task_from_before_the_seals_needs_none(
    lab: Lab, monkeypatch: pytest.MonkeyPatch, flow: str
) -> None:
    (lab.root / "progress/plan_task_1.2.sha256").unlink()
    monkeypatch.setattr(_harness, "phase_flow", lambda pid: flow)
    assert _next(lab) == (Stage.SUBTASK, "1.2.1")
