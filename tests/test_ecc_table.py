"""docs/ecc-catalog.md: one row for each skill and agent of catalog/ecc/ (Track 2, E2)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from conftest import TOOLKIT
from pack_rules import NAMES, NOT_UNDER_MIT_OF_ECC, NOTHING, ecc_references

ECC = TOOLKIT / "catalog" / "ecc"
TABLE = TOOLKIT / "docs" / "ecc-catalog.md"
COLUMNS = ["Name", "What it is for", "Clash", "Risk", "ECC references"]
CLASHES = {"none", "review", "plan", "code", "docs", "git", "flow", "py-*"}
RISKS = ("low", "medium", "high")
NONE = "—"
COPIED_WORDS = 8  # a run this long in both texts is a copy


def _rows(text: str, title: str) -> list[list[str]]:
    section = text.partition(f"\n## {title}\n")[2].partition("\n## ")[0]
    lines = [line for line in section.splitlines() if line.startswith("|")]
    cells = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
    assert cells[0] == COLUMNS
    return cells[2:]


def _entries(kind: str) -> dict[str, Path]:
    found = (ECC / kind).iterdir()
    return {path.name.removesuffix(".md"): path for path in found}


def _pages(entry: Path) -> str:
    files = [entry] if entry.is_file() else sorted(entry.rglob("*.md"))
    return "\n\n".join(path.read_text("utf-8", "replace") for path in files)


def _references(name: str, entry: Path) -> str:
    """What an adapted copy has to replace: `NOTHING` is ours, so no name is excused."""
    found = [cited for cited in ecc_references(_pages(entry), NAMES, NOTHING) if cited != name]
    return ", ".join(found) or NONE


def _runs(text: str) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {tuple(words[i : i + COPIED_WORDS]) for i in range(len(words) - COPIED_WORDS + 1)}


@pytest.mark.parametrize(("title", "kind"), [("Skills", "skills"), ("Agents", "agents")])
def test_the_table_has_every_entry_once_and_no_other(title: str, kind: str) -> None:
    rows = _rows(TABLE.read_text("utf-8"), title)
    assert [row[0] for row in rows] == sorted(_entries(kind))


@pytest.mark.parametrize(("title", "kind"), [("Skills", "skills"), ("Agents", "agents")])
def test_every_row_is_complete(title: str, kind: str) -> None:
    for row in _rows(TABLE.read_text("utf-8"), title):
        assert len(row) == len(COLUMNS) and all(row), row
        assert set(row[2].split(", ")) <= CLASHES, row
        assert row[3].split(":")[0] in RISKS, row


@pytest.mark.parametrize(("title", "kind"), [("Skills", "skills"), ("Agents", "agents")])
def test_the_references_are_the_ones_the_text_has(title: str, kind: str) -> None:
    entries = _entries(kind)
    wrong = {
        row[0]: expected
        for row in _rows(TABLE.read_text("utf-8"), title)
        if row[0] in entries and row[4] != (expected := _references(row[0], entries[row[0]]))
    }
    assert wrong == {}, "the last column of these rows has to be as shown"


@pytest.mark.parametrize(("title", "kind"), [("Skills", "skills"), ("Agents", "agents")])
def test_no_row_is_a_copy_of_the_text_of_ecc(title: str, kind: str) -> None:
    entries = _entries(kind)
    copied = [
        row[0]
        for row in _rows(TABLE.read_text("utf-8"), title)
        if _runs(row[1]) & _runs(_pages(entries[row[0]]))
        or _runs(row[3]) & _runs(_pages(entries[row[0]]))
    ]
    assert copied == []


def test_the_source_of_the_table_is_the_catalog_of_now() -> None:
    commit = re.search(r'^commit = "([0-9a-f]{40})"', (ECC / "SOURCE.toml").read_text(), re.M)
    assert commit and commit[1] in TABLE.read_text("utf-8")


def test_what_is_not_under_the_license_of_ecc_is_known() -> None:
    """A page that says another license, or a folder with the license of somebody else: no pack
    can come from them, and the table says it."""
    found = set()
    for name, entry in _entries("skills").items():
        said = re.search(r"^license:\s*(.+)$", (entry / "SKILL.md").read_text("utf-8"), re.M)
        owner = [p for p in entry.glob("LICENSE*") if "Affaan" not in p.read_text("utf-8")]
        if (said and said[1] != "MIT") or owner:
            found.add(f"skills/{name}")
    assert found == NOT_UNDER_MIT_OF_ECC
    rows = {f"skills/{row[0]}": row for row in _rows(TABLE.read_text("utf-8"), "Skills")}
    assert [name for name in sorted(found) if "licence" not in rows[name][3]] == []
