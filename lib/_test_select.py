#!/usr/bin/env python3
"""The tests a subtask step runs (tiered suite): those of its task and the touched ones.

A project turns it on by declaring an empty `TEST_FILES` in its Makefile and passing it on
to its tests; without that declaration nothing here applies and every check is the full
one. `run_check.sh --subset <task>` asks this script for the list and hands it to `make
check` as TEST_FILES. Lint, types, dependencies and check.sh always run whole, and a
partial green is its own record (_green_seal.py): task-close, phase-close, the issue gate,
the PR and a manual commit need the full one.

The list, file by file:
  - the test of every acceptance criterion of every subtask of the task;
  - the tests that the close commits of its done subtasks touched;
  - the tests that differ from HEAD now, untracked ones included;
  - once its own oracle is sealed, the `reruns:` of the subtask itself: the task gate left them
    out because this subtask repairs them, so its code gate and its close have to run them.

Any doubt means the full suite: a change that is not production code, a note or a plain
test (configuration, conftest.py, fixtures, tests/support, a deleted test, a file nobody
declared), a test that should exist and does not, a done subtask without its close commit
(but the one that is being closed),
an issue (it has no close gate that runs the rest), a C project, or a Makefile whose
`verify` does not pass every file on.

  select <N.M.K|N.M> [--without <a,b>]
              exit 0  the files, one per line
              exit 3  the full suite, with the reason
              exit 4  the project does not declare TEST_FILES (prints nothing)
              exit 5  the full suite, with the reason, and no saved green stands for it:
                      git ignores a file a test may read, so no record describes it
              --without: files the caller leaves out of its run. pytest runs a file named
              on its command line whatever --ignore says.
  active      exit 4 when the project does not declare TEST_FILES for sure, 0 when it does
              or may (a declaration under a condition, a Makefile that cannot be read)
  on          exit 0 only when a partial check is possible: TEST_FILES declared, no doubt
  commit      the commit that the tree is exactly, progress/ apart; exit 1 when a change is
              not committed, or git ignores or hides one a test may read
  red-close <N.M>
              exit 0 when the last task-close of the task had a red check that counts: on a
              commit of this branch (written by review_with_codex.sh)
  left-out    the targets of the tests that `make test` leaves out (TEST_SELECT deselects the
              integration or the e2e marker; another marker is the project's own), one per
              line, for the task-close: none when the tiered suite is off, or `make verify`
              runs them all. Exit 3, with the reason, when one of them has no target that
              make can run
  adds        exit 0 when the makefiles declare TEST_FILES, under a condition too, and 4 when
              they do not: then the task-close asks for left-out, and an inherited
              TEST_SELECT is dropped
  current     the one leaf in progress; exit 1 when there is none, or more than one
  unselected <a,b>
              the sealed oracles that are not in that list, comma separated: a partial run
              is no evidence about them (_oracle.py evidence --expect-red)
"""

from __future__ import annotations

import ast
import functools
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import _expect_red
import _harness
import _oracle

