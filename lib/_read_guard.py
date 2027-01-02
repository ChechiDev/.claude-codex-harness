#!/usr/bin/env python3
"""The guard of reads: the checks of codex/checks/ are only for Codex (Track 2, D4).

Usage: python3 _read_guard.py   PreToolUse (Read|Grep|Glob); hook JSON on stdin

Exit 0 to allow, 2 to block (reason on stderr). In an installed project no call of Claude
may reach the folder, whatever the path: a link, the real path, a variable, a glob, a search
of a folder above it. Closed with it: another copy of the toolkit, its git history and the
sessions of Codex, which have the texts: the file where a gate leaves one and those that Codex
keeps in its home. A session of the toolkit itself is free: there Claude reviews what Codex
writes.

It only looks at what the call says. What a program opens once it runs (a test, a make
recipe, a compiled path) is not seen: docs/configuration.md says what stays open. The
scripts of the harness read the folder that way, and have to.

Here: which paths are closed, and the file tools. _bash_guard.py judges the lines of Bash.
This module imports little, because Python compiles it all in each call (lib/__pycache__).
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
from collections.abc import Callable, Iterator
from functools import cache
from pathlib import Path

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _shell

BLOCK = 2
ROOT = Path(os.path.realpath(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()))
TOOLKIT = Path(__file__).resolve().parents[1]
CHECKS = ("codex", "checks")
# The links of a project that lead to the folder (a search that follows links takes them).
LINKS = (ROOT / ".claude/codex", ROOT / ".harness/toolkit")
GATE_SESSION = "harness-codex-"  # + <gate>.XXXXXX in $TMPDIR (review_with_codex.sh)
TEMPORARY = {Path(os.path.realpath(os.environ.get("TMPDIR") or "/tmp")), Path("/tmp")}
# The home of Codex, and what it keeps there of its sessions: files and databases. The default
# one too when $CODEX_HOME is set: it may have those of before.
CODEX_HOMES = tuple(
    {
        Path(os.path.realpath(ROOT / os.path.expanduser(home)))
        for home in ("~/.codex", os.environ.get("CODEX_HOME") or "~/.codex")
    }
)
KEPT_FOLDERS = ("sessions", "archived_sessions")
RE_KEPT = re.compile("|".join(KEPT_FOLDERS) + r"|.+\.sqlite.*")
PATTERN = frozenset("*?[")
RE_BRACES = re.compile(r"\{[^{}]*\}")
MAX_SPELLINGS = 64

MSG = (
    "BLOCKED: {target} reaches the checks of the harness, or a session of Codex that may have "
    "them, and their text is only for Codex. What it will check in your subtask is the section "
    "`## Will be checked` of progress/plan_review_<id>.md. If you were after something else, name "
    "a narrower path: not the whole toolkit, .claude/codex, ~/.codex or a folder above them, and "
    "`grep -r` instead of `-R`."
)


class Closed(Exception):
    """A call that reaches the checks."""

    def __init__(self, target: str) -> None:
        shown = " ".join(target.split())
        super().__init__(MSG.format(target=f"{shown[:117]}..." if len(shown) > 120 else shown))


# ── which paths are closed ───────────────────────────────────────────────────


@cache
def is_toolkit(folder: Path) -> bool:
    """A checkout or a copy of the toolkit, the running one or not."""
    # os.path: a folder that it may not open is none, and no error.
    return os.path.isdir(folder / "codex/checks") and os.path.isfile(folder / "lib/_checks.py")


@cache
def sessions() -> tuple[Path, ...]:
    """The files where the gates left a session of Codex."""
    found = {real(f / e.name) for f in TEMPORARY for e in _entries(f) if _is_session(e.name)}
    return tuple(found)


def _is_session(name: str) -> bool:
    return name.startswith(GATE_SESSION)


def _folded(path: Path) -> tuple[str, ...]:
    return tuple(part.casefold() for part in path.parts)  # a disk may ignore the case


@cache
def kept_folders() -> tuple[Path, ...]:
    """Where Codex keeps its sessions; one of them may be a link."""
    return tuple({real(home / name) for home in CODEX_HOMES for name in KEPT_FOLDERS})


@cache
def keepers() -> tuple[Path, ...]:
    """The folders that have sessions of Codex now."""
    homes = (h for h in CODEX_HOMES if any(RE_KEPT.fullmatch(e.name) for e in _entries(h)))
    return (*homes, *(folder for folder in kept_folders() if os.path.isdir(folder)))


def _kept(path: Path) -> bool:
    """`path` is, or is in, what Codex keeps of its sessions."""
    parts = _folded(path)
    for home in map(_folded, CODEX_HOMES):
        below = parts[len(home) :] if parts[: len(home)] == home else ()
        if below and RE_KEPT.fullmatch(below[0]):
            return True
    return any(parts[: len(folder)] == folder for folder in map(_folded, kept_folders()))


def closed(path: Path) -> bool:
    """`path`, real, is the folder of the checks, is in it or is a session of Codex. A folder
    of the project that only has the same name is the project's."""
    if _is_session(path.name) and (not path.is_relative_to(ROOT) or path in sessions()):
        return True
    if _kept(path):
        return True
    parts = _folded(path)
    for i in range(len(parts) - 1):
        if parts[i : i + 2] == CHECKS:
            folder = Path(*path.parts[:i])
            if is_toolkit(folder) or not path.is_relative_to(ROOT):
                return True
    return False


