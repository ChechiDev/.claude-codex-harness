"""The three plain-word fields have one spelling: what claude-planner is told to write,
what the plan template documents, what the card reads and what Codex checks (a renamed one
would silently empty cards)."""

from __future__ import annotations

import re
import tomllib

import _project_card as card
import pytest
from conftest import TOOLKIT

KEYS = ("plain", "done_when", "try_it")
TEMPLATE_SETS = ("templates", "templates-c")
RE_FIELD = re.compile(r"\s*- (plain|done_when|try_it): ")


def _plan_template(tset: str) -> str:
    return (TOOLKIT / tset / "docs" / "plan" / "PLAN.md").read_text()


def _plain_words(tset: str) -> str:
    """The template's section about the three fields."""
    return _plan_template(tset).split("\n### Plain words", 1)[1].split("\n### ", 1)[0]


def test_the_planners_example_is_what_the_card_reads() -> None:
    text = (TOOLKIT / "agents" / "claude-planner.md").read_text()
    lines = [ln.strip() for ln in text.splitlines() if RE_FIELD.match(ln)]
    assert [ln.split(":")[0].removeprefix("- ") for ln in lines] == list(KEYS)
    words = card.words("# 1.1.1 Parser\n- depends: none\n" + "\n".join(lines) + "\n")
    assert words.plain.startswith("Checks the map")
    assert words.done_when and words.try_it
    assert card.task_words("## 1.1 Maps\n- goal: g.\n" + "\n".join(lines), "1.1") == words


def test_codex_and_the_docs_name_the_same_fields() -> None:
    for rel in ("codex/spec-checks.md", "docs/configuration.md", "docs/usage.md"):
        text = (TOOLKIT / rel).read_text()
        assert all(f"{key}:`" in text for key in KEYS), rel


@pytest.mark.parametrize("tset", TEMPLATE_SETS)
def test_the_plan_templates_example_is_what_the_card_reads(tset: str) -> None:
    fields = _plain_words(tset).split("```markdown\n", 1)[1].split("```", 1)[0]
    words = card.words(f"# 1.1.1 Email\n- depends: none\n{fields}")
    assert words.plain and words.done_when and words.try_it
    assert card.task_words(f"## 1.1 Users\n- goal: g.\n{fields}", "1.1") == words


@pytest.mark.parametrize("tset", TEMPLATE_SETS)
def test_the_plan_template_says_the_fields_are_optional_and_only_with_project(tset: str) -> None:
    said = _plain_words(tset)
    assert "optional" in said and "sealed" in said
    assert re.search(r"\bonly (when|if|with)\b.{0,40}`\[project\]`", said, re.DOTALL)


@pytest.mark.parametrize("tset", TEMPLATE_SETS)
def test_the_spec_example_of_the_plan_template_does_not_need_them(tset: str) -> None:
    """A project without [project] copies the example as it is."""
    spec = _plan_template(tset).split("### Subtask spec", 1)[1].split("```markdown", 1)[1]
    assert not any(RE_FIELD.match(ln) for ln in spec.split("```", 1)[0].splitlines())


@pytest.mark.parametrize("tset", TEMPLATE_SETS)
def test_the_plan_template_belongs_to_the_project(tset: str) -> None:
    """Copied once, never managed: a new text gives an installed project no drift."""
    manifest = tomllib.loads((TOOLKIT / tset / "MANIFEST.toml").read_text())
    assert "docs/plan/PLAN.md" not in [t["path"] for t in manifest["template"]]
