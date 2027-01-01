"""The checks in the code gate, and what the implementer answers to them (Track 2, B3).

With checks that apply to the subtask, the code gate gives Codex the paths of those for code
review and the short list that its plan gate approved, which is all that Claude knows of them.
The approval of the code is bound to both: a change of either repeats the gate. Without checks
that apply, the prompt, the record and the gate are the ones of before.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import _checks
import _standards
import pytest
from conftest import LEAF_ID, Plan, Project, write_control
from test_checks import INDEX, NOT_APPLICABLE, _index
from test_checks_plan_list import (
    APPROVED,
    GOOD,
    ONE_CHECK,
    _after_the_check,
    _gate,
    _linked,
    _run_checks,
    _said,
    _texts,
    _without_the_step,
    toolkit,
    two_lanes,
)
from test_code_gate_record import _close, _fake_codex, _head, _reviewer

__all__ = ["toolkit", "two_lanes"]  # fixtures

PLAN_REVIEW = "progress/plan_review_1.1.1.md"
ALL_OFF = '[checks]\noff = ["lint", "stability", "component"]\n'
PHASE_CLOSE = INDEX.replace('gates = ["phase-close"]', 'base = true\ngates = ["phase-close"]')
Edit = Callable[[Plan], object]


def _approve_plan(plan: Plan, section: str = GOOD, leaf: str = "1.1.1") -> None:
    (plan.root / "progress" / f"plan_review_{leaf}.md").write_text(APPROVED + section)


@pytest.fixture
def planned(two_lanes: Plan) -> Plan:
    """The plan of 1.1.1 is approved with its short list."""
    _approve_plan(two_lanes)
    return two_lanes


# ── what the gate gives Codex ────────────────────────────────────────────────


def test_the_code_gate_gets_the_paths_of_the_checks_for_code(toolkit: Path, planned: Plan) -> None:
    """Not those of another gate (fuzz: phase-close), and with what the human decided."""
    planned.config('[checks]\nuse = ["fuzz"]\n' + NOT_APPLICABLE)
    _approve_plan(planned, GOOD.replace("stability.timeouts", "fuzz"))
    code, out, err = _run_checks(toolkit, planned, "gate", "code", "1.1.1")
    assert (code, err) == (0, "")
    folder = toolkit / "codex" / "checks"
    lines = out.splitlines()
    assert [line for line in lines if str(folder) in line] == [
        f"  - lint: {folder}/static.md",
        f"  - stability: {folder}/stability.md",
    ]
    points = [line.split(": ", 1)[1] for line in lines if line.startswith("    what applies: ")]
    assert points == ["lint", "stability.errors"]
    assert "  - stability.timeouts: no network calls" in lines


def test_the_code_gate_gets_the_short_list_and_how_to_judge_it(
    toolkit: Path, planned: Plan
) -> None:
    """Each line as approved, where the answers are, and the mark of what nobody announced."""
    _, out, _ = _run_checks(toolkit, planned, "gate", "code", "1.1.1")
    for line in GOOD.splitlines()[1:]:
        assert f"  {line}" in out.splitlines()
    assert "progress/impl_1.1.1.md" in out and "[not announced]" in out
    assert "CHANGES_REQUESTED" in out


def test_a_list_about_checks_of_other_gates_is_judged_too(toolkit: Path, planned: Plan) -> None:
    """The implementer answers it all the same. There is no file to read."""
    _index(toolkit, PHASE_CLOSE.replace('["code"]', '["plan"]').replace('"plan", "code"', '"plan"'))
    planned.config('[checks]\noff = ["lint", "stability"]\n')
    _approve_plan(planned, "## Will be checked\n" + "- fuzz: an empty cart does not crash\n" * 3)
    code, out, err = _run_checks(toolkit, planned, "gate", "code", "1.1.1")
    assert (code, err) == (0, "")
    assert "  - fuzz: an empty cart does not crash" in out and ".md:" not in out
    assert str(toolkit) not in out


@pytest.mark.parametrize("toml", [ALL_OFF, ""])
def test_without_checks_the_code_gate_gets_nothing(
    toolkit: Path, two_lanes: Plan, toml: str
) -> None:
    """And nobody asks for the list of its plan."""
    two_lanes.config(toml)
    if not toml:
        _index(toolkit, "")
    assert _run_checks(toolkit, two_lanes, "gate", "code", "1.1.1") == (0, "", "")


@pytest.mark.parametrize(
    ("verdict", "says"),
    [
        (None, "PLAN_APPROVED"),
        ("# Review\n\n**Verdict:** CHANGES_REQUESTED\n\n" + GOOD, "PLAN_APPROVED"),
        (APPROVED, "no `## Will be checked`"),
        (APPROVED + GOOD.replace("- lint", "- lnt"), "'lnt'"),
        ("**Verdict:** PLAN_APPROVED\r\n**Verdict:** CHANGES_REQUESTED\n" + GOOD, "line endings"),
    ],
    ids=["no-verdict", "rejected", "no-list", "invented", "two-verdicts"],
)
def test_without_an_approved_list_the_code_gate_stops(
    toolkit: Path, two_lanes: Plan, verdict: str | None, says: str
) -> None:
    """The implementer was told nothing: the plan gate has to run again first."""
    if verdict is not None:
        (two_lanes.root / PLAN_REVIEW).write_bytes(verdict.encode())
    code, out, err = _run_checks(toolkit, two_lanes, "gate", "code", "1.1.1")
    assert (code, out) == (1, "")
    assert "[FAIL]" in err and says in err and "review_with_codex.sh plan 1.1.1" in err


def test_a_finished_subtask_is_reviewed_without_a_list(toolkit: Path, plan: Plan) -> None:
    """Its plan gate never runs again: asking for the list would close its only way out."""
    plan.phase("01", "1.1").sub("1.1.1", "done").sync()
    _approve_plan(plan, "")
    code, out, err = _run_checks(toolkit, plan, "gate", "code", "1.1.1")
    assert (code, err) == (0, "")
    assert "stability.md" in out and "has no short list" in out and "[not announced]" in out


def test_an_approval_with_windows_line_endings_counts(toolkit: Path, planned: Plan) -> None:
    """`seal` and the guards take it (manual mode): the same list, in the prompt and in the
    fingerprint."""
    before = (_run_checks(toolkit, planned, "gate", "code", "1.1.1"), _fp(planned))
    (planned.root / PLAN_REVIEW).write_bytes((APPROVED + GOOD).replace("\n", "\r\n").encode())
    assert before[0][0] == 0
    assert (_run_checks(toolkit, planned, "gate", "code", "1.1.1"), _fp(planned)) == before


def test_an_approval_behind_a_link_is_none(toolkit: Path, planned: Plan) -> None:
    """The receipt and `seal` do not follow it either."""
    path = planned.root / PLAN_REVIEW
    path.rename(planned.root / "elsewhere.md")
    path.symlink_to(planned.root / "elsewhere.md")
    code, out, err = _run_checks(toolkit, planned, "gate", "code", "1.1.1")
    assert (code, out) == (1, "") and "PLAN_APPROVED" in err


def test_an_index_with_two_sizes_names_no_file(toolkit: Path, planned: Plan) -> None:
    index = INDEX.replace('file = "static"', 'file = "shared"')
    _index(toolkit, index + ONE_CHECK.replace("[lint]", '[audit]\nfile = "shared"'))
    code, out, err = _run_checks(toolkit, planned, "gate", "code", "1.1.1")
    assert (code, out) == (1, "")
    assert "'audit'" in err and "'lint'" in err and "shared" not in err


def test_the_limits_count_what_the_code_gate_gets(toolkit: Path, planned: Plan) -> None:
    """fuzz is over the limit, but this gate does not get it."""
    planned.config('[checks]\nuse = ["fuzz"]\n')
    _texts(toolkit, 6_001)
    _, out, err = _run_checks(toolkit, planned, "gate", "code", "1.1.1")
    assert "the text of lint has 6,001 bytes" in err and "fuzz" not in err and ".md" not in err
    assert "(code gate)" in err and "stability.md" in out


# ── what the approval is bound to ────────────────────────────────────────────


def _entries(plan: Plan, index: str = INDEX) -> list[tuple[object, ...]]:
    path = _index(plan.root, index)
    return _checks.approval_entries(plan.root, "1.1.1", ["src/app/m111.py"], path)


def _fp(plan: Plan, index: str = INDEX) -> str:
    return _standards.fingerprint(plan.root, [], extra=_entries(plan, index))


@pytest.mark.parametrize("index", ["", ONE_CHECK.replace(".py", ".tsx")], ids=["empty", "others"])
def test_without_checks_the_fingerprint_is_the_one_of_before(planned: Plan, index: str) -> None:
    assert _entries(planned, index) == []
    files = ["src/app/m111.py"]
    extra = _entries(planned, index)
    now = _standards.fingerprint(planned.root, files, extra=extra)
    assert now == _standards.fingerprint(planned.root, files)
    assert _fp(planned, index) == ""


@pytest.mark.parametrize(
    "edit",
    [
        lambda plan: plan.config('[checks]\noff = ["lint"]\n'),
        lambda plan: plan.config(NOT_APPLICABLE),
        lambda plan: _approve_plan(plan, GOOD.replace("KeyError", "ValueError")),
        lambda plan: _approve_plan(plan, GOOD + "- lint: nor a print\n"),
        lambda plan: (plan.root / PLAN_REVIEW).unlink(),
        lambda plan: plan.config(ALL_OFF),
    ],
    ids=["check-off", "point-off", "line-changed", "line-added", "no-plan-review", "all-off"],
)
def test_what_the_reviewer_was_given_moves_it(planned: Plan, edit: Edit) -> None:
    before = _fp(planned)
    edit(planned)
    assert before not in ("", _fp(planned))


def test_the_reason_of_a_point_counts(planned: Plan) -> None:
    """The reviewer compares the code with it."""
    planned.config(NOT_APPLICABLE)
    before = _fp(planned)
    planned.config(NOT_APPLICABLE.replace("no network calls", "only local calls"))
    assert _fp(planned) != before


@pytest.mark.parametrize(
    "edit",
    [
        lambda plan: plan.config('[checks]\nuse = ["fuzz"]\n'),
        lambda plan: plan.config('[checks]\nuse = ["contract"]\n'),
        lambda plan: _approve_plan(plan, GOOD + "\n## Summary\n- a note\n"),
        lambda plan: _approve_plan(plan, GOOD.replace("\n", "\r\n")),
    ],
    ids=["of-another-gate", "of-other-files", "rest-of-the-verdict", "line-endings"],
)
def test_what_it_was_not_given_does_not_move_it(planned: Plan, edit: Edit) -> None:
    before = _fp(planned)
    edit(planned)
    assert _fp(planned) == before


def test_the_order_of_the_selection_does_not_move_it(planned: Plan) -> None:
    index = INDEX.replace('globs = ["src/api/**"]', 'globs = ["**"]')
    index += ONE_CHECK.replace("[lint]", "[audit]").replace("base = true\n", "")
    planned.config('[checks]\nuse = ["contract", "audit"]\n')
    before = _fp(planned, index)
    planned.config('[checks]\nuse = ["audit", "contract"]\n')
    assert _fp(planned, index) == before


def test_checks_that_cannot_be_known_give_no_fingerprint(planned: Plan) -> None:
    planned.config('[checks]\nuse = ["contrat"]\n')
    with pytest.raises(_standards.ResolveError, match="contrat"):
        _fp(planned)


def test_a_list_that_is_not_approved_counts_as_none(planned: Plan) -> None:
    """As in the prompt: what Codex is not given does not move it, and losing it does."""
    path = planned.root / PLAN_REVIEW
    before = _fp(planned)
    path.write_text(path.read_text().replace("PLAN_APPROVED", "CHANGES_REQUESTED"))
    without = _fp(planned)
    assert without not in ("", before)
    path.write_text(path.read_text().replace("KeyError", "ValueError"))
    assert _fp(planned) == without
    _approve_plan(planned, GOOD.replace("- lint", "- lnt"))
    assert _fp(planned) == without


@pytest.fixture
def approved(toolkit: Path, planned: Plan) -> Plan:
    """The code gate of 1.1.1 approved, with its checks."""
    subprocess.run(["git", "init", "-q"], cwd=planned.root, check=True)
    (planned.root / "progress" / "review_1.1.1.md").write_text("**Verdict:** APPROVED\n")
    (planned.root / "log").write_text("ok\n")
    for args in (("record", "1.1.1", "0", "log", "1"), ("approve", "1.1.1", "1")):
        code, err = _gate_run(toolkit, planned, *args)
        assert code == 0, err
    return planned


def _gate_run(toolkit: Path, plan: Plan, *args: str) -> tuple[int, str]:
    res = subprocess.run(
        ["python3", str(toolkit / "lib" / "_gate_run.py"), *args],
        cwd=plan.root,
        text=True,
        capture_output=True,
        check=False,
    )
    return res.returncode, res.stderr


def test_an_approval_with_other_checks_is_stale(toolkit: Path, approved: Plan) -> None:
    assert _gate_run(toolkit, approved, "fresh", "1.1.1") == (0, "")
    _approve_plan(approved, GOOD.replace("KeyError", "ValueError"))
    code, err = _gate_run(toolkit, approved, "fresh", "1.1.1")
    assert code == 1 and "its standards or checks changed since" in err


def test_an_approval_with_another_text_of_a_check_is_stale(toolkit: Path, approved: Plan) -> None:
    """The texts are in codex/, which the fingerprint of the toolkit covers."""
    (toolkit / "codex" / "checks" / "static.md").write_text("new rule")
    code, err = _gate_run(toolkit, approved, "fresh", "1.1.1")
    assert code == 1 and "the toolkit changed since" in err


def test_an_approval_whose_checks_cannot_be_known_never_passes(
    toolkit: Path, approved: Plan
) -> None:
    approved.config('[checks]\nuse = ["contrat"]\n')
    code, err = _gate_run(toolkit, approved, "fresh", "1.1.1")
    assert code == 1 and "did you mean 'contract'?" in err and "Traceback" not in err


# ── the gate and the close ───────────────────────────────────────────────────

LIST_LINE = "  - stability.errors: an unknown product raises CartError, not KeyError"


def _ready(project: Project, toolkit: Path, mode: str = "manual") -> Project:
    """In progress, with its plan approved with the list, and its code written."""
    _linked(project, toolkit, mode)
    project.write(f"progress/plan_review_{LEAF_ID}.md", APPROVED + GOOD)
    return project


@pytest.mark.e2e
def test_the_prompt_of_the_code_gate_has_the_checks(project: Project, toolkit: Path) -> None:
    _ready(project, toolkit)
    res = _gate(project, "code", LEAF_ID)
    assert res.returncode == 0, res.stdout + res.stderr
    step = _after_the_check(res.stdout)
    assert str(toolkit / "codex" / "checks" / "stability.md") in step
    assert LIST_LINE in step.splitlines() and "[not announced]" in step


@pytest.mark.e2e
@pytest.mark.parametrize("index", ["", ONE_CHECK.replace(".py", ".tsx")], ids=["empty", "others"])
def test_without_checks_the_code_gate_says_what_it_said_before(
    project: Project, toolkit: Path, index: str
) -> None:
    """The whole output, prompt included, with a plan approved without any list."""
    _index(toolkit, index)
    _linked(project, toolkit)
    project.write(f"progress/plan_review_{LEAF_ID}.md", APPROVED)
    now = _pidless(_gate(project, "code", LEAF_ID))
    _without_the_step(toolkit)
    assert now[0] == 0 and now == _pidless(_gate(project, "code", LEAF_ID))


def _pidless(res: subprocess.CompletedProcess[str]) -> tuple[int, str, str]:
    """`_said`, without the pid that the bind step of the manual mode names."""
    code, out, err = _said(res)
    lines = [line.rsplit(" ", 1)[0] if "_gate_run.py approve" in line else line
             for line in out.splitlines()]  # fmt: skip
    return code, "\n".join(lines), err


@pytest.mark.e2e
def test_a_plan_without_its_list_stops_the_code_gate_before_the_check(
    project: Project, toolkit: Path
) -> None:
    _linked(project, toolkit)
    project.write(f"progress/plan_review_{LEAF_ID}.md", APPROVED)
    ran = project.root.parent / "check-ran"
    res = _gate(project, "code", LEAF_ID, HARNESS_CHECK_CMD=f"touch {ran}")
    assert res.returncode == 1 and "no `## Will be checked`" in res.stderr
    assert "codex exec" not in res.stdout and not ran.exists()


@pytest.fixture
def reviewed(project: Project, toolkit: Path, tmp_path: Path) -> Project:
    """Its code gate approved, in auto mode."""
    _ready(project, toolkit, "auto")
    project.write("src/pkg/domain/user.py", "USER = 1\n")
    project.commit_all("base")
    for name in ("rev", "doc"):
        (tmp_path / name).mkdir()
    res = _code(project, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    return project


def _code(
    project: Project, tmp_path: Path, check: str = "true"
) -> subprocess.CompletedProcess[str]:
    return _gate(
        project, "code", LEAF_ID,
        **{**_reviewer(tmp_path / "rev", "APPROVED"), "HARNESS_CHECK_CMD": check},
    )  # fmt: skip


ECHO = """#!/bin/sh
prompt="$(cat)"
echo "$prompt"; echo "$prompt" >&2
printf '# r\\n\\n**Verdict:** {token}\\n\\n{section}' >"{verdict}"
exit {code}
"""


@pytest.mark.e2e
@pytest.mark.parametrize("code", [0, 7])
@pytest.mark.parametrize("gate", ["plan", "code"])
def test_what_codex_prints_of_the_checks_does_not_reach_the_caller(
    project: Project, toolkit: Path, tmp_path: Path, gate: str, code: int
) -> None:
    """Claude runs the gate, and the session of Codex prints its prompt and the files it reads.
    It is kept in a file, and the gate still ends as the reviewer does."""
    _texts(toolkit, 6_001)  # with its warning
    _ready(project, toolkit, "auto")
    project.write(f"tests/acceptance/test_{LEAF_ID}.py", "def test_ac1_works() -> None: ...\n")
    token, name = ("PLAN_APPROVED", "plan_review") if gate == "plan" else ("APPROVED", "review")
    (tmp_path / "bin").mkdir()
    (tmp_path / "logs").mkdir()
    fake = ECHO.format(token=token, section=GOOD.replace("\n", "\\n"), code=code,
                       verdict=f"progress/{name}_{LEAF_ID}.md")  # fmt: skip
    (tmp_path / "bin" / "codex").write_text(fake)
    (tmp_path / "bin" / "codex").chmod(0o755)
    path = f"{tmp_path / 'bin'}:{os.environ['PATH']}"
    res = _gate(project, gate, LEAF_ID, PATH=path, TMPDIR=str(tmp_path / "logs"))
    assert res.returncode == code, res.stdout + res.stderr
    texts = str(toolkit / "codex" / "checks")
    assert texts not in res.stdout + res.stderr and "stability.md" not in res.stderr
    assert "the text of stability has 6,001 bytes" in res.stderr
    (log,) = (tmp_path / "logs").glob("harness-codex-*")
    assert log.read_text().count(f"{texts}/stability.md") == 2 and str(log) in res.stdout


@pytest.mark.e2e
@pytest.mark.parametrize("index", ["", ONE_CHECK.replace('"code"', '"phase-close"')],
                         ids=["no-checks", "only-the-list"])  # fmt: skip
def test_without_a_text_to_hide_codex_prints_where_it_did(
    project: Project, toolkit: Path, tmp_path: Path, index: str
) -> None:
    _index(toolkit, index)
    _ready(project, toolkit, "auto")
    project.write(f"progress/plan_review_{LEAF_ID}.md",
                  APPROVED + "## Will be checked\n" + "- lint: no unused import\n" * 3)  # fmt: skip
    env = _fake_codex(tmp_path, f"echo SESSION; printf '**Verdict:** APPROVED\\n' "
                                f">progress/review_{LEAF_ID}.md\n")  # fmt: skip
    res = _gate(project, "code", LEAF_ID, **env)
    assert res.returncode == 0 and "SESSION" in res.stdout, res.stdout + res.stderr


@pytest.mark.e2e
def test_an_approval_with_its_checks_closes(reviewed: Project, tmp_path: Path) -> None:
    """The close itself changes nothing of what the approval is bound to."""
    res = _close(reviewed, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "closed ->" in res.stdout


@pytest.mark.e2e
def test_changing_the_checks_repeats_the_code_gate(reviewed: Project, tmp_path: Path) -> None:
    write_control(reviewed.root, '[codex]\nmode = "auto"\n' + NOT_APPLICABLE)
    head = _head(reviewed)
    res = _close(reviewed, tmp_path)
    assert res.returncode != 0 and "its standards or checks changed since" in res.stderr
    assert not (tmp_path / "doc" / "codex-ran").exists() and _head(reviewed) == head
    res = _code(reviewed, tmp_path)  # its list names the point that does not apply any more
    assert res.returncode == 1 and "'stability.timeouts' does not apply" in res.stderr
    reviewed.write(f"progress/plan_review_{LEAF_ID}.md",
                   APPROVED + GOOD.replace("stability.timeouts", "lint"))  # fmt: skip
    assert _code(reviewed, tmp_path).returncode == 0
    res = _close(reviewed, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.e2e
def test_checks_that_change_during_the_check_of_the_code_gate_stop_it(
    reviewed: Project, tmp_path: Path
) -> None:
    """Codex would review with the ones of before, and the record has the ones of now."""
    (tmp_path / "rev" / "codex-ran").unlink()
    res = _code(reviewed, tmp_path, "printf '[checks]\\noff = [\"lint\"]\\n' >> harness.toml")
    assert res.returncode == 1
    assert f"the checks of {LEAF_ID} changed while the check ran" in res.stderr
    assert not (tmp_path / "rev" / "codex-ran").exists()
