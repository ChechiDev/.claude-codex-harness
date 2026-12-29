"""What the agent and the shared rules say of the orchestrator, against its program."""

from __future__ import annotations

import re

import _orchestrate as cli
import pytest
from _orchestrate_plan import Stage
from _orchestrate_watch import Event
from conftest import TOOLKIT

AGENT = (TOOLKIT / "agents/orchestrator.md").read_text()
FLAT = " ".join(AGENT.split())


def test_the_agent_runs_on_the_model_that_open_asks_for() -> None:
    head = AGENT.split("---")[1]
    assert f"name: {cli.AGENT}\n" in head
    assert f"model: {cli.MODEL}\n" in head and f"effort: {cli.EFFORT}\n" in head


def test_the_agent_cannot_edit_nor_delegate() -> None:
    tools = re.search(r"^tools: (.+)$", AGENT, re.MULTILINE)
    assert tools and set(tools.group(1).split(", ")) == {"Read", "Glob", "Grep", "Bash"}


def test_every_command_it_names_exists() -> None:
    named = set(re.findall(r"`orch (\w+)", AGENT))
    assert named and named <= {*cli.OF_TASK, "note"}


@pytest.mark.parametrize(
    "rule",
    ["Never answer, approve or close a dialog", "Never decide what is irreversible",
     "only when **the user asks**", "merge only with a green CI", "**of the user in this window**",
     "in the background"],
)  # fmt: skip
def test_the_agent_has_the_rules_of_the_user(rule: str) -> None:
    assert rule.replace("**", "") in FLAT.replace("**", "")


def test_the_sessions_know_who_authorizes_them() -> None:
    rules = (TOOLKIT / "lib/WORKFLOW.md").read_text()
    assert "### Orchestrated task" in rules and "_orchestrate.py note" in rules


def test_the_agent_knows_every_stage_and_every_event() -> None:
    for name in (*Stage, *Event):
        assert f"`{name}`" in AGENT, name
