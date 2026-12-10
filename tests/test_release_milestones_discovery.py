"""The release discovery proposes and debates the milestones (docs/design/releases.md §5).

One release of `## Planned releases` = one big milestone grouping one or more roadmap
phases. claude-planner proposes the table from the plan, codex-planner debates it in
the releases gate, and the user decides. The table keeps a stable, deterministic
format (project-sync will read it); the reason of each milestone lives in its own
section so the table stays parseable.
"""

from __future__ import annotations

import re
from pathlib import Path

import _releases
import pytest
from conftest import TOOLKIT, Plan

LEADER = TOOLKIT / "agents" / "leader.md"
PLANNER = TOOLKIT / "agents" / "claude-planner.md"
REVIEW_MODE = TOOLKIT / "codex" / "releases-mode.md"
DESIGN = TOOLKIT / "docs" / "design" / "releases.md"
WORKFLOW = TOOLKIT / "lib" / "WORKFLOW.md"
USAGE = TOOLKIT / "docs" / "usage.md"
WHY = "## Why these releases"
TEMPLATES = ("templates", "templates-c")


def _section(text: str, start: str, end: str) -> str:
    """The text between the first `start` and the next `end` after it."""
    head = text.index(start)
    return text[head : text.index(end, head + len(start))]


def _flat(text: str) -> str:
    return " ".join(text.split())


def _leader_discovery() -> str:
    return _flat(
        _section(LEADER.read_text(), "- **Release discovery**", "- **Revise the release plan**")
    )


def _planner_step() -> str:
    return _flat(_section(PLANNER.read_text(), "5. **Release plan**", "6. **Gate fixes**"))


# ── the table format (stable for project-sync) ───────────────────────────────

RE_PHASES = re.compile(r"\d{2}(, \d{2})*")
RE_SEPARATOR = re.compile(r"\|( *-+ *\|){3}")


def _cells(line: str) -> list[str]:
    assert line.startswith("|") and line.endswith("|"), line
    return [cell.strip() for cell in line[1:-1].split("|")]


def _table(text: str) -> list[tuple[str, list[str], str]]:
    """Parse `## Planned releases` with the §5 grammar (what project-sync will do)."""
    lines = text[text.index("## Planned releases") :].splitlines()[1:]
    lines = lines[: next((i for i, line in enumerate(lines) if not line.strip()), len(lines))]
    assert _cells(lines[0]) == ["release", "phases", "goal"]
    assert RE_SEPARATOR.fullmatch(lines[1]), lines[1]
    rows = []
    for line in lines[2:]:
        release, phases, goal = _cells(line)
        assert release and not re.search(r"\s", release), line
        assert RE_PHASES.fullmatch(phases), line
        assert goal and len(goal) <= 60, line
        ids = phases.split(", ")
        assert ids == sorted(set(ids)), line
        rows.append((release, ids, goal))
    assert rows
    assert len({release for release, _, _ in rows}) == len(rows), "a release twice"
    return rows


def _why(text: str) -> list[str]:
    """The releases `## Why these releases` gives a reason for, in order."""
    section = text[text.index(WHY) :].split("\n## ")[0]
    return [
        line[2:].split()[0].rstrip(":") for line in section.splitlines() if line.startswith("- ")
    ]


def _example(text: str) -> str:
    """A filled-in copy of a template (placeholders unwrapped)."""
    return text.replace("‹", "").replace("›", "")


def test_the_example_tables_follow_the_grammar() -> None:
    design = DESIGN.read_text()
    block = design[design.index("```\n# Releases") :]
    examples = [block[: block.index("\n```")], NEW_PLAN]
    examples += [_example((TOOLKIT / t / "releases.md").read_text()) for t in TEMPLATES]
    for text in examples:
        rows = _table(text)
        phases = [p for _, ps, _ in rows for p in ps]
        assert len(phases) == len(set(phases)), "a phase in two releases"
        assert _why(text) == [release for release, _, _ in rows], "one reason per release"
        assert WHY not in text[text.index("## Planned releases") : text.index(WHY)].split("\n\n")[0]


