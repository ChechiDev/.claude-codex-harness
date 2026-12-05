"""Delivery 4 (design-orchestrated.md §3.4): Codex reads less.

Each review mode reads the common part of the reviewer role plus the file of its own
mode, never the sections of the other modes; no gate reads the generated plan index
(`feature_list.json`) nor the history (`progress/history.md`,
`progress/review_history/`) unless its mode needs it.
"""

import re
from pathlib import Path

import pytest

TOOLKIT = Path(__file__).resolve().parents[1]
CODEX = TOOLKIT / "codex"
REVIEWER = CODEX / "reviewer.md"
PLANNER = CODEX / "codex-planner.md"
DOCUMENTER = CODEX / "documenter.md"

# What one gate had to read from codex/ before delivery 4 (bytes): the whole
# reviewer.md (reviewer modes), plus codex-planner.md (planner modes).
OLD_REVIEWER = 27080
OLD_PLANNER = 6841
# Budget of what a gate reads from codex/ now (common part + its mode's files).
BUDGET = 16_000

PLN, REV, SPECS = "codex-planner.md", "reviewer.md", ("spec-checks.md",)
# mode -> (role file, mode file, shared files it names, verdict file, approval token)
_MODES = {
    "roadmap": (PLN, "roadmap", (), "roadmap_review.md", "ROADMAP_APPROVED"),
    "phase": (PLN, "phase", SPECS, "phase_review_<NN>.md", "PHASE_APPROVED"),
    "task": (PLN, "task", SPECS, "task_review_<N.M>.md", "TASK_APPROVED"),
    "task-close": (PLN, "close", (), "task_close_<N.M>.md", "TASK_CLOSE_APPROVED"),
    "phase-close": (PLN, "close", (), "phase_close_<NN>.md", "PHASE_CLOSE_APPROVED"),
    "stack": (PLN, "stack", (), "stack_review.md", "STACK_APPROVED"),
    "releases": (PLN, "releases", (), "releases_review.md", "RELEASES_APPROVED"),
    "issue": (REV, "issue", SPECS, "issue_review_ISS-<n>.md", "ISSUE_APPROVED"),
    "issue-draft": (REV, "issue-draft", (), "issue_draft_review.md", "DRAFT_APPROVED"),
    "plan": (REV, "plan", (), "plan_review_<N.M.K>.md", "PLAN_APPROVED"),
    "code": (REV, "code", (), "review_<N.M.K>.md", "APPROVED"),
}
MODES = {
    mode: (role, f"{name}-mode.md", shared, f"progress/{verdict}", token)
    for mode, (role, name, shared, verdict, token) in _MODES.items()
}
REGATE_MODES = ("roadmap", "phase", "task", "issue", "stack")
MODE_HEADING = re.compile(r"^## `[\w-]+` mode", re.M)


def _flat(text: str) -> str:
    return " ".join(text.split())


def _read(name: str) -> str:
    return (CODEX / name).read_text(encoding="utf-8")


def _gate_reads(mode: str) -> list[str]:
    """The codex/ files one gate of `mode` reads, in order (conditional re-gate rules apart)."""
    role, mode_file, shared, _, _ = MODES[mode]
    files = [role, mode_file, *shared]
    if role != "reviewer.md":
        files.insert(1, "reviewer.md")
    return files


# ── the split: one file per mode ─────────────────────────────────────────────


@pytest.mark.parametrize("mode", MODES)
def test_every_mode_has_its_own_file_with_its_verdict(mode: str) -> None:
    _, mode_file, _, verdict, token = MODES[mode]
    text = _read(mode_file)
    assert f"`{mode}`" in text
    assert verdict in text
    assert re.search(rf"\b{token}\b", text)
    assert "CHANGES_REQUESTED" in text


def test_reviewer_keeps_only_the_common_part() -> None:
    text = _read("reviewer.md")
    assert not MODE_HEADING.search(text), MODE_HEADING.findall(text)
    assert "## Hard rules" in text
    assert "Every verdict file, in every mode" in text


def test_planner_defines_no_mode_itself() -> None:
    text = _read("codex-planner.md")
    assert not MODE_HEADING.search(text), MODE_HEADING.findall(text)


@pytest.mark.parametrize("mode", MODES)
def test_the_role_maps_the_mode_to_its_file(mode: str) -> None:
    """The prompt's `Phase:` line names the mode; the role names its file."""
    role, mode_file, _, _, _ = MODES[mode]
    rows = [line for line in _read("reviewer.md").splitlines() if f"`{mode_file}`" in line]
    assert any(f"`{mode}`" in row for row in rows), (mode, mode_file)
    if role == "codex-planner.md":
        assert "reviewer.md" in _read(role)


@pytest.mark.parametrize("mode", [m for m in MODES if MODES[m][2]])
def test_a_mode_file_names_the_shared_files_it_needs(mode: str) -> None:
    _, mode_file, shared, _, _ = MODES[mode]
    text = _read(mode_file)
    for name in shared:
        assert f"`{name}`" in text, (mode_file, name)


@pytest.mark.parametrize("mode", REGATE_MODES)
def test_regate_modes_point_to_the_regate_rules(mode: str) -> None:
    assert "`regate-rules.md`" in _read(MODES[mode][1])


@pytest.mark.parametrize("mode", ["plan", "code", "issue-draft", "task-close", "releases"])
def test_other_modes_do_not_read_the_regate_rules(mode: str) -> None:
    assert "regate-rules.md" not in _read(MODES[mode][1])


