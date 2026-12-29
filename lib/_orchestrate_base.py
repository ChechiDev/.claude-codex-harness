"""What the modules of the orchestrator share: its refusal, git and the task it runs.

The orchestrator (`_orchestrate.py`) runs a whole task by itself, one clean session per
subtask. Its state is git and the plan; see `_orchestrate_plan.py`.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Final, Protocol

import _config
import _harness
import _parallel

__all__ = [
    "BASE",
    "Clock",
    "ENTRY",
    "GATES",
    "Halt",
    "SystemClock",
    "base_branch",
    "base_ref",
    "clean_env",
    "common_dir",
    "enter",
    "fetch_base",
    "git",
    "one_line",
    "pid_of",
    "try_git",
    "worktrees",
]

ENTRY: Final = "python3 harness/_orchestrate.py"
GATES: Final = "./harness/review_with_codex.sh"
BASE: Final = "origin"
RE_TASK: Final = re.compile(r"[0-9]+\.[0-9]+")
# What `make` leaves for its children: a gate runs its own make.
MAKE_ENV: Final = frozenset({"MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES", "MAKELEVEL"})


class Halt(Exception):
    """The orchestrator stops here: why, and what a person does about it."""

    def __init__(self, reason: str, action: str) -> None:
        """Keep both halves: the CLI prints them as one line.

        Args:
            reason: what is wrong.
            action: what to do next.
        """
        self.reason = reason
        self.action = action
        super().__init__(f"orchestrate: {reason} → {action}")


class Clock(Protocol):
    """The time, and waiting for it."""

    def now(self) -> datetime:
        """The local time, with its zone."""

    def sleep(self, seconds: float) -> None:
        """Wait."""


class SystemClock:
    """The clock of the machine."""

    def now(self) -> datetime:
        """The local time.

        Returns:
            Now, with its zone.
        """
        return datetime.now().astimezone()

    def sleep(self, seconds: float) -> None:
        """Wait.

        Args:
            seconds: how long.
        """
        time.sleep(seconds)


def one_line(text: str) -> str:
    """Untrusted text (a pane, a session, GitHub) without control characters or newlines.

    Args:
        text: what somebody else wrote.
    Returns:
        The same words on one line.
    """
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _run_git(args: tuple[str, ...]) -> subprocess.CompletedProcess[str]:
    real = {"GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.devnull}  # as origin has it
    return subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        env={**os.environ, **real},
    )


def git(*args: str) -> str:
    """The answer of git; a failure stops the orchestrator.

    Args:
        args: the git command.
    Returns:
        Its stdout without the last newline.
    """
    res = _run_git(args)
    if res.returncode != 0:
        said = one_line(res.stderr or res.stdout)
        raise Halt(f"git {' '.join(args[:2])} failed: {said}", "fix it and run it again")
    return res.stdout.rstrip("\n")


def try_git(*args: str) -> str | None:
    """The answer of git, for a question whose failure is an answer too.

    Args:
        args: the git command.
    Returns:
        Its stdout, or None when it failed.
    """
    res = _run_git(args)
    return res.stdout.rstrip("\n") if res.returncode == 0 else None


def clean_env() -> dict[str, str]:
    """The environment for a gate: nothing of the `make` that may have started us.

    Returns:
        A copy of the environment.
    """
    return {name: value for name, value in os.environ.items() if name not in MAKE_ENV}


def common_dir() -> Path:
    """The git directory that every worktree of the project shares.

    Returns:
        Its absolute path.
    """
    return Path(git("rev-parse", "--git-common-dir")).resolve()


def base_branch() -> str:
    """The branch a task is merged into, as the PR step of the harness finds it.

    Returns:
        Its name without the remote.
    """
    head = try_git("symbolic-ref", "--quiet", f"refs/remotes/{BASE}/HEAD")
    return (head or f"refs/remotes/{BASE}/main").removeprefix(f"refs/remotes/{BASE}/")


def base_ref() -> str:
    """The base branch as origin has it, by its whole name: a local branch may be called
    `origin/main`, and git would take that one first.

    Returns:
        The ref.
    """
    return f"refs/remotes/{BASE}/{base_branch()}"


def fetch_base() -> str:
    """Ask origin for its base branch, whatever this clone is set to fetch; without an answer
    the orchestrator stops, because an old one could call merged what is not.

    Returns:
        The commit it is at.
    """
    git("fetch", "-q", BASE, f"+refs/heads/{base_branch()}:{base_ref()}")
    return git("rev-parse", base_ref())


def worktrees() -> dict[Path, str]:
    """Every worktree of the project, the main one first.

    Returns:
        Its path and its branch ("" when it has none).
    """
    found: dict[Path, str] = {}
    path = Path()
    for row in git("worktree", "list", "--porcelain").splitlines():
        name, _, value = row.partition(" ")
        if name == "worktree":
            path = Path(value)
            found[path] = ""
        elif name == "branch":
            found[path] = value.removeprefix("refs/heads/")
    return found


def pid_of(tid: str) -> str:
    """The phase of a task of the plan.

    Args:
        tid: the task, N.M.
    Returns:
        The id of its phase.
    """
    task = _harness._task(tid) if RE_TASK.fullmatch(tid) else None
    if task is None:
        raise Halt(f"{one_line(tid)!r} is not a task (N.M) of the plan", "look at make status")
    return str(task["phase"])


def enter(tid: str) -> Path:
    """Go to the worktree of the task: the one on its branch, else the one we are in.

    Args:
        tid: the task, N.M.
    Returns:
        The project root in that worktree, now the current directory.
    """
    pid_of(tid)
    prefix = git("rev-parse", "--show-prefix")
    branches = _parallel.Branches(_config.load(Path.cwd()))
    for path, branch in worktrees().items():
        if branch and branches.owner(branch) == tid:
            os.chdir(path / prefix)
            break
    return Path.cwd()
