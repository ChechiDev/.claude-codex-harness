#!/usr/bin/env python3
"""Start the second line of a pair on this machine (docs: parallel design, step 11a).

Usage: make parallel-start T=N.M [FOR=<login>]
       python3 _parallel_launch.py start <N.M> [--for <login>]

From the worktree of the line in progress: check the pair, make the worktree of the new
line next to the repository, install the harness in it, register the pair, create its
branch from origin/main, take its place and open its session (a herdr tab, or the command
to run by hand). With FOR= someone else, the pair is only registered: they join it.

The rules are those of `_parallel_pair` (register, join). A command that died half way is
run again: it goes on from what there is. A step that fails takes back the worktree and
the branch it made, but only once origin is seen not to have their token.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import _config
import _issue
import _parallel
import _parallel_pair as pair
import _parallel_registry as registry
import _session_launch
from _parallel import Pair, Refusal, Refused
from _status import say

INSTALL = Path(__file__).resolve().parents[1] / "install.sh"
VARIABLES = ("T", "FOR")
# What a `make` passes to its children: the one that install.sh runs is another command.
MAKE_ENV = ("MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES", "MAKELEVEL", *VARIABLES)
OPENED = "harness-parallel-tab"  # in the git dir of the new worktree: do not open two
HERDR_TIMEOUT = 30
USAGE = "usage: make parallel-start T=N.M [FOR=<login>]"


def _git(*args: str, where: Path | None = None) -> str:
    res = registry._git(*(("-C", str(where)) if where else ()), *args)
    if res.returncode != 0:
        raise registry.RegistryError(
            f"git {' '.join(args[:2])} failed: {' '.join(res.stderr.split())}",
            "fix it and run make parallel-start again",
        )
    return res.stdout.rstrip("\n")


def _refuse(reason: str, action: str) -> Refused:
    return Refused(Refusal(reason, action))


# ── before anything is made ──────────────────────────────────────────────────


def _running(line: str) -> str:
    """The line of the branch this is run from."""
    branch = _git("branch", "--show-current")
    running = _parallel.Branches(_config.load(Path.cwd())).owner(branch)
    if running is None or running == line:
        raise _refuse(
            f"branch '{branch}' is not that of another line",
            "run it in the worktree of the line in progress",
        )
    return running


def _registered(wanted: Pair) -> registry.Line | None:
    """The entry of the new line, when origin already has this very pair."""
    before = registry.read()
    if before is None or {line.id for line in before.registry.lines} != set(wanted.lines):
        return None
    return before.registry.line(wanted.new)


def _require_startable(wanted: Pair) -> None:
    """What `register` would refuse, asked before there is a worktree to take back."""
    problems = _parallel.problems_of(wanted)
    if not problems:
        data = _parallel.published_data(wanted.running)
        problems = _parallel.migrates_problems(data)
    if problems:
        raise Refused(*problems)


# ── the worktree of the new line ─────────────────────────────────────────────


def _worktrees() -> dict[Path, str]:
    """Every worktree of this repository and its branch ("" detached), the main one first."""
    found: dict[Path, str] = {}
    path = Path()
    for row in _git("worktree", "list", "--porcelain").splitlines():
        name, _, value = row.partition(" ")
        if name == "worktree":
            path = Path(value)
            found[path] = ""
        elif name == "branch":
            found[path] = value.removeprefix("refs/heads/")
    return found


def _worktree_path(line: str) -> Path:
    main = next(iter(_worktrees()))
    return main.with_name(f"{main.name}-{line}")


def _has_own_commits(path: Path) -> bool:
    base = f"refs/remotes/{_issue.BASE}"
    res = registry._git("-C", str(path), "merge-base", "--is-ancestor", "HEAD", base)
    return res.returncode != 0


def _add_worktree(path: Path, line: str) -> bool:
    """A detached worktree at origin/main: the branch comes once the pair is registered,
    whose rules refuse a new task that already has one. False when it was there."""
    if not os.path.lexists(path):
        _git("worktree", "add", "--quiet", "--detach", str(path), f"refs/remotes/{_issue.BASE}")
        return True
    branches = _parallel.Branches(_config.load(Path.cwd()))
    branch = _worktrees().get(path.resolve())
    if branch is None or (branch and branches.owner(branch) != line):
        raise _refuse(f"{path} is in the way: it is not the worktree of {line}", "move it away")
    if not branch and _has_own_commits(path):  # leaving them detached would lose them
        raise _refuse(f"{path} has commits of its own", "put them on a branch and move it away")
    if _git("status", "--porcelain", where=path):  # install.sh writes over some files
        raise _refuse(f"{path} has uncommitted changes", "commit them there or move them away")
    return False


def _language(project: Path) -> list[str]:
    """The templates the project was installed with: install.sh takes python by default."""
    try:
        record = json.loads((project / ".harness/templates.json").read_text("utf-8"))
    except FileNotFoundError:
        return []
    return ["--lang", "c"] if record["set"] == "templates-c" else []


def _install(path: Path, project: Path) -> None:
    env = {
        name: value
        for name, value in os.environ.items()
        # -E of the recipe does not reach the python3 that install.sh runs.
        if name not in MAKE_ENV and not name.startswith("PYTHON")
    }
    res = subprocess.run(
        ["bash", str(INSTALL), str(project), *_language(project)],
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode != 0:
        print(res.stdout + res.stderr, file=sys.stderr)
        raise _refuse(
            f"install.sh failed in {project} (its output is above)",
            "fix it and run make parallel-start again",
        )
    for name, there in (
        ("harness/", (project / "harness").is_dir()),
        (".claude/settings.json", (project / ".claude/settings.json").is_file()),
    ):
        if not there:
            raise _refuse(
                f"there is no {name} in {project} after install.sh",
                "no session works there without it: fix the toolkit and run it again",
            )
    changed = _git("status", "--porcelain", where=path)
    if changed:
        files = ", ".join(row[3:] for row in changed.splitlines())
        raise _refuse(
            f"install.sh changed files of the new worktree ({files})",
            "bring them up to date on main by a PR, then run make parallel-start again",
        )


def _switch(branch: str) -> None:
    """To the branch of the new line, at origin/main while it has no commit of its own."""
    base = f"refs/remotes/{_issue.BASE}"
    current = _git("branch", "--show-current") == branch
    if not current and not _git("branch", "--list", branch):
        _git("switch", "--quiet", "--no-track", "-c", branch, base)
        return
    behind = registry._git("merge-base", "--is-ancestor", branch, base).returncode == 0
    if not current:
        if not behind:
            raise _refuse(f"branch {branch} already has commits of its own", "delete or rename it")
        _git("switch", "--quiet", branch)
    if behind:
        _git("merge", "--quiet", "--ff-only", base)


def _has_token(project: Path, entry: registry.Line | None) -> bool:
    if entry is None or not project.is_dir():
        return False
    with contextlib.chdir(project):
        return registry.is_mine(entry)


def _may_have_our_token(line: str, project: Path) -> bool:
    """Only an answer of origin without it says no."""
    try:
        with contextlib.chdir(project):
            found = registry.read()
            entry = found.registry.line(line) if found else None
            return entry is not None and registry.is_mine(entry)
    except (registry.RegistryError, OSError):
        return True


def _take_back(line: str, path: Path, project: Path) -> None:
    if _may_have_our_token(line, project):
        say("WARN", f"parallel: {path} is kept: origin may have its token; run it again")
        return
    branch = _worktrees().get(path.resolve(), "")
    removed = registry._git("worktree", "remove", "--force", str(path))
    if removed.returncode != 0:
        say("WARN", f"parallel: {path} could not be removed: {' '.join(removed.stderr.split())}")
        return
    if branch and registry._git("branch", "--quiet", "-D", branch).returncode != 0:
        say("WARN", f"parallel: branch {branch} is still here: git branch -D {branch}")
    say("WARN", f"parallel: {path} is removed: origin does not have its token")


def _register_and_join(wanted: Pair, project: Path) -> None:
    pair.register(wanted)
    entry = _registered(wanted)
    if entry is None:
        raise _refuse(f"{wanted.new} is not in the pair any more", "look at the pair again")
    with contextlib.chdir(project):
        _switch(entry.branch)
        pair.join(wanted.new)


def _set_up(wanted: Pair, path: Path, project: Path) -> None:
    created = _add_worktree(path, wanted.new)
    try:
        _install(path, project)
        _register_and_join(wanted, project)
    except Exception:
        if created:
            _take_back(wanted.new, path, project)
        raise


# ── its session ──────────────────────────────────────────────────────────────


def _command_line(line: str, project: Path) -> str:
    """The launch command of `harness/session_launch.sh`, for the new worktree."""
    with contextlib.chdir(project):
        target = _session_launch.unit(line)
        choice = _session_launch.resolve(target, _config.load(Path.cwd()))
    words = _session_launch.argv(choice, _session_launch.default_prompt(target))
    return _session_launch.command_line(words, project)


def _herdr(*args: str) -> str:
    res = subprocess.run(
        ["herdr", *args], capture_output=True, text=True, check=False, timeout=HERDR_TIMEOUT
    )
    if res.returncode != 0:
        raise OSError(" ".join(res.stderr.split()) or f"herdr exit {res.returncode}")
    return res.stdout


def _new_tab(line: str, project: Path) -> str:
    workspace = os.environ.get("HERDR_WORKSPACE_ID", "")
    where = ("--workspace", workspace) if workspace else ()
    made = _herdr("tab", "create", "--cwd", str(project), "--label", line, "--no-focus", *where)
    return str(json.loads(made)["result"]["root_pane"]["pane_id"])


HERDR_ERRORS = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


def _run_in_tab(line: str, project: Path, command: str, marker: Path) -> None:
    by_hand = f"open it by hand: {command}"
    try:
        pane = _new_tab(line, project)
        marker.touch()  # from here on it may be running, answered or not: never two
        _herdr("pane", "run", pane, command)
    except HERDR_ERRORS as exc:
        if marker.exists():
            by_hand = f"look at the tab {line}; only if nothing runs there, {by_hand}"
        say("WARN", f"parallel: herdr did not open the session ({exc}); {by_hand}")
        return
    say("OK", f"parallel: the session of {line} is running in a herdr tab")


def _open_session(line: str, project: Path) -> None:
    command = _command_line(line, project)
    marker = project / _git("rev-parse", "--git-path", OPENED, where=project)
    if marker.exists():
        say(
            "OK",
            f"parallel: the session of {line} may be running: look at the tab {line}; only if "
            f"nothing runs there, open it by hand: {command}",
        )
    elif os.environ.get("HERDR_ENV") != "1" or not shutil.which("herdr"):
        say("OK", f"parallel: no herdr here; open it by hand: {command}")
    else:
        _run_in_tab(line, project, command, marker)


# ── start ────────────────────────────────────────────────────────────────────


def start(line: str, person: str = "") -> int:
    pair._require_project()
    pair._fetch()
    me = _issue._me()
    other = "" if person.casefold() == me.casefold() else person
    wanted = Pair(_running(line), line, other)
    entry = _registered(wanted)
    if entry is None:
        _require_startable(wanted)
    elif person and person.casefold() != entry.owner.casefold():
        raise _refuse(f"{line} is reserved for {entry.owner}", "run it without FOR=")
    owner = entry.owner if entry else other or me
    if owner.casefold() != me.casefold():
        pair.register(wanted)
        say("OK", f"parallel: {owner} runs, in their clone: make parallel-join T={line}")
        return 0
    path = _worktree_path(line)
    project = path / _git("rev-parse", "--show-prefix")
    if _has_token(project, entry):
        _register_and_join(wanted, project)
    else:
        _set_up(wanted, path, project)
    _open_session(line, project)
    return 0


# ── command line ─────────────────────────────────────────────────────────────


def _command(argv: list[str]) -> Callable[[], int] | None:
    if argv == ["make"]:  # the variables of the recipe, which never go through a shell
        line, person = (os.environ.get(name, "") for name in VARIABLES)
        argv = ["start", line, *(("--for", person) if person else ())]
    match argv:
        case ["start", line, *rest] if registry.RE_LINE.fullmatch(line):
            if line.startswith("ISS-"):
                return None  # an issue in a pair comes with step 13
            match rest:
                case []:
                    return lambda: start(line)
                case ["--for", person] if registry.RE_OWNER.fullmatch(person):
                    return lambda: start(line, person)
    return None


def main(argv: list[str]) -> int:
    command = _command(argv)
    if command is None:
        print(USAGE, file=sys.stderr)
        return 2
    return _parallel.refusing(command)


if __name__ == "__main__":
    # Every git below, also those of the other modules: the history that other clones see.
    os.environ.update(GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE=os.devnull)
    raise SystemExit(main(sys.argv[1:]))
