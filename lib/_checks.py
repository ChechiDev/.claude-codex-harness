#!/usr/bin/env python3
"""Checks of a project: `[checks]` of harness.toml (Track 2).

The toolkit's codex/checks/index.toml describes each check (format in its header). The
selection is read by `_config.load_checks` alone; this module compares it with the index
and is the only one that says which checks a subtask gets (`resolve`).

The base checks apply in every project, with or without the section. Only harness.toml,
which Claude cannot write, takes one away (`off`) or says that a point does not apply
(`[checks.not_applicable]`, with the reason); a point nobody decided on applies.

Nothing uses the answer yet: no gate and no prompt changes.

Usage: python3 _checks.py check
         the `make check` rules. Without [checks] it prints nothing and the index is not
         read. A name or a point the index does not have is a WARN with its fix, and so is
         an index that cannot be read (a fault of the toolkit, not of the project). Exit 1
         only for a malformed [checks]. A harness.toml that cannot be read at all is left
         to the checks that already report it.
       python3 _checks.py for <N.M.K|ISS-n.k>
         the checks of the subtask, one per line: the base ones in the order of the index,
         then the chosen ones in theirs, each followed by its points that apply, as
         <check>.<point>. It never prints a partial list: an unknown subtask, an unknown
         name or a file it cannot read is a [FAIL] on stderr and exit 1.
"""

from __future__ import annotations

import difflib
import sys
import tomllib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import _standards
from _standards import IndexFormatError, ResolveError
from _status import say

INDEX = Path(__file__).resolve().parent.parent / "codex" / "checks" / "index.toml"
RELEASES = "releases"
GATES = ("task", "plan", "code", "security", "task-close", "phase-close", RELEASES)
CHECK_KEYS = _standards.PACK_KEYS | {"file", "base", "points"}
EVERY_SUBTASK = "**"  # this glob also takes a subtask without files: (only tests)
WHERE = f"{_config.CONFIG_FILE} [checks]"


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    summary: str
    file: str  # codex/checks/<file>.md
    base: bool
    globs: tuple[str, ...]
    gates: tuple[str, ...]
    size: int  # bytes of its file
    points: dict[str, str] = field(default_factory=dict)  # name: kind of project it is for
    formerly: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Applied:
    """A check that a subtask gets, with the decisions of the human about its points."""

    check: Check
    points: tuple[str, ...]  # the ones that apply
    not_applicable: dict[str, str]  # point: reason


# ── codex/checks/index.toml ──────────────────────────────────────────────────