def whole(path: Path) -> bool:
    """`path` is a toolkit, its codex/ or the home of Codex: what is closed is right below."""
    if path in CODEX_HOMES:
        return path in keepers()
    return is_toolkit(path) or (path.name == CHECKS[0] and is_toolkit(path.parent))


def above(path: Path) -> bool:
    """`path` is a folder that has the toolkit, or a session of Codex, somewhere below. That of a
    gate in the project itself (its $TMPDIR) does not close every search of the project."""
    if TOOLKIT.is_relative_to(path) and path != TOOLKIT:
        return True
    if any(folder != path and folder.is_relative_to(path) for folder in keepers()):
        return True
    if not any(folder.is_relative_to(path) for folder in TEMPORARY):
        return False  # without reading those folders: they may be big
    return any(f.is_relative_to(path) and not f.is_relative_to(ROOT) for f in sessions())


def above_a_link(path: Path) -> bool:
    return any(link.is_relative_to(path) for link in LINKS)


def _leads(path: Path) -> bool:
    """A glob is followed only through what may end in the folder: no walk of the project."""
    known = closed(path) or whole(path) or above(path) or above_a_link(path)
    return known or path.is_relative_to(TOOLKIT)


# ── what a path, or a pattern, stands for ────────────────────────────────────


def real(path: Path) -> Path:
    return Path(os.path.realpath(path))


def resolve(raw: str, base: Path) -> Path:
    return real(base / os.path.expanduser(raw))


def _matching(folder: Path, pattern: str, dots: bool) -> Iterator[Path]:
    """The entries of `folder` for one component of a glob that may lead to the checks. Of a
    big folder of the project it only reads the names."""
    inside = closed(folder) or folder in CODEX_HOMES
    for entry in _entries(folder):
        hidden = entry.name.startswith(".") and not (dots or pattern.startswith("."))
        if hidden or not fnmatch.fnmatchcase(entry.name, pattern):
            continue
        link = entry.is_symlink()
        known = link or inside or _is_session(entry.name)
        if not known and not entry.is_dir(follow_symlinks=False):
            continue  # a file of any other folder
        path = real(folder / entry.name) if link else folder / entry.name
        if _leads(path):
            yield path


