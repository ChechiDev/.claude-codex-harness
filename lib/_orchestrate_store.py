"""The local record of the orchestrator: its journal of each task, and who is orchestrating.

Both live in the git directory that the worktrees share (`harness-orchestrator/`): local to
the machine, never committed. The journal says what git and the plan cannot: the tabs that
were opened, what was decided without the user and why, the doubts, and the user's OK. It
never says how far the task is.
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import IO, Final

from _orchestrate_base import Halt, common_dir

__all__ = ["NOTES", "Entry", "Journal", "Kind", "folder", "require_seat", "take_seat"]

FOLDER: Final = "harness-orchestrator"
SEAT: Final = "seat.json"
PANE_VAR: Final = "HERDR_PANE_ID"


class Kind(StrEnum):
    """What an entry of the journal says."""

    LAUNCHED = "launched"  # a session: its pane, and its stage as the text
    CLOSED = "closed"  # its tab is closed
    DECISION = "decision"
    DOUBT = "doubt"
    TRY = "try"  # how to try by hand what was built
    QUESTION = "question"
    ANSWER = "answer"
    QUOTA = "quota"
    RESUMED = "resumed"  # after a quota pause; the text is the message that was handled
    APPROVED = "approved"  # the user's OK to the commit `sha`
    GAPS = "gaps"  # the task-close found gaps at the commit `sha`
    JUDGED = "judged"  # the task-close approved the commit `sha`
    RERUN = "rerun"  # the failed CI jobs of the commit `sha` ran again
    MERGED = "merged"
    CLEANING = "cleaning"  # the branches that it may delete
    CLEANED = "cleaned"  # nothing of the task is left to close or delete


# What a session may write itself.
NOTES: Final = (Kind.DECISION, Kind.DOUBT, Kind.TRY, Kind.QUESTION, Kind.QUOTA)


@dataclass(frozen=True, slots=True)
class Entry:
    """One line of the journal. Every field but `kind` is text."""

    kind: Kind
    unit: str
    text: str = ""
    why: str = ""
    pane: str = ""
    sha: str = ""
    at: str = ""


def folder() -> Path:
    """Where the record is kept, made when it is not there.

    Returns:
        The directory.
    """
    path = common_dir() / FOLDER
    path.mkdir(exist_ok=True)
    return path


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _flock(lock: IO[str]) -> bool:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _parse(line: str, path: Path) -> Entry:
    """One entry, checked: a journal that somebody broke is never half read."""
    names = {field.name for field in fields(Entry)}
    try:
        raw = json.loads(line)
        kind = Kind(raw.pop("kind"))
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        raise Halt(
            f"{path} has a line that is not an entry", "look at it, or move it away"
        ) from exc
    if set(raw) - names or not all(isinstance(value, str) for value in raw.values()):
        raise Halt(f"{path} has an entry with other fields", "look at it, or move it away")
    return Entry(kind, **raw)


class Journal:
    """What was launched, decided and approved for one task, in order."""

    def __init__(self, tid: str) -> None:
        """Open the journal of a task; it may not exist yet.

        Args:
            tid: the task, N.M.
        """
        self.path = folder() / f"{tid}.jsonl"

    def add(self, entry: Entry) -> None:
        """Write one entry at the end, with the time.

        Args:
            entry: what happened.
        """
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        line = json.dumps({**asdict(entry), "at": now}, ensure_ascii=False)
        with _locked(self.path), self.path.open("a", encoding="utf-8") as out:
            out.write(line + "\n")

    def entries(self, *kinds: Kind) -> list[Entry]:
        """What it says.

        Args:
            kinds: only these, or all when there are none.
        Returns:
            The entries, oldest first.
        """
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        found = [_parse(line, self.path) for line in lines if line.strip()]
        return [entry for entry in found if not kinds or entry.kind in kinds]

    def last(self, kind: Kind) -> Entry | None:
        """The newest entry of a kind.

        Args:
            kind: which one.
        Returns:
            The entry, or None.
        """
        return next(reversed(self.entries(kind)), None)

    def tabs(self) -> list[Entry]:
        """The sessions whose tab was not closed yet.

        Returns:
            Their launch entries, oldest first.
        """
        closed = {entry.pane for entry in self.entries(Kind.CLOSED)}
        return [entry for entry in self.entries(Kind.LAUNCHED) if entry.pane not in closed]

    def since(self, launch: Entry) -> list[Entry]:
        """What was written after a session was launched.

        Args:
            launch: its entry.
        Returns:
            The entries after it, oldest first.
        """
        found = self.entries()
        return found[found.index(launch) + 1 :] if launch in found else []


# ── one orchestrator per project ─────────────────────────────────────────────


def _started(pid: int) -> str:
    """When a process started ("" when there is none): a pid alone may be another one now."""
    res = subprocess.run(
        ["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, check=False
    )
    return " ".join(res.stdout.split()) if res.returncode == 0 else ""


def _seat() -> dict[str, str]:
    """Who orchestrates now; {} when nobody does or their process ended."""
    try:
        raw = json.loads((folder() / SEAT).read_text(encoding="utf-8"))
        seat = {name: str(raw[name]) for name in ("pid", "pane", "started")}
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        return {}
    alive = seat["pid"].isdigit() and _started(int(seat["pid"])) == seat["started"] != ""
    return seat if alive else {}


def _ancestors() -> set[int]:
    """This process and the ones it comes from."""
    res = subprocess.run(["ps", "-eo", "pid=,ppid="], capture_output=True, text=True, check=False)
    parent = {int(pid): int(up) for pid, up in (row.split() for row in res.stdout.splitlines())}
    pid, found = os.getpid(), set[int]()
    while pid and pid not in found:
        found.add(pid)
        pid = parent.get(pid, 0)
    return found


def take_seat() -> None:
    """This process, which becomes the orchestrator session, is the only one of the project."""
    path = folder() / SEAT
    with _locked(path):
        now = _seat()
        if now and now["pid"] != str(os.getpid()):
            raise Halt(
                f"this project already has an orchestrator, in the pane {now['pane']}",
                "use that window, or close it first",
            )
        pid = os.getpid()
        seat = {"pid": str(pid), "pane": os.environ.get(PANE_VAR, ""), "started": _started(pid)}
        path.write_text(json.dumps(seat), encoding="utf-8")


def require_seat() -> None:
    """Refuse a command of the orchestrator to any other session: only it drives the others.
    It has to come from the very process that took the seat: a pane is only a variable."""
    now = _seat()
    mine = now and now["pane"] == os.environ.get(PANE_VAR, "") and int(now["pid"]) in _ancestors()
    if not mine:
        raise Halt("only the orchestrator session runs this", "open it with: make orchestrate")


@contextmanager
def alone(name: str) -> Iterator[None]:
    """One process of the project at a time does this; a second one stops at once.

    Args:
        name: what it does.
    """
    with (folder() / f"{name}.alone").open("a") as lock:
        if not _flock(lock):
            raise Halt(f"another {name} is running", "wait for its end")
        yield
