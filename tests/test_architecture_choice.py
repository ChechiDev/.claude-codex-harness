"""Issue #116: the architecture is chosen in docs/stack.md, hexagonal is not assumed."""

from __future__ import annotations

import re

import pytest
from conftest import TOOLKIT

SETS = ("templates", "templates-c")
STACK_REF = "docs/stack.md"


def _text(tset: str, name: str) -> str:
    return (TOOLKIT / tset / name).read_text(encoding="utf-8")


def _c3(tset: str) -> str:
    text = _text(tset, "CHECKPOINTS.md")
    match = re.search(r"^## C3 .*?(?=^## C4)", text, re.S | re.M)
    assert match, "C3 section not found"
    return match.group(0)


@pytest.mark.parametrize("tset", SETS)
def test_architecture_doc_follows_the_stack_decision(tset: str) -> None:
    text = _text(tset, "docs/architecture.md")
    head = text.split("\n## ", 1)[0]
    assert STACK_REF in head
    assert "Architecture" in head
    assert "none" in head.lower()


def test_python_architecture_doc_keeps_hexagonal_rules_for_hexagonal_or_no_answer() -> None:
    text = _text("templates", "docs/architecture.md")
    assert "## Dependency rules" in text
    assert re.search(r"hexagonal.*(no answer|not recorded|no `docs/stack.md`)", text, re.I | re.S)


@pytest.mark.parametrize("tset", SETS)
def test_c3_checkpoint_is_conditional_on_the_stack_decision(tset: str) -> None:
    c3 = _c3(tset)
    assert STACK_REF in c3
    assert "none" in c3.lower()
    assert "hexagonal architecture is respected" not in c3.lower()


@pytest.mark.parametrize("tset", SETS)
def test_agents_table_does_not_fix_hexagonal_layers(tset: str) -> None:
    for line in _text(tset, "AGENTS.md").splitlines():
        if line.startswith(("| `docs/architecture.md`", "| `src/`")):
            assert "hexagonal" not in line.lower(), line


def test_claude_template_does_not_assume_hexagonal() -> None:
    assert "hexagonal" not in _text("templates", "CLAUDE.md").lower()


@pytest.mark.parametrize("tset", SETS)
def test_plan_template_does_not_assume_hexagonal(tset: str) -> None:
    text = _text(tset, "docs/plan/PLAN.md")
    assert "‹architecture (docs/stack.md)" in text
    for line in text.splitlines():
        if "hexagonal" in line.lower():
            assert "layer" in line and "otherwise" in line, line


@pytest.mark.parametrize("tset", SETS)
def test_stack_template_asks_for_a_clear_architecture_value(tset: str) -> None:
    text = _text(tset, "docs/stack.md")
    section = text.split("## Architecture", 1)[1].split("\n## ", 1)[0]
    for value in ("hexagonal", "layered", "none"):
        assert value in section
    assert "first word" in section.lower()


def test_conventions_do_not_name_a_hexagonal_layer_unconditionally() -> None:
    for line in _text("templates", "docs/conventions.md").splitlines():
        if "interfaces/" in line:
            assert "hexagonal" in line, line
