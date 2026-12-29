"""Wait for the session of a task, as one background process: no model polls anything.

It ends when something has to be decided. A gate at work is not a quiet session. A quota
with its hour is waited for here, and the session is told to go on.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Final

import _resume
from _orchestrate_base import Clock, Halt
from _orchestrate_herdr import HerdrError, Panes, State
from _orchestrate_launch import is_ours
from _orchestrate_plan import Stage, is_over
from _orchestrate_quota import find_quota, pause
from _orchestrate_store import Entry, Journal, Kind

__all__ = ["Event", "Happened", "wait"]

POLL: Final = 120.0
SLOW_AFTER: Final = timedelta(hours=4)  # since the wait began, or since a quota came back
QUIET_LOOKS: Final = 2  # in a row: between two steps a session looks quiet for a moment
HERDR_FAILURES: Final = 5  # in a row
SCREEN_LINES: Final = 25
QUIET: Final = (State.IDLE, State.DONE, State.UNKNOWN)
GO_ON: Final = (
    "The quota is back. Go on with {unit} from where it stopped: python3 harness/_resume.py says "
    "the next action. The same rules hold."
)


class Event(StrEnum):
    """Why the wait ended."""

    OVER = "over"  # git and the plan have what it was launched for
    QUESTION = "question"
    DIALOG = "dialog"  # only the user answers it, in that tab
    QUOTA = "quota"  # with no hour
    IDLE = "idle"  # it stopped, and its unit is not over
    GONE = "gone"
    SLOW = "slow"  # hours at work: look whether it goes on


@dataclass(frozen=True, slots=True)
class Happened:
    """The end of the wait: what, of which unit, where, and what it says."""

    event: Event
    unit: str
    pane: str
    text: str


class _Watch:
    """The session that was launched last."""

    def __init__(self, tid: str, journal: Journal, panes: Panes, clock: Clock) -> None:
        tabs = journal.tabs()
        if not tabs:
            raise Halt(f"{tid} has no session to wait for", "launch its next step")
        self.tid = tid
        self.tab = tabs[-1]
        self.journal = journal
        self.panes = panes
        self.clock = clock
        self.quiet = 0
        self.failures = 0
        self.since = clock.now()

    def _happened(self, event: Event, text: str) -> Happened:
        return Happened(event, self.tab.unit, self.tab.pane, text)

    def _state(self) -> State | None:
        """None while herdr does not answer, a few times."""
        try:
            state = self.panes.state(self.tab.pane)
        except HerdrError:
            self.failures += 1
            if self.failures >= HERDR_FAILURES:
                raise
            return None
        self.failures = 0
        return state

    def _screen(self) -> str:
        lines = [line for line in self.panes.read(self.tab.pane).splitlines() if line.strip()]
        return "\n".join(lines[-SCREEN_LINES:])

    def _over(self) -> bool:
        try:
            return is_over(Stage(self.tab.text), self.tab.unit, self.tid)
        except ValueError:  # the plan is being written right now
            return False

    def _question(self) -> str:
        """Its last question, "" once it was answered."""
        said = self.journal.since(self.tab)
        last = next((e for e in reversed(said) if e.kind in (Kind.QUESTION, Kind.ANSWER)), None)
        return last.text if last and last.kind is Kind.QUESTION else ""

    def _quota(self) -> str:
        """The quota message that nobody waited for yet, "" when there is none."""
        said = self.journal.since(self.tab)
        last = next((e for e in reversed(said) if e.kind in (Kind.QUOTA, Kind.RESUMED)), None)
        if last and last.kind is Kind.QUOTA:
            return last.text
        seen = find_quota(self._screen())
        return "" if seen in {e.text for e in said if e.kind is Kind.RESUMED} else seen

    def _wait_quota(self, text: str) -> Happened | None:
        if not pause(text, self.clock):
            return self._happened(Event.QUOTA, text)
        self.journal.add(Entry(Kind.RESUMED, self.tab.unit, text, pane=self.tab.pane))
        if self._state() in QUIET:  # it may have gone on by itself
            if not is_ours(self.tab, self.panes):
                return self._happened(Event.GONE, "there is another session in its tab")
            self.panes.prompt(self.tab.pane, GO_ON.format(unit=self.tab.unit))
        self.quiet = 0
        self.since = self.clock.now()
        return None

    def _stopped(self) -> Happened | None:
        """The session does nothing: why, or None to look once more."""
        if question := self._question():
            return self._happened(Event.QUESTION, question)
        if quota := self._quota():
            return self._wait_quota(quota)
        self.quiet += 1
        return self._happened(Event.IDLE, self._screen()) if self.quiet >= QUIET_LOOKS else None

    def look(self) -> Happened | None:
        """One look at the session.

        Returns:
            What happened, or None when it has to be waited for.
        """
        state = self._state()
        if state is State.BLOCKED:
            return self._happened(Event.DIALOG, self._screen())
        if state is None or state is State.WORKING or _resume.running():
            self.quiet = 0
            slow = state is not None and self.clock.now() - self.since > SLOW_AFTER
            return self._happened(Event.SLOW, self._screen()) if slow else None
        if self._over():
            return self._happened(Event.OVER, f"{self.tab.unit} is over")
        if state not in QUIET:
            return self._happened(Event.GONE, f"its session is not there any more ({state})")
        return self._stopped()


def wait(tid: str, journal: Journal, panes: Panes, clock: Clock) -> Happened:
    """Wait for the session of a task until something has to be decided.

    Args:
        tid: the task, N.M.
        journal: its journal.
        panes: the terminal.
        clock: the time.
    Returns:
        What happened.
    """
    watch = _Watch(tid, journal, panes, clock)
    while (found := watch.look()) is None:
        clock.sleep(POLL)
    return found
