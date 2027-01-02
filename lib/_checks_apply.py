#!/usr/bin/env python3
"""`make checks-apply`: the human takes the proposal of checks to harness.toml (Track 2).

Human-only, from a terminal: the guards refuse it to Claude, and so does this program inside an
agent session. It reads the proposal of `make checks-propose` with the rules of
_checks_propose.py, shows each change with its reason and asks. A yes writes `[checks]` and
`[standards]` of harness.toml, whole or not at all; the rest of the file stays byte for byte.

What you had decided stays:
  - `off` is never touched: a proposal cannot take a base check away;
  - a check or a pack that you chose stays, also when the proposal says no;
  - the reason you gave for a point that does not apply stays, if the proposal agrees.
A point that the proposal says does apply is taken out of [checks.not_applicable].

A section that has comments, or is written in a way that cannot be replaced safely, is left to
you: it prints what to write and changes nothing.

Usage: python3 _checks_apply.py apply
Exit: 0 written, or nothing to change; 1 a failure or a no: harness.toml is as it was; 2 usage.
"""

from __future__ import annotations

import json
import shlex
import sys
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _changelog
import _checks_propose
import _config
import project_init
from _checks_propose import Offer, Proposal, ProposalError, quoted
from _status import say

CHECKS, STANDARDS = "checks", "standards"
SINGLE_LINK = Path(".claude/skills")  # a link: no place in it for a pack
FAILURES = (ProposalError, _changelog.ChangelogError, *_checks_propose.CANNOT)


class ByHandError(ValueError):
    """The section cannot be replaced without losing something of the human's."""


@dataclass(frozen=True, slots=True)
class Selection:
    """What harness.toml says, or will say, in its two sections."""

    checks: _config.ChecksChoice
    packs: tuple[str, ...]


def _now(root: Path) -> Selection:
    checks = _config.load_checks(root) or _config.ChecksChoice()
    return Selection(checks, _config.load_standards(root) or ())


# ── what it will say ─────────────────────────────────────────────────────────


def _wanted(now: Selection, proposal: Proposal, available: Offer) -> Selection:
    off = now.checks.off
    chosen = [
        name
        for name, choice in proposal.checks.items()
        if choice.use and not available.checks[name].base and name not in off
    ]
    return Selection(
        _config.ChecksChoice(
            tuple(dict.fromkeys((*now.checks.use, *chosen))),
            off,
            _not_applicable(now.checks, proposal, available),
        ),
        tuple(dict.fromkeys((*now.packs, *(n for n, c in proposal.packs.items() if c.use)))),
    )


def _not_applicable(
    now: _config.ChecksChoice, proposal: Proposal, available: Offer
) -> dict[str, str]:
    """The proposal decides on the points of what it uses; the rest stays as it is."""
    proposed = {
        f"{name}.{point}": reason
        for name, choice in proposal.checks.items()
        if name not in now.off
        for point, reason in choice.not_applicable.items()
    }
    decided = {
        f"{name}.{point}"
        for name, choice in proposal.checks.items()
        if choice.use and name not in now.off
        for point in available.checks[name].points
    }
    mine = {k: why for k, why in now.not_applicable.items() if k in proposed or k not in decided}
    return {**mine, **{key: why for key, why in proposed.items() if key not in mine}}


# ── what it shows ────────────────────────────────────────────────────────────


def _changes(now: Selection, want: Selection, proposal: Proposal) -> Iterator[str]:
    for name in want.checks.use:
        if name not in now.checks.use:
            yield f"+ check {name}: {proposal.checks[name].reason}"
    for key, reason in want.checks.not_applicable.items():
        if key not in now.checks.not_applicable:
            yield f"+ does not apply: {key}: {reason}"
    for key, reason in now.checks.not_applicable.items():
        if key not in want.checks.not_applicable:
            why = proposal.checks[key.split(".")[0]].reason
            yield f"- does not apply: {key}: it does ({why}). You had: {reason}"
    for name in want.packs:
        if name not in now.packs:
            yield f"+ pack {name}: {proposal.packs[name].reason}"


