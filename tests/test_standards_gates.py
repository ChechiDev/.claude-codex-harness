"""Standards of a subtask in Codex's prompt (Track 2, A6).

The plan and code gates add the exact path of each standard that applies to the `files:`
of the subtask: the chosen packs whose index entry lists the gate, then the py-* skills.
A pack over 12 KB, or packs that add up to more than 30 KB in a gate (the py-* do not
count), warn with their names and are handed over all the same. Without any standard the
prompt is the one of before.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import _standards
import pytest
from conftest import LEAF_ID, TOOLKIT, Plan, Project, write_control
from test_standards import _set_files, _toml, _toolkit

PY_SKILLS = ("py-style", "py-typing", "py-pydantic", "py-pytest")
PACK_KB, GATE_KB = 12_000, 30_000
ENTRY = '[{name}]\nsummary = "s"\nglobs = ["**/*.tsx"]\ngates = {gates}\nsize = 1\n'
STANDARDS = "Standards of this subtask"


def _packs(toolkit: Path, sizes: dict[str, int], gates: str = '["plan", "code"]') -> Path:
    """packs/ with a SKILL.md of each size; returns its index."""
    for name, size in sizes.items():
        folder = toolkit / "packs" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_bytes(b"x" * size)
    index = toolkit / "packs" / "index.toml"
    index.write_text("".join(ENTRY.format(name=name, gates=gates) for name in sizes))
    return index


def _python_skills(toolkit: Path, size: int = 10) -> None:
    for name in PY_SKILLS:
        (toolkit / "skills" / name).mkdir(parents=True)
        (toolkit / "skills" / name / "SKILL.md").write_bytes(b"x" * size)


def _choose(*names: str) -> str:
    return f"[standards]\npacks = [{', '.join(repr(name) for name in names)}]\n"


# ── which ones each gate gets ────────────────────────────────────────────────


def test_a_gate_gets_only_the_packs_of_its_index_entry(tmp_path: Path) -> None:
    index = _packs(tmp_path, {"react": 10})
    index.write_text(index.read_text() + ENTRY.format(name="ui", gates='["code"]'))
    root = _toml(tmp_path, _choose("ui", "react"))
    files = ["a.tsx", "b.py"]
    assert _standards.resolve(root, files, index, gate="plan") == ("react", *PY_SKILLS)
    assert _standards.resolve(root, files, index, gate="code") == ("ui", "react", *PY_SKILLS)
    assert _standards.resolve(root, files, index) == ("ui", "react", *PY_SKILLS)


# ── limits ───────────────────────────────────────────────────────────────────


def _over(tmp_path: Path, sizes: dict[str, int]) -> list[str]:
    index = _packs(tmp_path, sizes)
    return _standards.over_limits(_standards.skill_files(tuple(sizes), index)[0])


def test_packs_at_the_limits_say_nothing(tmp_path: Path) -> None:
    assert _over(tmp_path, {"a": PACK_KB, "b": PACK_KB, "c": GATE_KB - 2 * PACK_KB}) == []


def test_a_pack_over_its_limit_is_named_with_its_size(tmp_path: Path) -> None:
    (warning,) = _over(tmp_path, {"small": 10, "big": PACK_KB + 1})
    assert "'big'" in warning and "12,001 bytes" in warning and "12,000" in warning
    assert "small" not in warning


def test_the_packs_past_the_limit_of_the_gate_are_named(tmp_path: Path) -> None:
    (warning,) = _over(tmp_path, {"a": 11_000, "b": 11_000, "c": 11_000, "d": 500})
    assert "33,500 bytes" in warning and "30,000" in warning
    assert "past it: c, d" in warning


def test_the_python_skills_count_for_no_limit(tmp_path: Path) -> None:
    _python_skills(tmp_path, PACK_KB + 1)
    index = _packs(tmp_path, {"a": 11_000, "b": 11_000})
    files, missing = _standards.skill_files(("a", "b", *PY_SKILLS), index)
    assert missing == []
    assert sum(path.stat().st_size for path in files.values()) > GATE_KB
    assert files["py-style"].stat().st_size > PACK_KB
    assert _standards.over_limits(files) == []


def test_a_pack_without_its_file_stops_with_the_reason(tmp_path: Path) -> None:
    index = _packs(tmp_path, {"react": 10})
    (tmp_path / "packs" / "react" / "SKILL.md").unlink()
    with pytest.raises(_standards.ResolveError, match=r"'react'.*SKILL\.md"):
        _standards.skill_files(("react",), index)


def test_a_pack_that_leads_out_of_packs_is_refused(tmp_path: Path) -> None:
    """The same rule as its link in .claude/skills (never catalog/)."""
    index = _packs(tmp_path, {"react": 10})
    (tmp_path / "catalog").mkdir()
    (tmp_path / "packs" / "react").rename(tmp_path / "catalog" / "react")
    (tmp_path / "packs" / "react").symlink_to("../catalog/react")
    with pytest.raises(_standards.ResolveError, match="inside the toolkit's packs/"):
        _standards.skill_files(("react",), index)


def test_the_whole_packs_folder_cannot_lead_out_either(tmp_path: Path) -> None:
    _packs(tmp_path / "elsewhere", {"react": 10})
    toolkit = tmp_path / "toolkit"
    toolkit.mkdir()
    (toolkit / "packs").symlink_to(tmp_path / "elsewhere" / "packs")
    with pytest.raises(_standards.ResolveError, match="inside the toolkit's packs/"):
        _standards.skill_files(("react",), toolkit / "packs" / "index.toml")


# ── the command ──────────────────────────────────────────────────────────────


@pytest.fixture
def toolkit(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """With its own skills/: a link to the one of this repository would lead out of it."""
    toolkit = _toolkit(tmp_path_factory.mktemp("machine"), "now")
    (toolkit / "skills").unlink()
    _python_skills(toolkit)
    return toolkit


def _gate_cmd(toolkit: Path, plan: Plan, *args: str) -> tuple[int, str, str]:
    res = subprocess.run(
        ["python3", str(toolkit / "lib" / "_standards.py"), "gate", *args],
        cwd=plan.root,
        text=True,
        capture_output=True,
        check=False,
    )
    return res.returncode, res.stdout, res.stderr


def _paths(toolkit: Path, *names: str) -> list[str]:
    return [
        str(toolkit / ("skills" if name in PY_SKILLS else "packs") / name / "SKILL.md")
        for name in names
    ]


def test_each_lane_gets_the_paths_of_its_own_subtask(toolkit: Path, plan: Plan) -> None:
    _packs(toolkit, {"react": 10})
    plan.phase("01", "1.1").sub("1.1.1").issue(4).isub("ISS-4.1").sync().config(_choose("react"))
    _set_files(plan, "ISS-4.1", "src/Card.tsx")
    for item_id, names in (("1.1.1", PY_SKILLS), ("ISS-4.1", ("react",))):
        code, out, err = _gate_cmd(toolkit, plan, "code", item_id)
        assert (code, out.splitlines(), err) == (0, _paths(toolkit, *names), "")
        assert all(Path(line).is_file() for line in out.splitlines())


@pytest.mark.parametrize("state", ["missing", "elsewhere", "closed-folder", "closed-file"])
def test_a_toolkit_without_a_python_skill_warns_and_gives_the_rest(
    toolkit: Path, plan: Plan, state: str
) -> None:
    """No project chose it: its gates cannot stop for it."""
    if state.startswith("closed") and os.geteuid() == 0:
        pytest.skip("root reads everything")
    style = toolkit / "skills" / "py-style"
    plan.phase("01", "1.1").sub("1.1.1").sync()
    if state in ("missing", "elsewhere"):
        style.rename(toolkit / "moved")
    if state == "elsewhere":
        style.symlink_to(toolkit / "moved")
    closed = {"closed-folder": style, "closed-file": style / "SKILL.md"}.get(state)
    if closed:
        closed.chmod(0)
    code, out, err = _gate_cmd(toolkit, plan, "code", "1.1.1")
    if closed:
        closed.chmod(0o755)
    assert (code, out.splitlines()) == (0, _paths(toolkit, *PY_SKILLS[1:]))
    assert err.count("[WARN]") == 1 and "py-style" in err


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_a_closed_skills_folder_does_not_stop_a_gate_with_packs(toolkit: Path, plan: Plan) -> None:
    _packs(toolkit, {"react": 10})
    plan.phase("01", "1.1").sub("1.1.1").sync().config(_choose("react"))
    _set_files(plan, "1.1.1", "src/Card.tsx")
    (toolkit / "skills").chmod(0)
    code, out, err = _gate_cmd(toolkit, plan, "code", "1.1.1")
    (toolkit / "skills").chmod(0o755)
    assert (code, out.splitlines(), err) == (0, _paths(toolkit, "react"), "")


def test_over_a_limit_it_warns_and_prints_them_all(toolkit: Path, plan: Plan) -> None:
    sizes = {"a": 13_000, "b": 11_000, "c": 11_000}
    _packs(toolkit, sizes)
    plan.phase("01", "1.1").sub("1.1.1").sync().config(_choose(*sizes))
    _set_files(plan, "1.1.1", "src/Card.tsx")
    code, out, err = _gate_cmd(toolkit, plan, "plan", "1.1.1")
    assert (code, out.splitlines()) == (0, _paths(toolkit, *sizes))
    assert err.count("[WARN]") == 2 and "'a'" in err and "past it: c" in err


@pytest.mark.parametrize(
    ("toml", "text"), [(_choose("raect"), "raect"), ("[standards]\npack = []\n", "pack")]
)
def test_a_wrong_selection_prints_no_path(toolkit: Path, plan: Plan, toml: str, text: str) -> None:
    plan.phase("01", "1.1").sub("1.1.1").sync().config(toml)
    code, out, err = _gate_cmd(toolkit, plan, "code", "1.1.1")
    assert (code, out) == (1, "")
    assert "[FAIL]" in err and text in err


@pytest.mark.parametrize("args", [("code",), ("doc", "1.1.1"), ("task", "1.1"), ("plan", "1", "x")])
def test_only_the_plan_and_code_gates_have_standards(
    toolkit: Path, plan: Plan, args: tuple[str, ...]
) -> None:
    code, out, err = _gate_cmd(toolkit, plan, *args)
    assert (code, out) == (2, "")
    assert "gate <plan|code>" in err


# ── the prompt of the gates ──────────────────────────────────────────────────


def _linked(project: Project, toolkit: Path, files: list[str], toml: str = "") -> None:
    """The project over the toolkit with test packs and no base checks (they are not what these
    tests are about, and add their own paths to the prompt), in manual mode."""
    (toolkit / "codex").unlink()
    shutil.copytree(TOOLKIT / "codex", toolkit / "codex")
    (toolkit / "codex" / "checks" / "index.toml").write_text("")
    (project.root / "harness").unlink()
    (project.root / "harness").symlink_to(toolkit / "lib")
    project.write(f"docs/plan/phase-01-users/{LEAF_ID}-user-entity.md",
                  f"# {LEAF_ID} user entity\n- status: in_progress\n")  # fmt: skip
    project.set_leaf(files=files)
    write_control(project.root, '[codex]\nmode = "manual"\n' + toml)


def _run(
    project: Project, phase: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return project.run(
        "review_with_codex.sh",
        None,
        phase,
        LEAF_ID,
        env={"HARNESS_CHECK_CMD": "true", **(env or {})},
    )


def _after_the_check(prompt: str) -> str:
    """What the prompt says between the check's result and the output contract."""
    return prompt.split("AGENTS.md step 1 asks for.", 1)[1].split("\n\nRespect your role", 1)[0]