def test_the_grammar_refuses_ranges_and_pipes() -> None:
    for bad in ("| 0.1.0 | 01-03 | x |", "| 0.1.0 | 01,02 | x |", "| 0 1 | 01 | x |",
                "| 0.1.0 | 01 | a | b |", "| 0.1.0 | 01 | " + "x" * 61 + " |",
                "| 0.1.0 | 02, 01 | x |", "| 0.1.0 | 01 |  |", "0.1.0 | 01 | x",
                "| 0.1.0 | 01 | x |\n| 0.1.0 | 02 | y |"):  # fmt: skip
        text = f"## Planned releases\n| release | phases | goal |\n|---|---|---|\n{bad}\n"
        with pytest.raises((AssertionError, ValueError)):
            _table(text)
    aligned = (
        "## Planned releases\n| release | phases | goal |\n|:--|---|---|\n| 0.1.0 | 01 | x |\n"
    )
    with pytest.raises(AssertionError):
        _table(aligned)


def test_design_fixes_the_table_format() -> None:
    text = _flat(_section(DESIGN.read_text(), "## 5. Release discovery", "Review triggers"))
    for needle in (
        "| release | phases | goal |",
        "`01, 02, 03`",
        "no ranges",
        "exactly one release",
        "one line",
        "no `|`",
        "60 characters",
        WHY,
        "project-sync",
        "milestone",
        "`<release> — <goal>`",
        "no whitespace",
        "one or more phases",
        "separator",
    ):
        assert needle in text, needle


def test_design_keeps_plans_sealed_before_the_new_format() -> None:
    text = _flat(_section(DESIGN.read_text(), "## 5. Release discovery", "Review triggers"))
    assert "sealed before" in text
    assert "never invalidated" in text


@pytest.mark.parametrize("tset", TEMPLATES)
def test_template_has_the_why_section_and_the_phase_list(tset: str) -> None:
    text = (TOOLKIT / tset / "releases.md").read_text(encoding="utf-8")
    assert "| release | phases | goal |" in text
    assert WHY in text
    why = text[text.index(WHY) :]
    assert "‹" in why.split("\n## ")[0], "the why section is a placeholder to fill in"
    assert "01, 02" in text


@pytest.mark.parametrize("tset", TEMPLATES)
def test_template_is_still_a_draft(tset: str) -> None:
    text = (TOOLKIT / tset / "releases.md").read_text(encoding="utf-8")
    problems = _releases.ready_problems_text(text, python=tset == "templates")
    assert any("placeholder" in p for p in problems)


NEW_PLAN = """# Releases
- applies: yes
- versioning: semver
- version source: VERSION
- audience: CLI users, through GitHub releases

## Planned releases
| release | phases | goal |
|---------|--------|------|
| 0.1.0   | 01, 02 | MVP: import and list the user's notes |
| 0.2.0   | 03     | sync notes between two machines |

## Why these releases
- 0.1.0 (MVP): phases 01-02 give the smallest flow a user can try end to end.
- 0.2.0: phase 03 adds sync, a separate promise with its own compatibility risk.

## Compatibility
SemVer; in 0.x an incompatible change bumps MINOR.

## Patches and early releases
A patch for any fix that cannot wait for the next release.
"""


def test_a_plan_with_the_why_section_is_ready(plan: Plan) -> None:
    (plan.root / "docs").mkdir(exist_ok=True)
    (plan.root / "docs" / "releases.md").write_text(NEW_PLAN, encoding="utf-8")
    res = plan.run_py("_releases.py", "ready")
    assert res.returncode == 0, res.stdout + res.stderr


def test_a_plan_written_before_the_why_section_stays_ready(plan: Plan) -> None:
    old = NEW_PLAN.replace(NEW_PLAN[NEW_PLAN.index(WHY) : NEW_PLAN.index("## Compatibility")], "")
    assert WHY not in old
    (plan.root / "docs").mkdir(exist_ok=True)
    (plan.root / "docs" / "releases.md").write_text(old, encoding="utf-8")
    res = plan.run_py("_releases.py", "ready")
    assert res.returncode == 0, res.stdout + res.stderr


LEGACY_PLAN = """# Releases
- applies: yes
- versioning: semver
- version source: VERSION
- audience: CLI users

## Planned releases
| release | phases | goal |
|---------|--------|------|
| 0.1.0   | 01-03  | first usable CLI, with import and export of every note format |
| 1.0.0   | Phase 04 (sync) | stable |

## Compatibility
SemVer; in 0.x an incompatible change bumps MINOR.

## Patches and early releases
A patch for any fix that cannot wait.
"""