VARIABLE = "TEST_FILES"
SELECT = "TEST_SELECT"
MARKERS = ("integration", "e2e")  # make test-<marker> runs its tests
EXIT_FULL, EXIT_OFF, EXIT_FRESH = 3, 4, 5
RE_TASK = re.compile(r"\d+\.\d+")
RE_SUBTASK = re.compile(r"(\d+\.\d+)\.\d+")
# An empty assignment in the text of a makefile, whatever condition or target it is under.
RE_DECLARATION = re.compile(
    rf"^([^#=]*[^#=\w])?{VARIABLE}[ \t]*(:|::|:::|[?]|[+])?=[ \t)]*(#.*)?$", re.MULTILINE
)
RE_MADE = re.compile(r"^\S+:\d+: (?:update )?target '([^']+)' ", re.MULTILINE)  # make --trace
# A step in another folder, or with another makefile.
RE_ELSEWHERE = re.compile(
    r"(?:^|[\s;&|(])(?:-C|--directory|cd\s)|make\b[^\n;&|]*\s(?:-[A-Za-z]*[fC]|--file|--makefile)",
    re.MULTILINE,
)
RE_SELECT = re.compile(
    rf"^(?:[^#=\n]*[^#=\w\n])?{SELECT}[ \t]*(?::{{1,3}}|[?+])?=([^#\n]*)", re.MULTILINE
)
DEFAULT_MAKEFILES = ("GNUmakefile", "makefile", "Makefile")
RE_INCLUDE = re.compile(r"^\s*(?:-|s)?include\s+([^#\n]+)", re.MULTILINE)
# What ends a command in a dry run, and the options that never take the next word. After
# any other one a file may be its value (--cov <file>), so it does not count as passed on.
SHELL_BREAKS = "();<>|&"
RE_FLAG = re.compile(
    r"-[qvxsl]+|-[rn]\w+|-\w=.*|--[\w-]+=.*"
    r"|--(?:no-cov|no-header|no-summary|strict|strict-markers|strict-config|exitfirst|quiet|verbose)"
)
PRINTS = frozenset({"echo", "printf", ":"})
# What a check goes through (harness.mk): check, check under the lock, verify. A makefile
# may look at the goal or at the depth.
GOALS = ("check", "verify", "test")
LEVELS = ("0", "1", "2")
STEPS = tuple((goal, level) for goal in GOALS for level in LEVELS)
RE_TEST_NAME = re.compile(r"test_.+\.py|.+_test\.py")
# Files whose change can reach any test, besides _oracle.selection_input.
LOCKS = ("uv.lock", "uv.toml", ".python-version")
CONFIG_NAMES = frozenset({*LOCKS, *_oracle.INI_FILES, _config.CONFIG_FILE})
CACHE_DIRS = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})
IGNORED_DIRS = _oracle.PRUNE | CACHE_DIRS
BUILT_DIRS = frozenset({"build", "dist", ".tox", ".nox", ".eggs"})
CLOSE_VERDICTS = ("TASK_CLOSE_APPROVED", "CHANGES_REQUESTED")
NOTE_SUFFIXES = frozenset({".md", ".json", ".sha256", ".msg"})
SHARED_DIRS = frozenset({"fixtures", "support"})  # under tests/; a fixtures/ anywhere
# What a subtask writes that no test depends on.
NOTES = ("docs/", "progress/", "changelog.d/")
SRC_DIRS = ("src", "include")
MAKE_TIMEOUT = 60
PROBES = ("current", "commit", "on", "active", "left-out", "adds")
RED_CLOSE = "harness-gate-runs/task-close-red_"  # git path, then the task


class FullSuiteError(Exception):
    """This run cannot be partial; the message says why."""


class UnknownIncludeError(FullSuiteError):
    """The makefiles have an include that nothing can follow."""


class NotDeclaredError(Exception):
    """The project does not declare TEST_FILES: the tiered suite is off."""


# ── the declaration in the Makefile ──────────────────────────────────────────


