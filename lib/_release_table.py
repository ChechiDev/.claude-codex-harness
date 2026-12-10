"""The `## Planned releases` table of docs/releases.md (docs/design/releases.md §5).

    ## Planned releases
    | release | phases | goal |
    |---------|--------|------|
    | 0.1.0   | 01, 02 | Import and list notes from the CLI |

The header row, a separator of three cells of dashes (no `:`), then one row per
release up to the first blank line. A row: exactly three cells, read trimmed;
`release` without whitespace; `phases` the ids `NN`, ascending, separated by `, `;
`goal` one line of at most 60 characters. The milestone title is `<release> — <goal>`.

Pure: text in, rows and warnings out. Never raises on what it reads: a plan sealed
before this format, or a row off it, is a warning and the row is skipped (the
caller, project-sync, never fails on it).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

SECTION = "## Planned releases"
HEADER = ("release", "phases", "goal")
GOAL_MAX = 60
SEPARATOR = " — "
RE_COMMENT = re.compile(r"<!--.*?-->", re.S)
RE_FIELD = re.compile(r"^- +(?P<key>[a-z ]+?) *:(?P<value>.*)$")  # as _releases.py reads it
RE_SEPARATOR = re.compile(r"\|( *-+ *\|){3}")
RE_PHASES = re.compile(r"\d{2}(, \d{2})*")
RE_RELEASE = re.compile(r"\S+")


@dataclass(frozen=True)
class Release:
    name: str
    phases: tuple[str, ...]
    goal: str

    @property
    def title(self) -> str:
        """The title of its GitHub milestone."""
        return f"{self.name}{SEPARATOR}{self.goal}"


@dataclass(frozen=True)
class Table:
    releases: tuple[Release, ...]
    warnings: tuple[str, ...]


def applies(text: str) -> bool | None:
    """`- applies: yes` True, `- applies: no: <why>` False, anything else None. Read
    as the releases gate reads it: the header (before the first `## `), comments
    dropped, the last `- applies:` line winning."""
    value = ""
    for line in RE_COMMENT.sub("", text).splitlines():
        if line.startswith("## "):
            break
        if (found := RE_FIELD.match(line)) and found["key"] == "applies":
            value = found["value"].strip()
    if value == "yes":
        return True
    return False if re.fullmatch(r"no:\s*\S.*", value) else None


def _cells(line: str) -> list[str] | None:
    if len(line) < 2 or not (line.startswith("|") and line.endswith("|")):
        return None
    return [cell.strip() for cell in line[1:-1].split("|")]


def _block(text: str) -> list[str] | None:
    """The lines of the table (header first), or None without the section."""
    # A line that is only a comment is dropped, not read as the blank line ending the table.
    marked = [line.strip() for line in RE_COMMENT.sub("\0", text).splitlines()]
    only_comment = ("\0" in line and not line.strip("\0 \t") for line in marked)
    lines = [
        line.replace("\0", "").strip()
        for line, drop in zip(marked, only_comment, strict=True)
        if not drop
    ]
    if SECTION not in lines:
        return None
    rest = lines[lines.index(SECTION) + 1 :]
    while rest and not rest[0]:
        rest.pop(0)
    end = next((i for i, line in enumerate(rest) if not line or line.startswith("#")), len(rest))
    return rest[:end]


def _printable(text: str) -> bool:
    return not any(unicodedata.category(c)[0] == "C" for c in text)


def _row_problem(cells: list[str] | None) -> str | None:
    if cells is None:
        return "not a `| … |` row"
    if len(cells) != len(HEADER):
        return f"{len(cells)} cells, not 3"
    release, phases, goal = cells
    ids = phases.split(", ")
    checks = (
        (
            bool(RE_RELEASE.fullmatch(release)) and _printable(release),
            "the release is empty or has whitespace",
        ),
        (
            bool(RE_PHASES.fullmatch(phases)),
            "phases must be ids `NN` separated by `, ` (no ranges, no names)",
        ),
        (ids == sorted(set(ids)), "phases must be ascending, each once"),
        (
            0 < len(goal) <= GOAL_MAX and _printable(goal),
            f"the goal must be one line of 1-{GOAL_MAX} characters",
        ),
    )
    return next((why for ok, why in checks if not ok), None)


def parse(text: str) -> Table:
    """The releases of `## Planned releases`, in order, and why anything was skipped."""
    block = _block(text)
    if block is None:
        return Table((), (f"no `{SECTION}` section: no release read",))
    if len(block) < 2 or _cells(block[0]) != list(HEADER) or not RE_SEPARATOR.fullmatch(block[1]):
        return Table(
            (),
            (
                f"`{SECTION}` is not a `| release | phases | goal |` table with a "
                "`|---|---|---|` separator: no release read",
            ),
        )
    releases: list[Release] = []
    warnings: list[str] = []
    for line in block[2:]:
        cells = _cells(line)
        problem = _row_problem(cells)
        if problem is None and cells is not None:
            name, phases, goal = cells
            if any(r.name == name for r in releases):
                warnings.append(f"release {name} is twice in `{SECTION}`: the second row skipped")
                continue
            releases.append(Release(name, tuple(phases.split(", ")), goal))
            continue
        warnings.append(f"row skipped in `{SECTION}` ({problem}): {line[:120]}")
    return Table(tuple(releases), tuple(warnings))


def phase_releases(table: Table, phases: Sequence[str]) -> tuple[dict[str, str], list[str]]:
    """({phase: its release} for the phases in exactly one release, coverage warnings)."""
    owners: dict[str, list[str]] = {}
    for release in table.releases:
        for pid in release.phases:
            owners.setdefault(pid, []).append(release.name)
    warnings = [
        f"phase {pid} is in no release of `{SECTION}`" for pid in phases if pid not in owners
    ]
    warnings += [
        f"phase {pid} is in several releases ({', '.join(names)}): it gets none"
        for pid, names in owners.items()
        if len(names) > 1
    ]
    known = set(phases)
    warnings += [
        f"phase {pid} of release {', '.join(names)} is not in the roadmap"
        for pid, names in owners.items()
        if pid not in known
    ]
    single = {pid: names[0] for pid, names in owners.items() if len(names) == 1 and pid in known}
    return single, warnings