def _kept(now: Selection, proposal: Proposal) -> Iterator[str]:
    """What stays although the proposal says otherwise."""
    for names, choices in ((now.checks.use, proposal.checks), (now.packs, proposal.packs)):
        for name in names:
            if name in choices and not choices[name].use:
                yield f"{name} stays, you chose it; the proposal says no: {choices[name].reason}"
    for name in now.checks.off:
        yield f"{name} stays off: only you put it back, by hand"


def _show(now: Selection, want: Selection, proposal: Proposal, available: Offer) -> None:
    print(f"── Proposal for harness.toml: {proposal.project}")
    print(f"Based on: {proposal.based_on}\n")
    for line in _changes(now, want, proposal):
        print(f"  {line}")
    for line in _kept(now, proposal):
        print(f"    {line}")
    for name, check in available.checks.items():
        left_out = [p for p in check.points if f"{name}.{p}" in want.checks.not_applicable]
        in_use = check.base or name in want.checks.use
        if in_use and name not in want.checks.off and _checks_propose.nothing_left(check, left_out):
            _checks_propose.warn_nothing_left(name)


# ── harness.toml ─────────────────────────────────────────────────────────────


def _current(path: Path) -> str:
    """Its text, "" without the file; line endings as they are. Never through a link: writing
    would turn it into a file."""
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ProposalError(f"{path.name} is not a regular file (a link?)")
    return path.read_bytes().decode("utf-8") if path.exists() else ""


def _blocks(now: Selection, want: Selection) -> dict[str, list[str]]:
    """The sections that change, as their lines."""
    blocks = {}
    if want.packs != now.packs:
        blocks[STANDARDS] = ["[standards]", f"packs = {_names(want.packs)}"]
    if want.checks != now.checks:
        blocks[CHECKS] = list(_checks_block(want.checks))
    return blocks


def _checks_block(choice: _config.ChecksChoice) -> Iterator[str]:
    yield "[checks]"
    if choice.use:
        yield f"use = {_names(choice.use)}"
    if choice.off:
        yield f"off = {_names(choice.off)}"
    if choice.not_applicable:
        yield from ("", "[checks.not_applicable]")
        yield from (f"{quoted(k)} = {quoted(why)}" for k, why in choice.not_applicable.items())


def _names(names: tuple[str, ...]) -> str:
    return f"[{', '.join(quoted(name) for name in names)}]"


def _replaced(text: str, section: str, block: list[str]) -> str:
    """The text with that section changed, or added at the end. Raises ByHandError."""
    data = tomllib.loads(text)
    eol = "\r\n" if "\r\n" in text else "\n"
    lines = text.split("\n")
    places = _places(lines, section)
    if section not in data:
        gap = "" if not text else (eol if text.endswith("\n") else eol * 2)
        new = text + gap + eol.join([*block, ""])
    elif not places or _has_comments(lines, places, data[section]):
        raise ByHandError(f"[{section}] has comments, or it is not written as a table of its own")
    else:
        new = "\n".join(_put(lines, places, [line + eol[:-1] for line in block]))
    if not text.endswith("\n"):  # the section was the last one, without a final newline
        new = new.removesuffix("\r")
    _same_otherwise(new, {**data, **tomllib.loads("\n".join(block))})
    return new


def _put(lines: list[str], places: list[range], block: list[str]) -> list[str]:
    """The block in the first place; the others go."""
    out, at = [], 0
    for place in places:
        out += lines[at : place.start]
        out += block if place is places[0] else []
        at = place.stop
    return out + lines[at:]


def _same_otherwise(new: str, expected: dict[str, Any]) -> None:
    """Whatever the text was like, only the section can have changed."""
    try:
        same = tomllib.loads(new) == expected
    except ValueError:
        same = False
    if not same:
        raise ByHandError("its sections cannot be told apart safely")