def _make(root: Path, *args: str, level: str = LEVELS[-1]) -> subprocess.CompletedProcess[str]:
    dropped = ("MAKE", "GNUMAKE", "PYTEST_")
    names = ("MFLAGS", "TESTS", VARIABLE, SELECT)
    env = {k: v for k, v in os.environ.items() if not k.startswith(dropped) and k not in names}
    # As in the check itself, but in a language that can be read here.
    env |= {"HARNESS_RUN_CHECK": "1", "MAKELEVEL": level, "LC_ALL": "C"}
    env.pop("HARNESS_CHECK_LOCK_HELD", None)
    if level != LEVELS[0]:
        env["HARNESS_CHECK_LOCK_HELD"] = "1"
    try:
        return subprocess.run(
            ["make", "--no-print-directory", *args], cwd=root, env=env, text=True,
            capture_output=True, check=False, timeout=MAKE_TIMEOUT, stdin=subprocess.DEVNULL,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FullSuiteError(f"make did not answer ({type(exc).__name__})") from exc


@functools.cache
def _variable(
    root: Path, name: str, goal: str = GOALS[0], level: str = LEVELS[0]
) -> tuple[str, str]:
    """(origin, value) of a make variable as the makefiles leave it when making <goal>."""
    ask = "__harness_variable__"
    show = f"{ask}: ; @: $(info {ask} $(origin {name}) [$({name})])"
    res = _make(root, "-s", f"--eval={show}", ask, f"MAKECMDGOALS={goal}", level=level)
    match = re.search(rf"^{ask} (\w+(?: \w+)?) \[(.*)\]$", res.stdout, re.MULTILINE)
    if res.returncode != 0 or match is None:
        raise FullSuiteError(f"make cannot say what {name} is")
    return match[1], match[2].strip()


def _makefile_text(root: Path, name: str) -> str:
    try:
        return (root / name).read_text().replace("\\\n", " ")
    except (OSError, ValueError) as exc:
        raise FullSuiteError(f"{name} cannot be read") from exc


@functools.cache
def _includes(root: Path) -> tuple[dict[str, str], tuple[str, ...]]:
    """({path: text} of every makefile the check may read, the include lines that nothing
    can follow, any but plain names): the ones make names and every include of theirs, the
    condition it is under not looked at. An optional one that does not exist has no text."""
    lists = [_variable(root, "MAKEFILE_LIST", goal, level)[1] for goal, level in STEPS]
    return _follow(root, sorted({name for names in lists for name in names.split()}))


def _follow(root: Path, pending: list[str]) -> tuple[dict[str, str], tuple[str, ...]]:
    found: dict[str, str] = {}
    # Make read them: one that is not there is a name with spaces, split.
    unknown = [name for name in pending if not (root / name).is_file()]
    while pending:
        name = os.path.normpath(pending.pop())
        if name in found:
            continue
        found[name] = _makefile_text(root, name) if (root / name).is_file() else ""
        for line in (line.strip() for line in RE_INCLUDE.findall(found[name])):
            if re.search(r"[$*?\[~\\]", line):
                unknown.append(line)
            else:
                pending += line.split()
    return found, tuple(unknown)


def _makefiles(root: Path) -> frozenset[str]:
    found, unknown = _includes(root)
    if unknown:
        raise UnknownIncludeError(f"nothing says which file `include {unknown[0]}` reads")
    return frozenset(found)


def declared(root: Path) -> bool:
    """TEST_FILES is assigned, empty, in the makefiles. A project that gives it a value of
    its own uses the name for something else. FullSuiteError when that cannot be told."""
    if not any((root / name).is_file() for name in DEFAULT_MAKEFILES):
        return False
    found = {_variable(root, VARIABLE, goal, level) == ("file", "") for goal, level in STEPS}
    if found == {True}:
        return True
    if len(found) > 1 or any(map(RE_DECLARATION.search, _includes(root)[0].values())):
        raise FullSuiteError(f"the Makefile declares {VARIABLE} only under a condition")
    _makefiles(root)  # raises when one may be out of sight
    return False


def _commands(dry_run: str) -> list[list[str]]:
    """The commands of a dry run, in words as the shell splits them, without comments."""
    commands: list[list[str]] = []
    for line in dry_run.replace("\\\n", " ").splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=SHELL_BREAKS)
        lexer.whitespace_split = True
        commands.append([])
        for word in lexer:
            if word and not word.strip(SHELL_BREAKS):
                commands.append([])
            else:
                commands[-1].append(word)
    return commands


def _test_arguments(dry_run: str) -> set[str]:
    """The words that are arguments of a pytest command: not the ones it prints, nor the
    options or what may be the value of one (--ignore=<file>, --cov <file>)."""
    try:
        commands = _commands(dry_run)
    except ValueError as exc:  # a quote that does not close on its line
        raise FullSuiteError("the recipe of make verify cannot be read") from exc
    found: set[str] = set()
    for words in commands:
        start = next((i for i, w in enumerate(words) if PurePosixPath(w).name == "pytest"), None)
        if start is None or PRINTS.intersection(words[:start]):
            continue
        before = ["", *words[start + 1 :]]
        found.update(
            word
            for last, word in zip(before, before[1:], strict=False)
            if not word.startswith("-") and (not last.startswith("-") or RE_FLAG.fullmatch(last))
        )
    return found


