"""The standards of a subtask in its code approval (Track 2, A7).

The record of a code gate keeps one more fingerprint: which standards that gate handed to
Codex and the content of their folders. Any change of it between the approval and the close
makes the approval stale. A standard the subtask does not use never does, and a subtask
without standards has an empty one: its approval is the one of before.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import _gate_run
import _standards
import pytest
from conftest import LEAF_ID, Plan, Project, write_control
from test_code_gate_record import _close, _documenter, _head, _record, _reviewer
from test_gate_run import _attempt
from test_standards import _set_files, _toml, _toolkit
from test_standards_gates import (
    ENTRY,
    PY_SKILLS,
    _choose,
    _gate_cmd,
    _linked,
    _packs,
    _python_skills,
)

Edit = Callable[[Path], object]


@pytest.fixture
def toolkit(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """With its own skills/ and the packs react (.tsx), css (.css) and planned (.tsx, but
    only for the plan gate)."""
    toolkit = _toolkit(tmp_path_factory.mktemp("machine"), "now")
    (toolkit / "skills").unlink()
    _python_skills(toolkit)
    _packs(toolkit, {"react": 10, "css": 10, "planned": 10})
    css = ENTRY.format(name="css", gates='["code"]').replace("tsx", "css")
    _index(toolkit).write_text(
        ENTRY.format(name="react", gates='["plan", "code"]')
        + css
        + ENTRY.format(name="planned", gates='["plan"]')
    )
    return toolkit


def _index(toolkit: Path) -> Path:
    return toolkit / "packs" / "index.toml"


def _fp(toolkit: Path, root: Path, *files: str) -> str:
    return _standards.fingerprint(root, files, _index(toolkit))


# ── what moves it ────────────────────────────────────────────────────────────


def test_a_subtask_without_standards_has_an_empty_one(toolkit: Path, tmp_path: Path) -> None:
    assert _fp(toolkit, tmp_path, "src/a.css") == ""
    root = _toml(tmp_path, _choose("react"))
    assert _fp(toolkit, root, "src/a.css") == ""
    assert _fp(toolkit, root, "src/a.tsx") != ""


@pytest.mark.parametrize(
    "edit",
    [
        lambda pack: (pack / "SKILL.md").write_text("new rule"),
        lambda pack: (pack / "references" / "hooks.md").write_text("new rule"),
        lambda pack: (pack / "references" / "hooks.md").unlink(),
        lambda pack: (pack / "references" / "hooks.md").rename(pack / "references" / "b.md"),
        lambda pack: (pack / "more.md").write_text(""),
    ],
    ids=["skill", "reference", "deleted", "renamed", "added"],
)
def test_any_change_inside_a_used_pack_moves_it(toolkit: Path, tmp_path: Path, edit: Edit) -> None:
    pack = toolkit / "packs" / "react"
    (pack / "references").mkdir()
    (pack / "references" / "hooks.md").write_text("rule")
    root = _toml(tmp_path, _choose("react"))
    before = _fp(toolkit, root, "src/a.tsx")
    assert _fp(toolkit, root, "src/a.tsx") == before
    edit(pack)
    assert _fp(toolkit, root, "src/a.tsx") != before


@pytest.mark.parametrize("name", PY_SKILLS)
def test_each_python_skill_counts_only_with_python(
    toolkit: Path, tmp_path: Path, name: str
) -> None:
    root = _toml(tmp_path, _choose("react"))
    python, react = _fp(toolkit, root, "src/a.py"), _fp(toolkit, root, "src/a.tsx")
    (toolkit / "skills" / name / "SKILL.md").write_text("new rule")
    assert _fp(toolkit, root, "src/a.py") != python
    assert _fp(toolkit, root, "src/a.tsx") == react


@pytest.mark.parametrize("name", ["css", "planned"])
def test_a_pack_the_code_gate_did_not_hand_over_does_not_move_it(
    toolkit: Path, tmp_path: Path, name: str
) -> None:
    """Chosen, but for other files or only for the plan gate; then, not even chosen."""
    for chosen in (("react", name), ("react",)):
        root = _toml(tmp_path, _choose(*chosen))
        before = _fp(toolkit, root, "src/a.tsx")
        (toolkit / "packs" / name / "SKILL.md").write_text(f"new rule {chosen}")
        assert _fp(toolkit, root, "src/a.tsx") == before


def test_the_selection_counts_but_not_its_order(toolkit: Path, tmp_path: Path) -> None:
    files = ("src/a.tsx", "src/a.css")
    both = _fp(toolkit, _toml(tmp_path, _choose("react", "css")), *files)
    assert _fp(toolkit, _toml(tmp_path, _choose("css", "react")), *files) == both
    assert _fp(toolkit, _toml(tmp_path, _choose("css")), *files) != both
    assert _fp(toolkit, tmp_path, "src/a.tsx") != both


def test_two_packs_with_the_same_content_are_not_the_same(toolkit: Path, tmp_path: Path) -> None:
    files = ("src/a.tsx", "src/a.css")
    react = _fp(toolkit, _toml(tmp_path, _choose("react")), *files)
    assert _fp(toolkit, _toml(tmp_path, _choose("css")), *files) != react


def test_the_index_moves_it_only_through_the_selection(toolkit: Path, tmp_path: Path) -> None:
    root = _toml(tmp_path, _choose("react"))
    before = _fp(toolkit, root, "src/a.tsx")
    text = _index(toolkit).read_text()
    _index(toolkit).write_text(text.replace('summary = "s"', 'summary = "other"'))
    assert _fp(toolkit, root, "src/a.tsx") == before
    _index(toolkit).write_text(text.replace('["plan", "code"]', '["plan"]'))
    assert _fp(toolkit, root, "src/a.tsx") == ""


def test_the_place_of_the_toolkit_does_not_count(toolkit: Path, tmp_path: Path) -> None:
    root = _toml(tmp_path, _choose("react"))
    before = _fp(toolkit, root, "src/a.tsx", "src/a.py")
    moved = toolkit.rename(toolkit.parent / "moved")
    assert _fp(moved, root, "src/a.tsx", "src/a.py") == before


@pytest.mark.parametrize("rel", ["a.pyc", "rules.pyc/policy.md", "policy.md"])
def test_no_file_of_the_folder_is_left_out(toolkit: Path, tmp_path: Path, rel: str) -> None:
    """Not even what looks like bytecode: nothing there is run, so there is none."""
    before = _fp(toolkit, tmp_path, "src/a.py")
    rule = toolkit / "skills" / "py-style" / "assets" / "__pycache__" / rel
    rule.parent.mkdir(parents=True)
    rule.write_text("rule")
    assert _fp(toolkit, tmp_path, "src/a.py") != before


# ── odd folders ──────────────────────────────────────────────────────────────


def test_what_a_link_leads_to_counts_and_a_loop_ends(toolkit: Path, tmp_path: Path) -> None:
    shared = toolkit / "shared"
    shared.mkdir()
    (shared / "rule.md").write_text("rule")
    pack = toolkit / "packs" / "react"
    (pack / "shared").symlink_to(shared)
    (pack / "loop").symlink_to(pack)
    root = _toml(tmp_path, _choose("react"))
    before = _fp(toolkit, root, "src/a.tsx")
    (shared / "rule.md").write_text("new rule")
    assert _fp(toolkit, root, "src/a.tsx") != before


@pytest.mark.parametrize("state", ["missing", "elsewhere", "closed"])
def test_a_python_skill_that_was_not_handed_over_counts_once_it_is(
    toolkit: Path, tmp_path: Path, state: str
) -> None:
    """The gate warns and goes on without it (A6); given back, the approval is stale."""
    if state == "closed" and os.geteuid() == 0:
        pytest.skip("root reads everything")
    style = toolkit / "skills" / "py-style"
    given = _fp(toolkit, tmp_path, "src/a.py")
    if state == "closed":
        (style / "SKILL.md").chmod(0)
    else:
        style.rename(toolkit / "moved")
    if state == "elsewhere":
        style.symlink_to(toolkit / "moved")
    without = _fp(toolkit, tmp_path, "src/a.py")
    if state == "closed":
        (style / "SKILL.md").chmod(0o644)
    assert without not in ("", given)


@pytest.mark.parametrize(
    "state", ["closed-folder", "unsearchable", "closed-file", "broken", "pipe"]
)
def test_what_cannot_be_read_stops_the_code_gate_before_its_check(
    toolkit: Path, plan: Plan, state: str
) -> None:
    """A mark in its place would hide what changes there. The plan gate has no approval."""
    if os.geteuid() == 0 and state not in ("broken", "pipe"):
        pytest.skip("root reads everything")
    folder = toolkit / "packs" / "react" / "references"
    folder.mkdir()
    rule = folder / "hooks.md"
    if state == "broken":
        rule.symlink_to("nowhere")
    elif state == "pipe":
        os.mkfifo(rule)
    else:
        rule.write_text("rule")
    plan.phase("01", "1.1").sub("1.1.1").sync().config(_choose("react"))
    _set_files(plan, "1.1.1", "src/Card.tsx")
    closed = {
        "closed-folder": (folder, 0),
        "unsearchable": (folder, 0o600),
        "closed-file": (rule, 0),
    }
    if state in closed:
        closed[state][0].chmod(closed[state][1])
    code, out, err = _gate_cmd(toolkit, plan, "code", "1.1.1")
    plan_code, _, _ = _gate_cmd(toolkit, plan, "plan", "1.1.1")
    folder.chmod(0o755)
    assert (code, out) == (1, "")
    assert "[FAIL]" in err and "references" in err and "Traceback" not in err
    assert plan_code == 0


def test_a_chosen_name_without_a_pack_gives_none(toolkit: Path, tmp_path: Path) -> None:
    with pytest.raises(_standards.ResolveError, match="raect"):
        _fp(toolkit, _toml(tmp_path, _choose("raect")), "src/a.tsx")


# ── the record of the gate ───────────────────────────────────────────────────


def test_an_approval_with_other_standards_is_stale() -> None:
    approved = _attempt(standards_fp="a" * 64)
    assert not _gate_run.is_stale(approved, approved)
    for other in ("b" * 64, ""):
        assert _gate_run.is_stale(approved, replace(approved, standards_fp=other))
        assert _gate_run.is_stale(replace(approved, standards_fp=other), approved)


def test_a_record_of_before_has_no_standards(tmp_path: Path) -> None:
    path = tmp_path / "g.json"
    _gate_run.record_attempt(path, _attempt(standards_fp="a" * 64))
    data = json.loads(path.read_text())
    del data["standards_fp"]
    path.write_text(json.dumps(data))
    assert _gate_run.load_attempt(path) == _attempt(standards_fp="")
    path.write_text(json.dumps({**data, "standards_fp": None}))
    with pytest.raises(_gate_run.GateRunError, match="standards_fp"):
        _gate_run.load_attempt(path)


@pytest.fixture
def approved(toolkit: Path, plan: Plan) -> Plan:
    """A subtask with a .tsx, in progress, whose code gate approved with react."""
    plan.phase("01", "1.1").sub("1.1.1").sync().config(_choose("react", "css"))
    _set_files(plan, "1.1.1", "src/Card.tsx")
    subprocess.run(["git", "init", "-q"], cwd=plan.root, check=True)
    (plan.root / "progress" / "review_1.1.1.md").write_text("**Verdict:** APPROVED\n")
    (plan.root / "log").write_text("ok\n")
    for args in (("record", "1.1.1", "0", "log", "1"), ("approve", "1.1.1", "1")):
        code, err = _gate(toolkit, plan, *args)
        assert code == 0, err
    return plan


def _gate(toolkit: Path, plan: Plan, *args: str) -> tuple[int, str]:
    res = subprocess.run(
        ["python3", str(toolkit / "lib" / "_gate_run.py"), *args],
        cwd=plan.root,
        text=True,
        capture_output=True,
        check=False,
    )
    return res.returncode, res.stderr


def test_the_approval_says_that_the_standards_changed(toolkit: Path, approved: Plan) -> None:
    (toolkit / "packs" / "css" / "SKILL.md").write_text("new rule")
    assert _gate(toolkit, approved, "fresh", "1.1.1") == (0, "")
    (toolkit / "packs" / "react" / "SKILL.md").write_text("new rule")
    code, err = _gate(toolkit, approved, "fresh", "1.1.1")
    assert code == 1
    assert "stale (its standards or checks changed since)" in err
    assert "run the code gate again" in err


@pytest.mark.parametrize(
    ("toml", "text"), [(_choose("raect"), "raect"), ("[standards]\npack = []\n", "pack")]
)
def test_standards_that_cannot_be_known_never_pass(
    toolkit: Path, approved: Plan, toml: str, text: str
) -> None:
    approved.config(toml)
    code, err = _gate(toolkit, approved, "fresh", "1.1.1")
    assert code == 1
    assert "[FAIL]" in err and text in err and "Traceback" not in err


# ── from the approval to the close ───────────────────────────────────────────


@pytest.fixture
def reviewed(project: Project, toolkit: Path, tmp_path: Path) -> Project:
    """Its code gate, in auto mode, approved a .tsx with react; css is chosen too."""
    _linked(project, toolkit, ["src/a.tsx"])
    write_control(project.root, _choose("react", "css"))
    project.write("src/a.tsx", "export const a = 1\n")
    project.commit_all("base")
    for name in ("rev", "doc"):
        (tmp_path / name).mkdir()
    res = _code(project, tmp_path, "true")
    assert res.returncode == 0, res.stdout + res.stderr
    return project


def _code(project: Project, tmp_path: Path, check: str) -> subprocess.CompletedProcess[str]:
    env = {**_reviewer(tmp_path / "rev", "APPROVED"), "HARNESS_CHECK_CMD": check}
    return project.run("review_with_codex.sh", None, "code", LEAF_ID, env=env)


@pytest.mark.e2e
def test_changing_a_used_pack_repeats_the_code_gate(
    reviewed: Project, toolkit: Path, tmp_path: Path
) -> None:
    (toolkit / "packs" / "react" / "SKILL.md").write_text("new rule")
    head = _head(reviewed)
    res = _close(reviewed, tmp_path)
    assert res.returncode != 0 and "its standards or checks changed since" in res.stderr
    assert not (tmp_path / "doc" / "codex-ran").exists() and _head(reviewed) == head
    assert _code(reviewed, tmp_path, "true").returncode == 0
    res = _close(reviewed, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.e2e
def test_changing_a_pack_it_does_not_use_closes(
    reviewed: Project, toolkit: Path, tmp_path: Path
) -> None:
    (toolkit / "packs" / "css" / "SKILL.md").write_text("new rule")
    (toolkit / "skills" / "py-style" / "SKILL.md").write_text("new rule")
    res = _close(reviewed, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "closed ->" in res.stdout


@pytest.mark.e2e
def test_a_change_during_the_check_of_the_close_commits_nothing(
    reviewed: Project, toolkit: Path, tmp_path: Path
) -> None:
    skill = toolkit / "packs" / "react" / "SKILL.md"
    env = {**_documenter(tmp_path / "doc"), "HARNESS_CHECK_CMD": f"echo rule >> '{skill}'"}
    head = _head(reviewed)
    res = reviewed.run("review_with_codex.sh", None, "doc", LEAF_ID, env=env)
    assert res.returncode != 0 and "its standards or checks changed since" in res.stderr
    assert _head(reviewed) == head


@pytest.mark.e2e
def test_a_selection_that_changes_during_the_check_of_the_code_gate_stops_it(
    reviewed: Project, tmp_path: Path
) -> None:
    """The prompt has the list of before the check, the record the one of after it."""
    before = _record(reviewed, "code.approved").read_bytes()
    (tmp_path / "rev" / "codex-ran").unlink()
    res = _code(reviewed, tmp_path, "printf '[standards]\\npacks = []\\n' > harness.toml")
    assert res.returncode == 1
    assert "the standards of 1.1.1 changed while the check ran" in res.stderr
    assert not (tmp_path / "rev" / "codex-ran").exists()
    assert _record(reviewed, "code.approved").read_bytes() == before
    fresh = subprocess.run(
        ["python3", "harness/_gate_run.py", "fresh", LEAF_ID],
        cwd=reviewed.root,
        text=True,
        capture_output=True,
        check=False,
    )
    assert fresh.returncode == 1 and "its standards or checks changed since" in fresh.stderr
