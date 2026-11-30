"""Delivery 3c: the leader and the implementer run on sonnet / medium; a stronger model
is only used after the user says so (2 rejections of the `code` gate)."""

from __future__ import annotations

import re

import pytest
from conftest import TOOLKIT

START = "claude --model sonnet --effort medium"


def _read(rel: str) -> str:
    return (TOOLKIT / rel).read_text(encoding="utf-8")


def _flat(rel: str) -> str:
    return " ".join(_read(rel).split())


def _section(rel: str, title: str) -> str:
    body = _read(rel).split(f"\n{title}\n", 1)[1]
    return " ".join(re.split(r"\n##+ ", body, maxsplit=1)[0].split())


@pytest.mark.parametrize("agent", ["leader", "implementer"])
def test_the_agent_declares_sonnet_medium(agent: str) -> None:
    frontmatter = _read(f"agents/{agent}.md").split("---", 2)[1]
    assert re.search(r"^model: sonnet$", frontmatter, re.M)
    assert re.search(r"^effort: medium$", frontmatter, re.M)


@pytest.mark.parametrize("rel", ["lib/WORKFLOW.md", "docs/usage.md", "README.md"])
def test_the_docs_start_the_main_session_with_both_flags(rel: str) -> None:
    assert START in _read(rel)


@pytest.mark.parametrize(
    "rel", ["agents/leader.md", "lib/WORKFLOW.md", "docs/usage.md", "README.md"]
)
def test_no_doc_still_runs_the_leader_on_opus(rel: str) -> None:
    text = _flat(rel)
    assert "claude --model opus" not in text
    assert "Opus 5.5 / high)" not in text and "(main session, Opus" not in text
    assert not re.search(r"\| `?leader`?[^|\n]*\|[^\n]*[Oo]pus", _read(rel))


def test_two_code_rejections_ask_before_using_opus() -> None:
    text = _section("agents/leader.md", "## Model routing")
    assert "2 `code` gate rejections in a row" in text
    assert "progress/review_history/" in text
    assert "new `implementer` subagent" in text
    assert "ask the user" in text and "Opus 5.5 / high" in text
    assert '`model: "opus"`' in text and '`effort: "high"`' in text
    assert "resumed `fix`" in text


@pytest.mark.parametrize("rel", ["agents/leader.md", "lib/WORKFLOW.md"])
def test_every_model_change_is_asked(rel: str) -> None:
    assert "Never change a model without asking the user" in _flat(rel)


def test_the_frontmatter_model_of_the_implementer_names_the_approved_exception() -> None:
    text = _section("lib/WORKFLOW.md", "### Parallel sessions")
    assert (
        "keep the model of their own frontmatter, unless the user approves Opus for "
        'the implementer after 2 `code` gate rejections (see "Model routing")' in text
    )


def test_the_cycle_points_a_rejected_code_gate_to_the_rule() -> None:
    cycle = _section("agents/leader.md", "## Per-subtask cycle")
    assert 'after the 2nd rejection in a row, see "Model routing"' in cycle