def _check_passed_on(root: Path, files: list[str]) -> None:
    """The dry run of `verify` gives every file to a pytest command. Which branch of a
    recipe runs is the project's own: this finds a list that is dropped or filtered."""
    res = _make(root, "-n", "verify", f"{VARIABLE}={' '.join(files)}")
    passed = _test_arguments(res.stdout)
    lost = [f for f in files if f not in passed]
    if res.returncode != 0 or lost:
        raise FullSuiteError(
            f"make verify does not pass {VARIABLE} on to pytest"
            + (f" ({', '.join(lost)})" if lost else "")
        )


# ── what changed ─────────────────────────────────────────────────────────────


def _git(root: Path, *args: str) -> str:
    res = _expect_red._git_out(root, *args)
    if res.returncode != 0:
        raise FullSuiteError(f"git {args[0]} failed")
    return res.stdout


def _names(out: str) -> list[str]:
    return [name for name in out.split("\0") if name]


def _inside(root: Path, names: Iterable[str]) -> list[str]:
    """Repository paths as project paths; one outside the project is a doubt."""
    prefix = _git(root, "rev-parse", "--show-prefix").strip()
    outside = [name for name in names if not name.startswith(prefix)]
    if outside:
        raise FullSuiteError(f"{outside[0]} changed outside the project")
    return [name.removeprefix(prefix) for name in names]


def _changed(root: Path) -> list[str]:
    """Every path that differs from HEAD: staged, unstaged, deleted or untracked."""
    if re.search(r"^([a-z]|S)", _git(root, "ls-files", "-v"), re.MULTILINE):
        raise FullSuiteError("files marked assume-unchanged or skip-worktree hide changes")
    diff = ("diff", "--name-only", "--no-renames", "--no-ext-diff", "--no-relative",
            "--ignore-submodules=none")  # fmt: skip
    found = {
        *_names(_git(root, *diff, "-z", "HEAD")),
        *_names(_git(root, *diff, "-z", "--cached", "HEAD")),
        *_names(_git(root, "ls-files", "-o", "--exclude-standard", "--full-name", "-z", ":/")),
    }
    return sorted({*_inside(root, sorted(found)), *_changed_config(root)})


def _changed_config(root: Path) -> list[str]:
    """Test configuration that differs from HEAD, or that git ignores."""
    changed = _expect_red.changed_config(root)
    if changed is None:
        raise FullSuiteError("the test configuration cannot be compared with HEAD")
    return [*changed, *_ignored(root)]


def _skipped(names: Iterable[str]) -> list[str]:
    """harness/ is the toolkit only at the root: deeper it is a folder like any other."""
    return [
        f":(exclude,glob){'' if name == 'harness' else '**/'}{name}/**" for name in sorted(names)
    ]


def _is_installed(rel: str, virtualenvs: list[PurePosixPath]) -> bool:
    """In the site-packages of a virtualenv; beside its pyvenv.cfg a test is one of ours."""
    path = PurePosixPath(rel)
    return any(
        path.is_relative_to(env)
        and path.relative_to(env).parts[0] in {"lib", "lib64", "Lib"}
        and "site-packages" in path.relative_to(env).parts[1:3]
        for env in virtualenvs
    )


def _ignored(root: Path) -> list[str]:
    """What git ignores among the files a test may read, installed or generated code aside.
    Nothing says whether they changed, and no green record describes them."""
    makefiles = [name for name in _makefiles(root) if not name.startswith("harness/")]
    wanted = (*LOCKS, *sorted(_oracle.SELECTION_FILES), *makefiles,
              ":(glob)**/conftest.py", ":(glob)**/fixtures/**")  # fmt: skip
    elsewhere = (":(glob)**/test_*.py", ":(glob)**/*_test.py")
    ignored = ("ls-files", "-o", "-i", "--exclude-standard", "-z", "--")
    marks = _names(_git(root, *ignored, ":(glob)**/pyvenv.cfg"))
    virtualenvs = [PurePosixPath(mark).parent for mark in marks]
    tests = _names(_git(root, *ignored, *elsewhere, *_skipped(IGNORED_DIRS | BUILT_DIRS)))
    return sorted(
        {
            *_names(_git(root, *ignored, *wanted, *_skipped(IGNORED_DIRS))),
            *(rel for rel in tests if not _is_installed(rel, virtualenvs)),
            # Under tests/ only what tools write: pytest collects a folder of any other name.
            *_names(_git(root, *ignored, "tests", *_skipped(CACHE_DIRS))),
        }
    )