@pytest.mark.e2e
@pytest.mark.parametrize("phase", ["plan", "code"])
def test_the_prompt_lists_the_exact_paths(project: Project, toolkit: Path, phase: str) -> None:
    index = _packs(toolkit, {"react": 10, "late": 10, "other": 10})
    both = ENTRY.format(name="late", gates='["plan", "code"]')
    assert both in index.read_text()
    index.write_text(index.read_text().replace(both, ENTRY.format(name="late", gates='["code"]')))
    _linked(project, toolkit, ["src/a.tsx", "src/b.py"], _choose("react", "late"))
    res = _run(project, phase)
    assert res.returncode == 0, res.stdout + res.stderr
    step = _after_the_check(res.stdout)
    assert STANDARDS in step
    listed = [line[4:] for line in step.splitlines() if line.startswith("  - ")]
    packs = ("react", "late") if phase == "code" else ("react",)
    assert listed == _paths(toolkit, *packs, *PY_SKILLS)
    assert res.stdout.count("SKILL.md") == len(listed)


@pytest.mark.e2e
@pytest.mark.parametrize("phase", ["plan", "code"])
def test_without_standards_the_prompt_is_the_one_of_before(
    project: Project, toolkit: Path, phase: str
) -> None:
    _packs(toolkit, {"react": 10})
    _linked(project, toolkit, ["src/a.css"], _choose("react"))
    res = _run(project, phase)
    assert res.returncode == 0, res.stdout + res.stderr
    assert _after_the_check(res.stdout) == ""
    assert STANDARDS not in res.stdout


