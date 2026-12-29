"""One clean session per unit: what it is told, and that it really started."""

from __future__ import annotations

import pytest
from _orchestrate_base import Halt
from _orchestrate_herdr import State
from _orchestrate_launch import close_tabs, launch, prompt
from _orchestrate_plan import Stage, Step
from _orchestrate_store import Entry, Kind
from orchestrate_world import TID, Lab, lab, lab_template

__all__ = ["lab", "lab_template"]

UNIT = Step(Stage.SUBTASK, "1.2.1", "start")


def _launch(lab: Lab, step: Step = UNIT) -> Entry:
    return launch(TID, step, lab.journal, lab.panes, lab.clock)


def test_a_session_starts_with_the_model_of_the_project(lab: Lab) -> None:
    (lab.root / "harness.toml").write_text('[sessions]\nmodel = "opus"\neffort = "high"\n')
    entry = _launch(lab)
    command = lab.panes.asked("run")[0][2]
    assert command.startswith(f"cd {lab.root} && claude --model opus --effort high ")
    assert "--permission-mode auto" in command
    assert (entry.unit, entry.text, entry.pane) == ("1.2.1", "subtask", "w1:p1")
    assert [tab.pane for tab in lab.journal.tabs()] == ["w1:p1"]


@pytest.mark.parametrize("stage", [Stage.KICKOFF, Stage.SUBTASK, Stage.GAPS])
def test_what_every_session_is_told(stage: Stage) -> None:
    unit = "1.2.1" if stage is Stage.SUBTASK else TID
    text = prompt(Step(stage, unit, ""))
    note = f"python3 harness/_orchestrate.py note {unit}"
    for said in (f"{note} decision", f"{note} doubt", f"{note} question", f"{note} quota"):
        assert said in text
    for rule in ("unattended", "irreversible", "never a question dialog", "do not push, merge"):
        assert rule in text.lower()
    assert "\n" not in text  # one command line


def test_a_session_that_runs_something_else_did_not_start(lab: Lab) -> None:
    lab.panes.args = ["claude", "--model", "haiku", "--effort", "medium"]
    with pytest.raises(Halt, match="did not start with sonnet/medium"):
        _launch(lab)


def test_a_session_that_never_appears_did_not_start(lab: Lab) -> None:
    lab.panes.on_run = State.NO_AGENT
    lab.panes.screens["w1:p1"] = "claude: command not found"
    with pytest.raises(Halt, match="command not found"):
        _launch(lab)
    assert sum(lab.clock.slept) <= 120


def test_a_dialog_at_the_start_is_the_users(lab: Lab) -> None:
    lab.panes.on_run = State.BLOCKED
    with pytest.raises(Halt, match="dialog"):
        _launch(lab)
    assert not lab.panes.asked("prompt")


def test_nobody_else_may_work_in_the_tree(lab: Lab) -> None:
    lab.panes.others = ["w1:p7"]
    with pytest.raises(Halt, match="w1:p7"):
        _launch(lab)
    assert not lab.panes.asked("open")


def test_a_unit_never_has_two_sessions(lab: Lab) -> None:
    _launch(lab)
    with pytest.raises(Halt, match="already has a session, in the pane w1:p1"):
        _launch(lab)
    assert len(lab.panes.asked("open")) == 1


def test_the_tab_of_a_closed_unit_goes_before_the_next(lab: Lab) -> None:
    _launch(lab)
    lab.close("1.2.1")
    lab.panes.states["w1:p1"] = State.DONE
    _launch(lab, Step(Stage.SUBTASK, "1.2.2", ""))
    assert lab.panes.asked("close") == [("close", "w1:p1")]
    assert [tab.unit for tab in lab.journal.tabs()] == ["1.2.2"]


def test_a_session_still_at_work_keeps_its_tab(lab: Lab) -> None:
    _launch(lab)
    lab.close("1.2.1")
    with pytest.raises(Halt, match="w1:p1"):
        _launch(lab, Step(Stage.SUBTASK, "1.2.2", ""))
    assert not lab.panes.asked("close")


def test_a_pane_that_is_gone_is_launched_again(lab: Lab) -> None:
    _launch(lab)
    del lab.panes.states["w1:p1"]
    assert _launch(lab).pane


def test_only_our_tabs_are_closed_at_the_end(lab: Lab) -> None:
    _launch(lab)
    lab.panes.states["w9:p9"] = State.IDLE
    lab.panes.states["w1:p1"] = State.IDLE
    close_tabs(lab.journal, lab.panes)
    assert lab.panes.asked("close") == [("close", "w1:p1")]
    assert lab.journal.last(Kind.CLOSED)


def test_a_pane_the_user_took_is_left_to_them(lab: Lab) -> None:
    _launch(lab)
    lab.panes.states["w1:p1"] = State.IDLE
    lab.panes.words["w1:p1"] = ["claude", "--resume"]
    assert _launch(lab).pane == "w1:p2"
    assert not lab.panes.asked("close")


def test_a_pane_with_a_command_of_the_user_is_not_closed(lab: Lab) -> None:
    _launch(lab)
    lab.panes.states["w1:p1"] = State.NO_AGENT
    assert _launch(lab).pane == "w1:p2"
    assert not lab.panes.asked("close")
    lab.panes.states["w1:p2"] = State.NO_AGENT
    lab.panes.shells = {"w1:p2"}
    _launch(lab)
    assert lab.panes.asked("close") == [("close", "w1:p2")]


def test_a_tab_nobody_can_read_is_not_closed(lab: Lab) -> None:
    _launch(lab)
    lab.close("1.2.1")
    lab.panes.states["w1:p1"] = State.UNKNOWN
    with pytest.raises(Halt, match="w1:p1"):
        _launch(lab, Step(Stage.SUBTASK, "1.2.2", ""))
    assert not lab.panes.asked("close")
