#!/usr/bin/env python3
"""Standards a project chooses: `[standards] packs` of harness.toml (Track 2).

The toolkit's packs/index.toml describes each pack (format in its header). The
selection is read by `_config.load_standards` alone; this module compares it with the
index. Nothing here runs for a project without `[standards]`.

Usage: python3 _standards.py check
  the `make check` rules. Without [standards] it prints nothing and the index is not
  read. A name the index does not have is a WARN with its fix, and so is an index that
  cannot be read (a fault of the toolkit, not of the project). Exit 1 only for a
  malformed [standards]. A harness.toml that cannot be read at all is left to the
  checks that already report it.
"""

from __future__ import annotations

import difflib
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
from _status import say

INDEX = Path(__file__).resolve().parent.parent / "packs" / "index.toml"
GATES = ("plan", "code")  # the gates whose reviewer can get a pack
REQUIRED_KEYS = frozenset({"summary", "globs", "gates", "size"})
PACK_KEYS = REQUIRED_KEYS | {"formerly"}


class IndexFormatError(ValueError):
    """packs/index.toml is missing, unreadable or malformed."""


@dataclass(frozen=True, slots=True)
class Pack:
    name: str
    summary: str
    globs: tuple[str, ...]
    gates: tuple[str, ...]
    size: int  # bytes of its SKILL.md
    formerly: tuple[str, ...] = ()


# ── packs/index.toml ─────────────────────────────────────────────────────────


def load_index(path: Path = INDEX) -> dict[str, Pack]:
    """The packs of the toolkit by name. Raises IndexFormatError."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise IndexFormatError(f"{path} is unreadable: {exc}") from exc
    index = {name: _pack(name, table) for name, table in data.items()}
    _unique_names(index)
    return index


def _pack(name: str, table: object) -> Pack:
    if not _is_name(name):
        raise IndexFormatError(f"pack {name!r}: the name must be a-z, 0-9, -")
    if not isinstance(table, dict):
        raise IndexFormatError(f"pack {name!r} must be a table")
    if wrong := (REQUIRED_KEYS - set(table)) | (set(table) - PACK_KEYS):
        raise IndexFormatError(f"pack {name!r}: missing or unknown key(s) {sorted(wrong)}")
    return Pack(
        name=name,
        summary=_summary(name, table["summary"]),
        globs=_globs(name, table["globs"]),
        gates=_gates(name, table["gates"]),
        size=_size(name, table["size"]),
        formerly=_formerly(name, table),
    )


def _is_name(value: object) -> bool:
    return isinstance(value, str) and bool(_config.RE_RULE_NAME.fullmatch(value))


def _summary(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise IndexFormatError(f"pack {name!r}: summary must be one line of text")
    return value


def _globs(name: str, value: object) -> tuple[str, ...]:
    globs = [_config._risk_glob(glob) for glob in value] if isinstance(value, list) else []
    valid = tuple(glob for glob in globs if glob is not None)
    if not valid or len(valid) != len(globs):
        raise IndexFormatError(
            f"pack {name!r}: globs must be a non-empty list of project-relative globs (* ? ** only)"
        )
    return valid


def _gates(name: str, value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or any(gate not in GATES for gate in value):
        raise IndexFormatError(f"pack {name!r}: gates must list some of {', '.join(GATES)}")
    return tuple(value)


def _size(name: str, value: object) -> int:
    # bool is an int subclass: `size = true` is a mistake, not 1.
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise IndexFormatError(f"pack {name!r}: size must be its bytes, an integer >= 1")
    return value


def _formerly(name: str, table: Mapping[str, Any]) -> tuple[str, ...]:
    value = table.get("formerly", [])
    if not isinstance(value, list) or not all(_is_name(old) for old in value):
        raise IndexFormatError(f"pack {name!r}: formerly must be a list of pack names")
    return tuple(value)


def _unique_names(index: Mapping[str, Pack]) -> None:
    """A former name leads to one pack, and never hides one that exists."""
    seen = set(index)
    for pack in index.values():
        for old in pack.formerly:
            if old in seen:
                raise IndexFormatError(f"pack {pack.name!r}: the former name {old!r} is taken")
            seen.add(old)


# ── make check ───────────────────────────────────────────────────────────────


def unknown_warning(name: str, index: Mapping[str, Pack]) -> str:
    """What is wrong with a chosen name that the index does not have, and its fix."""
    where = f"{_config.CONFIG_FILE} [standards] packs"
    renamed = next((pack.name for pack in index.values() if name in pack.formerly), None)
    if renamed:
        return f"{where}: {name!r} is now {renamed!r}; write the new name there"
    if not index:
        return f"{where}: unknown pack {name!r}; the toolkit has no packs yet: remove it"
    close = difflib.get_close_matches(name, index, n=1)
    hint = f"did you mean {close[0]!r}? " if close else ""
    available = ", ".join(sorted(index))
    return (
        f"{where}: unknown pack {name!r}; {hint}Correct it there or remove it "
        f"(available: {available})"
    )


def _report(packs: Sequence[str], index: Mapping[str, Pack]) -> None:
    known = [name for name in packs if name in index]
    for name in packs:
        if name not in index:
            say("WARN", unknown_warning(name, index))
    if known or not packs:
        say("OK", f"packs: {', '.join(known) or 'none chosen'}")


def _title() -> None:
    print(f"\n── Standards ({_config.CONFIG_FILE} [standards]) " + "─" * 17)


def _selection(root: Path) -> tuple[str, ...] | None:
    """The chosen packs; None without the section or with a harness.toml that cannot be
    read (its section is unknown). Raises StandardsError."""
    try:
        return _config.load_standards(root)
    except _config.StandardsError:
        raise
    except _config.ConfigError:
        return None


def check(root: Path, index_path: Path = INDEX) -> int:
    try:
        packs = _selection(root)
        if packs is None:
            return 0
        _title()
        _report(packs, load_index(index_path))
    except _config.StandardsError as exc:
        _title()
        say("FAIL", str(exc))
        return 1
    except IndexFormatError as exc:
        say("WARN", f"the packs cannot be checked, the toolkit's index is wrong: {exc}")
    return 0


def main(argv: list[str]) -> int:
    if argv != ["check"]:
        print("usage: _standards.py check", file=sys.stderr)
        return 2
    return check(Path.cwd())


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
