"""Delivery 4, phase B: the gate prompt names the mode's file and asks for no plan index.

The manual mode prints the codex command and the prompt (see test_review_risk_44.py).
"""

import re
import subprocess
from pathlib import Path

import pytest
from conftest import TOOLKIT, Plan, Project, write_control
from i0_projects import install_project

SCRIPT = TOOLKIT / "lib" / "review_with_codex.sh"
LEAF_ID = "1.1.1"
HISTORY = ("feature_list.json", "progress/history.md", "progress/review_history/")


def _routed_modes() -> list[str]:
    """Every gate mode the script routes to a Codex role."""
    modes: list[str] = []
    for line in SCRIPT.read_text().splitlines():
        m = re.match(r"\s*([\w|-]+)\)\s.*ROLE=\"\$CODEX_DIR/(reviewer|codex-planner)\.md\"", line)
        if m:
            modes += m.group(1).split("|")
    return modes


def _mode_file(mode: str) -> str:
    return "close-mode.md" if mode in ("task-close", "phase-close") else f"{mode}-mode.md"


def test_every_routed_mode_has_its_file() -> None:
    modes = _routed_modes()
    assert set(modes) == {"roadmap", "stack", "releases", "phase", "task", "task-close",
                          "phase-close", "plan", "code", "issue", "issue-draft"}  # fmt: skip
    for mode in modes:
        assert (TOOLKIT / "codex" / _mode_file(mode)).is_file(), mode


def test_the_default_context_no_longer_asks_for_the_plan_index() -> None:
    text = SCRIPT.read_text()
    contexts = re.findall(r'CONTEXT="(.*?)"', text, re.S)
    assert contexts
    for context in contexts:
        assert "feature_list.json" not in context, context


def _gate(project: Project, phase: str) -> subprocess.CompletedProcess[str]:
    project.write(f"docs/plan/phase-01-users/{LEAF_ID}-user-entity.md",
                  f"# {LEAF_ID} user entity\n- status: in_progress\n")  # fmt: skip
    write_control(project.root, '[codex]\nmode = "manual"\n')
    return project.run(
        "review_with_codex.sh", None, phase, LEAF_ID, env={"HARNESS_CHECK_CMD": "true"}
    )


def _prompt(out: str) -> str:
    return out.split("--- prompt ---", 1)[1]


@pytest.mark.e2e
@pytest.mark.parametrize("phase", ["plan", "code"])
def test_the_prompt_names_the_mode_file(project: Project, phase: str) -> None:
    res = _gate(project, phase)
    assert res.returncode == 0, res.stdout + res.stderr
    prompt = _prompt(res.stdout)
    assert f"{project.root}/.claude/codex/{phase}-mode.md" in prompt
    others = {_mode_file(m) for m in _routed_modes()} - {f"{phase}-mode.md"}
    for other in others:
        assert other not in prompt, other


@pytest.mark.e2e
@pytest.mark.parametrize("phase", ["plan", "code"])
def test_the_prompt_asks_for_no_plan_index_nor_history(project: Project, phase: str) -> None:
    res = _gate(project, phase)
    assert res.returncode == 0, res.stdout + res.stderr
    prompt = _prompt(res.stdout)
    context = prompt.split("Context you must read:", 1)[1].split("\n\n", 1)[0]
    for name in HISTORY:
        assert name not in context, name
    rule = next(line for line in prompt.splitlines() if line.startswith("Do not read"))
    rule += prompt.split(rule, 1)[1].split("\n\n", 1)[0]
    for name in (*HISTORY, "harness/WORKFLOW.md"):
        assert name in rule, name


@pytest.mark.e2e
def test_an_install_reaches_every_mode_file(tmp_path: Path) -> None:
    """install.sh links the whole codex/ directory: the split files need no migration."""
    installed = install_project(tmp_path, "python")
    codex = installed.root / ".claude" / "codex"
    for src in sorted((TOOLKIT / "codex").glob("*.md")):
        assert (codex / src.name).read_bytes() == src.read_bytes(), src.name


def test_the_configuration_guide_describes_the_split() -> None:
    text = " ".join((TOOLKIT / "docs" / "configuration.md").read_text().split())
    for needle in ("`codex/<mode>-mode.md`", "`spec-checks.md`", "`regate-rules.md`",
                   "`feature_list.json`", "What not to read"):  # fmt: skip
        assert needle in text, needle
    assert "modes are defined in `codex-planner.md` itself" not in text


def test_the_close_diff_leaves_out_the_plan_index_and_the_history(tmp_path: Path) -> None:
    """task-close / phase-close: the git show the prompt hands Codex skips both files."""
    line = next(ln for ln in SCRIPT.read_text().splitlines() if 'SHOW="git show' in ln)
    pathspec = line.split(" -- ", 1)[1].rstrip('"')
    assert ":(exclude)feature_list.json" in pathspec
    assert ":(exclude)progress/history.md" in pathspec
    assert ":(exclude)progress/review_history" in pathspec
    repo = tmp_path / "repo"
    (repo / "progress" / "review_history").mkdir(parents=True)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    archived = ("feature_list.json", "progress/history.md", "progress/review_history/1.1.1.md")
    for rel in (*archived, "src.py"):
        (repo / rel).write_text("x\n")
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "close"], check=True)
    cmd = f"git show --stat --patch HEAD -- {pathspec}"
    out = subprocess.run(
        cmd, shell=True, cwd=repo, text=True, capture_output=True, check=True
    ).stdout
    assert "src.py" in out
    for rel in archived:
        assert rel not in out, rel


@pytest.mark.e2e
def test_the_task_close_prompt_names_the_close_mode_file(plan: Plan, tmp_path: Path) -> None:
    import test_task_flow_62 as flow  # its task-close fixture: one finished task 1.1

    flow._gate_project(plan, tmp_path.parent / f"{tmp_path.name}-runs.txt")
    res = flow._gate(plan, "task-close", "1.1")
    assert res.returncode == 0, flow._out(res)
    prompt = _prompt(res.stdout)
    assert "/.claude/codex/close-mode.md" in prompt
    assert ":(exclude)progress/review_history" in prompt


def test_a_missing_mode_file_stops_the_gate() -> None:
    text = SCRIPT.read_text()
    assert 'echo "mode prompt not found: $MODE_FILE" >&2; exit 1' in text
