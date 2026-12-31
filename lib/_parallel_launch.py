#!/usr/bin/env python3
"""Start or join the second line of a pair (docs: parallel design, steps 11a, 11b and 13).

Usage: make parallel-start T=N.M|ISS-n [FOR=<login>]
       make parallel-join T=N.M|ISS-n
       python3 _parallel_launch.py start <N.M|ISS-n> [--for <login>]
       python3 _parallel_launch.py join <N.M|ISS-n>

From the worktree of the line in progress: check the pair, make the worktree of the new
line next to the repository, install the harness in it, register the pair, create its
branch from origin/main, take its place and open its session (a herdr tab, or the command
to run by hand). With FOR= someone else, the pair is only registered: they join it.

join does the same for a line that is already registered: on another machine, or on this
one to do an abandoned line again.

An issue is also claimed, in its new worktree and before it takes its place: `_issue.start`
makes its branch and its header. What takes the worktree back gives the claim back first.

The rules are those of `_parallel_pair` (register, join). A command that died half way is
run again: it goes on from what there is. A step that fails takes back the worktree and
the branch it made, but only once origin is seen not to have their token. Only one run at
a time prepares, takes back or opens the session of a line.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import _harness
import _issue
import _parallel
import _parallel_pair as pair
import _parallel_registry as registry
import _session_launch
import _workflow
from _parallel import Pair, Refusal, Refused
from _status import say

INSTALL = Path(__file__).resolve().parents[1] / "install.sh"
VARIABLES = ("T", "FOR")
# What a `make` passes to its children: the one that install.sh runs is another command.
MAKE_ENV = ("MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES", "MAKELEVEL", *VARIABLES)
OPENED = "harness-parallel-tab"  # in the git dir of the new worktree: do not open two
HERDR_TIMEOUT = 30
USAGE = (
    "usage: make parallel-start T=N.M [FOR=<login>] | make parallel-join T=N.M "
    "(or T=ISS-n, an issue)"
)


def _git(*args: str, where: Path | None = None) -> str:
    res = registry._git(*(("-C", str(where)) if where else ()), *args)
    if res.returncode != 0:
        raise registry.RegistryError(
            f"git {' '.join(args[:2])} failed: {' '.join(res.stderr.split())}",
            "fix it and run the same command again",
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
        problems = _parallel.migrates_problems(data) or _turn_problems(wanted)
    if problems:
        raise Refused(*problems)
    if _is_issue(wanted.new) and not wanted.owner:  # what its claim refuses in this clone
        _issue.require_only({_git("branch", "--show-current")})


def _is_issue(line: str) -> bool:
    return bool(_harness.RE_ISSUE_ID.match(line))


def _turn_problems(wanted: Pair) -> list[Refusal]:
    """Only a pair of tasks skips others (D7): out of its turn, a task beside an issue could
    never be kicked off."""
    task = _harness._task(wanted.new)
    if task is None or not _is_issue(wanted.running):
        return []
    waiting = _harness._open_before(wanted.new, str(task["phase"]))
    if not waiting:
        return []
    return [
        Refusal(
            f"task {wanted.new} goes after task {waiting[0]}, which is not closed, and beside "
            "an issue no task is skipped",
            f"start {waiting[0]} instead",
        )
    ]


# ── one run at a time ────────────────────────────────────────────────────────


@contextlib.contextmanager
def _locked(line: str) -> Iterator[None]:
    """One run at a time for the worktree of <line>: what one takes back or opens, no other
    is preparing. The system drops the lock when its process ends, however it ends."""
    common = Path(_git("rev-parse", "--git-common-dir")).resolve()
    with (common / f"harness-parallel-{line}.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            say("WARN", f"parallel: waiting for another run on {line} to end")
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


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


def _own_claim(line: str, project: Path) -> _issue.Item | None:
    """The claim that the worktree of <project> has of the issue <line>."""
    if not _is_issue(line) or not project.is_dir():
        return None
    with contextlib.chdir(project):
        return _issue._load_claim(_issue._number(line))


def _changes(path: Path, line: str) -> list[str]:
    """`git status` of that worktree, without the header that the claim of <line> writes."""
    prefix = _git("rev-parse", "--show-prefix")
    claim = _own_claim(line, path / prefix)
    header = f"?? {prefix}{claim['header']}" if claim else ""
    rows = _git("status", "--porcelain", "--untracked-files=all", where=path).splitlines()
    return [row for row in rows if row != header]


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
    if _changes(path, line):  # install.sh writes over some files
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
            "fix it and run the same command again",
        )
    claude_md = project / "CLAUDE.md"
    imported = claude_md.is_file() and _workflow.imports(
        claude_md.read_text("utf-8", errors="replace"), _workflow.IMPORT
    )
    for name, there in (
        ("harness/", (project / "harness").is_dir()),
        (".claude/settings.json", (project / ".claude/settings.json").is_file()),
        (_workflow.COPY, not imported or _workflow.in_sync(project)),
    ):
        if not there:
            raise _refuse(
                f"there is no {name} in {project} after install.sh",
                "no session works there without it: fix the toolkit and run it again",
            )


def _require_unchanged(path: Path, line: str) -> None:
    changed = _changes(path, line)
    if changed:
        files = ", ".join(row[3:] for row in changed)
        raise _refuse(
            f"install.sh changed files of the new worktree ({files})",
            "bring them up to date on main by a PR, then run the same command again",
        )


def _switch(branch: str, resumes: bool) -> None:
    """To the branch of the new line, at origin/main while it has no commit of its own:
    only the clone that <resumes> an attempt it already has goes on with commits."""
    base = f"refs/remotes/{_issue.BASE}"
    current = _git("branch", "--show-current") == branch
    if not current and not _git("branch", "--list", branch):
        _git("switch", "--quiet", "--no-track", "-c", branch, base)
        return
    behind = (
        registry._git("merge-base", "--is-ancestor", f"refs/heads/{branch}", base).returncode == 0
    )
    if not behind and not (current and resumes):
        raise _refuse(f"branch {branch} already has commits of its own", "delete or rename it")
    if not current:
        _git("switch", "--quiet", branch)
    if behind:
        _git("merge", "--quiet", "--ff-only", base)


def _has_token(project: Path, entry: registry.Line | None) -> bool:
    """Whether that worktree has the attempt that holds the place now."""
    if entry is None or entry.state not in pair.TAKEN or not project.is_dir():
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


def _branch_names() -> set[str]:
    return set(_git("for-each-ref", "refs/heads", "--format=%(refname:strip=2)").splitlines())


def _give_claim_back(line: str, project: Path) -> str:
    """Why the claim of that worktree is still there, "" when it has none any more."""
    if _own_claim(line, project) is None:
        return ""
    try:
        with contextlib.chdir(project):
            _issue.give_back(_issue._number(line))
    except _issue.IssueError as exc:
        return " ".join(str(exc).split())
    return ""


def _take_back(line: str, path: Path, project: Path, before: set[str]) -> None:
    """The worktree this run made, and its branch unless it was there <before>."""
    if _may_have_our_token(line, project):
        say("WARN", f"parallel: {path} is kept: origin may have its token; run it again")
        return
    claimed = _give_claim_back(line, project)
    if claimed:
        say(
            "WARN",
            f"parallel: {path} is kept: it has the claim of {line} ({claimed}); run it again",
        )
        return
    branch = _worktrees().get(path.resolve(), "")
    removed = registry._git("worktree", "remove", "--force", str(path))
    if removed.returncode != 0:
        say("WARN", f"parallel: {path} could not be removed: {' '.join(removed.stderr.split())}")
        return
    made = branch and branch not in before
    if made and registry._git("branch", "--quiet", "-D", branch).returncode != 0:
        say("WARN", f"parallel: branch {branch} is still here: git branch -D {branch}")
    say("WARN", f"parallel: {path} is removed: origin does not have its token")


def _claim(line: str) -> None:
    """The issue is of this worktree: its claim, its branch and its header."""
    n = _issue._number(line)
    claim = _issue._load_claim(n)
    if claim and claim.get("releasing"):  # an earlier run could not finish giving it back
        _issue.give_back(n)
    _issue.start(n)


def _join(line: str, branch: str, project: Path, resumes: bool = False) -> None:
    with contextlib.chdir(project):
        if not _is_issue(line):
            _switch(branch, resumes)
        elif not resumes:  # whoever has the place claimed it before; its PR drops the claim
            _claim(line)
        pair.join(line, resumes=resumes)


def _register_and_join(wanted: Pair, project: Path, resumes: bool = False) -> None:
    pair.register(wanted)
    entry = _registered(wanted)
    if entry is None:
        raise _refuse(f"{wanted.new} is not in the pair any more", "look at the pair again")
    _join(wanted.new, entry.branch, project, resumes)


def _set_up(line: str, path: Path, project: Path, attach: Callable[[], None]) -> None:
    """The worktree of <line> with the harness, and <attach> it to the pair."""
    before = _branch_names()
    created = _add_worktree(path, line)
    try:
        _install(path, project)
        _require_unchanged(path, line)
        attach()
    except Exception:
        if created:
            _take_back(line, path, project, before)
        raise


# ── its session ──────────────────────────────────────────────────────────────


def _unit(line: str) -> _session_launch.Unit:
    """An issue is in the plan from its first `make plan` on: until then, what its claim says."""
    if not _is_issue(line) or _harness._issue(line):
        return _session_launch.unit(line)
    claim = _issue._load_claim(_issue._number(line))
    title = str(claim["issue"]["title"]) if claim else ""
    return _session_launch.Unit(line, "issue", title, ())


def _command_line(line: str, project: Path) -> str:
    """The launch command of `harness/session_launch.sh`, for the new worktree."""
    with contextlib.chdir(project):
        target = _unit(line)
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


def _place(line: str) -> tuple[Path, Path]:
    """The worktree of <line> and the project root in it."""
    path = _worktree_path(line)
    return path, path / _git("rev-parse", "--show-prefix")


def _start(running: str, line: str, person: str) -> int:
    pair._fetch()
    me = _issue._me()
    other = "" if person.casefold() == me.casefold() else person
    wanted = Pair(running, line, other)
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
    path, project = _place(line)
    if _has_token(project, entry):
        _register_and_join(wanted, project, resumes=True)
    else:
        _set_up(line, path, project, lambda: _register_and_join(wanted, project))
    _open_session(line, project)
    return 0


def start(line: str, person: str = "") -> int:
    pair._require_project()
    running = _running(line)
    with _locked(line):
        return _start(running, line, person)


# ── join ─────────────────────────────────────────────────────────────────────


def _reserved() -> registry.Registry:
    before = registry.read()
    if before is None:
        raise registry.RegistryError(
            pair.NO_PAIR, "whoever runs the other line registers the pair first"
        )
    return before.registry


def _claim_problems(found: registry.Registry, line: str, project: Path, me: str) -> list[Refusal]:
    """What the claim of an issue would refuse, unless that worktree already has it."""
    if not _is_issue(line) or _own_claim(line, project):
        return []
    origin = _parallel.Origin(_parallel._origin_refs(), ())
    problems = _parallel._check_new_issue(_issue._number(line), origin, me)
    if not problems:
        _issue.require_only({entry.branch for entry in found.lines})
    return problems


def _join_line(line: str) -> int:
    pair._fetch()
    found = _reserved()
    entry = pair._entry(found, line)
    path, project = _place(line)
    if _has_token(project, entry):
        _join(line, entry.branch, project, resumes=True)
    else:  # asked before there is a worktree to take back
        me = _issue._me()
        problems = pair._join_problems(found, line, me, pair._shared_host())
        problems = problems or _claim_problems(found, line, project, me)
        if problems:
            raise Refused(*problems)
        _set_up(line, path, project, lambda: _join(line, entry.branch, project))
    _open_session(line, project)
    return 0


def join(line: str) -> int:
    pair._require_project()
    with _locked(line):
        return _join_line(line)


# ── command line ─────────────────────────────────────────────────────────────


def _command(argv: list[str]) -> Callable[[], int] | None:
    if argv in (["make"], ["make-join"]):  # the variables of the recipe, never in a shell
        line, person = (os.environ.get(name, "") for name in VARIABLES)
        verb = "join" if argv == ["make-join"] else "start"
        argv = [verb, line, *(("--for", person) if person else ())]
    match argv:
        case [_, line, *_] if not registry.RE_LINE.fullmatch(line) or line.startswith("ISS-0"):
            return None  # ISS-014 would be another line, with the claim of ISS-14
        case ["join", line]:
            return lambda: join(line)
        case ["start", line]:
            return lambda: start(line)
        case ["start", line, "--for", person] if registry.RE_OWNER.fullmatch(person):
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