def load_index(path: Path = INDEX) -> dict[str, Check]:
    """The checks of the toolkit by name. Raises IndexFormatError."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise IndexFormatError(f"{path} is unreadable: {exc}") from exc
    index = {name: _check(name, entry) for name, entry in data.items()}
    _standards._unique_names("check", {name: check.formerly for name, check in index.items()})
    _same_sizes(index.values())
    return index


def _check(name: str, entry: object) -> Check:
    what = f"check {name!r}"
    table = _standards._table(what, name, entry, CHECK_KEYS)
    return Check(
        name=name,
        summary=_standards._summary(what, table["summary"]),
        file=_file(what, table.get("file", name)),
        base=_base(what, table.get("base", False)),
        globs=_standards._globs(what, table["globs"]),
        gates=_standards._gates(what, table["gates"], GATES),
        size=_standards._size(what, table["size"]),
        points=_points(what, table.get("points", {})),
        formerly=_standards._formerly(what, table),
    )


def _file(what: str, value: object) -> str:
    if not isinstance(value, str) or not _standards._is_name(value):
        raise IndexFormatError(f"{what}: file must be the name of its .md, without the suffix")
    return value


def _base(what: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise IndexFormatError(f"{what}: base must be true or false")
    return value


def _points(what: str, value: object) -> dict[str, str]:
    if not isinstance(value, dict) or not all(_standards._is_name(point) for point in value):
        raise IndexFormatError(f"{what}: points must be a table of names (a-z, 0-9, -)")
    return {point: _standards._summary(f"{what}, {point}", kind) for point, kind in value.items()}


def _same_sizes(checks: Iterable[Check]) -> None:
    sizes: dict[str, int] = {}
    for check in checks:
        if sizes.setdefault(check.file, check.size) != check.size:
            raise IndexFormatError(f"check {check.name!r}: another size for {check.file}.md")


# ── the checks of a subtask ──────────────────────────────────────────────────


def resolve(root: Path, files: Iterable[str], index_path: Path = INDEX) -> tuple[Applied, ...]:
    """The checks that apply to a subtask with these `files`, whatever their gate: the base
    ones in the order of the index, then the chosen ones in theirs. Raises ResolveError,
    IndexFormatError or ConfigError: never a partial list."""
    choice = _config.load_checks(root) or _config.ChecksChoice()
    index = load_index(index_path)
    if unknown := list(_unknown(choice, index)):
        raise ResolveError("; ".join(unknown))
    paths = [_standards._project_path(rel) for rel in files]
    return tuple(
        _applied(check, choice.not_applicable)
        for check in _in_use(choice, index)
        if set(check.gates) != {RELEASES} and _takes(check, paths)
    )


def _in_use(choice: _config.ChecksChoice, index: Mapping[str, Check]) -> list[Check]:
    """The checks of the project: the base without `off`, and `use`."""
    base = [name for name, check in index.items() if check.base and name not in choice.off]
    return [index[name] for name in dict.fromkeys((*base, *choice.use)) if name in index]


def _takes(check: Check, paths: Sequence[str]) -> bool:
    return EVERY_SUBTASK in check.globs or _standards._applies(check.globs, paths)


def _applied(check: Check, not_applicable: Mapping[str, str]) -> Applied:
    reasons = {
        point: not_applicable[key]
        for point in check.points
        if (key := f"{check.name}.{point}") in not_applicable
    }
    return Applied(check, tuple(p for p in check.points if p not in reasons), reasons)


def print_for(root: Path, item_id: str) -> int:
    try:
        found = resolve(root, _standards.subtask_files(item_id))
    except (ResolveError, IndexFormatError, _config.ConfigError) as exc:
        say("FAIL", f"checks of {item_id}: {exc}", sys.stderr)
        return 1
    for applied in found:
        print(applied.check.name)
        for point in applied.points:
            print(f"{applied.check.name}.{point}")
    return 0


# ── names that do not exist ──────────────────────────────────────────────────


def _unknown(choice: _config.ChecksChoice, index: Mapping[str, Check]) -> Iterator[str]:
    """What is wrong with each name that the index does not have, and its fix."""
    for key, names in (("use", choice.use), ("off", choice.off)):
        for name in names:
            if name not in index:
                yield _unknown_check(f"{WHERE} {key}", name, index)
    for key in choice.not_applicable:
        name, point = key.split(".")
        where = f"{_config.CONFIG_FILE} [checks.not_applicable] {key!r}"
        if name not in index:
            yield _unknown_check(where, name, index)
        elif point not in index[name].points:
            yield _unknown_point(where, point, index[name])


def _unknown_check(where: str, name: str, index: Mapping[str, Check]) -> str:
    renamed = next((check.name for check in index.values() if name in check.formerly), None)
    if renamed:
        return f"{where}: {name!r} is now {renamed!r}; write the new name there"
    if not index:
        return f"{where}: unknown check {name!r}; the toolkit has no checks yet: remove it"
    return f"{where}: unknown check {name!r}; {_fix(name, index)}"


def _unknown_point(where: str, point: str, check: Check) -> str:
    if not check.points:
        return f"{where}: unknown point {point!r}; {check.name!r} has no points: remove it"
    return f"{where}: unknown point {point!r}; {_fix(point, check.points)}"


def _fix(name: str, available: Iterable[str]) -> str:
    names = sorted(available)
    close = difflib.get_close_matches(name, names, n=1)
    hint = f"did you mean {close[0]!r}? " if close else ""
    return f"{hint}Correct it there or remove it (available: {', '.join(names)})"


# ── make check ───────────────────────────────────────────────────────────────


def _title() -> None:
    print(f"\n── Checks ({WHERE}) " + "─" * 23)


def _report(choice: _config.ChecksChoice, index: Mapping[str, Check]) -> None:
    for warning in _unknown(choice, index):
        say("WARN", warning)
    for name in choice.off:
        if name in index and not index[name].base:
            say("WARN", f"{WHERE} off: {name!r} is not a base check, it is not in use: remove it")
    in_use = _in_use(choice, index)
    base = ", ".join(check.name for check in in_use if check.base) or "none"
    chosen = ", ".join(check.name for check in in_use if not check.base) or "none"
    say("OK", f"base: {base}; chosen: {chosen}")
    if off := [name for name in choice.off if name in index and index[name].base]:
        print(f"        off: {', '.join(off)}")
    for check in index.values():
        for point, reason in _applied(check, choice.not_applicable).not_applicable.items():
            print(f"        not applicable: {check.name}.{point} ({reason})")


def _selection(root: Path) -> _config.ChecksChoice | None:
    """[checks]; None without it or with a harness.toml that cannot be read (its section is
    unknown). Raises ChecksError."""
    try:
        return _config.load_checks(root)
    except _config.ChecksError:
        raise
    except _config.ConfigError:
        return None


def check(root: Path, index_path: Path = INDEX) -> int:
    try:
        choice = _selection(root)
        if choice is None:
            return 0
        _title()
        _report(choice, load_index(index_path))
    except _config.ChecksError as exc:
        _title()
        say("FAIL", str(exc))
        return 1
    except IndexFormatError as exc:
        say("WARN", f"the checks cannot be verified, the toolkit's index is wrong: {exc}")
    return 0


def main(argv: list[str]) -> int:
    match argv:
        case ["check"]:
            return check(Path.cwd())
        case ["for", item_id]:
            return print_for(Path.cwd(), item_id)
    print("usage: _checks.py check | for <N.M.K|ISS-n.k>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