def _is_test(rel: str) -> bool:
    path = PurePosixPath(rel)
    return (
        path.parts[0] == "tests"
        and RE_TEST_NAME.fullmatch(path.name) is not None
        and not SHARED_DIRS.intersection(path.parts)
    )


def _is_test_elsewhere(rel: str) -> bool:
    """A test, or a file beside tests, out of tests/: pytest may collect it, and no list
    names it."""
    path = PurePosixPath(rel)
    return not _is_test(rel) and (
        RE_TEST_NAME.fullmatch(path.name) is not None or "tests" in path.parts[1:-1]
    )


def _is_config(rel: str) -> bool:
    path = PurePosixPath(rel)
    return (
        path.name in CONFIG_NAMES or "fixtures" in path.parts[:-1] or _oracle.selection_input(rel)
    )


def _is_code_or_note(rel: str, production: tuple[str, ...], own: frozenset[str]) -> bool:
    return (
        rel in own
        or rel == _harness.FEATURES_FILE.as_posix()
        or rel.startswith((*NOTES, *(f"{folder}/" for folder in production)))
        or ("/" not in rel and rel.endswith(".md"))
    )


def _touched(root: Path, leaves: list[_harness.Item]) -> set[str]:
    """The tests in the diff. Any other change has to be one no other test depends on
    beyond what the user accepted (production code: task-close runs the rest)."""
    try:
        production = _config.load(root).src_dirs or SRC_DIRS
    except _config.ConfigError as exc:
        raise FullSuiteError(f"{_config.CONFIG_FILE} cannot be read") from exc
    own = frozenset(f for leaf in leaves for f in _harness.leaf_files(str(leaf["id"])) or [])
    makefiles = _makefiles(root)
    if hidden := _ignored(root):  # no record would tell its next change
        raise FullSuiteError(f"{hidden[0]} is ignored by git: it can reach any test")
    tests = set()
    for rel in _changed(root):
        if _is_config(rel) or _is_test_elsewhere(rel) or rel in makefiles:
            raise FullSuiteError(f"{rel} changed: it can reach any test")
        if _is_test(rel):
            tests.add(rel)
        elif rel.startswith("tests/") or not _is_code_or_note(rel, production, own):
            raise FullSuiteError(f"{rel} changed: it can reach any test")
    return tests


# ── the tests of the task ────────────────────────────────────────────────────


def _done_in_head(root: Path, sid: str) -> bool:
    try:
        data = json.loads(_git(root, "show", f"HEAD:./{_harness.FEATURES_FILE.as_posix()}"))
        return any(leaf["id"] == sid and leaf["status"] == "done" for leaf in _harness.leaves(data))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise FullSuiteError("the plan of the last commit cannot be read") from exc


def _closed(root: Path, leaves: list[_harness.Item], target: str) -> set[str]:
    """The tests that the close commits of the done subtasks touched. One that is gone since then
    is left in: it is a doubt, but after a red task-close whose full check ran without it: the
    subtask that repairs that would have no way out. The target itself may be done with no
    commit yet: its close checks the tree before it commits, and what it touched is in the diff.
    """
    tests: set[str] = set()
    for sid in (str(leaf["id"]) for leaf in leaves if leaf["status"] == "done"):
        commits = _harness.tagged_commits(sid)
        if not commits and sid == target and not _done_in_head(root, sid):
            continue
        if not commits:
            raise FullSuiteError(f"{sid} is done and has no close commit")
        show = ("show", "--format=", "--name-only", "--no-renames", "--relative", "-m", "-z")
        names = _names(_git(root, *show, *commits))
        tests.update(rel for rel in names if _is_test(rel))
    gone = {rel for rel in tests if not os.path.lexists(root / rel)}
    task = ".".join(target.split(".")[:2])
    if gone and last_close(root, task) == "red":
        for commit in ("HEAD", _close_note(root, task)):
            gone -= set(_names(_git(root, "ls-tree", "-r", "-z", "--name-only", commit)))
        tests -= gone
    return tests


