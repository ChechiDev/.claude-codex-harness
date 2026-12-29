"""The herdr adapter, against a program that answers what the real herdr 0.9.5 does."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from _orchestrate_base import Halt
from _orchestrate_herdr import Herdr, State

FAKE = """#!/usr/bin/env python3
import json, sys
from pathlib import Path
here = Path(__file__).parent
args = sys.argv[1:]
with (here / "calls").open("a") as log:
    log.write(json.dumps(args) + "\\n")
answers = json.loads((here / "answers.json").read_text())
answer = answers.get(" ".join(args[:2]), {"result": {}})
if "error" in answer:
    print(json.dumps(answer), file=sys.stderr)
    sys.exit(1)
print(answer if isinstance(answer, str) else json.dumps(answer))
"""


def _error(code: str) -> dict[str, object]:
    return {"error": {"code": code, "message": code}}


@pytest.fixture
def answers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    program = tmp_path / "herdr"
    program.write_text(FAKE)
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p1")
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    path = tmp_path / "answers.json"
    path.write_text("{}")
    return path


def _calls(answers: Path) -> list[list[str]]:
    log = answers.with_name("calls")
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_outside_herdr_nothing_is_done(answers: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HERDR_ENV")
    with pytest.raises(Halt, match="herdr"):
        Herdr.connect()
    assert _calls(answers) == []


def test_without_the_program_nothing_is_done(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p1")
    monkeypatch.setenv("PATH", "/nowhere")
    with pytest.raises(Halt, match="herdr"):
        Herdr.connect()


def test_a_server_that_does_not_answer_stops(answers: Path) -> None:
    answers.write_text(json.dumps({"pane get": _error("connection_failed")}))
    with pytest.raises(Halt, match="connection_failed"):
        Herdr.connect()


def test_a_tab_opens_in_our_workspace_without_the_focus(answers: Path, tmp_path: Path) -> None:
    answers.write_text(json.dumps({"tab create": {"result": {"root_pane": {"pane_id": "w1:p9"}}}}))
    assert Herdr.connect().open_tab("1.2.1", tmp_path) == "w1:p9"
    asked = ["tab", "create", "--cwd", str(tmp_path), "--label", "1.2.1", "--no-focus"]
    assert _calls(answers)[-1] == [*asked, "--workspace", "w1"]


@pytest.mark.parametrize("status", ["idle", "working", "blocked", "done", "unknown"])
def test_the_state_of_an_agent(answers: Path, status: str) -> None:
    agent = {"agent": "claude", "agent_status": status}
    answers.write_text(json.dumps({"agent get": {"result": {"agent": agent}}}))
    assert Herdr.connect().state("w1:p9") == State(status)


def test_a_pane_without_agent_and_no_pane_are_told_apart(answers: Path) -> None:
    herdr = Herdr.connect()
    said = {"agent get": _error("agent_not_found")}
    answers.write_text(json.dumps(said))
    assert herdr.state("w1:p9") is State.NO_AGENT
    answers.write_text(json.dumps({**said, "pane get": _error("pane_not_found")}))
    assert herdr.state("w1:p9") is State.GONE


def test_a_failure_of_herdr_is_no_state(answers: Path) -> None:
    herdr = Herdr.connect()
    answers.write_text(json.dumps({"agent get": _error("timeout")}))
    with pytest.raises(Halt, match="timeout"):
        herdr.state("w1:p9")


def test_who_else_works_in_a_directory(answers: Path, tmp_path: Path) -> None:
    agents = [
        {"pane_id": "w1:p1", "cwd": str(tmp_path)},  # ourselves
        {"pane_id": "w1:p2", "cwd": str(tmp_path / "src")},
        {"pane_id": "w1:p3", "cwd": "/elsewhere"},
        {"pane_id": "w1:p4", "cwd": "/elsewhere", "foreground_cwd": str(tmp_path)},
        {"pane_id": "w1:p5", "cwd": f"{tmp_path}-1.5"},
    ]
    answers.write_text(json.dumps({"agent list": {"result": {"agents": agents}}}))
    assert Herdr.connect().busy(tmp_path) == ["w1:p2", "w1:p4"]


def test_a_dialog_is_never_answered(answers: Path) -> None:
    herdr = Herdr.connect()
    answers.write_text(json.dumps({"agent prompt": _error("agent_blocked")}))
    with pytest.raises(Halt, match="agent_blocked"):
        herdr.prompt("w1:p9", "yes")
    assert not any("send-keys" in call or "send-text" in call for call in _calls(answers))


@pytest.mark.parametrize(
    ("pids", "expected"), [([1], True), ([1, 2], False), ([2], False), ([], False)]
)
def test_a_pane_where_only_the_shell_is_left(
    answers: Path, pids: list[int], expected: bool
) -> None:
    """A script that a shell runs is a shell too: only the process of the tab counts."""
    found = [{"name": "bash", "pid": pid} for pid in pids]
    info = {"shell_pid": 1, "foreground_processes": found}
    answers.write_text(json.dumps({"pane process-info": {"result": {"process_info": info}}}))
    assert Herdr.connect().at_shell("w1:p9") is expected
