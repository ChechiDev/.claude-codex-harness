#!/usr/bin/env python3
"""Standards a project chooses: `[standards] packs` of harness.toml (Track 2).

The toolkit's packs/index.toml describes each pack (format in its header). The
selection is read by `_config.load_standards` alone; this module compares it with the
index and is the only one that says which standards some files get (`resolve`).

The py-* skills of PY_SKILLS go with every .py, in any project and without being chosen
(D10): the packs only add to them.

Usage: python3 _standards.py check
         the `make check` rules. Without [standards] it prints nothing and the index is
         not read. A name the index does not have is a WARN with its fix, and so is an
         index that cannot be read (a fault of the toolkit, not of the project). Exit 1
         only for a malformed [standards]. A harness.toml that cannot be read at all is
         left to the checks that already report it.
       python3 _standards.py for <N.M.K|ISS-n.k>
         the names of the standards whose globs match the `files:` of the subtask, one
         per line: the chosen packs in their order, then the py-* skills. Nothing when
         none applies. It never prints a partial list: an unknown subtask, a chosen name
         without a pack or a file it cannot read is a [FAIL] on stderr and exit 1.
       python3 _standards.py gate <plan|code> <N.M.K|ISS-n.k>
         for review_with_codex.sh: the path of the SKILL.md of each of those standards that
         the gate gets, one per line. Same order and same errors as `for`; the packs are
         filtered by the `gates` of the index, the py-* go to both. A pack over
         MAX_PACK_BYTES, or packs that add up to more than MAX_GATE_BYTES, are a [WARN] on
         stderr that names them: they are printed all the same, never cut. A py-* that the
         toolkit lacks is a [WARN] too, and the only thing left out. For `code`, any file of
         those standards that cannot be read is a [FAIL]: its approval is bound to them.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import sys
import tomllib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import _harness
import _session_launch
from _status import say

INDEX = Path(__file__).resolve().parent.parent / "packs" / "index.toml"
GATES = ("plan", "code")  # the gates whose reviewer can get a pack
# What a reviewer should read at most: of each pack, and of all of them in one gate (about
# 3k and 7.5k tokens). The py-* do not count.
MAX_PACK_BYTES = 12_000
MAX_GATE_BYTES = 30_000
REQUIRED_KEYS = frozenset({"summary", "globs", "gates", "size"})
PACK_KEYS = REQUIRED_KEYS | {"formerly"}
# The user's skills that say how Python is written. All four go with any .py: its path does
# not tell whether it needs types or validation, and its unit tests are not in `files:`.
# Not py-init: it creates projects.
PY_SKILLS = ("py-style", "py-typing", "py-pydantic", "py-pytest")
PY_GLOBS = ("**/*.py",)


class IndexFormatError(ValueError):
    """packs/index.toml is missing, unreadable or malformed."""


class ResolveError(ValueError):
    """The standards of a subtask cannot be known; the message says what to fix."""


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
    _unique_names("pack", {name: pack.formerly for name, pack in index.items()})
    _not_skills(index, path.parent.parent / "skills")
    return index


def _pack(name: str, entry: object) -> Pack:
    what = f"pack {name!r}"
    table = _table(what, name, entry, PACK_KEYS)
    return Pack(
        name=name,
        summary=_summary(what, table["summary"]),
        globs=_globs(what, table["globs"]),
        gates=_gates(what, table["gates"], GATES),
        size=_size(what, table["size"]),
        formerly=_formerly(what, table),
    )


def _table(what: str, name: str, entry: object, allowed: frozenset[str]) -> dict[str, Any]:
    """The entry of an index, with its keys checked. `what` names it in every error: these
    readers also serve codex/checks/index.toml (_checks.py)."""
    if not _is_name(name):
        raise IndexFormatError(f"{what}: the name must be a-z, 0-9, -")
    if not isinstance(entry, dict):
        raise IndexFormatError(f"{what} must be a table")
    if wrong := (REQUIRED_KEYS - set(entry)) | (set(entry) - allowed):
        raise IndexFormatError(f"{what}: missing or unknown key(s) {sorted(wrong)}")
    return entry


def _is_name(value: object) -> bool:
    return isinstance(value, str) and bool(_config.RE_RULE_NAME.fullmatch(value))


def _summary(what: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise IndexFormatError(f"{what}: summary must be one line of text")
    return value


def _globs(what: str, value: object) -> tuple[str, ...]:
    globs = [_config._risk_glob(glob) for glob in value] if isinstance(value, list) else []
    valid = tuple(glob for glob in globs if glob is not None)
    if not valid or len(valid) != len(globs):
        raise IndexFormatError(
            f"{what}: globs must be a non-empty list of project-relative globs (* ? ** only)"
        )
    return valid


def _gates(what: str, value: object, allowed: Sequence[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or any(gate not in allowed for gate in value):
        raise IndexFormatError(f"{what}: gates must list some of {', '.join(allowed)}")
    return tuple(value)


def _size(what: str, value: object) -> int:
    # bool is an int subclass: `size = true` is a mistake, not 1.
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise IndexFormatError(f"{what}: size must be its bytes, an integer >= 1")
    return value


def _formerly(what: str, table: Mapping[str, Any]) -> tuple[str, ...]:
    value = table.get("formerly", [])
    if not isinstance(value, list) or not all(_is_name(old) for old in value):
        raise IndexFormatError(f"{what}: formerly must be a list of names")
    return tuple(value)


def _unique_names(kind: str, formerly: Mapping[str, Sequence[str]]) -> None:
    """A former name leads to one entry, and never hides one that exists."""
    seen = set(formerly)
    for name, olds in formerly.items():
        for old in olds:
            if old in seen:
                raise IndexFormatError(f"{kind} {name!r}: the former name {old!r} is taken")
            seen.add(old)


def _not_skills(index: Mapping[str, Pack], skills: Path) -> None:
    """The user's skill always wins: both would be the same link in .claude/skills."""
    if taken := [name for name in index if os.path.exists(skills / name)]:
        raise IndexFormatError(f"pack {taken[0]!r}: the toolkit's skills/ has that name")