def _places(lines: list[str], section: str) -> list[range]:
    """The lines of each run of tables of the section. What comes after its last value (blank
    lines, comments) is of the next table."""
    headers = [(at, key) for at, line in enumerate(lines) if (key := _header(line))]
    places: list[range] = []
    ends = [*(at for at, _ in headers[1:]), len(lines)]
    for (at, key), after in zip(headers, ends, strict=False):  # one end more without headers
        if key != section:
            continue
        goes_on = after < len(lines) and _header(lines[after]) == section
        end = after if goes_on else _last_value(lines, at, after)
        start = places.pop().start if places and places[-1].stop == at else at
        places.append(range(start, end))
    return places


def _last_value(lines: list[str], start: int, end: int) -> int:
    while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].lstrip()[0] == "#"):
        end -= 1
    return end


def _header(line: str) -> str:
    """The first key of a line `[a.b]` or `[[a]]`; "" for any other."""
    if not line.lstrip().startswith("["):
        return ""
    try:
        return next(iter(tomllib.loads(line.strip())), "")
    except ValueError:
        return ""


def _has_comments(lines: list[str], places: list[range], section: object) -> bool:
    """Every `#` of a section without comments is in its values. One written as an escape
    (`\\u0023`) would hide a comment from the count: with any escape of that kind, a `#` is
    taken for a comment."""
    text = "\n".join(lines[at] for place in places for at in place)
    written = text.count("#")
    if written and "\\u" in text.lower():
        return True
    return written != json.dumps(section, ensure_ascii=False, default=str).count("#")


# ── the run ──────────────────────────────────────────────────────────────────


def _apply(root: Path) -> int:
    _changelog.require_human("make checks-apply")
    path = root / _config.CONFIG_FILE
    text, now = _current(path), _now(root)
    available = _checks_propose.offer(root)
    proposal = _checks_propose.read(root, available)
    want = _wanted(now, proposal, available)
    _show(now, want, proposal, available)
    blocks = _blocks(now, want)
    if not blocks:
        say("OK", "nothing to change: harness.toml already says it")
        return 0
    new = _rewritten(text, blocks)
    if new is None:
        return 1
    if not _agreed():
        say("SKIP", "cancelled: harness.toml is as it was")
        return 1
    if _current(path) != text:
        raise ProposalError(f"{path.name} changed while it was asking: run it again")
    project_init._atomic(path, new)
    say("OK", f"written: {', '.join(f'[{section}]' for section in blocks)} of {path.name}")
    _next_steps(root, blocks)
    return 0


def _rewritten(text: str, blocks: Mapping[str, list[str]]) -> str | None:
    """The new text; None, with what to write, if it is the human who has to do it."""
    new = text
    try:
        for section, block in blocks.items():
            new = _replaced(new, section, block)
    except ByHandError as exc:
        print("\nThese sections should say:\n")
        print("\n\n".join("\n".join(block) for block in blocks.values()))
        say("FAIL", f"write them by hand in harness.toml: {exc}. Nothing was changed", sys.stderr)
        return None
    return new


def _agreed() -> bool:
    try:
        return input("\nWrite it in harness.toml? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def _next_steps(root: Path, blocks: Mapping[str, list[str]]) -> None:
    print("Next:")
    if STANDARDS in blocks and (root / SINGLE_LINK).is_symlink():
        toolkit = Path(__file__).resolve().parent.parent
        command = [f"{toolkit}/install.sh", str(root), "--migrate-skills"]
        print("  so that the packs reach Claude, see the plan and then run it with --apply:")
        print(f"    {shlex.join(command)}")
    elif STANDARDS in blocks:
        print("  make harness-link   # the packs reach Claude")
    print("  make check, and commit harness.toml")
    if CHECKS in blocks:
        print("  a subtask in progress may have to repeat its plan gate")


def _run(root: Path) -> int:
    try:
        return _apply(root)
    except FAILURES as exc:
        say("FAIL", f"checks-apply: {exc}", sys.stderr)
        return 1


def main(argv: list[str]) -> int:
    if argv != ["apply"]:
        print("usage: _checks_apply.py apply", file=sys.stderr)
        return 2
    return _run(Path.cwd())


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