def _declared_tests(root: Path, leaf: _harness.Item) -> set[str]:
    """The test files of its criteria. One not written yet is no doubt before its plan gate
    seals it; afterwards it has to be there."""
    sid = str(leaf["id"])
    written = leaf["status"] in _harness.STARTED | {"baseline"} and (
        leaf["status"] != "in_progress" or (root / f"progress/acceptance_{sid}.sha256").is_file()
    )
    if not leaf["acceptance"]:
        raise FullSuiteError(f"{sid} has no acceptance criterion")
    tests = set()
    for criterion in leaf["acceptance"]:
        rel = _harness._normalize(str(criterion.get("test") or "").split("::", 1)[0].strip())
        if not rel or ".." in PurePosixPath(rel).parts or not _is_test(rel):
            raise FullSuiteError(f"{sid} {criterion.get('id')} names no test file under tests/")
        if (root / rel).is_file():
            tests.add(rel)
        elif written:
            raise FullSuiteError(f"{rel} of {sid} does not exist")
    return tests


def _repaired_tests(root: Path, leaf: _harness.Item) -> set[str]:
    """Its `reruns:`, once sealed: before its plan gate rewrites the migrated ones, they are red."""
    if not (root / f"progress/acceptance_{leaf['id']}.sha256").is_file():
        return set()
    return {_harness._normalize(str(rel)) for rel in leaf.get("reruns") or []}


def _task_leaves(target: str) -> list[_harness.Item]:
    match = RE_SUBTASK.fullmatch(target)
    task = match[1] if match else target
    if not RE_TASK.fullmatch(task):
        raise FullSuiteError(f"'{target}' is not a task: only a task has its own tests")
    try:
        leaves = _harness._task_leaves(task)
    except (OSError, ValueError, KeyError) as exc:
        raise FullSuiteError("the plan cannot be read") from exc
    if not leaves or (match and target not in {str(leaf["id"]) for leaf in leaves}):
        raise FullSuiteError(f"{target} is not in the plan")
    return leaves


def _check_plain(root: Path, files: Iterable[str]) -> None:
    for rel in files:
        if not os.path.lexists(root / rel):
            raise FullSuiteError(f"{rel} was deleted")
        if not _expect_red.SAFE_PATH.match(rel) or not _expect_red._plain(root, root / rel):
            raise FullSuiteError(f"{rel} cannot be named exactly")


def _turned_on(root: Path) -> bool:
    """Off, when make says so and only an include out of sight could declare it: off is the
    full check, and `active` already keeps an inherited list out of it."""
    try:
        return declared(root)
    except UnknownIncludeError:
        return False


def selection(root: Path, target: str, without: frozenset[str] = frozenset()) -> list[str]:
    """The test files of a partial check of <target>, never empty. Raises NotDeclaredError or
    FullSuiteError."""
    if not _turned_on(root):
        raise NotDeclaredError
    if not (root / "pyproject.toml").is_file() or _variable(root, "TESTS")[0] != "undefined":
        raise FullSuiteError("only a Python project has a partial check")
    leaves = _task_leaves(target)
    found = _touched(root, leaves) | _closed(root, leaves, target)
    for leaf in leaves:
        found |= _declared_tests(root, leaf)
        if leaf["id"] == target:
            found |= _repaired_tests(root, leaf)
    _check_plain(root, sorted(found))
    files = sorted(found - without)
    if not files:
        raise FullSuiteError(f"{target} has no test to run yet")
    _check_passed_on(root, files)
    return files


# ── the tests that `make test` leaves out ────────────────────────────────────