# ── the standards of a subtask ───────────────────────────────────────────────


def resolve(
    root: Path, files: Iterable[str], index_path: Path = INDEX, *, gate: str | None = None
) -> tuple[str, ...]:
    """The names of the standards that apply to `files`: the chosen packs in their order,
    then the py-* skills. With `gate`, only the packs that the index gives to that gate. The
    index is read only if the project chose some pack. Raises ResolveError,
    IndexFormatError or ConfigError: never a partial list."""
    paths = [_project_path(rel) for rel in files]
    packs = [
        pack.name
        for pack in _chosen(root, index_path)
        if _applies(pack.globs, paths) and (gate is None or gate in pack.gates)
    ]
    return (*packs, *(PY_SKILLS if _applies(PY_GLOBS, paths) else ()))


def _project_path(rel: str) -> str:
    try:
        return _session_launch._normalize(rel)
    except ValueError as exc:
        raise ResolveError(str(exc)) from exc


def _chosen(root: Path, index_path: Path) -> list[Pack]:
    names = _config.load_standards(root)
    if not names:
        return []
    index = load_index(index_path)
    if unknown := [unknown_warning(name, index) for name in names if name not in index]:
        raise ResolveError("; ".join(unknown))
    return [index[name] for name in names]


def _applies(globs: Sequence[str], paths: Sequence[str]) -> bool:
    """Some file matches some glob. The file itself, unlike `_session_launch.matches`: a
    folder called next.js does not make its README JavaScript."""
    regexes = [_session_launch._glob_regex(glob) for glob in globs]
    return any(regex.fullmatch(path) for regex in regexes for path in paths)


def subtask_files(item_id: str) -> list[str]:
    """The `files:` of a subtask of either lane, from the feature_list.json of the cwd."""
    return files_of(item_id, _leaves())


def files_of(item_id: str, leaves: Iterable[_harness.Item]) -> list[str]:
    """The `files:` of a subtask among these. Raises ResolveError."""
    leaf = next((leaf for leaf in leaves if leaf["id"] == item_id), None)
    if leaf is None:
        raise ResolveError(f"unknown subtask {item_id!r} (N.M.K or ISS-n.k of docs/plan/)")
    files = leaf["files"]
    if not isinstance(files, list) or not all(isinstance(rel, str) for rel in files):
        raise ResolveError(f"its files: in {_harness.FEATURES_FILE} are not a list; run make plan")
    return files


def _leaves() -> list[_harness.Item]:
    try:
        return _harness.leaves()
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        # The last three: valid JSON that is not a plan.
        raise ResolveError(
            f"{_harness.FEATURES_FILE} is unreadable ({exc!r}); run make plan"
        ) from exc


def print_for(root: Path, item_id: str) -> int:
    try:
        names = resolve(root, subtask_files(item_id))
    except (ResolveError, IndexFormatError, _config.ConfigError) as exc:
        say("FAIL", f"standards of {item_id}: {exc}", sys.stderr)
        return 1
    for name in names:
        print(name)
    return 0


# ── what a Codex gate gets ───────────────────────────────────────────────────


def skill_files(
    names: Iterable[str], index_path: Path = INDEX
) -> tuple[dict[str, Path], list[str]]:
    """The SKILL.md of each standard, in the toolkit itself (the links of a project may be
    missing or out of date), and the py-* it cannot give. Those only warn: no project chose
    them, and the role of the reviewer asks for them by name all the same. A pack that
    cannot be given raises ResolveError."""
    toolkit = index_path.parent.parent
    found: dict[str, Path] = {}
    missing = []
    for name in names:
        folder = "skills" if name in PY_SKILLS else "packs"
        path = toolkit / folder / name / "SKILL.md"
        if _readable_inside(path, toolkit / folder):
            found[name] = path
        elif name in PY_SKILLS:
            missing.append(name)
        else:
            raise ResolveError(
                f"the pack {name!r} has no readable {name}/SKILL.md inside the toolkit's packs/, "
                f"a fault of the toolkit: update it, or remove the pack from {_config.CONFIG_FILE}"
            )
    return found, missing


