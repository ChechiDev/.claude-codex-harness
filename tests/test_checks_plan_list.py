"""The short list of checks in the plan gate (Track 2, B2).

With checks that apply to the subtask, the plan gate gives Codex their paths and points and
asks for `## Will be checked`: 3-6 lines, each with the name of a point. An approval without
that section, or with a name that does not exist, is not valid, in auto mode (the commit of
the verdict) and in manual mode (`seal` and the receipt). The task and issue gates get only
names and summaries. Without checks that apply, prompts and gates are the ones of before.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

import _checks
import _harness
import _verdict
import conftest
import plan_status
import pytest
from conftest import (
    LEAF_ID,
    SHORT_LIST,
    Plan,
    Project,
    review_text,
    write_control,
    write_payload,
)
from test_checks import INDEX, NOT_APPLICABLE, _index, _toml, _toolkit
from test_regate_coupled_125 import ORACLE, PHASE_DIR, _approve, _spec_text
from test_regate_deadlock import _commit, _seal, _sh, _write
from test_rejected_replan import APPROVED as CHANGED_AND_LISTED
from test_rejected_replan import GOOD as SEALED_E2E
from test_rejected_replan import (
    OPEN,
    REWRITTEN,
    SEALED,
    TO_BUILD,
    _plan_round,
    _record,
    _round,
    _sealed_project,
    _tolerated,
)
from test_risk_gates_107 import _rate_leaf, _with_issue
from test_standards import _set_files

SPEC_FILES = ("static", "stability", "component", "contract", "fuzz", "canary")
ONE_CHECK = '[lint]\nsummary = "s"\nbase = true\nglobs = ["**/*.py"]\ngates = ["code"]\nsize = 9\n'
# With INDEX and a .py outside src/api: lint, stability.errors and stability.timeouts.
GOOD = """## Will be checked
- lint: no unused import is left in the cart module
- stability.errors: an unknown product raises CartError, not KeyError
- stability.timeouts: the price request gives up after its limit
"""
# The approval of a re-plan without its list: the one it has is of the real checks.
CHANGED = CHANGED_AND_LISTED.removesuffix(SHORT_LIST)


def _texts(toolkit: Path, size: int = 10) -> None:
    for name in SPEC_FILES:
        (toolkit / "codex" / "checks" / f"{name}.md").write_bytes(b"x" * size)


@pytest.fixture
def toolkit(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of the toolkit with the test index and a text for each check."""
    toolkit = _toolkit(tmp_path_factory.mktemp("machine"), "now")
    _texts(toolkit)
    return toolkit


def _run_checks(toolkit: Path, plan: Plan, *args: str) -> tuple[int, str, str]:
    res = subprocess.run(
        ["python3", str(toolkit / "lib" / "_checks.py"), *args],
        cwd=plan.root,
        text=True,
        capture_output=True,
        check=False,
    )
    return res.returncode, res.stdout, res.stderr


@pytest.fixture
def two_lanes(plan: Plan) -> Plan:
    """Task 1.1 with two subtasks and issue 4 with one; every spec has a .py in files:."""
    plan.phase("01", "1.1").sub("1.1.1").sub("1.1.2").issue(4).isub("ISS-4.1")
    return plan.sync()


# ── the section of the verdict ───────────────────────────────────────────────


def _problem(
    plan: Plan, monkeypatch: pytest.MonkeyPatch, text: str, index: str = INDEX, toml: str = ""
) -> str:
    monkeypatch.chdir(plan.root)
    plan.config(toml)
    return _checks.short_list_problem(plan.root, "1.1.1", text, _index(plan.root, index))


