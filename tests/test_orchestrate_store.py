"""The journal of the orchestrator and its only seat."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from _orchestrate_base import Halt
from _orchestrate_store import Entry, Journal, Kind, alone, folder, require_seat, take_seat
from conftest import TOOLKIT
from orchestrate_world import TID, Lab, git, lab, lab_template

__all__ = ["lab", "lab_template"]


def test_the_journal_keeps_the_order_and_the_time(lab: Lab) -> None:
    lab.journal.add(Entry(Kind.DECISION, "1.2.1", "round it", why="simpler"))
    lab.journal.add(Entry(Kind.DOUBT, "1.2.1", "ñ and\na newline"))
    found = Journal(TID).entries()
    assert [entry.text for entry in found] == ["round it", "ñ and\na newline"]
    assert all(entry.at for entry in found)


def test_the_journal_is_outside_the_tree(lab: Lab) -> None:
    before = git(lab.root, "status", "--porcelain")
    lab.journal.add(Entry(Kind.DOUBT, "1.2.1", "x"))
    assert git(lab.root, "status", "--porcelain") == before


@pytest.mark.parametrize(
    "line",
    ["not json", "[]", '{"unit": "1.2.1"}', '{"kind": "nope", "unit": "1"}',
     '{"kind": "doubt", "unit": 3}', '{"kind": "doubt", "unit": "1", "more": "x"}'],
    ids=["text", "list", "no-kind", "other-kind", "number", "other-field"],
)  # fmt: skip
def test_a_broken_journal_stops(lab: Lab, line: str) -> None:
    lab.journal.path.write_text(line + "\n")
    with pytest.raises(Halt, match="has a"):
        lab.journal.entries()


def test_a_closed_tab_is_not_a_tab_any_more(lab: Lab) -> None:
    lab.journal.add(Entry(Kind.LAUNCHED, "1.2.1", pane="w1:p1"))
    lab.journal.add(Entry(Kind.LAUNCHED, "1.2.2", pane="w1:p2"))
    lab.journal.add(Entry(Kind.CLOSED, "1.2.1", pane="w1:p1"))
    assert [entry.pane for entry in lab.journal.tabs()] == ["w1:p2"]


def test_only_the_pane_of_the_seat_may_go_on(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p1")
    with pytest.raises(Halt, match="only the orchestrator"):
        require_seat()
    take_seat()
    require_seat()
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p2")
    with pytest.raises(Halt, match="only the orchestrator"):
        require_seat()


def _seat_of(pid: int, started: str) -> None:
    seat = {"pid": str(pid), "pane": "w9:p9", "started": started}
    (folder() / "seat.json").write_text(json.dumps(seat))


def test_a_second_orchestrator_is_refused_while_the_first_lives(lab: Lab) -> None:
    with subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as other:
        started = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(other.pid)], capture_output=True, text=True
        ).stdout
        _seat_of(other.pid, " ".join(started.split()))
        with pytest.raises(Halt, match="already has an orchestrator, in the pane w9:p9"):
            take_seat()
        other.communicate(b"\n")
    take_seat()


def test_a_pid_used_again_does_not_hold_the_seat(lab: Lab) -> None:
    _seat_of(os.getppid(), "Mon Jan 1 00:00:00 2001")
    take_seat()


def test_the_pane_alone_does_not_make_the_orchestrator(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another process that says it is in the pane of the seat."""
    monkeypatch.setenv("HERDR_PANE_ID", "w9:p9")
    with subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as other:
        started = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(other.pid)], capture_output=True, text=True
        ).stdout
        _seat_of(other.pid, " ".join(started.split()))
        with pytest.raises(Halt, match="only the orchestrator"):
            require_seat()
        other.communicate(b"\n")


def test_what_the_orchestrator_runs_has_its_seat(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p1")
    take_seat()
    program = "import _orchestrate_store as store; store.require_seat()"
    res = subprocess.run(
        ["sh", "-c", f"{sys.executable} -c '{program}'; exit $?"],
        env={**os.environ, "PYTHONPATH": str(TOOLKIT / "lib")}, capture_output=True, text=True,
    )  # fmt: skip
    assert res.returncode == 0, res.stderr


def test_one_at_a_time(lab: Lab) -> None:
    with alone("launch"), pytest.raises(Halt, match="another launch"), alone("launch"):
        pass
    with alone("launch"):
        pass
