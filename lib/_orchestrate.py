#!/usr/bin/env python3
"""The orchestrator of a task (agents/orchestrator.md): one clean session per subtask, a
stop for the user before the task-close, and with their OK the PR, a green CI and the merge.

  make orchestrate                 open the orchestrator session (the user, in a herdr pane)

Its commands, `python3 harness/_orchestrate.py …` (T is the task, N.M):
  next T                           what comes next, and the sessions that are open
  launch T [N.M.K]                 open the session of the next step, or of that subtask
  wait T                           wait for it, in the background; ends with one EVENT line
  answer T "<text>" --why "<why>"  answer its question; never a dialog
  summary T                        what the user needs to know before the OK, and its print
  approve T <print>                the user gave the OK to exactly that
  finish T                         task-close, PR, green CI, merge, cleaning (background)
  pair T                           make parallel-start for T, only when the user asked
  log T                            the journal of the task
Of any session:
  note <N.M[.K]> decision|doubt|try|question|quota "<text>" [--why "<why>"]

The state is git and the plan (_orchestrate_plan.py), so a new window goes on. Only the
session that `make orchestrate` opened drives the others.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _harness
import _parallel
import _parallel_launch
import _sandbox_check
import _session_launch
from _orchestrate_base import (
    ENTRY,
    Halt,
    SystemClock,
    clean_env,
    enter,
    git,
    pid_of,
    try_git,
)
from _orchestrate_finish import finish
from _orchestrate_herdr import Herdr, Panes, State
from _orchestrate_launch import is_live, is_ours, launch
from _orchestrate_plan import Stage, Step, next_step, require_unit
from _orchestrate_store import NOTES, Entry, Journal, Kind, alone, require_seat, take_seat
from _orchestrate_watch import wait
from _status import say

__all__ = ["main"]

AGENT: Final = "orchestrator"
MODEL: Final = "sonnet"
EFFORT: Final = "medium"
FIRST: Final = "Say in a few lines where the project is (make status) and wait for my order."
PRINT: Final = 12  # characters of the commit that the user approves
LAUNCHABLE: Final = (Stage.KICKOFF, Stage.SUBTASK, Stage.GAPS)
NO_ANSWER: Final = (State.BLOCKED, State.NO_AGENT, State.GONE)
AGENT_VARS: Final = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX")
WHAT_NOW: Final = {
    Stage.KICKOFF: "launch {tid}",
    Stage.SUBTASK: "launch {tid}",
    Stage.GAPS: "launch {tid}",
    Stage.READY: "summary {tid}",
    Stage.FINISH: "finish {tid}",
}


# ── the session of the orchestrator ──────────────────────────────────────────


def _warn_sandbox() -> None:
    managed = _sandbox_check.MANAGED.get(sys.platform, _sandbox_check.MANAGED["linux"])
    user = _sandbox_check._user_settings()
    found = _sandbox_check.load_sources(Path.cwd(), user, managed)
    if _sandbox_check.is_on(_sandbox_check.effective(found)):
        say("WARN", "orchestrate: the Bash sandbox is on, and it may keep herdr out of reach")


def _open(_: argparse.Namespace) -> int:
    """Become the agent, in this very terminal."""
    if any(os.environ.get(name) for name in AGENT_VARS):
        raise Halt("this is an agent session", "the user opens it, in a terminal of their own")
    Herdr.connect()
    if not _harness.FEATURES_FILE.exists():
        raise Halt("there is no plan here (feature_list.json)", "run it at the project root")
    _warn_sandbox()
    take_seat()
    choice = _session_launch.Choice(MODEL, EFFORT, None)
    program, *words = _session_launch.argv(choice, FIRST)
    os.execvpe(program, [program, "--agent", AGENT, *words], clean_env())
    return 0


# ── the steps ────────────────────────────────────────────────────────────────


def _panes() -> Panes:
    require_seat()
    return Herdr.connect()


def _describe(tid: str, tab: Entry, panes: Panes) -> bool:
    """Print one session; whether it has to be waited for."""
    print(f"{tab.unit} has a session in the pane {tab.pane} ({panes.state(tab.pane)})")
    return is_live(tid, tab, panes)


def _next(args: argparse.Namespace) -> int:
    try_git("fetch", "-q")  # a PR merged by hand; without a network, what is known
    tid, journal = args.task, Journal(args.task)
    step = next_step(tid, journal)
    print(f"{step.stage} {step.unit}: {step.text}")
    tabs = journal.tabs()
    panes = Herdr.connect() if tabs else None
    live = [_describe(tid, tab, panes) for tab in tabs] if panes else []
    if any(live) and step.stage is not Stage.DONE:
        then = f"wait {tid}"
    elif step.stage is Stage.DONE:  # a crash after the merge leaves the cleaning
        then = "" if journal.last(Kind.CLEANED) or not journal.entries() else f"finish {tid}"
    else:
        then = WHAT_NOW.get(step.stage, "").format(tid=tid)
    print(f"then: {ENTRY} {then}" if then else "nothing to run: tell the user")
    return 0


def _launch(args: argparse.Namespace) -> int:
    panes, journal = _panes(), Journal(args.task)
    with alone("launch"):  # the step is decided inside: a second launch would decide the same
        step = next_step(args.task, journal)
        if step.stage not in LAUNCHABLE:
            raise Halt(f"nothing to launch, {args.task} is {step.stage}: {step.text}", "see next")
        if args.unit and step.stage is Stage.SUBTASK:
            require_unit(args.task, args.unit)
            step = Step(Stage.SUBTASK, args.unit, "chosen by hand")
        entry = launch(args.task, step, journal, panes, SystemClock())
    say("OK", f"orchestrate: {step.stage} {entry.unit} is running in the pane {entry.pane}")
    return 0


def _wait(args: argparse.Namespace) -> int:
    found = wait(args.task, Journal(args.task), _panes(), SystemClock())
    print(f"EVENT {found.event} {found.unit} (pane {found.pane})\n{found.text}")
    return 0


def _answer(args: argparse.Namespace) -> int:
    panes, journal = _panes(), Journal(args.task)
    tabs = journal.tabs()
    if not tabs:
        raise Halt(f"{args.task} has no session", "launch its next step")
    tab = tabs[-1]
    if (state := panes.state(tab.pane)) in NO_ANSWER:
        raise Halt(f"the session of {tab.unit} is {state}", "the user looks at that tab")
    if not is_ours(tab, panes):
        raise Halt(f"another session is in the tab of {tab.unit}", "the user looks at that tab")
    panes.prompt(tab.pane, args.text)
    journal.add(Entry(Kind.ANSWER, tab.unit, args.text, why=args.why, pane=tab.pane))
    say("OK", f"orchestrate: answered to {tab.unit}")
    return 0


def _pair(args: argparse.Namespace) -> int:
    """The second line, without the session that parallel-start opens: ours do its work."""
    _panes()
    env = {name: value for name, value in clean_env().items() if name != "HERDR_ENV"}
    program = [sys.executable, "-B", _parallel_launch.__file__, "start", args.task]
    return subprocess.run(program, env=env, check=False).returncode


# ── the user's OK ────────────────────────────────────────────────────────────


def _show(title: str, entries: list[Entry]) -> None:
    print(f"\n{title}")
    for entry in entries:
        why = f" (why: {entry.why})" if entry.why else ""
        print(f"- {entry.unit} {entry.kind}: {entry.text}{why}")
    if not entries:
        print("- none")


def _summary(args: argparse.Namespace) -> int:
    head = git("rev-parse", "HEAD")  # what is read from here on is of this commit
    journal = Journal(args.task)
    step = next_step(args.task, journal)
    print(f"{args.task} is {step.stage}: {step.text}\n\nClosed subtasks")
    for leaf in _harness._task_leaves(args.task):
        for sha in _harness.tagged_commits(str(leaf["id"])):
            print(f"- {git('log', '-1', '--format=%h %s', sha)}")
    _show("Decided without the user", journal.entries(Kind.DECISION, Kind.QUESTION, Kind.ANSWER))
    _show("Doubts and unstable tests", journal.entries(Kind.DOUBT))
    _show("How to try it", journal.entries(Kind.TRY))
    if loose := git("status", "--porcelain"):
        print(f"\nNot committed, and the PR needs a clean tree:\n{loose}")
    if git("rev-parse", "HEAD") != head:
        raise Halt("the branch changed while this was read", "run it again")
    if step.stage is Stage.READY:
        print(f"\nOnly when the user says OK: {ENTRY} approve {args.task} {head[:PRINT]}")
    return 0


def _approve(args: argparse.Namespace) -> int:
    _panes()
    journal = Journal(args.task)
    step = next_step(args.task, journal)
    if step.stage is not Stage.READY:
        raise Halt(f"{args.task} is {step.stage}: {step.text}", "there is nothing to approve now")
    head = git("rev-parse", "HEAD")
    if args.print != head[:PRINT]:
        raise Halt(f"the user saw {args.print}, and this is {head[:PRINT]}", "show it again")
    journal.add(Entry(Kind.APPROVED, args.task, sha=head))
    say("OK", f"orchestrate: {args.task} is approved at {args.print}")
    return 0


def _finish(args: argparse.Namespace) -> int:
    panes = _panes()
    say("OK", f"orchestrate: {finish(args.task, Journal(args.task), panes, SystemClock())}")
    return 0


# ── the journal ──────────────────────────────────────────────────────────────


def _note(args: argparse.Namespace) -> int:
    kind, tid = Kind(args.kind), ".".join(args.unit.split(".")[:2])
    pid_of(tid)
    if args.unit != tid and _harness._leaf(args.unit) is None:
        raise Halt(f"{args.unit!r} is not a subtask, and it is not a task", "see make status")
    if not args.text.strip():
        raise Halt("the note is empty", "say what happened")
    if kind is Kind.DECISION and not args.why.strip():
        raise Halt("a decision needs its reason", 'add --why "<why>"')
    Journal(tid).add(Entry(kind, args.unit, args.text, why=args.why))
    say("OK", f"orchestrate: noted, a {kind} of {args.unit}")
    return 0


def _log(args: argparse.Namespace) -> int:
    for entry in Journal(args.task).entries():
        more = " · ".join(filter(None, (entry.text, entry.why, entry.pane, entry.sha[:PRINT])))
        print(f"{entry.at} {entry.kind} {entry.unit}: {more}")
    return 0


# ── command line ─────────────────────────────────────────────────────────────


Command = Callable[[argparse.Namespace], int]
# Each command and its arguments after the task.
OF_TASK: Final[dict[str, tuple[Command, tuple[str, ...]]]] = {
    "next": (_next, ()),
    "launch": (_launch, ("unit?",)),
    "wait": (_wait, ()),
    "answer": (_answer, ("text", "--why")),
    "summary": (_summary, ()),
    "approve": (_approve, ("print",)),
    "finish": (_finish, ()),
    "pair": (_pair, ()),
    "log": (_log, ()),
}


def _add(command: argparse.ArgumentParser, name: str) -> None:
    if name.endswith("?"):
        command.add_argument(name[:-1], nargs="?", default="")
    elif name.startswith("--"):
        command.add_argument(name, default="")
    else:
        command.add_argument(name)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=ENTRY, description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(required=True, metavar="command")
    commands.add_parser("open").set_defaults(run=_open, task="")
    for name, (run, more) in OF_TASK.items():
        command = commands.add_parser(name)
        command.add_argument("task")
        command.set_defaults(run=run)
        for argument in more:
            _add(command, argument)
    note = commands.add_parser("note")
    note.add_argument("unit")
    note.add_argument("kind", choices=[str(kind) for kind in NOTES])
    note.add_argument("text")
    note.add_argument("--why", default="")
    note.set_defaults(run=_note, task="")
    return parser


def _run(args: argparse.Namespace) -> int:
    """The command, in the worktree of its task."""
    if args.task and args.run is not _pair:  # the pair starts from the line that runs
        enter(args.task)
    run: Command = args.run
    return run(args)


def main(argv: list[str]) -> int:
    """Run one command; what it refuses is one [FAIL] line.

    Args:
        argv: the command line without the program.
    Returns:
        The exit code.
    """
    args = _parser().parse_args(argv)
    try:
        return _parallel.refusing(lambda: _run(args))
    except Halt as exc:
        say("FAIL", str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
