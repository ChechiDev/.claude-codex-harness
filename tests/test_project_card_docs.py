"""The three plain-word fields have one spelling: what claude-planner is told to write,
what the card reads and what Codex checks (a renamed one would silently empty cards)."""

from __future__ import annotations

import re

import _project_card as card
from conftest import TOOLKIT

KEYS = ("plain", "done_when", "try_it")


def test_the_planners_example_is_what_the_card_reads() -> None:
    text = (TOOLKIT / "agents" / "claude-planner.md").read_text()
    lines = [
        ln.strip() for ln in text.splitlines() if re.match(r"\s*- (plain|done_when|try_it): ", ln)
    ]
    assert [ln.split(":")[0].removeprefix("- ") for ln in lines] == list(KEYS)
    words = card.words("# 1.1.1 Parser\n- depends: none\n" + "\n".join(lines) + "\n")
    assert words.plain.startswith("Checks the map")
    assert words.done_when and words.try_it
    assert card.task_words("## 1.1 Maps\n- goal: g.\n" + "\n".join(lines), "1.1") == words


def test_codex_and_the_docs_name_the_same_fields() -> None:
    for rel in ("codex/spec-checks.md", "docs/configuration.md", "docs/usage.md"):
        text = (TOOLKIT / rel).read_text()
        assert all(f"{key}:`" in text for key in KEYS), rel
