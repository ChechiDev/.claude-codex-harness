"""The base checks that the toolkit brings (Track 2, E3): the real index and its texts.

Every project gets them without choosing anything, also one that was already running. Codex
writes the texts and Claude accepts each version (codex/checks/PROVENANCE.toml).
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from pathlib import Path

import _checks
import _standards
import pytest

TEXTS = _checks.INDEX.parent
# Once published a name does not change: projects write it in [checks.not_applicable], and it is
# in the approved plans. To rename one, `formerly` of the index.
POINTS = {
    "unit": ("behaviour", "edges"),
    "functional": ("entry",),
    "component": ("states", "interaction"),
    "integration": ("boundary",),
    "acceptance": ("criteria",),
    "regression": ("bug", "contract"),
    "smoke": ("start",),
    "coverage": ("branches",),
    "static-analysis": ("types", "flow"),
    "lint": ("suppressions", "conventions"),
    "penetration": ("injection", "access", "destinations", "decoding", "exposure"),
    "threat-model": ("entries", "abuse"),
    "config": ("secrets", "defaults", "validation"),
    "stability": (
        "errors", "timeouts", "retries", "concurrency", "resources", "partial", "exit",
        "interruption",
    ),
}  # fmt: skip
FILES = {
    "tests-base": ("unit", "functional", "component", "integration", "acceptance", "regression",
                   "smoke", "coverage"),
    "static": ("static-analysis", "lint"),
    "security": ("penetration", "threat-model", "config"),
    "stability": ("stability",),
}  # fmt: skip
HOW = "## How to apply\n"


def _text(name: str) -> str:
    return (TEXTS / f"{name}.md").read_text(encoding="utf-8")


def _sections(text: str) -> dict[str, str]:
    _, *parts = re.split(r"^## ", text, flags=re.M)
    return {title: body for title, _, body in (part.partition("\n") for part in parts)}


def test_every_project_gets_these_checks() -> None:
    index = _checks.load_index()
    base = {name: tuple(check.points) for name, check in index.items() if check.base}
    assert base == POINTS
    for name, checks in FILES.items():
        assert [check.name for check in index.values() if check.file == name] == list(checks)


def test_codex_gets_them_when_it_reviews_the_code() -> None:
    """All of them: one that only ran in a gate that gets no text would never be looked at."""
    assert all("code" in check.gates for check in _checks.load_index().values() if check.base)


@pytest.mark.parametrize("name", FILES)
def test_each_text_has_a_section_per_check_and_says_when_each_point_does_not_apply(
    name: str,
) -> None:
    sections = _sections(_text(name))
    assert list(sections) == ["How to apply", *FILES[name]]
    for check in FILES[name]:
        bullets = re.split(r"^- ", sections[check], flags=re.M)[1:]
        named = [re.match(r"\*\*([a-z-]+)\*\*", bullet) for bullet in bullets]
        assert tuple(match[1] for match in named if match) == POINTS[check]
        for bullet in bullets:
            assert "does not apply" in " ".join(bullet.lower().split()), bullet


def test_they_share_how_to_apply_them() -> None:
    """Codex can get only one of them."""
    assert len({_sections(_text(name))["How to apply"] for name in FILES}) == 1


def test_they_fit_in_a_gate_with_the_largest_pack() -> None:
    sizes = {name: (TEXTS / f"{name}.md").stat().st_size for name in FILES}
    assert all(size <= _checks.MAX_TEXT_BYTES for size in sizes.values()), sizes
    assert sum(sizes.values()) + _standards.MAX_PACK_BYTES <= _standards.MAX_GATE_BYTES, sizes


def test_claude_accepted_each_text_as_it_is() -> None:
    """D4: an edit, by whoever, needs to be accepted again."""
    accepted = tomllib.loads((TEXTS / "PROVENANCE.toml").read_text("utf-8"))
    assert set(accepted) == {path.stem for path in TEXTS.glob("*.md")}
    for name, entry in accepted.items():
        digest = hashlib.sha256((TEXTS / f"{name}.md").read_bytes()).hexdigest()
        assert entry["sha256"] == digest, f"{name}.md is not the text that was accepted"


# ── which ones a subtask gets ────────────────────────────────────────────────


def _of(root: Path, files: list[str], toml: str = "") -> list[str]:
    (root / "harness.toml").write_text(toml)
    return [name for applied in _checks.resolve(root, files) for name in applied.names]


@pytest.mark.parametrize("files", [["src/pkg/cart.py"], ["src/main.c"], []])
def test_a_project_that_chose_nothing_gets_all_but_those_of_an_interface(
    tmp_path: Path, files: list[str]
) -> None:
    found = _of(tmp_path, files)
    assert {"stability.errors", "penetration.access", "unit.behaviour"} <= set(found)
    assert not [name for name in found if name.startswith("component.")]


@pytest.mark.parametrize(
    "rel",
    ["src/ui/Cart.tsx", "src/Cart.vue", "src/index.html", "src/cart.component.ts", "web/cart.js"],
)
def test_an_interface_file_gets_those_of_components(tmp_path: Path, rel: str) -> None:
    assert "component.states" in _of(tmp_path, [rel])


def test_a_point_that_the_human_marked_is_not_asked_for(tmp_path: Path) -> None:
    toml = '[checks.not_applicable]\n"stability.timeouts" = "no network calls"\n'
    found = _of(tmp_path, ["src/pkg/cart.py"], toml)
    assert "stability.timeouts" not in found and "stability.errors" in found


def test_the_security_pack_can_be_chosen_with_all_the_base_checks(tmp_path: Path) -> None:
    (tmp_path / "harness.toml").write_text('[standards]\npacks = ["security"]\n')
    names = _standards.resolve(tmp_path, ["src/api/cart.ts"], gate="code")
    assert names == ("security",)
    packs, _ = _standards.skill_files(names)
    total = packs["security"].stat().st_size + sum(
        (TEXTS / f"{name}.md").stat().st_size for name in FILES
    )
    assert total <= _standards.MAX_GATE_BYTES