@pytest.mark.parametrize(
    "text",
    [
        GOOD,
        f"# Plan review\n\n**Verdict:** PLAN_APPROVED\n\n{GOOD}\n## Summary\n- other: text\n",
        GOOD.replace("- lint:", "* `lint`:").replace(
            "- stability.errors:", "- **stability.errors**:"
        ),
        GOOD.replace("raises CartError,", "raises\n  CartError,"),
        GOOD.replace("- lint:", "\n- lint:").replace("- lint: no", "- lint:\n  no"),
        GOOD + "- lint: nor an unused name\n- lint: nor a print\n- lint: nor a bare except\n",
        f"```\n{GOOD}```\n{GOOD}",
        GOOD.replace("\n", "\r\n"),
    ],
    ids=["plain", "inside-a-verdict", "marks", "wrapped", "blank-lines", "six", "example", "crlf"],
)
def test_a_list_with_real_names_is_valid(
    two_lanes: Plan, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    """Every name exists and there are 3 to 6 lines."""
    assert _problem(two_lanes, monkeypatch, text) == ""


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("**Verdict:** PLAN_APPROVED\n", "no `## Will be checked`"),
        (GOOD.replace("## Will", "### Will"), "no `## Will be checked`"),
        (GOOD + "\n" + GOOD, "more than one"),
        ("## Will be checked\n\n## Summary\n" + GOOD.split("\n", 1)[1], "has 0 lines"),
        ("\n".join(GOOD.splitlines()[:3]), "has 2 lines"),
        (GOOD + "- lint: a\n" * 4, "has 7 lines"),
        (GOOD.replace("stability.errors", "stability.erors"), "did you mean 'stability.errors'?"),
        (GOOD.replace("stability.errors", "stability"), "'stability'"),
        (GOOD.replace("- lint", "- lint.style"), "'lint.style'"),
        (GOOD.replace("- lint", "- contract.schema"), "'contract.schema'"),
        (GOOD.replace("- lint:", "- lint"), "- <name>: <what"),
        ("## Will be checked\n- lint:\n- stability.errors: a\n- lint: b\n", "- <name>"),
        (GOOD.replace("- lint", "These:\n- lint"), "'These:'"),
        (GOOD.replace("- stability.errors", "  - stability.nope"), "'stability.nope'"),
        (GOOD + "  1. stability.nope: text\n", "'1. stability.nope: text'"),
        (GOOD.replace("- lint", "- lint*"), "'lint*'"),
        (GOOD.replace("- lint", "- `lint"), "'`lint'"),
        (GOOD + "- lint: a\r- stability.nope: text\n", "'stability.nope'"),
        (f"```markdown\n{GOOD}\n## Summary\n```\n", "no `## Will be checked`"),
        (f"~~~~\n{GOOD}~~~\n{GOOD}", "no `## Will be checked`"),
        (GOOD + "```\n- stability.nope: text\n```\n", "not '```'"),
        (GOOD + "  ```\n  - lint: an example\n  ```\n", "not '```'"),
        (GOOD.replace("\n- ", "\n\n    - "), "not '- lint"),
        (GOOD + "\t- lint: an example\n", "not '- lint: an example'"),
        (GOOD + "##  Will be checked ##\n- nope: a\n", "more than one"),
        (GOOD + " ## Will be checked\n- nope: a\n", "more than one"),
        (f"<!--\n{GOOD}\n## Summary\n-->\n", "no `## Will be checked`"),
    ],
    ids=[
        "no-section", "other-level", "twice", "empty", "two", "seven", "typo", "whole-check",
        "point-of-a-check-without-points", "check-of-other-files", "no-colon", "no-text",
        "other-text", "nested", "numbered", "half-a-mark", "open-mark", "carriage-return",
        "fenced", "fence-never-closed", "fence-inside", "indented-fence",
        "code-block", "tab-block", "spaced-twice", "indented-twice", "comment",
    ],
)  # fmt: skip
def test_a_wrong_list_says_what_is_wrong(
    two_lanes: Plan, monkeypatch: pytest.MonkeyPatch, text: str, says: str
) -> None:
    """Missing, badly written, or with a name that this subtask does not have."""
    assert says in _problem(two_lanes, monkeypatch, text)