def _holds(node: ast.expr, markers: tuple[str, ...]) -> bool:
    """A marker expression (-m) for a test that has those markers and no other."""
    match node:
        case ast.Name(id=name):
            return name in markers
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return not _holds(operand, markers)
        case ast.BoolOp(op=op, values=values):
            each = (_holds(value, markers) for value in values)
            return all(each) if isinstance(op, ast.And) else any(each)
    raise ValueError("not a plain marker expression")


def _deselects(select: str, *markers: str) -> bool:
    """True also for an expression that cannot be read here: a test may run twice, never
    not at all."""
    try:
        return not _holds(ast.parse(select, mode="eval").body, markers)
    except (ValueError, SyntaxError):
        return True


def _adds_left_out(root: Path) -> bool:
    """A declaration under a condition counts: a subtask then runs every test of `make test`,
    and these are still left out of it."""
    try:
        return _turned_on(root)
    except FullSuiteError:
        try:
            texts = [*_includes(root)[0].values()]
        except FullSuiteError:  # make does not answer: the makefiles as they are
            names = [name for name in DEFAULT_MAKEFILES if (root / name).is_file()]
            texts = [*_follow(root, names)[0].values()]
        return any(map(RE_DECLARATION.search, texts))


def _selections(root: Path) -> set[str]:
    """What TEST_SELECT may be in the check: its value, and every one the makefiles assign,
    whatever target or condition it is under."""
    texts = _includes(root)[0].values()
    assigned = {value.strip() for text in texts for value in RE_SELECT.findall(text)}
    return {_variable(root, SELECT, "test")[1], *assigned} - {""}


def _marked_targets(selections: set[str]) -> list[str]:
    """The target of each marker that is left out; when only a test with both is, one has it."""
    alone = [m for m in MARKERS if any(_deselects(select, m) for select in selections)]
    if not alone and any(_deselects(select, *MARKERS) for select in selections):
        alone = [MARKERS[-1]]
    return [f"test-{marker}" for marker in alone]


def _made_by_verify(root: Path) -> set[str]:
    """The targets that `make verify` makes, whatever step does it. A recipe that looks the same
    would be no proof. None when a step may read the targets of another folder or makefile."""
    trace = _make(root, "-n", "--trace", "verify").stdout
    return set() if RE_ELSEWHERE.search(trace) else set(RE_MADE.findall(trace))


def left_out(root: Path) -> list[str]:
    """The targets that run what `make verify` does not. FullSuiteError when one is missing."""
    if not _adds_left_out(root):
        return []
    wanted = _marked_targets(_selections(root))
    # Only now: a dry run still runs the recipe lines that have $(MAKE).
    made = _made_by_verify(root) if wanted else set()
    targets, broken = [], []
    for target in wanted:
        dry = _make(root, "-n", "-s", target)  # -s: no word about a target with nothing to do
        if dry.returncode != 0 or not dry.stdout.strip():
            broken.append(f"make {target}")
        elif target not in made:
            targets.append(target)
    if broken:
        raise FullSuiteError(
            f"{SELECT} leaves tests out of make test, and the target that runs them is missing"
            f" or does nothing: {', '.join(broken)}. Fix the Makefile (templates/Makefile has"
            " those targets, green when there is no test)"
        )
    return targets


# ── command line ─────────────────────────────────────────────────────────────


def _paths(value: str) -> frozenset[str]:
    return frozenset(_harness._normalize(part) for part in value.split(",") if part)


def _hides_changes(root: Path) -> bool:
    try:
        return bool(_ignored(root))
    except FullSuiteError:
        return True


def _select(root: Path, target: str, without: frozenset[str]) -> int:
    try:
        files = selection(root, target, without)
    except NotDeclaredError:
        return EXIT_OFF
    except FullSuiteError as reason:
        print(reason)
        return EXIT_FRESH if _hides_changes(root) else EXIT_FULL
    print("\n".join(files))
    return 0


def _active(root: Path) -> int:
    try:
        return 0 if declared(root) else EXIT_OFF
    except FullSuiteError:
        return 0


def is_on(root: Path) -> bool:
    try:
        return _turned_on(root)
    except FullSuiteError:
        return False