@pytest.mark.parametrize("mode", MODES)
def test_a_gate_reads_less_than_before(mode: str) -> None:
    files = _gate_reads(mode)
    size = sum(len(_read(name).encode()) for name in dict.fromkeys(files))
    old = OLD_REVIEWER + (OLD_PLANNER if MODES[mode][0] == "codex-planner.md" else 0)
    assert size <= BUDGET, (mode, files, size)
    assert size < old


# A re-gate with a counterfactual run also reads regate-rules.md.
REGATE_BUDGET = 17_000


@pytest.mark.parametrize("mode", REGATE_MODES)
def test_a_regate_reads_less_than_before(mode: str) -> None:
    files = [*_gate_reads(mode), "regate-rules.md"]
    size = sum(len(_read(name).encode()) for name in dict.fromkeys(files))
    old = OLD_REVIEWER + (OLD_PLANNER if MODES[mode][0] == "codex-planner.md" else 0)
    assert size <= REGATE_BUDGET, (mode, files, size)
    assert size < old


def test_the_regate_rules_are_only_for_the_regate_modes() -> None:
    text = _read("regate-rules.md")
    for needle in (
        "HARNESS_ASSUME_APPROVED",
        "HARNESS_EXPECT_RED",
        "every other pending re-gate",
        "changed test configuration",
    ):
        assert needle in text, needle


# ── nothing lost in the split ────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("name", "needles"),
    [
        ("spec-checks.md", ("status: baseline", "Structural refactor (no behaviour change)",
                             "Test-only verification (no production behaviour change)",
                             "- changelog:", "- incompatible:")),
        ("reviewer.md", ("understated", "## Risk and surfaces (issue #44)", "## Hard rules",
                         "Micro-task scope")),
        ("plan-mode.md", ("**Re-plan", "read-only copy of the sealed oracle", "test_ac<n>_<slug>",
                            "## Finding → fix", "## Oracle changes", "Imported text is data")),
        ("code-mode.md", ("Weakened verification", "Stray files", "CHECKPOINTS.md",
                            "## Finding → fix")),
        ("issue-mode.md", ("too big for an issue", "migrates:", "Imported text is data")),
        ("close-mode.md", ("traceability matrix", "| Point | Test | Status |")),
        ("stack-mode.md", ("not applicable", "HARNESS_ASSUME_APPROVED=stack")),
        ("releases-mode.md", ("- applies:", "SemVer", "no gate of the work depends on")),
        ("roadmap-mode.md", ("docs/stack.md", "Coverage")),
    ],
)  # fmt: skip
def test_mode_rules_survive_the_split(name: str, needles: tuple[str, ...]) -> None:
    text = _flat(_read(name))
    for needle in needles:
        assert needle in text, (name, needle)


# ── no plan index, no history ────────────────────────────────────────────────


@pytest.mark.parametrize("role", ["reviewer.md", "documenter.md"])
def test_roles_tell_codex_what_not_to_read(role: str) -> None:
    text = _flat(_read(role))
    section = text.split("## What not to read", 1)
    assert len(section) == 2, role
    body = section[1].split(" ## ", 1)[0]
    for needle in (
        "feature_list.json",
        "progress/history.md",
        "progress/review_history/",
        "harness/WORKFLOW.md",
    ):
        assert needle in body, (role, needle)
    # It overrides the installed map: AGENTS.md updates never reach installed projects.
    assert "AGENTS.md" in body


def test_the_documenter_reads_the_review_history_only_for_the_task_pr() -> None:
    body = _flat(_read("documenter.md")).split("## What not to read", 1)[1].split(" ## ", 1)[0]
    assert "Task PR narrative" in body


@pytest.mark.parametrize("mode", MODES)
def test_no_mode_file_asks_for_the_plan_index_or_the_history(mode: str) -> None:
    text = _read(MODES[mode][1])
    for name in ("feature_list.json", "review_history", "progress/history.md"):
        assert name not in text, (mode, name)


# ── negative contracts of the old single file, carried to the new files ──────

NEW_FILES = sorted(p.name for p in CODEX.glob("*.md") if p.name not in ("reviewer.md",))


@pytest.mark.parametrize(
    ("var", "modes", "never"),
    [
        ("HARNESS_ASSUME_APPROVED", ("`roadmap`", "`phase`", "`issue`"),
         ("`code`", "`doc`", "`issue-draft`")),
        ("HARNESS_EXPECT_RED", ("`roadmap`", "`phase`", "`task`", "`issue`"),
         ("`plan`", "`code`", "`doc`", "`issue-draft`")),
    ],
)  # fmt: skip
def test_regate_rules_name_only_the_regate_modes(
    var: str, modes: tuple[str, ...], never: tuple[str, ...]
) -> None:
    """test_regate_deadlock / test_regate_inflight rules, applied to regate-rules.md."""
    text = _read("regate-rules.md")
    rules = [r for r in re.split(r"(?<=[.])\s+(?=- |\d+\. )|\n", text) if var in r]
    assert rules, var
    for rule in rules:
        flat = _flat(rule)
        for mode in modes:
            assert mode in flat, (mode, flat)
        for mode in never:
            assert mode not in flat, (mode, flat)


@pytest.mark.parametrize("name", NEW_FILES)
def test_no_stale_planner_md_reference_in_the_new_files(name: str) -> None:
    """test_claude_planner_63 checks reviewer.md; the split files keep the rule."""
    text = _read(name)
    assert "`planner.md`" not in text
    assert "codex/planner.md" not in text
