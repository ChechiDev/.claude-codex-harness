"""The commands of the orchestrator, as its agent and the sessions run them."""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

import _orchestrate as cli
import pytest
from _orchestrate_herdr import Herdr, State
from _orchestrate_store import Entry, Kind, alone, take_seat
from conftest import AGENT_ENV, TOOLKIT, Project, bash_payload, human_env
from orchestrate_world import TID, Lab, git, lab, lab_template

__all__ = ["lab", "lab_template"]

PANE = "w1:p1"
WRONG = [(), ("nope",), ("next",), ("wait", TID, "x"), ("note", "1.2.1", "approved", "x")]


@pytest.fixture
def seated(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> Lab:
    """We are the orchestrator session, with the panes of the lab."""
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p0")
    monkeypatch.setattr(Herdr, "connect", classmethod(lambda cls: lab.panes))
    monkeypatch.setattr(cli, "SystemClock", lambda: lab.clock)
    take_seat()
    return lab


Out = pytest.CaptureFixture[str]


def _run(capsys: Out, *args: str) -> tuple[int, str]:
    capsys.readouterr()
    rc = cli.main(list(args))
    out, err = capsys.readouterr()
    return rc, out + err


def test_next_says_the_step_and_the_live_session(seated: Lab, capsys: Out) -> None:
    rc, out = _run(capsys, "next", TID)
    assert (rc, "subtask 1.2.1" in out, "launch" in out) == (0, True, True)
    seated.panes.states[PANE] = State.WORKING
    seated.journal.add(Entry(Kind.LAUNCHED, "1.2.1", "subtask", pane=PANE))
    assert f"1.2.1 has a session in the pane {PANE} (working)" in _run(capsys, "next", TID)[1]


def test_launch_and_wait(seated: Lab, capsys: Out) -> None:
    rc, out = _run(capsys, "launch", TID)
    assert (rc, PANE in out) == (0, True)
    seated.panes.states[PANE] = State.BLOCKED
    seated.panes.screens[PANE] = "Allow this?"
    rc, out = _run(capsys, "wait", TID)
    assert (rc, "EVENT dialog 1.2.1" in out, "Allow this?" in out) == (0, True, True)


def test_a_chosen_subtask_has_to_be_able_to_start(seated: Lab, capsys: Out) -> None:
    rc, out = _run(capsys, "launch", TID, "1.2.2")
    assert (rc, "waits for 1.2.1" in out) == (1, True)
    assert not seated.panes.asked("open")


def test_nothing_is_launched_when_it_is_the_users_turn(seated: Lab, capsys: Out) -> None:
    seated.finish_subtasks()
    rc, out = _run(capsys, "launch", TID)
    assert (rc, "OK" in out) == (1, True)


@pytest.mark.parametrize(
    "args",
    [("launch", TID), ("wait", TID), ("answer", TID, "yes"), ("approve", TID, "x"),
     ("finish", TID), ("pair", "1.3")],
    ids=lambda args: args[0],
)  # fmt: skip
def test_another_session_does_not_orchestrate(
    seated: Lab, capsys: Out, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...]
) -> None:
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p5")
    rc, out = _run(capsys, *args)
    assert (rc, "only the orchestrator" in out) == (1, True)
    assert seated.panes.did == []