def _read_elsewhere(root: Path) -> set[Path]:
    """The real path of every makefile and of what each committed link points to."""
    entries = _names(_git(root, "ls-files", "-s", "-z"))
    links = [entry.split("\t", 1)[1] for entry in entries if entry.startswith("120000 ")]
    return {Path(os.path.realpath(root / rel)) for rel in (*_makefiles(root), *links)}


def _is_session_note(root: Path, rel: str, read: set[Path]) -> bool:
    """What a session leaves in progress/, which no test run reads by this or another name."""
    if not rel.startswith("progress/") or _is_config(rel):
        return False
    real = Path(os.path.realpath(root / rel))
    return PurePosixPath(rel).suffix in NOTE_SUFFIXES and read.isdisjoint({real, *real.parents})


def _commit(root: Path) -> int:
    try:
        read = _read_elsewhere(root)
        loose = [rel for rel in _changed(root) if not _is_session_note(root, rel, read)]
        head = _git(root, "rev-parse", "--verify", "HEAD").strip()
    except FullSuiteError:
        return 1
    if loose:
        return 1
    print(head)
    return 0


def _has_new_verdict(root: Path, task: str, before: str) -> bool:
    """The verdict of the task-close is there, and is not the one with that sha256."""
    path = root / _harness.task_close(task)
    if not path.is_file() or _harness.read_verdict(path) not in CLOSE_VERDICTS:
        return False
    return hashlib.sha256(path.read_bytes()).hexdigest() != before


def _close_note(root: Path, task: str) -> str:
    where = _expect_red._git_out(root, "rev-parse", "--git-path", f"{RED_CLOSE}{task}")
    record = root / where.stdout.strip()
    if where.returncode != 0 or not RE_TASK.fullmatch(task) or not record.is_file():
        return ""
    note, pending, before = record.read_text(errors="replace").strip().partition("\nafter ")
    if pending and not _has_new_verdict(root, task, before):
        return "no commit"
    return note or "empty"


def last_close(root: Path, task: str) -> str:
    """The check of the last task-close of <task> since its last red PR: "red" on a commit of
    this branch, "void" (it does not count), "green", or "" for none at all."""
    commit = _close_note(root, task)
    if not commit or not is_on(root):
        return ""
    if commit == "green":
        return commit
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        return "void"
    mine = _expect_red._git_out(root, "merge-base", "--is-ancestor", commit, "HEAD")
    return "red" if mine.returncode == 0 else "void"


def _current() -> int:
    """The implementer's Stop hook does not know which subtask it ran for."""
    try:
        started = [leaf["id"] for leaf in _harness.leaves() if leaf["status"] == "in_progress"]
    except (OSError, ValueError, KeyError):
        return 1
    if len(started) != 1:
        return 1
    print(started[0])
    return 0


def _left_out(root: Path) -> int:
    try:
        targets = left_out(root)
    except FullSuiteError as reason:
        print(reason)
        return EXIT_FULL
    if targets:
        print("\n".join(targets))
    return 0


def _probe(root: Path, name: str) -> int:
    """The questions that take no argument; 2 for an unknown one."""
    if name == "current":
        return _current()
    if name == "commit":
        return _commit(root)
    if name == "on":
        return 0 if is_on(root) else 1
    if name == "left-out":
        return _left_out(root)
    if name == "adds":
        return 0 if _adds_left_out(root) else EXIT_OFF
    return _active(root) if name == "active" else 2


def main(argv: list[str]) -> int:
    root = Path.cwd()
    if len(argv) == 1 and argv[0] in PROBES:
        return _probe(root, argv[0])
    if len(argv) == 2 and argv[0] == "red-close":
        return 0 if last_close(root, argv[1]) == "red" else 1
    if len(argv) == 2 and argv[0] == "unselected":
        sealed = {rel for _, _, rel, _ in _oracle.oracles()}
        print(",".join(sorted(sealed - _paths(argv[1]))))
        return 0
    if len(argv) == 2 and argv[0] == "select":
        return _select(root, argv[1], frozenset())
    if len(argv) == 4 and argv[0] == "select" and argv[2] == "--without":
        return _select(root, argv[1], _paths(argv[3]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
