"""The terminal of the orchestrator: herdr tabs, one per session.

Only the harness drives herdr, never a session through its Bash (the guard blocks that).
A dialog of another session is never answered: `prompt` goes through `herdr agent prompt`,
which refuses an agent that waits at one, and nothing here sends keys.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Protocol, Self

from _orchestrate_base import Halt, one_line

__all__ = ["Herdr", "HerdrError", "Panes", "State"]

TIMEOUT: Final = 30
AGENT: Final = "claude"
READ_LINES: Final = "60"
NO_HERDR: Final = "open herdr (https://herdr.dev), and run it again in one of its panes"


class State(StrEnum):
    """What the session of a pane is doing."""

    IDLE = "idle"
    WORKING = "working"
    BLOCKED = "blocked"  # at a permission or question dialog
    DONE = "done"  # idle, and nobody has looked at it yet
    UNKNOWN = "unknown"
    NO_AGENT = "no-agent"
    GONE = "gone"


class HerdrError(Halt):
    """herdr said no: its error code, or why it could not be asked."""

    def __init__(self, what: str, code: str) -> None:
        """Keep the code: two of them are answers.

        Args:
            what: the command.
            code: its error code.
        """
        self.code = code
        super().__init__(f"herdr {what} failed: {code}", "look at that tab in herdr")


class Panes(Protocol):
    """What the orchestrator needs of a terminal manager."""

    def open_tab(self, label: str, cwd: Path) -> str:
        """Open a tab and return its pane."""

    def run(self, pane: str, command: str) -> None:
        """Run a command line in the shell of a new pane."""

    def state(self, pane: str) -> State:
        """What its session is doing."""

    def busy(self, cwd: Path) -> list[str]:
        """The panes of other agents that work in a directory."""

    def running(self, pane: str) -> list[str]:
        """The arguments of the Claude process in the pane, [] when there is none."""

    def at_shell(self, pane: str) -> bool:
        """Whether only a shell at its prompt is left in the pane."""

    def read(self, pane: str) -> str:
        """The end of what its screen shows."""

    def prompt(self, pane: str, text: str) -> None:
        """Send a message to its session, unless it is at a dialog."""

    def close(self, pane: str) -> None:
        """Close the pane; one that is gone is closed."""


def _code(stderr: str) -> str:
    """The error code of herdr, or what it wrote when that is not its JSON."""
    try:
        return str(json.loads(stderr)["error"]["code"])
    except (ValueError, KeyError, TypeError):
        return one_line(stderr) or "no answer"


def _ask(*args: str) -> str:
    what = " ".join(args[:2])
    try:
        res = subprocess.run(
            ["herdr", *args], capture_output=True, text=True, check=False, timeout=TIMEOUT
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HerdrError(what, one_line(str(exc))) from exc
    if res.returncode != 0:
        raise HerdrError(what, _code(res.stderr))
    return res.stdout


def _result(*args: str) -> Any:  # the JSON of herdr: each caller takes what it needs
    said = _ask(*args)
    try:
        return json.loads(said)["result"]
    except (ValueError, KeyError, TypeError) as exc:
        raise HerdrError(" ".join(args[:2]), "an answer that is not its JSON") from exc


def _inside(path: object, cwd: Path) -> bool:
    return isinstance(path, str) and Path(path).is_relative_to(cwd)


class Herdr:
    """The panes of the herdr this process runs in."""

    def __init__(self, own: str, workspace: str) -> None:
        """Use `connect`, which checks that herdr is there.

        Args:
            own: the pane of the orchestrator.
            workspace: where new tabs go, "" for the default one.
        """
        self.own = own
        self.workspace = workspace

    @classmethod
    def connect(cls) -> Self:
        """The herdr of this pane; without one the orchestrator does nothing.

        Returns:
            The adapter.
        """
        own = os.environ.get("HERDR_PANE_ID", "")
        if os.environ.get("HERDR_ENV") != "1" or not own:
            raise Halt("this terminal is not a pane of herdr", NO_HERDR)
        if not shutil.which("herdr"):
            raise Halt("the herdr program is not in PATH", NO_HERDR)
        _ask("pane", "get", own)
        return cls(own, os.environ.get("HERDR_WORKSPACE_ID", ""))

    def open_tab(self, label: str, cwd: Path) -> str:
        """Open a tab without taking the focus from the user.

        Args:
            label: its name.
            cwd: where its shell starts.
        Returns:
            The id of its pane.
        """
        where = ("--workspace", self.workspace) if self.workspace else ()
        made = _result("tab", "create", "--cwd", str(cwd), "--label", label, "--no-focus", *where)
        return str(made["root_pane"]["pane_id"])

    def run(self, pane: str, command: str) -> None:
        """Run a command line in the shell of a new pane.

        Args:
            pane: the pane.
            command: the line, already quoted.
        """
        _ask("pane", "run", pane, command)

    def state(self, pane: str) -> State:
        """What the session of a pane is doing.

        Args:
            pane: the pane.
        Returns:
            Its state; NO_AGENT when only the shell is there, GONE when nothing is.
        """
        try:
            return State(_result("agent", "get", pane)["agent"]["agent_status"])
        except HerdrError as exc:
            if exc.code != "agent_not_found":
                raise
        return self._without_agent(pane)

    def _without_agent(self, pane: str) -> State:
        try:
            _ask("pane", "get", pane)
        except HerdrError as exc:
            if exc.code != "pane_not_found":
                raise
            return State.GONE
        return State.NO_AGENT

    def busy(self, cwd: Path) -> list[str]:
        """Who else works in a directory: two sessions there would spoil each other's work.

        Args:
            cwd: the directory.
        Returns:
            The panes of the agents in it, ours apart.
        """
        return [
            str(agent["pane_id"])
            for agent in _result("agent", "list")["agents"]
            if agent["pane_id"] != self.own
            and any(_inside(agent.get(key), cwd) for key in ("cwd", "foreground_cwd"))
        ]

    def running(self, pane: str) -> list[str]:
        """The arguments the session of a pane really runs with.

        Args:
            pane: the pane.
        Returns:
            The words of its Claude process, [] when there is none.
        """
        pids = [
            p["pid"] for p in self._processes(pane)["foreground_processes"] if p["name"] == AGENT
        ]
        if not pids:
            return []
        res = subprocess.run(
            ["ps", "-ww", "-o", "args=", "-p", str(pids[0])],
            capture_output=True,
            text=True,
            check=False,
        )
        return res.stdout.split()

    def _processes(self, pane: str) -> dict[str, Any]:  # the JSON of herdr
        found = _result("pane", "process-info", "--pane", pane)["process_info"]
        return dict(found)

    def at_shell(self, pane: str) -> bool:
        """Whether only the shell of a tab is left, at its prompt.

        Args:
            pane: the pane.
        Returns:
            False when anything else runs there, another shell with a script too.
        """
        info = self._processes(pane)
        return [p["pid"] for p in info["foreground_processes"]] == [info["shell_pid"]]

    def read(self, pane: str) -> str:
        """The end of what a pane shows.

        Args:
            pane: the pane.
        Returns:
            Its last lines.
        """
        return _ask("pane", "read", pane, "--source", "recent-unwrapped", "--lines", READ_LINES)

    def prompt(self, pane: str, text: str) -> None:
        """Send a message to the session of a pane; herdr refuses it at a dialog.

        Args:
            pane: the pane.
            text: the message.
        """
        _ask("agent", "prompt", pane, text)

    def close(self, pane: str) -> None:
        """Close a pane; one that is gone is closed.

        Args:
            pane: the pane.
        """
        try:
            _ask("pane", "close", pane)
        except HerdrError as exc:
            if exc.code != "pane_not_found":
                raise