def test_a_session_writes_its_notes(
    seated: Lab, capsys: Out, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p5")
    assert _run(capsys, "note", "1.2.1", "decision", "round", "--why", "simpler")[0] == 0
    entry = seated.journal.last(Kind.DECISION)
    assert entry is not None
    assert (entry.unit, entry.text, entry.why) == ("1.2.1", "round", "simpler")


@pytest.mark.parametrize(
    ("args", "said"),
    [(("1.2.1", "decision", "round"), "--why"), (("9.9.9", "doubt", "x"), "not a task"),
     (("1.2.1", "doubt", " "), "empty")],
    ids=["no-reason", "no-unit", "empty"],
)  # fmt: skip
def test_a_note_that_says_nothing_is_refused(
    seated: Lab, capsys: Out, args: tuple[str, ...], said: str
) -> None:
    rc, out = _run(capsys, "note", *args)
    assert rc != 0 and said in out
    assert seated.journal.entries() == []


def test_an_answer_goes_to_the_session_and_to_the_journal(seated: Lab, capsys: Out) -> None:
    _run(capsys, "launch", TID)
    seated.panes.states[PANE] = State.IDLE
    assert _run(capsys, "answer", TID, "take B", "--why", "it asked")[0] == 0
    assert seated.panes.asked("prompt") == [("prompt", PANE, "take B")]
    answer = seated.journal.last(Kind.ANSWER)
    assert answer is not None and answer.why == "it asked"


@pytest.mark.parametrize("state", [State.BLOCKED, State.NO_AGENT, State.GONE])
def test_a_dialog_or_a_shell_gets_no_answer(seated: Lab, capsys: Out, state: State) -> None:
    _run(capsys, "launch", TID)
    seated.panes.states[PANE] = state
    rc, out = _run(capsys, "answer", TID, "yes", "--why", "x")
    assert (rc, str(state) in out) == (1, True)
    assert not seated.panes.asked("prompt")
    assert seated.journal.last(Kind.ANSWER) is None


def test_the_summary_has_what_the_user_needs(seated: Lab, capsys: Out) -> None:
    seated.finish_subtasks()
    notes = {Kind.DECISION: "round it", Kind.DOUBT: "slow test", Kind.TRY: "make x"}
    for kind, text in notes.items():
        seated.journal.add(Entry(kind, "1.2.1", text, why="because"))
    (seated.root / "loose.txt").write_text("x")
    rc, out = _run(capsys, "summary", TID)
    assert rc == 0
    for said in ("[1.2.1]", "[1.2.2]", "round it", "because", "slow test", "make x", "loose.txt"):
        assert said in out
    assert f"approve {TID} {seated.head()[:12]}" in out


def test_the_ok_is_for_the_print_that_was_shown(seated: Lab, capsys: Out) -> None:
    assert _run(capsys, "approve", TID, seated.head()[:12])[0] == 1  # nothing is finished
    seated.finish_subtasks()
    shown = seated.head()[:12]
    assert _run(capsys, "approve", TID, "0" * 12)[0] == 1
    assert _run(capsys, "approve", TID, shown)[0] == 0
    assert "finish" in _run(capsys, "next", TID)[1]


def test_a_command_works_in_the_worktree_of_its_task(
    seated: Lab, capsys: Out, tmp_path: Path
) -> None:
    git(seated.root, "stash", "-q", "-u")
    branch = git(seated.root, "branch", "--show-current")
    git(seated.root, "switch", "-q", "main")
    second = tmp_path / "app-1.2"
    git(seated.root, "worktree", "add", "-q", str(second), branch)
    git(second, "stash", "pop", "-q")
    _run(capsys, "launch", TID)
    assert seated.panes.asked("open")[0][2] == str(second)


@pytest.mark.parametrize("args", WRONG)
def test_a_wrong_command_says_how(seated: Lab, capsys: Out, args: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit) as stop:
        _run(capsys, *args)
    assert stop.value.code == 2


# ── opening it ───────────────────────────────────────────────────────────────


@pytest.fixture
def opened(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """What `open` turns into, in a terminal of the user inside herdr."""
    ran: list[list[str]] = []
    for name in AGENT_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p0")
    monkeypatch.setattr(Herdr, "connect", classmethod(lambda cls: lab.panes))
    monkeypatch.setattr(os, "execvpe", lambda name, words, env: ran.append([name, *words]))
    return ran


def test_open_becomes_the_agent(opened: list[list[str]], capsys: Out) -> None:
    _run(capsys, "open")
    words = shlex.join(opened[0])
    assert words.startswith("claude claude --agent orchestrator --model sonnet --effort medium ")
    assert "dangerously" not in words and "bypass" not in words


@pytest.mark.parametrize("var", AGENT_ENV)
def test_an_agent_does_not_open_an_orchestrator(
    opened: list[list[str]], capsys: Out, monkeypatch: pytest.MonkeyPatch, var: str
) -> None:
    monkeypatch.setenv(var, "1")
    rc, out = _run(capsys, "open")
    assert (rc, opened, "terminal" in out) == (1, [], True)


def test_without_herdr_make_orchestrate_does_nothing(lab: Lab, tmp_path: Path) -> None:
    (lab.root / "harness").symlink_to(TOOLKIT / "lib")
    (lab.root / "Makefile").write_text("include harness/harness.mk\n")
    hidden = ("HERDR_", "CLAUDE")
    env = {name: value for name, value in human_env().items() if not name.startswith(hidden)}
    res = subprocess.run(
        ["make", "orchestrate"], cwd=lab.root, env=env, capture_output=True, text=True, check=False
    )
    assert res.returncode != 0
    said = [line for line in (res.stdout + res.stderr).splitlines() if "[FAIL]" in line]
    assert len(said) == 1 and "not a pane of herdr" in said[0]
    assert not (lab.root / ".git/harness-orchestrator").exists()


# ── the guard stays as it was ────────────────────────────────────────────────


def test_the_guard_still_blocks_herdr_and_lets_the_launcher_through(project: Project) -> None:
    for command in ("herdr pane list", 'herdr agent prompt w1:p1 "yes"', "claude -p x"):
        res = project.run("guard_bash.sh", bash_payload(command))
        assert res.returncode == 2 and "in another terminal" in res.stderr, command
    for verb in ("next 1.2", "launch 1.2", "wait 1.2", "finish 1.2"):
        res = project.run("guard_bash.sh", bash_payload(f"python3 harness/_orchestrate.py {verb}"))
        assert res.returncode == 0, res.stderr


# ── what a new window is told ────────────────────────────────────────────────


@pytest.mark.parametrize("state", [State.WORKING, State.IDLE, State.BLOCKED])
def test_next_waits_for_a_session_that_is_there(seated: Lab, capsys: Out, state: State) -> None:
    _run(capsys, "launch", TID)
    seated.panes.states[PANE] = state
    out = _run(capsys, "next", TID)[1]
    assert f"wait {TID}" in out and f"launch {TID}" not in out


def test_next_goes_on_when_that_session_is_over(seated: Lab, capsys: Out) -> None:
    _run(capsys, "launch", TID)
    seated.close("1.2.1")
    seated.panes.states[PANE] = State.DONE
    assert f"launch {TID}" in _run(capsys, "next", TID)[1]


def test_next_asks_for_the_cleaning_that_a_crash_left(seated: Lab, capsys: Out) -> None:
    seated.finish_subtasks()
    seated.journal.add(Entry(Kind.APPROVED, TID, sha=seated.head()))
    seated.judge()
    seated.save("chore: close")
    git(seated.root, "push", "-q", "origin", "HEAD:main")
    assert f"finish {TID}" in _run(capsys, "next", TID)[1]
    assert _run(capsys, "finish", TID)[0] == 0
    assert git(seated.root, "branch", "--show-current") == "main"
    assert "then:" not in _run(capsys, "next", TID)[1]


def test_two_launches_do_not_run_at_once(seated: Lab, capsys: Out) -> None:
    with alone("launch"):
        rc, out = _run(capsys, "launch", TID)
    assert (rc, "another launch" in out) == (1, True)
    assert seated.panes.did == []


def test_a_session_that_is_not_ours_gets_no_answer(seated: Lab, capsys: Out) -> None:
    _run(capsys, "launch", TID)
    seated.panes.states[PANE] = State.IDLE
    seated.panes.words[PANE] = ["claude", "--resume"]
    rc, out = _run(capsys, "answer", TID, "yes", "--why", "x")
    assert (rc, "another session" in out) == (1, True)
    assert not seated.panes.asked("prompt")


def test_the_print_is_of_what_the_summary_read(
    seated: Lab, capsys: Out, monkeypatch: pytest.MonkeyPatch
) -> None:
    seated.finish_subtasks()
    normal = cli._show

    def show(title: str, entries: list[Entry]) -> None:
        git(seated.root, "commit", "-q", "--allow-empty", "-m", f"late {title}")
        normal(title, entries)

    monkeypatch.setattr(cli, "_show", show)
    rc, out = _run(capsys, "summary", TID)
    assert (rc, "changed while" in out, "approve" in out) == (1, True, False)
