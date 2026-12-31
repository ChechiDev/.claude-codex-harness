"""No criterion or test pins the default of a setting the user can change (fly-in 3.4.5).

The rule is defined once, in the common part of the reviewer role; whoever writes or
reviews criteria and tests points to it or states it. These are instruction texts for
agents, so the contract is that each reader finds the rule, its exception and its limits.
"""

import re
from pathlib import Path

import pytest

TOOLKIT = Path(__file__).resolve().parents[1]


def _flat(rel: str) -> str:
    return " ".join((TOOLKIT / rel).read_text(encoding="utf-8").split())


def _rule() -> str:
    """The `Tunables` criterion of the reviewer role, up to the next criterion."""
    match = re.search(r"- \*\*Tunables\*\*.*?(?= - \*\*)", _flat("codex/reviewer.md"))
    assert match, "reviewer.md defines no Tunables criterion"
    return match.group(0)


def test_the_rule_covers_criteria_and_tests_even_when_pinned_through_the_effect() -> None:
    rule = _rule()
    assert "no criterion or test pins the default" in rule
    assert "a setting the user can change" in rule
    assert "through its effect" in rule
    assert "CHANGES_REQUESTED" in rule


def test_the_rule_still_demands_a_test_that_the_setting_is_obeyed() -> None:
    """Never a weaker test: an implementation that ignores the setting must fail it."""
    rule = _rule()
    assert "sets the values it needs itself" in rule
    assert "the setting's own test, two distinct ones, so that ignoring it fails" in rule


def test_the_only_exception_is_a_value_the_spec_states_as_the_requirement() -> None:
    rule = _rule()
    assert "Only exception: the spec says the value itself is the requirement" in rule
    for case in ("contract", "format", "limit the user asked for"):
        assert case in rule, case


def test_the_rule_never_reopens_finished_or_sealed_work() -> None:
    assert (
        "CHANGES_REQUESTED, but never for `done` or `baseline` subtasks nor for sealed "
        "assertions outside an approved change."
    ) in _rule()


@pytest.mark.parametrize("rel", ["codex/plan-mode.md", "codex/spec-checks.md"])
def test_the_gates_that_write_or_check_them_point_to_the_rule(rel: str) -> None:
    assert re.search(r"Tunables[^.]*`reviewer\.md`", _flat(rel)), rel


def test_the_plan_gate_rejects_a_pinned_criterion_instead_of_testing_it() -> None:
    text = _flat("codex/plan-mode.md")
    assert "a criterion that asks for it → `CHANGES_REQUESTED`, the spec changes first" in text


CLAUDE_ROLES = {
    "agents/claude-planner.md": (
        "Write the behaviour and that the setting is obeyed, with two distinct values the test "
        "sets",
        "so that ignoring the setting fails",
    ),
    "agents/implementer.md": (
        "a test sets the values it needs itself, and the setting's own test sets two distinct "
        "ones and checks each is obeyed",
    ),
    "lib/WORKFLOW.md": (
        "a test sets the values it needs itself, and the setting's own test sets two distinct "
        "ones and checks each is obeyed",
    ),
}


@pytest.mark.parametrize("rel", CLAUDE_ROLES)
def test_claude_roles_state_the_rule(rel: str) -> None:
    """They never read codex/, so a pointer would not reach them."""
    text = _flat(rel)
    needles = ("default of a setting the user can change", "the value itself is the requirement")
    for needle in (*needles, *CLAUDE_ROLES[rel]):
        assert needle in text, (rel, needle)