def _entries(folder: Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as entries:
            return list(entries)
    except OSError:
        return []


def _most_words(raw: str) -> int:
    """At least as many as the braces of `raw` make, without making them."""
    total, open_groups = 1, [1]
    for char in raw:
        if char == "{":
            open_groups.append(1)
        elif char == ",":
            open_groups[-1] += 1
        elif char == "}" and len(open_groups) > 1:
            total *= open_groups.pop()
    return total


def spellings(raw: str) -> list[str]:
    """The words Bash makes of the braces of `raw`. Of too many, one pattern for all: quoted
    text, such as a regular expression, comes here too."""
    while _most_words(raw) > MAX_SPELLINGS:
        raw = RE_BRACES.sub("*", raw)  # from the inside out
    return _shell.brace_alternatives(raw)


def _below(folder: Path) -> set[Path]:
    """What `**` adds to `folder`: the checks and the sessions of Codex, where they are below it."""
    found = _session_folders(folder)
    if is_toolkit(folder):
        found.add(folder.joinpath(*CHECKS))
    elif folder.name == CHECKS[0] and is_toolkit(folder.parent):
        found.add(folder / CHECKS[1])
    elif TOOLKIT.is_relative_to(folder):
        found.add(TOOLKIT.joinpath(*CHECKS))
    return found


def _session_folders(folder: Path) -> set[Path]:
    """The home of Codex and each folder of its sessions, if they are below `folder`."""
    if not (whole(folder) or above(folder) or _kept(folder)):
        return set()
    tops = {top for top in keepers() if top.is_relative_to(folder)}
    tops |= {folder} if _kept(folder) else set()
    homes = tops & {*CODEX_HOMES}
    return homes | {Path(at) for top in tops - homes for at, _, _ in os.walk(top)}


@cache
def walk(base: Path, raw: str, dots: bool = False) -> frozenset[Path]:
    """The real paths that `raw` stands for from `base`, as the disk is now. A glob gives
    only those that may lead to the checks. `dots`: a `*` takes hidden names too."""
    raw = os.path.expanduser(raw)
    here = {Path("/") if raw.startswith("/") else base}
    globbed = False
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            here = {path.parent for path in here}
        elif part.startswith("**"):
            globbed = True
            here = {
                found
                for path in here
                for found in (path, *_matching(path, "*", dots), *_below(path))
                if found == path or _leads(found)
            }
        elif PATTERN & set(part):
            here = {found for path in here for found in _matching(path, part, dots)}
        else:
            here = {real(path / part) for path in here}
            # A `**` gives every folder of the sessions: it matches only a file that is there.
            here = {path for path in here if not (globbed and _kept(path)) or os.path.exists(path)}
    return frozenset(here)


# ── Read, Grep and Glob ──────────────────────────────────────────────────────


def _text(tool_input: dict[str, object], key: str, default: str | None = None) -> str:
    value = tool_input.get(key)
    value = default if value is None else value
    if not isinstance(value, str) or not value:
        raise ValueError(f"the payload has no {key} string")
    return value


def guard_file(tool_input: dict[str, object], cwd: Path) -> None:
    raw = _text(tool_input, "file_path")
    if any(closed(resolve(raw, base)) for base in (cwd, ROOT)):
        raise Closed(raw)


def guard_grep(tool_input: dict[str, object], cwd: Path) -> None:
    """It searches every file below its folder; it follows no link but that one."""
    raw = _text(tool_input, "path", ".")
    path = resolve(raw, cwd)
    if closed(path) or whole(path) or above(path):
        raise Closed(f"Grep in {path if raw == '.' else raw}")


def guard_glob(tool_input: dict[str, object], cwd: Path) -> None:
    pattern = _text(tool_input, "pattern")
    base = resolve(_text(tool_input, "path", "."), cwd)
    for spelled in spellings(pattern):
        if any(closed(path) for path in walk(base, spelled)):
            raise Closed(pattern)


# ── entry ────────────────────────────────────────────────────────────────────

TOOLS: dict[str, Callable[[dict[str, object], Path], None]] = {
    "Read": guard_file,
    "Grep": guard_grep,
    "Glob": guard_glob,
}


def call_of(payload: object) -> tuple[dict[str, object], Path]:
    """(tool_input, where the shell of Claude is). Raises ValueError if it is malformed (I9)."""
    tool_input = payload.get("tool_input") if isinstance(payload, dict) else None
    if not isinstance(payload, dict) or not isinstance(tool_input, dict):
        raise ValueError("the hook payload has no tool_input object")
    cwd = payload.get("cwd")
    return tool_input, resolve(cwd, ROOT) if isinstance(cwd, str) and cwd else ROOT


def guard_read(payload: object) -> None:
    tool_input, cwd = call_of(payload)
    name = payload.get("tool_name") if isinstance(payload, dict) else None
    if name not in TOOLS:
        raise ValueError(f"no rule for the tool {name!r}")
    if ROOT != TOOLKIT:  # else, a session that develops the toolkit
        TOOLS[name](tool_input, cwd)


def run_hook(
    guard: Callable[[object], None], refusals: tuple[type[Exception], ...] = (Closed,)
) -> int:
    """Judge the payload of stdin; anything that fails blocks: a broken guard allows nothing."""
    os.chdir(ROOT)
    try:
        guard(json.loads(sys.stdin.read() or "{}"))
    except refusals as refused:
        print(refused, file=sys.stderr)
        return BLOCK
    except Exception as exc:
        print(
            f"BLOCKED: harness guard error ({type(exc).__name__}: {exc}). "
            "Report it; do not work around it.",
            file=sys.stderr,
        )
        return BLOCK
    return 0


if __name__ == "__main__":
    raise SystemExit(run_hook(guard_read))