@pytest.mark.e2e
def test_over_a_limit_the_gate_warns_and_goes_on(project: Project, toolkit: Path) -> None:
    _packs(toolkit, {"big": PACK_KB + 1})
    _linked(project, toolkit, ["src/a.tsx"], _choose("big"))
    res = _run(project, "code")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "[WARN]" in res.stderr and "'big'" in res.stderr
    assert _paths(toolkit, "big")[0] in _after_the_check(res.stdout)


@pytest.mark.e2e
@pytest.mark.parametrize("phase", ["plan", "code"])
def test_an_unknown_pack_stops_the_gate_before_the_check(
    project: Project, toolkit: Path, phase: str
) -> None:
    _packs(toolkit, {"react": 10})
    _linked(project, toolkit, ["src/b.py"], _choose("raect"))
    ran = project.root.parent / "check-ran"
    res = _run(project, phase, {"HARNESS_CHECK_CMD": f"touch {ran}"})
    assert res.returncode == 1
    assert "[FAIL]" in res.stderr and "did you mean 'react'?" in res.stderr
    assert "codex exec" not in res.stdout and not ran.exists()


@pytest.mark.e2e
def test_codex_gets_the_same_paths_in_auto_mode(project: Project, toolkit: Path) -> None:
    _packs(toolkit, {"react": 10})
    _linked(project, toolkit, ["src/a.tsx"], _choose("react"))
    write_control(project.root, _choose("react"))  # auto: the default mode
    tools = project.root.parent / "bin"
    tools.mkdir()
    seen = project.root.parent / "prompt.txt"
    (tools / "codex").write_text(f"#!/bin/sh\ncat >'{seen}'\nexit 3\n")
    (tools / "codex").chmod(0o755)
    res = _run(project, "code", {"PATH": f"{tools}:{os.environ['PATH']}"})
    assert res.returncode == 3, res.stdout + res.stderr
    assert f"  - {_paths(toolkit, 'react')[0]}" in _after_the_check(seen.read_text())