def test_a_point_that_does_not_apply_cannot_be_listed(
    two_lanes: Plan, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The human said so, with a reason that the message repeats."""
    problem = _problem(two_lanes, monkeypatch, GOOD, toml=NOT_APPLICABLE)
    assert "'stability.timeouts'" in problem and "no network calls" in problem


def test_a_single_name_can_take_every_line(
    two_lanes: Plan, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three lines are asked for always: a name can be repeated with another thing to check."""
    title, one = "## Will be checked\n", "- lint: no unused import is left\n"
    assert _problem(two_lanes, monkeypatch, title + one * 3, index=ONE_CHECK) == ""
    assert "has 1 line" in _problem(two_lanes, monkeypatch, title + one, index=ONE_CHECK)


ALL_OFF = '[checks.not_applicable]\n"stability.errors" = "a"\n"stability.timeouts" = "b"\n'


@pytest.mark.parametrize(
    ("index", "toml"),
    [
        ("", ""),
        (ONE_CHECK.replace(".py", ".tsx"), ""),
        (INDEX, '[checks]\noff = ["lint", "stability", "component"]\n'),
        (INDEX, '[checks]\noff = ["lint"]\n' + ALL_OFF),
    ],
    ids=["empty-index", "other-files", "all-off", "no-point-applies"],
)
def test_without_anything_to_check_no_list_is_asked_for(
    two_lanes: Plan, monkeypatch: pytest.MonkeyPatch, index: str, toml: str
) -> None:
    """The verdict of before is valid."""
    assert _problem(two_lanes, monkeypatch, "no list", index=index, toml=toml) == ""


def test_without_checks_the_plan_is_not_even_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A feature_list.json that cannot be read stops nothing that it did not stop before."""
    monkeypatch.chdir(tmp_path)
    assert _checks.short_list_problem(tmp_path, "1.1.1", "", _index(tmp_path, "")) == ""


@pytest.mark.parametrize(
    ("index", "toml", "says"),
    [
        ("[broken", "", "unreadable"),
        (INDEX, '[checks]\nuse = ["nope"]\n', "unknown check 'nope'"),
        (INDEX, "[broken\n", "harness.toml"),
    ],
)
def test_what_cannot_be_known_is_a_problem(
    two_lanes: Plan, monkeypatch: pytest.MonkeyPatch, index: str, toml: str, says: str
) -> None:
    """Fail closed: even a right list is refused when its names cannot be compared."""
    assert says in _problem(two_lanes, monkeypatch, GOOD, index=index, toml=toml)


@pytest.mark.parametrize("item_id", ["9.9.9", ""])
def test_an_unknown_subtask_is_a_problem(
    two_lanes: Plan, monkeypatch: pytest.MonkeyPatch, item_id: str
) -> None:
    """A verdict that is of no subtask of the plan is not taken for one without checks."""
    monkeypatch.chdir(two_lanes.root)
    index = _index(two_lanes.root)
    problem = _checks.short_list_problem(two_lanes.root, item_id, GOOD, index)
    assert "unknown subtask" in problem


@pytest.mark.parametrize("toml", ["", '[checks]\nuse = ["renamed"]\n'])
@pytest.mark.parametrize("status", ["done", "baseline"])
def test_a_finished_subtask_needs_no_list(
    plan: Plan, monkeypatch: pytest.MonkeyPatch, status: str, toml: str
) -> None:
    """Its plan gate never runs again: an approval of before the checks stays valid."""
    plan.phase("01", "1.1").sub("1.1.1", status).sync()
    data = plan.root / "feature_list.json"
    data.write_text(data.read_text().replace("src/app/m111.py", "../shared.py"))
    spec = next((plan.root / "docs" / "plan").rglob("1.1.1-*.md"))
    spec.write_text(spec.read_text().replace("src/app/m111.py", "../shared.py"))
    assert _problem(plan, monkeypatch, "approved long ago", toml=toml) == ""


@pytest.mark.parametrize(
    ("old", "new"), [("m111.py", "cart.css"), ("status: in_progress", "status: done")]
)
def test_a_plan_that_says_two_things_is_a_problem(
    plan: Plan, monkeypatch: pytest.MonkeyPatch, old: str, new: str
) -> None:
    """The gate reviews docs/plan/ and the guards read feature_list.json: what is checked in
    one would open the other."""
    plan.phase("01", "1.1").sub("1.1.1", "in_progress").sync()
    assert _problem(plan, monkeypatch, GOOD) == ""
    spec = next((plan.root / "docs" / "plan").rglob("1.1.1-*.md"))
    spec.write_text(spec.read_text().replace(old, new))
    assert "run make plan" in _problem(plan, monkeypatch, GOOD)
    assert _problem(plan, monkeypatch, "no list", index="") == ""


def test_a_verdict_that_two_readers_read_differently_is_refused() -> None:
    """A carriage return hides the first line from one of them, and not from the other."""
    text = b"**Verdict:** PLAN_APPROVED\r\n**Verdict:** CHANGES_REQUESTED\n"
    with pytest.raises(_verdict.InvalidVerdict, match="line endings"):
        _verdict.checked_token("plan", VERDICT, text)


def test_the_readers_of_the_approval_on_disk_refuse_it_too(
    two_lanes: Plan, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`seal` and the guards do not go through the receipt."""
    monkeypatch.chdir(two_lanes.root)
    path = two_lanes.root / "progress" / "plan_review_1.1.1.md"
    path.write_bytes(b"**Verdict:** PLAN_APPROVED\r\n**Verdict:** CHANGES_REQUESTED\n")
    assert "line endings" in _verdict.plan_approval_problem(two_lanes.root, "1.1.1")
    windows = review_text("PLAN_APPROVED").replace("\n", "\r\n")  # only one verdict
    path.write_bytes(windows.encode())
    assert _verdict.plan_approval_problem(two_lanes.root, "1.1.1") == ""


def test_a_subtask_with_few_points_lists_one_of_them_several_times(
    two_lanes: Plan, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the real checks: the list of a change with no logic stays possible and true."""
    _set_files(two_lanes, "1.1.1", "docs/usage.md")
    monkeypatch.chdir(two_lanes.root)
    lines = [f"- acceptance.criteria: {what}\n" for what in ("AC1 fails first", "AC2", "AC3")]
    listed = "## Will be checked\n" + "".join(lines)
    assert _checks.short_list_problem(two_lanes.root, "1.1.1", listed) == ""
    assert "2 lines" in _checks.short_list_problem(
        two_lanes.root, "1.1.1", listed.replace(lines[2], "")
    )


# ── what each gate gives Codex ───────────────────────────────────────────────


def test_the_plan_gate_gets_paths_points_and_the_request(toolkit: Path, two_lanes: Plan) -> None:
    """Every check of the subtask, whatever its gate, with the points that apply."""
    two_lanes.config('[checks]\nuse = ["fuzz"]\n' + NOT_APPLICABLE)
    code, out, err = _run_checks(toolkit, two_lanes, "gate", "plan", "1.1.1")
    assert (code, err) == (0, "")
    folder = toolkit / "codex" / "checks"
    lines = out.splitlines()
    assert [line for line in lines if str(folder) in line] == [
        f"  - lint: {folder}/static.md",
        f"  - stability: {folder}/stability.md",
        f"  - fuzz: {folder}/fuzz.md",
    ]
    named = [line.split(": ", 1)[1] for line in lines if line.startswith("    to name: ")]
    assert named == ["lint", "stability.errors", "fuzz"]
    assert "  - stability.timeouts: no network calls" in lines
    assert "## Will be checked" in lines and "From 3 to 6 lines" in out


@pytest.mark.parametrize(("gate", "item_id"), [("task", "1.1"), ("issue", "ISS-4")])
def test_the_gates_of_the_specs_get_only_names_and_summaries(
    toolkit: Path, two_lanes: Plan, gate: str, item_id: str
) -> None:
    """Of the checks of any of its subtasks: no path, no point, no request."""
    _set_files(two_lanes, "1.1.2" if gate == "task" else "ISS-4.1", "src/ui/Cart.tsx")
    for sid in ("1.1.1", "ISS-4.1") if gate == "task" else ():  # finished: it is not asked
        spec = next((two_lanes.root / "docs" / "plan").rglob(f"{sid}-*.md"))
        text = spec.read_text().replace("status: pending", "status: done")
        spec.write_text(re.sub(r"src/app/m\w+\.py", "../old.py", text))
    code, out, err = _run_checks(toolkit, two_lanes, "gate", gate, item_id)
    assert (code, err) == (0, "")
    assert [line for line in out.splitlines() if line.startswith("  - ")] == [
        "  - lint: Linter findings",
        "  - stability: Errors, time limits and concurrency",
        "  - component: Components on their own",
    ]
    assert ".md" not in out and "stability." not in out and "Will be checked" not in out


@pytest.mark.parametrize(
    ("gate", "item_id"), [("plan", "1.1.1"), ("task", "1.1"), ("issue", "ISS-4")]
)
@pytest.mark.parametrize("toml", ["", '[checks]\noff = ["lint", "stability", "component"]\n'])
def test_a_gate_without_checks_gets_nothing(
    toolkit: Path, two_lanes: Plan, gate: str, item_id: str, toml: str
) -> None:
    """With an empty index, and with every base check off."""
    if not toml:
        _index(toolkit, "")
    two_lanes.config(toml)
    assert _run_checks(toolkit, two_lanes, "gate", gate, item_id) == (0, "", "")


@pytest.mark.parametrize("gate", ["plan", "task"])
def test_a_wrong_selection_stops_the_gate(toolkit: Path, two_lanes: Plan, gate: str) -> None:
    """With the fix, and without any partial list."""
    two_lanes.config('[checks]\nuse = ["contrat"]\n')
    item_id = "1.1.1" if gate == "plan" else "1.1"
    code, out, err = _run_checks(toolkit, two_lanes, "gate", gate, item_id)
    assert (code, out) == (1, "")
    assert "[FAIL]" in err and "did you mean 'contract'?" in err


@pytest.mark.parametrize("state", ["missing", "elsewhere"])
def test_a_check_without_its_text_stops_the_plan_gate(
    toolkit: Path, two_lanes: Plan, state: str
) -> None:
    """Codex would write the list without having read what it is about."""
    text = toolkit / "codex" / "checks" / "stability.md"
    text.rename(toolkit / "moved.md")
    if state == "elsewhere":
        text.symlink_to(toolkit / "moved.md")
    code, out, err = _run_checks(toolkit, two_lanes, "gate", "plan", "1.1.1")
    assert (code, out) == (1, "")
    assert "[FAIL]" in err and "'stability'" in err and ".md" not in err


@pytest.mark.parametrize("args", [("gate",), ("gate", "phase", "01"), ("gate", "plan", "1", "x")])
def test_only_four_gates_have_checks(toolkit: Path, plan: Plan, args: tuple[str, ...]) -> None:
    code, out, err = _run_checks(toolkit, plan, *args)
    assert (code, out) == (2, "")
    assert "gate <plan|code|task|issue>" in err


# ── limits ───────────────────────────────────────────────────────────────────


def test_a_text_over_its_limit_warns_once_and_is_given_whole(
    toolkit: Path, two_lanes: Plan
) -> None:
    """Never cut; a file that two checks share is one file."""
    shared = INDEX.replace('[component]\nsummary = "Components on their own"\n',
                           '[component]\nsummary = "c"\nfile = "static"\n')  # fmt: skip
    _index(toolkit, shared.replace("size = 3000", "size = 900").replace("**/*.tsx", "**"))
    (toolkit / "codex" / "checks" / "static.md").write_bytes(b"x" * 6_001)
    code, out, err = _run_checks(toolkit, two_lanes, "gate", "plan", "1.1.1")
    assert code == 0 and out.count("static.md") == 2
    assert err.count("[WARN]") == 1 and ".md" not in err  # who runs the gate does not get it
    assert "the text of lint, component has 6,001 bytes" in err and "6,000" in err


def test_the_packs_count_for_the_limit_of_the_gate(toolkit: Path, two_lanes: Plan) -> None:
    """30 KB between both; the texts past it are named."""
    (toolkit / "packs").unlink()
    for name in ("a", "b"):
        (toolkit / "packs" / name).mkdir(parents=True)
        (toolkit / "packs" / name / "SKILL.md").write_bytes(b"x" * 12_000)
    entry = '[{}]\nsummary = "s"\nglobs = ["**/*.py"]\ngates = ["plan"]\nsize = 1\n'
    (toolkit / "packs" / "index.toml").write_text(entry.format("a") + entry.format("b"))
    _texts(toolkit, 4_000)
    two_lanes.config('[standards]\npacks = ["a", "b"]\n')
    code, out, err = _run_checks(toolkit, two_lanes, "gate", "plan", "1.1.1")
    assert code == 0 and "stability.md" in out
    assert err.count("[WARN]") == 1
    assert "32,000 bytes" in err and "30,000" in err and "past it: stability." in err


# ── the gates ────────────────────────────────────────────────────────────────

FAKE = """#!/bin/sh
cat >"$FAKE_PROMPT"
mkdir -p tests/acceptance
printf 'def test_ac1_works() -> None:\\n    assert True\\n' >tests/acceptance/test_{leaf}.py
cp "$FAKE_VERDICT" progress/plan_review_{leaf}.md
"""
VERDICT = f"progress/plan_review_{LEAF_ID}.md"
RECEIPT = f"progress/verdict_plan_review_{LEAF_ID}.md.sha256"
SEAL = f"progress/acceptance_{LEAF_ID}.sha256"
PREVIOUS = "# Review\n\n**Verdict:** CHANGES_REQUESTED\n\nold round\n"
APPROVED = "# Plan review\n\n**Verdict:** PLAN_APPROVED\n\n"
CHECKS = "Checks of this subtask"
REFUSED = f".git/harness-replan/{LEAF_ID}/refused"
DECLARED_PY = "src/pkg/domain/user.py"


def _linked(project: Project, toolkit: Path, mode: str = "manual") -> Project:
    (project.root / "harness").unlink()
    (project.root / "harness").symlink_to(toolkit / "lib")
    _rate_leaf(project, "")  # docs/plan/ with the subtask, which has a .py in files:
    project.write(VERDICT, PREVIOUS)
    write_control(project.root, f'[codex]\nmode = "{mode}"\n')
    return project


def _gate(project: Project, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    env = {"HARNESS_CHECK_CMD": "true", **env}
    return project.run("review_with_codex.sh", None, *args, env=env)


def _auto(project: Project, verdict: str) -> tuple[subprocess.CompletedProcess[str], str]:
    """A plan gate whose reviewer leaves `verdict`; and the prompt it was given."""
    away = project.root.parent
    (away / "bin").mkdir()
    (away / "bin" / "codex").write_text(FAKE.format(leaf=LEAF_ID))
    (away / "bin" / "codex").chmod(0o755)
    (away / "verdict.md").write_text(verdict)
    path = f"{away / 'bin'}:{os.environ['PATH']}"
    res = _gate(
        project, "plan", LEAF_ID, PATH=path,
        FAKE_PROMPT=str(away / "prompt"), FAKE_VERDICT=str(away / "verdict.md"),
    )  # fmt: skip
    return res, (away / "prompt").read_text()


@pytest.mark.e2e
def test_an_approval_with_its_list_is_sealed(project: Project, toolkit: Path) -> None:
    """Auto mode: the prompt asks for the list, and the verdict that brings it counts."""
    _linked(project, toolkit, "auto")
    res, prompt = _auto(project, APPROVED + GOOD)
    assert res.returncode == 0, res.stdout + res.stderr
    assert CHECKS in prompt and str(toolkit / "codex" / "checks" / "stability.md") in prompt
    assert (project.root / RECEIPT).is_file() and (project.root / SEAL).is_file()


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("section", "says"),
    [("", "no `## Will be checked`"), (GOOD.replace("- lint", "- lnt"), "'lnt'")],
    ids=["missing", "invented"],
)
def test_an_approval_without_a_right_list_is_a_rejection(
    project: Project, toolkit: Path, section: str, says: str
) -> None:
    """Auto mode: no seal, and everything that follows a rejection, its history included."""
    _linked(project, toolkit, "auto")
    res, _ = _auto(project, APPROVED + section)
    assert "[FAIL]" in res.stderr and says in res.stderr
    _is_rejection(project, says)
    assert not (project.root / SEAL).exists()
    history = (project.root / f"progress/review_history/{LEAF_ID}.md").read_text()
    assert "plan gate, CHANGES_REQUESTED" in history and "PLAN_APPROVED (" not in history
    assert _expect_red(project, "leaf") == (0, f"tests/acceptance/test_{LEAF_ID}.py")


def _is_rejection(project: Project, says: str) -> None:
    """The verdict on disk, with its receipt, and with what the reviewer wrote."""
    path = project.root / VERDICT
    text = path.read_text()
    assert _harness.read_verdict(path) == "CHANGES_REQUESTED"
    assert says in text and "# Plan review" in text and "**Verdict:** PLAN_APPROVED" not in text
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert (project.root / RECEIPT).read_text() == f"{digest}  {VERDICT}  plan\n"


@pytest.mark.e2e
def test_a_rejection_needs_no_list(project: Project, toolkit: Path) -> None:
    """Nobody implements a rejected plan."""
    _linked(project, toolkit, "auto")
    res, _ = _auto(project, PREVIOUS.replace("old", "new"))
    assert res.returncode == 0, res.stdout + res.stderr
    assert (project.root / RECEIPT).is_file()


@pytest.mark.e2e
def test_manual_mode_has_the_same_prompt_and_the_same_validation(
    project: Project, toolkit: Path
) -> None:
    """The steps of the human, `seal` and the receipt, refuse what the auto mode undoes."""
    _linked(project, toolkit)
    res = _gate(project, "plan", LEAF_ID)
    assert res.returncode == 0, res.stdout + res.stderr
    assert CHECKS in res.stdout and "## Will be checked" in res.stdout
    project.write(f"tests/acceptance/test_{LEAF_ID}.py", "def test_ac1_works() -> None: ...\n")
    receipt = ["python3", "harness/_verdict.py", "receipt", "plan", LEAF_ID]
    for section, says in (
        ("", "no `## Will"),
        (GOOD.replace("- lint", "- lnt"), "lnt"),
        (GOOD, ""),
    ):
        project.write(VERDICT, APPROVED + section)
        sealed = _gate(project, "seal", LEAF_ID)
        assert sealed.returncode == (1 if says else 0) and says in sealed.stderr
        assert (project.root / SEAL).is_file() is (not says)
        given = subprocess.run(
            receipt, cwd=project.root, text=True, capture_output=True, check=False
        )
        assert given.returncode == 0 and says in given.stderr, given.stderr
        if says:
            _is_rejection(project, says)
    assert (project.root / VERDICT).read_text() == APPROVED + GOOD


def _after_the_check(prompt: str) -> str:
    """What the prompt says between the check's result and the output contract."""
    return prompt.split("AGENTS.md step 1 asks for.", 1)[1].split("\n\nRespect your role", 1)[0]


def _without_the_step(toolkit: Path) -> None:
    """The launcher of before this change: neither the step nor its place in the prompt."""
    script = toolkit / "lib" / "review_with_codex.sh"
    before, rest = script.read_text().split('CHECKS_STEP=""\n', 1)
    _, after = rest.split("esac\n", 1)
    again = '  checks_unchanged || CHANGED="checks"\n'  # in the code gate, after its check
    assert after.count("$CHECKS_STEP") == after.count(again) == 1
    script.write_text(before + after.replace("$CHECKS_STEP", "").replace(again, ""))


def _said(res: subprocess.CompletedProcess[str]) -> tuple[int, str, str]:
    """All a gate says, without the random name of its log."""
    log = re.compile(r"harness-check-([a-z-]+)\.\w+")
    return res.returncode, log.sub(r"\1", res.stdout), log.sub(r"\1", res.stderr)


@pytest.mark.e2e
@pytest.mark.parametrize("index", ["", ONE_CHECK.replace(".py", ".tsx")], ids=["empty", "others"])
@pytest.mark.parametrize("gate", [("plan", LEAF_ID), ("task", "1.1"), ("issue", "ISS-14")])
def test_without_checks_the_gate_says_what_it_said_before(
    project: Project, toolkit: Path, index: str, gate: tuple[str, str]
) -> None:
    """The whole output, prompt included, of the three gates."""
    _index(toolkit, index)
    _linked(project, toolkit)
    _with_issue(project, "")
    if gate[0] == "task":
        project.write("progress/task_review_1.1.md", PREVIOUS)
    now = _said(_gate(project, *gate))
    _without_the_step(toolkit)
    assert now[0] == 0 and now == _said(_gate(project, *gate))


@pytest.mark.e2e
def test_without_checks_an_approval_needs_no_list(project: Project, toolkit: Path) -> None:
    """With an empty index, the verdict of before is sealed."""
    _index(toolkit, "")
    _linked(project, toolkit, "auto")
    res, _ = _auto(project, APPROVED)
    assert res.returncode == 0, res.stdout + res.stderr
    assert (project.root / SEAL).is_file()


# ── an approval that is not valid opens nothing ──────────────────────────────


def _write_allowed(project: Project) -> tuple[int, str]:
    res = project.run("guard_write.sh", write_payload(project.root / DECLARED_PY))
    return res.returncode, res.stderr


def test_a_plan_without_a_right_list_lets_nobody_write(project: Project, toolkit: Path) -> None:
    """Manual mode: the verdict that `seal` refuses stays on disk, and it is no permission."""
    _linked(project, toolkit)
    project.write(VERDICT, APPROVED)
    code, err = _write_allowed(project)
    assert code == 2 and "no `## Will be checked`" in err and f"plan {LEAF_ID}" in err
    project.write(VERDICT, APPROVED + GOOD)
    assert _write_allowed(project) == (0, "")


def test_an_approval_of_before_the_checks_has_to_be_repeated(
    project: Project, toolkit: Path
) -> None:
    """Its receipt says that the bytes were accepted, not for what scope nor which checks."""
    _linked(project, toolkit)
    project.write(VERDICT, APPROVED)
    digest = hashlib.sha256(APPROVED.encode()).hexdigest()
    project.write(RECEIPT, f"{digest}  {VERDICT}  plan\n")
    assert _write_allowed(project)[0] == 2
    _index(toolkit, "")
    assert _write_allowed(project) == (0, "")


def _expect_red(project: Project, *command: str) -> tuple[int, str]:
    res = subprocess.run(
        ["python3", "harness/_expect_red.py", *command],
        cwd=project.root, text=True, capture_output=True, check=False,
    )  # fmt: skip
    return res.returncode, res.stdout.strip()


def test_a_refused_approval_opens_nothing_in_a_re_gate(project: Project, toolkit: Path) -> None:
    """Manual mode, before its receipt makes it a rejection: no changed test configuration is
    tolerated. Once sealed it counts as before, or nothing could approve the gates above it."""
    _linked(project, toolkit)
    spec = next((project.root / "docs" / "plan").rglob(f"{LEAF_ID}-*.md"))
    spec.write_text(spec.read_text().replace("user.py\n", "user.py\n  - pyproject.toml\n"))
    assert subprocess.run(["python3", "harness/sync_plan.py"], cwd=project.root, check=False,
                          capture_output=True).returncode == 0  # fmt: skip
    oracle = project.write(f"tests/acceptance/test_{LEAF_ID}.py", "def test_ac1() -> None: ...\n")
    project.write("pyproject.toml", "[project]\n")
    project.write(VERDICT, APPROVED)
    own = oracle.relative_to(project.root).as_posix()
    assert _expect_red(project, "leaf") == (0, "")
    assert _expect_red(project, "config-ok")[0] != 0
    project.write(SEAL, "")  # it seals nothing: in doubt, no exception at all
    assert _expect_red(project, "leaf") == (0, "")
    assert _expect_red(project, "config-ok")[0] != 0
    digest = hashlib.sha256(oracle.read_bytes()).hexdigest()
    project.write(SEAL, f"{digest}  {own}\n")
    assert _expect_red(project, "leaf") == (0, own)
    assert _expect_red(project, "config-ok") == (0, "pyproject.toml")


def test_a_refused_approval_is_not_recorded(project: Project, toolkit: Path) -> None:
    """In the history it would count as a seal, and would end the streak of rejections."""
    _linked(project, toolkit)
    for section, code in (("", 1), (GOOD, 0)):
        project.write(VERDICT, APPROVED + GOOD)
        project.write("other.md", APPROVED + section)
        res = subprocess.run(
            ["python3", "harness/_pr.py", "record", "plan", LEAF_ID, "other.md"],
            cwd=project.root, text=True, capture_output=True, check=False,
        )  # fmt: skip
        assert res.returncode == code, res.stderr
        assert (project.root / f"progress/review_history/{LEAF_ID}.md").exists() is (code == 0)


def _refuse(plan: Plan, text: str, auto: bool = False) -> None:
    """The reviewer leaves this approval without a list, and the harness takes it."""
    path = plan.root / VERDICT
    path.write_bytes(text.encode())
    for step in ("begin", "commit") if auto else ("receipt",):
        args = ("--owner", str(os.getpid()), "plan", VERDICT) if auto else ("plan", LEAF_ID)
        res = plan.run_py("_verdict.py", step, *args)
        assert res.returncode == 0, res.stderr
        path.write_bytes(text.encode()) if step == "begin" else None
    assert _harness.read_verdict(path) == "CHANGES_REQUESTED"


@pytest.mark.parametrize(
    ("auto", "text"),
    [(True, APPROVED), (False, APPROVED), (False, APPROVED.replace("\n", "\r\n"))],
    ids=["auto", "manual", "manual-crlf"],
)
def test_a_refused_re_plan_puts_the_sealed_oracle_back(
    plan: Plan, toolkit: Path, auto: bool, text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing is asked of the oracle, so the next round starts from the sealed one; what the
    reviewer wrote is kept apart."""
    _round(plan)
    monkeypatch.setattr(conftest, "TOOLKIT", toolkit)
    _refuse(plan, text, auto)
    assert (plan.root / ORACLE).read_text() == REWRITTEN
    res = _record(plan)
    assert res.returncode == 0, res.stdout + res.stderr
    assert (plan.root / ORACLE).read_text() == SEALED
    kept = list((plan.root / REFUSED).rglob("test_*.py"))
    assert [path.read_text() for path in kept] == [REWRITTEN]
    assert _tolerated(plan) == ([], [ORACLE])


def test_a_refused_re_plan_takes_away_the_files_it_added(
    plan: Plan, toolkit: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The oracle is exactly the sealed one again."""
    _round(plan)
    monkeypatch.setattr(conftest, "TOOLKIT", toolkit)
    added = plan.root / "tests" / "acceptance" / f"test_{LEAF_ID}.sh"
    added.write_text("exit 0\n")
    _refuse(plan, APPROVED)
    assert _record(plan).returncode == 0
    assert not added.exists() and (plan.root / ORACLE).read_text() == SEALED
    assert len(list((plan.root / REFUSED).rglob("test_*"))) == 2


def test_the_oracle_of_a_rejection_of_the_reviewer_stays(
    plan: Plan, toolkit: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is what the next round has to start from, as before."""
    _round(plan)
    monkeypatch.setattr(conftest, "TOOLKIT", toolkit)
    assert _record(plan).returncode == 0
    assert (plan.root / ORACLE).read_text() == REWRITTEN
    assert _tolerated(plan) == OPEN


@pytest.mark.parametrize("status", ["in_progress", "done"])
def test_checks_that_cannot_be_known_do_not_rewrite_an_approval(
    plan: Plan, toolkit: Path, status: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The approval may be right. One of a finished subtask needs no list at all."""
    plan.phase("01", "1.1").sub("1.1.1", status).sync()
    plan.config('[checks]\nuse = ["renamed"]\n')
    monkeypatch.setattr(conftest, "TOOLKIT", toolkit)
    path = plan.root / VERDICT
    path.parent.mkdir(exist_ok=True)
    path.write_text(APPROVED)
    res = plan.run_py("_verdict.py", "receipt", "plan", LEAF_ID)
    assert path.read_text() == APPROVED
    done = status == "done"
    assert (res.returncode, (plan.root / RECEIPT).is_file()) == (0 if done else 1, done)
    assert done or "unknown check 'renamed'" in res.stderr


@pytest.mark.e2e
def test_a_refused_re_plan_with_a_changed_configuration_can_be_approved(
    tmp_path: Path, toolkit: Path
) -> None:
    """The next round has no drifted oracle, so it needs no green run of a red one."""
    installed = _sealed_project(tmp_path)
    files = "  - src/demo/m111.py\n  - pyproject.toml\n"
    spec = _spec_text(LEAF_ID, "in_progress", "none", "works", files)
    _write(installed, f"{PHASE_DIR}/1.1.1-a.md", spec)
    _sh(installed, "make", "-s", "plan")
    _approve(installed, "task_review_1.1.md", "TASK_APPROVED", "task", "1.1")
    _seal(installed, LEAF_ID)
    _commit(installed, "the configuration is in files:")
    config = installed.root / "pyproject.toml"
    config.write_text(config.read_text() + "\n# in progress\n")
    (installed.root / "harness").unlink()
    (installed.root / "harness").symlink_to(toolkit / "lib")
    res = _plan_round(installed, tmp_path, TO_BUILD, CHANGED)
    assert "no `## Will be checked` section: it counts as CHANGES_REQUESTED" in res.stderr, (
        res.stdout + res.stderr
    )
    assert (installed.root / ORACLE).read_text() == SEALED_E2E
    res = _plan_round(installed, tmp_path, TO_BUILD, f"{CHANGED}\n{GOOD}")
    assert res.returncode == 0, res.stdout + res.stderr
    assert _harness.read_verdict(installed.root / VERDICT) == "PLAN_APPROVED"
    digest = hashlib.sha256(TO_BUILD.encode()).hexdigest()
    assert digest in (installed.root / SEAL).read_text()
    assert not (installed.root / REFUSED).exists()


def test_status_asks_for_the_plan_gate_again(project: Project, toolkit: Path) -> None:
    """The next step is not to implement."""
    _linked(project, toolkit)
    for section, step in (("", f"plan gate: ./harness/review_with_codex.sh plan {LEAF_ID}"),
                          (GOOD, f"implement {LEAF_ID}")):  # fmt: skip
        project.write(VERDICT, APPROVED + section)
        res = subprocess.run(
            ["python3", "harness/plan_status.py"],
            cwd=project.root, text=True, capture_output=True, check=False,
        )  # fmt: skip
        said = " ".join(res.stdout.split())
        assert step in said, res.stdout + res.stderr
        assert ("plan: PLAN_APPROVED (not valid)" in said) is (section == "")


@pytest.mark.parametrize("state", ["stale", "missing", "unknown", "fresh"])
def test_an_old_code_approval_does_not_hide_the_plan_gate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, state: str
) -> None:
    """Only one that still covers the tree can go on to its close: no more code is written."""
    (tmp_path / "progress").mkdir()
    (tmp_path / "progress" / "plan_review_1.1.1.md").write_text(APPROVED)
    (tmp_path / "progress" / "review_1.1.1.md").write_text("**Verdict:** APPROVED\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_verdict, "plan_approval_problem", lambda *_: "no list")
    monkeypatch.setattr(plan_status, "_approval", lambda _: state)
    monkeypatch.setattr(plan_status, "_plan_next", lambda *_: "plan gate")
    monkeypatch.setattr(plan_status, "_seal_next", lambda _: "")
    monkeypatch.setattr(plan_status, "_close_next", lambda _: "close")
    assert plan_status._leaf_next("1.1.1") == ("close" if state == "fresh" else "plan gate")


@pytest.mark.e2e
def test_a_wrong_selection_stops_before_the_check(project: Project, toolkit: Path) -> None:
    """Neither the suite nor Codex is launched."""
    _linked(project, toolkit)
    _toml(project.root, '[codex]\nmode = "manual"\n[checks]\nuse = ["contrat"]\n')
    ran = project.root.parent / "check-ran"
    res = _gate(project, "plan", LEAF_ID, HARNESS_CHECK_CMD=f"touch {ran}")
    assert res.returncode == 1 and "did you mean 'contract'?" in res.stderr
    assert "codex exec" not in res.stdout and not ran.exists()


@pytest.mark.e2e
def test_the_task_gate_gets_names_and_summaries(project: Project, toolkit: Path) -> None:
    """In the real prompt, and with no path of a check."""
    _linked(project, toolkit)
    project.write("progress/task_review_1.1.md", PREVIOUS)
    res = _gate(project, "task", "1.1")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "  - stability: Errors, time limits and concurrency" in _after_the_check(res.stdout)
    assert "codex/checks" not in res.stdout and "Will be checked" not in res.stdout
