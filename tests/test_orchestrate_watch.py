"""Waiting for a session: what ends the wait, and what does not."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from _orchestrate_base import Halt
from _orchestrate_herdr import HerdrError, State
from _orchestrate_store import Entry, Kind
from _orchestrate_watch import Event, Happened, wait
from orchestrate_world import TID, Lab, lab, lab_template

__all__ = ["lab", "lab_template"]

PANE = "w1:p1"
QUOTA = "You've hit your usage limit, or try again at 5:30 PM."


@pytest.fixture
def session(lab: Lab) -> Lab:
    """A session of 1.2.1 at work."""
    lab.panes.states[PANE] = State.WORKING
    lab.journal.add(Entry(Kind.LAUNCHED, "1.2.1", "subtask", pane=PANE))
    return lab


def _wait(lab: Lab) -> Happened:
    return wait(TID, lab.journal, lab.panes, lab.clock)


def _note(lab: Lab, kind: Kind, text: str) -> None:
    lab.journal.add(Entry(kind, "1.2.1", text))


@contextmanager
def _gate(lab: Lab) -> Iterator[None]:
    runs = lab.root / ".git/harness-gate-runs"
    runs.mkdir(exist_ok=True)
    script = ["bash", "-c", "read -r _", "review_with_codex.sh"]
    with subprocess.Popen(script, stdin=subprocess.PIPE) as gate:
        (runs / f"run_{gate.pid}").touch()
        yield
        gate.communicate(b"\n")


def test_the_close_commit_ends_it(session: Lab) -> None:
    def over() -> None:
        session.close("1.2.1")
        session.panes.states[PANE] = State.DONE

    session.clock.events = [lambda: None, over]
    assert _wait(session).event is Event.OVER


def test_a_session_that_still_works_after_its_commit_is_waited_for(session: Lab) -> None:
    session.close("1.2.1")
    session.clock.events = [lambda: None, lambda: session.panes.states.update({PANE: State.IDLE})]
    assert _wait(session).event is Event.OVER
    assert len(session.clock.slept) >= 2


def test_a_quiet_session_ends_it_only_the_second_time(session: Lab) -> None:
    session.panes.states[PANE] = State.IDLE
    session.panes.screens[PANE] = "what now?"
    found = _wait(session)
    assert (found.event, "what now?" in found.text) == (Event.IDLE, True)
    assert len(session.clock.slept) == 1


def test_a_gate_at_work_is_no_quiet_session(session: Lab) -> None:
    session.panes.states[PANE] = State.IDLE
    with _gate(session):
        session.clock.events = [lambda: None] * 5 + [
            lambda: session.panes.states.update({PANE: State.BLOCKED})
        ]
        assert _wait(session).event is Event.DIALOG
    assert len(session.clock.slept) == 6


def test_a_dialog_is_told_and_not_touched(session: Lab) -> None:
    session.panes.states[PANE] = State.BLOCKED
    session.panes.screens[PANE] = "Do you want to proceed?"
    found = _wait(session)
    assert (found.event, "proceed" in found.text) == (Event.DIALOG, True)
    assert session.panes.did == []


@pytest.mark.parametrize("state", [State.GONE, State.NO_AGENT])
def test_a_session_that_went_away(session: Lab, state: State) -> None:
    session.panes.states[PANE] = state
    assert _wait(session).event is Event.GONE


def test_a_question_waits_for_its_answer(session: Lab) -> None:
    _note(session, Kind.QUESTION, "drop the table?")
    session.panes.states[PANE] = State.IDLE
    found = _wait(session)
    assert (found.event, found.text) == (Event.QUESTION, "drop the table?")
    _note(session, Kind.ANSWER, "no")
    session.panes.states[PANE] = State.BLOCKED
    assert _wait(session).event is Event.DIALOG


def test_a_quota_with_its_hour_is_waited_for_and_the_session_goes_on(session: Lab) -> None:
    session.panes.states[PANE] = State.IDLE
    _note(session, Kind.QUOTA, QUOTA)

    def over() -> None:
        session.close("1.2.1")

    session.clock.events = [over]
    assert _wait(session).event is Event.OVER
    sent = session.panes.asked("prompt")
    assert len(sent) == 1 and "_resume.py" in sent[0][2]
    assert 5.5 * 3600 <= sum(session.clock.slept) <= 5.7 * 3600
    assert session.journal.last(Kind.RESUMED)


def test_the_quota_of_claude_is_read_from_its_screen(session: Lab) -> None:
    session.panes.states[PANE] = State.IDLE
    session.panes.screens[PANE] = "You've hit your session limit · resets 3pm"
    session.clock.events = [lambda: None, lambda: session.close("1.2.1")]
    assert _wait(session).event is Event.OVER
    assert len(session.panes.asked("prompt")) == 1


def test_an_old_quota_message_is_not_waited_for_again(session: Lab) -> None:
    session.panes.states[PANE] = State.IDLE
    session.panes.screens[PANE] = QUOTA
    session.journal.add(Entry(Kind.RESUMED, "1.2.1", QUOTA))
    assert _wait(session).event is Event.IDLE
    assert not session.panes.asked("prompt")


def test_a_quota_without_its_hour_is_the_users(session: Lab) -> None:
    session.panes.states[PANE] = State.IDLE
    _note(session, Kind.QUOTA, "You've hit your usage limit.")
    assert _wait(session).event is Event.QUOTA
    assert not session.panes.asked("prompt")


def test_a_herdr_that_fails_now_and_then_is_asked_again(session: Lab) -> None:
    real, failures = session.panes.state, [1, 1]

    def state(pane: str) -> State:
        if failures:
            failures.pop()
            raise HerdrError("agent get", "timeout")
        return real(pane)

    session.panes.state = state  # type: ignore[method-assign]
    session.panes.states[PANE] = State.BLOCKED
    assert _wait(session).event is Event.DIALOG


def test_a_herdr_that_never_answers_stops(session: Lab) -> None:
    def state(pane: str) -> State:
        raise HerdrError("agent get", "timeout")

    session.panes.state = state  # type: ignore[method-assign]
    with pytest.raises(Halt, match="timeout"):
        _wait(session)


def test_there_is_nothing_to_wait_for(lab: Lab) -> None:
    with pytest.raises(Halt, match="no session"):
        _wait(lab)


def test_a_session_that_works_for_hours_is_told(session: Lab) -> None:
    session.panes.screens[PANE] = "still at it"
    found = _wait(session)
    assert (found.event, "still at it" in found.text) == (Event.SLOW, True)
    assert 3 * 3600 <= sum(session.clock.slept) <= 6 * 3600
    assert session.panes.did == []


def test_the_quota_of_a_session_that_was_replaced_wakes_nobody(session: Lab) -> None:
    session.panes.states[PANE] = State.IDLE
    session.panes.screens[PANE] = QUOTA
    session.panes.words[PANE] = ["claude", "--resume"]
    assert _wait(session).event is Event.GONE
    assert not session.panes.asked("prompt")
