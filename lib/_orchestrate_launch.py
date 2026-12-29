"""One clean session per unit of a task, in its own herdr tab.

The command is the one of `harness/session_launch.sh` (model and effort of harness.toml);
the prompt is fixed here, never written by a model. Nothing here answers a dialog.
"""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum
from pathlib import Path
from typing import Final

import _config
import _session_launch
from _orchestrate_base import ENTRY, Clock, Halt, one_line
from _orchestrate_herdr import Panes, State
from _orchestrate_plan import Stage, Step, is_over
from _orchestrate_store import Entry, Journal, Kind

__all__ = ["close_tabs", "is_live", "is_ours", "launch", "prompt"]

START_LIMIT: Final = timedelta(seconds=90)
START_POLL: Final = 3.0
TAIL: Final = 400  # characters of a screen in an error
OVER: Final = (State.GONE, State.NO_AGENT)
ENDED: Final = (State.IDLE, State.DONE)

WORK: Final = {
    Stage.KICKOFF: (
        "Do the kickoff of task {unit}: its subtask specs (claude-planner) and its task gate, up "
        "to TASK_APPROVED. Record as a decision each assumption that changes behaviour. Start no "
        "subtask."
    ),
    Stage.GAPS: (
        "The task-close of task {unit} found gaps (progress/task_close_{unit}.md): plan the new "
        "subtasks that close them (claude-planner) and pass its task gate, up to TASK_APPROVED. "
        "Start no subtask."
    ),
    Stage.SUBTASK: (
        "Work on subtask {unit}, whose task breakdown the user approved through their "
        "orchestrator, up to its close commit. If it is half done, go on from "
        "python3 harness/_resume.py. Start no other subtask."
    ),
}
RULES: Final = (
    "Follow the harness workflow (CLAUDE.md). The user authorizes, through their orchestrator, "
    "running this unattended: nobody reads this window. Do not push, merge or open a PR (the "
    "harness does what is due). Never a question dialog. When you would ask and you recommend "
    'an option, take it and record it: {note} decision "<what>" --why "<why>". Record an '
    'unstable test or a doubt: {note} doubt "<text>", and how to try by hand what you built '
    '(command, settings to turn on): {note} try "<text>". If it is irreversible, you have no '
    "recommendation, a gate rejects twice with no clear way out, or the guard or a permission "
    'stops you, do not work around it: {note} question "<question>" and stop. If a quota runs '
    'out: {note} quota "<its message, whole>" and stop; you will be told when it is back.'
)


def prompt(step: Step) -> str:
    """What a session is told.

    Args:
        step: what it is launched for.
    Returns:
        Its first message, on one line.
    """
    rules = RULES.format(note=f"{ENTRY} note {step.unit}")
    return f"{WORK[step.stage].format(unit=step.unit)} {rules}"


# ── tabs ─────────────────────────────────────────────────────────────────────


class Fate(StrEnum):
    """What to do with a tab that we opened."""

    CLOSE = "close"
    KEEP = "keep"  # its session is not over, or nobody can tell
    FORGET = "forget"  # the user runs something of their own there now


def is_ours(tab: Entry, panes: Panes) -> bool:
    """Whether the session in a tab is still the one that was launched there.

    Args:
        tab: its launch entry.
        panes: the terminal.
    Returns:
        True when it runs with its first prompt, which names its unit.
    """
    return f"{ENTRY} note {tab.unit} " in " ".join(panes.running(tab.pane)) + " "


def _fate(tab: Entry, panes: Panes) -> Fate:
    state = panes.state(tab.pane)
    if state is State.GONE:
        return Fate.CLOSE
    if is_ours(tab, panes):
        return Fate.CLOSE if state in ENDED else Fate.KEEP
    if panes.running(tab.pane):
        return Fate.FORGET
    if state is State.NO_AGENT:
        return Fate.CLOSE if panes.at_shell(tab.pane) else Fate.FORGET
    return Fate.KEEP