def test_a_plan_sealed_before_the_new_format_stays_approved(plan: Plan) -> None:
    (plan.root / "docs").mkdir(exist_ok=True)
    (plan.root / "docs" / "releases.md").write_text(LEGACY_PLAN, encoding="utf-8")
    plan.verdict("releases_review.md", "RELEASES_APPROVED")
    res = plan.run_py("_releases.py", "seal")
    assert res.returncode == 0, res.stdout + res.stderr
    assert _releases.state(plan.root) == _releases.OK_STATE
    assert _releases.warnings(plan.root) == []
    assert plan.run_py("_releases.py", "ready").returncode == 0


# ── leader: asks for the milestones from the plan, the user decides ──────────


def test_leader_reads_the_plan_before_asking() -> None:
    text = _leader_discovery()
    for needle in ("docs/plan/PLAN.md", "phase files", "tasks already broken down"):
        assert needle in text, needle


def test_leader_asks_for_the_milestones_one_at_a_time_with_a_recommendation() -> None:
    text = _leader_discovery()
    for needle in ("one question at a time", "MVP", "how many big releases", "(Recommended)"):
        assert needle in text, needle
    assert "in the brief" in text


def test_leader_shows_the_table_with_the_why_and_the_user_decides() -> None:
    text = _leader_discovery()
    assert "RELEASES_APPROVED" in text
    assert WHY in text
    assert "the user decides" in text
    assert "a new round and a new seal" in text


def test_leader_ends_an_opt_out_with_only_that_decision() -> None:
    assert "only that decision" in _leader_discovery()


def test_leader_passes_the_incompatible_fragment_id() -> None:
    text = _flat(_section(LEADER.read_text(), "- **Revise the release plan**", "- ❌"))
    assert "fragment id" in text


def test_release_discovery_stays_optional() -> None:
    text = _leader_discovery()
    assert "nothing waits for it" in text
    assert "applies: no" in text


# ── claude-planner: proposes the table from the plan ─────────────────────────


def test_planner_proposes_the_table_from_the_plan() -> None:
    text = _planner_step()
    for needle in (
        "proposes",
        "the user decides",
        "exactly one release",
        "`01, 02`",
        "no ranges",
        "no `|`",
        "60 characters",
        "verifiable",
        WHY,
        "never a date",
        "one or more phases",
        "`<release> — <goal>`",
        "fragment id",
        "## Compatibility",
    ):
        assert needle in text, needle


def test_planner_no_longer_forbids_proposing_releases() -> None:
    assert "release the user did not ask for" not in _planner_step()


# ── codex-planner: debates the grouping ──────────────────────────────────────


def test_releases_review_checks_the_milestones() -> None:
    text = _flat(REVIEW_MODE.read_text())
    for needle in (
        "exactly one release",
        "empty release",
        "distinct",
        "verifiable",
        "justified by the plan",
        WHY,
        "`01, 02`",
        "CHANGES_REQUESTED",
        "only with `applies: yes`",
        "fragment id",
        "separator",
        "no whitespace",
        "dashes",
        "goal` not empty",
        "go in the first release",
        "stop there",
    ):
        assert needle in text, needle


def test_releases_review_keeps_its_old_rules() -> None:
    text = REVIEW_MODE.read_text()
    for needle in ("- applies:", "SemVer", "no gate of the work depends on"):
        assert needle in text, needle


@pytest.mark.parametrize("doc", [WORKFLOW, USAGE], ids=lambda p: p.name)
def test_docs_say_one_release_is_one_milestone(doc: Path) -> None:
    text = _flat(_section(doc.read_text(), "Release plan", "\n## "))
    assert "milestone" in text
    assert "the user decides" in text


@pytest.mark.parametrize("doc", [LEADER, PLANNER, REVIEW_MODE, DESIGN, WORKFLOW, USAGE],
                         ids=lambda p: p.name)  # fmt: skip
def test_a_milestone_may_hold_a_single_phase(doc: Path) -> None:
    assert "grouping several" not in _flat(doc.read_text())
