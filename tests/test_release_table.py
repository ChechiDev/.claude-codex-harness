"""The `## Planned releases` table of docs/releases.md (docs/design/releases.md §5).

project-sync reads it to set the Release field and one GitHub milestone per row. An
old table or a row off the grammar is a warning and is skipped, never a failure.
"""

from __future__ import annotations

import _release_table as rt
import pytest
from conftest import TOOLKIT

HEAD = "## Planned releases\n| release | phases | goal |\n|---------|--------|------|\n"
GOOD = (
    "# Releases\n- applies: yes\n\n"
    + HEAD
    + "| 0.1.0   | 01, 02 | Import and list notes from the CLI |\n"
    + "| 0.2.0   | 03     | Sync notes between two machines |\n"
    + "\n## Why these releases\n- 0.1.0 (MVP): x\n"
)


def _rows(text: str) -> list[tuple[str, tuple[str, ...], str]]:
    return [(r.name, r.phases, r.goal) for r in rt.parse(text).releases]


def test_a_table_in_the_grammar_is_read() -> None:
    table = rt.parse(GOOD)
    assert _rows(GOOD) == [
        ("0.1.0", ("01", "02"), "Import and list notes from the CLI"),
        ("0.2.0", ("03",), "Sync notes between two machines"),
    ]
    assert table.warnings == ()
    assert table.releases[0].title == "0.1.0 — Import and list notes from the CLI"


def test_the_design_and_template_examples_parse() -> None:
    design = (TOOLKIT / "docs/design/releases.md").read_text()
    block = design[design.index("```\n# Releases") :]
    assert _rows(block[: block.index("\n```")]) == [("0.1.0", ("01", "02"), "<what the user gets>")]


def test_rows_stop_at_the_first_blank_line_and_comments_are_ignored() -> None:
    text = HEAD + "<!-- a note -->\n| 0.1.0 | 01 | a |\n\n| 0.2.0 | 02 | b |\n"
    assert _rows(text) == [("0.1.0", ("01",), "a")]


@pytest.mark.parametrize(
    "row",
    [
        "| 0.1.0 | 01-03 | x |",  # a range
        "| 0.1.0 | 01,02 | x |",  # no space
        "| 0.1.0 | 02, 01 | x |",  # descending
        "| 0.1.0 | 01, 01 | x |",  # repeated
        "| 0.1.0 | Phase 01 | x |",  # a name
        "| 0.1.0 |  | x |",  # no phase
        "| 0 1 | 01 | x |",  # whitespace in the release
        "|  | 01 | x |",  # no release
        "| 0.1.0 | 01 |  |",  # no goal
        "| 0.1.0 | 01 | " + "x" * 61 + " |",  # goal too long
        "| 0.1.0 | 01 | a | b |",  # four cells
        "0.1.0 | 01 | x",  # no pipes around
        "| 0.1.0 | 01 | a\x07b |",  # a control character
    ],
)
def test_a_row_off_the_grammar_warns_and_is_skipped(row: str) -> None:
    table = rt.parse(HEAD + row + "\n| 0.9.0 | 09 | fine |\n")
    assert _rows(HEAD + row + "\n| 0.9.0 | 09 | fine |\n") == [("0.9.0", ("09",), "fine")]
    assert len(table.warnings) == 1 and "skipped" in table.warnings[0]


def test_a_release_twice_keeps_the_first() -> None:
    table = rt.parse(HEAD + "| 0.1.0 | 01 | a |\n| 0.1.0 | 02 | b |\n")
    assert [(r.name, r.goal) for r in table.releases] == [("0.1.0", "a")]
    assert "0.1.0" in table.warnings[0] and "twice" in table.warnings[0]


@pytest.mark.parametrize(
    "text",
    [
        "# Releases\n- applies: yes\n",  # no section
        "## Planned releases\n| Version | Phases | What |\n|---|---|---|\n| 1 | 01 | x |\n",
        "## Planned releases\n| release | phases | goal |\n|:--|---|---|\n| 0.1.0 | 01 | x |\n",
        "## Planned releases\n| release | phases | goal |\n| 0.1.0 | 01 | x |\n",
    ],
)
def test_an_old_or_unreadable_table_warns_and_reads_nothing(text: str) -> None:
    table = rt.parse(text)
    assert table.releases == ()
    assert len(table.warnings) == 1


def test_parse_never_raises_on_garbage() -> None:
    for text in ("", "## Planned releases", "## Planned releases\n|", "\x00|||\n## Planned"):
        rt.parse(text)


@pytest.mark.parametrize(
    ("line", "want"),
    [
        ("- applies: yes", True),
        ("- applies: no: an internal tool", False),
        ("- applies: maybe", None),
        ("", None),
    ],
)
def test_applies(line: str, want: bool | None) -> None:
    assert rt.applies(f"# Releases\n{line}\n\n{HEAD}") is want


def test_applies_is_read_like_the_releases_gate() -> None:
    """The header only (before the first `## `), the last line winning."""
    assert rt.applies("# Releases\n- applies: no: x\n- applies: yes\n") is True
    assert rt.applies("# Releases\n- applies: yes\n- applies: no: x\n") is False
    assert rt.applies("# Releases\n\n## Compatibility\n- applies: yes\n") is None


def test_applies_ignores_comments() -> None:
    assert rt.applies("# Releases\n<!--\n- applies: no: x\n-->\n- applies: yes\n") is True


def test_coverage_names_missing_doubled_and_unknown_phases() -> None:
    table = rt.parse(HEAD + "| 0.1.0 | 01, 02 | a |\n| 0.2.0 | 02, 07 | b |\n")
    owners, warnings = rt.phase_releases(table, ["01", "02", "03"])
    assert owners == {"01": "0.1.0"}
    text = "\n".join(warnings)
    assert "phase 03" in text and "no release" in text
    assert "phase 02" in text and "0.1.0, 0.2.0" in text
    assert "phase 07" in text and "not in the roadmap" in text


def test_full_coverage_has_no_warning() -> None:
    owners, warnings = rt.phase_releases(rt.parse(GOOD), ["01", "02", "03"])
    assert owners == {"01": "0.1.0", "02": "0.1.0", "03": "0.2.0"}
    assert warnings == []


def test_module_has_no_side_effects() -> None:
    """A pure parser: reading text, never files (project-sync reads the file)."""
    source = (TOOLKIT / "lib" / "_release_table.py").read_text()
    for needle in ("open(", "write_text", "subprocess", "read_text"):
        assert needle not in source, needle