def _readable_inside(path: Path, folder: Path) -> bool:
    """This user can read it and no link, of it or of the folder, leads elsewhere (the rule of
    the links of a project, _skill_links.py). False, never an error, in a closed folder."""
    home = Path(os.path.realpath(folder.parent)) / folder.name
    return (
        os.path.isfile(path)
        and os.access(path, os.R_OK)
        and Path(os.path.realpath(path)).is_relative_to(home)
    )


def over_limits(files: Mapping[str, Path]) -> list[str]:
    """A warning for each pack over its limit, and one for those past the limit of the gate."""
    sizes = {name: path.stat().st_size for name, path in files.items() if name not in PY_SKILLS}
    out = [
        f"the pack {name!r} has {size:,} bytes, over the limit of {MAX_PACK_BYTES:,} per pack; "
        "Codex gets it whole"
        for name, size in sizes.items()
        if size > MAX_PACK_BYTES
    ]
    total, past = 0, []
    for name, size in sizes.items():
        total += size
        if total > MAX_GATE_BYTES:
            past.append(name)
    if past:
        out.append(
            f"its packs add up to {total:,} bytes, over the limit of {MAX_GATE_BYTES:,} per "
            f"gate; past it: {', '.join(past)}. Codex gets them all; to spend less, remove "
            f"from {_config.CONFIG_FILE} [standards] packs the ones it can do without"
        )
    return out


def print_gate(root: Path, gate: str, item_id: str) -> int:
    try:
        declared = subtask_files(item_id)
        files, missing = skill_files(resolve(root, declared, gate=gate))
        warnings = over_limits(files)
        if gate == "code":  # its record needs it: what would fail then, fails now
            fingerprint(root, declared)
    except (ResolveError, IndexFormatError, _config.ConfigError, OSError) as exc:
        say("FAIL", f"standards of {item_id}: {exc}", sys.stderr)
        return 1
    for warning in warnings:
        say("WARN", f"standards of {item_id} ({gate} gate): {warning}", sys.stderr)
    if missing:
        text = f"the toolkit has no readable {', '.join(missing)}: Codex does not get the path"
        say("WARN", f"standards of {item_id} ({gate} gate): {text}", sys.stderr)
    for path in files.values():
        print(path)
    return 0


# ── what a code approval was given with ──────────────────────────────────────


def fingerprint(
    root: Path,
    files: Iterable[str],
    index_path: Path = INDEX,
    *,
    extra: Iterable[tuple[object, ...]] = (),
) -> str:
    """One digest of the standards the code gate hands over for `files`, for the record of its
    approval (_gate_run.py): their names, whatever their order, and the content of their
    folders. "" when there is none. Raises what `resolve` and `skill_files` raise, and
    ResolveError or OSError for a file of theirs that cannot be read.

    `extra` is what else the approval depends on for this subtask, each as entries of its own
    kind: the checks and the short list (_checks.approval_entries)."""
    names = resolve(root, files, index_path, gate="code")
    found, _ = skill_files(names, index_path)
    entries: list[tuple[object, ...]] = [
        ("standard", *entry)
        for name in sorted(names)
        for entry in (_tree(name, found[name].parent) if name in found else [(name, "missing")])
    ]
    entries += extra
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest() if entries else ""


def _tree(name: str, path: Path, above: frozenset[str] = frozenset()) -> Iterator[tuple[str, str]]:
    """(name, digest) of every file under `path`, through its links, none left out. Raises
    for anything it cannot read: what changes there would not be seen."""
    real = os.path.realpath(path)
    if real in above:  # a link to a folder it is in
        return
    if os.path.isdir(path):
        for entry in sorted(os.listdir(path)):
            yield from _tree(f"{name}/{entry}", path / entry, above | {real})
    elif os.path.isfile(path):
        yield name, hashlib.sha256(path.read_bytes()).hexdigest()
    else:
        raise ResolveError(f"{path} is not a file that can be read, a fault of the toolkit")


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
    match argv:
        case ["check"]:
            return check(Path.cwd())
        case ["for", item_id]:
            return print_for(Path.cwd(), item_id)
        case ["gate", gate, item_id] if gate in GATES:
            return print_gate(Path.cwd(), gate, item_id)
    print(
        "usage: _standards.py check | for <N.M.K|ISS-n.k> | gate <plan|code> <N.M.K|ISS-n.k>",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