def _close(tab: Entry, fate: Fate, journal: Journal, panes: Panes) -> None:
    if fate is Fate.CLOSE:
        panes.close(tab.pane)
    journal.add(Entry(Kind.CLOSED, tab.unit, str(fate), pane=tab.pane))


def close_tabs(journal: Journal, panes: Panes) -> list[str]:
    """Close the tabs that were opened for the task, and no other.

    Args:
        journal: its journal.
        panes: the terminal.
    Returns:
        The panes that stay, because their session is not over.
    """
    kept = []
    for tab in journal.tabs():
        fate = _fate(tab, panes)
        if fate is Fate.KEEP:
            kept.append(tab.pane)
        else:
            _close(tab, fate, journal, panes)
    return kept


def is_live(tid: str, tab: Entry, panes: Panes) -> bool:
    """Whether a session has to be waited for before anything else is launched.

    Args:
        tid: the task, N.M.
        tab: its launch entry.
        panes: the terminal.
    Returns:
        False when it went away, or ended with its unit over.
    """
    fate = _fate(tab, panes)
    if fate is Fate.CLOSE and panes.state(tab.pane) in ENDED:
        return not is_over(Stage(tab.text), tab.unit, tid)
    return fate is Fate.KEEP


def _clear(tid: str, journal: Journal, panes: Panes) -> None:
    """Close the tabs whose work is over; one that still works stops the launch."""
    for tab in journal.tabs():
        if is_live(tid, tab, panes):
            raise Halt(
                f"{tab.unit} already has a session, in the pane {tab.pane} "
                f"({panes.state(tab.pane)})",
                f"wait for it: {ENTRY} wait {tid}",
            )
        _close(tab, _fate(tab, panes), journal, panes)


# ── the session ──────────────────────────────────────────────────────────────


def _has(words: list[str], choice: _session_launch.Choice) -> bool:
    pairs = list(zip(words, words[1:], strict=False))
    return ("--model", choice.model) in pairs and ("--effort", choice.effort) in pairs


def _require_started(pane: str, choice: _session_launch.Choice, panes: Panes, clock: Clock) -> None:
    """Wait until the session is there, with the model and effort it was given."""
    wanted = f"{choice.model}/{choice.effort}"
    limit = clock.now() + START_LIMIT
    while (state := panes.state(pane)) in OVER and clock.now() < limit:
        clock.sleep(START_POLL)
    if state is State.BLOCKED:
        raise Halt(f"the session of the pane {pane} is at a dialog", "the user answers it there")
    if state in OVER or not _has(panes.running(pane), choice):
        screen = "" if state is State.GONE else one_line(panes.read(pane))[-TAIL:]
        raise Halt(
            f"the session of the pane {pane} did not start with {wanted}: {screen}",
            "look at that tab, close it and launch it again",
        )


def launch(tid: str, step: Step, journal: Journal, panes: Panes, clock: Clock) -> Entry:
    """Open the session of a unit and see that it started.

    Args:
        tid: the task, N.M.
        step: the unit and what for.
        journal: the journal of the task.
        panes: the terminal.
        clock: the time.
    Returns:
        Its entry in the journal.
    """
    root = Path.cwd()
    target = _session_launch.unit(step.unit)
    choice = _session_launch.resolve(target, _config.load(root))
    words = _session_launch.argv(choice, prompt(step))
    _clear(tid, journal, panes)
    if others := panes.busy(root):
        raise Halt(
            f"another session works in {root} (pane {', '.join(others)})",
            "the user ends it first: two in one tree spoil each other's work",
        )
    pane = panes.open_tab(step.unit, root)
    entry = Entry(Kind.LAUNCHED, step.unit, str(step.stage), pane=pane)
    journal.add(entry)  # before it runs: after a crash it is looked at, never launched twice
    panes.run(pane, _session_launch.command_line(words, root))
    _require_started(pane, choice, panes, clock)
    return entry
