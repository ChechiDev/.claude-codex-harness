"""The gates run project-sync (delivery 3), end to end on an installed project.

A throwaway Python project with `[project]` in harness.toml runs the real cycle
(stack -> roadmap -> phase -> plan -> code -> close -> PR -> task-close) with fakes on
PATH: codex (tests/i0_cycle.py) and a gh that is both the PR side and an in-memory
GitHub Project (the fake of test_project_sync). Nothing reaches the network.

- gh works: every approved planning gate, the code gate and the task-close mirror the
  plan; the map files (progress/project_items/) stay local: the directory ignores
  itself, the close commits none of them, the tree ends clean and the PR opens.
- a second clone (another person, an older view of the task) syncs with
  `make project-sync`: the first clone's task never moves back.
- gh fails or hangs: every gate keeps its verdict and exit code 0 and warns with
  `make project-sync`; nothing of the map reaches the close commit.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from conftest import TOOLKIT, human_env
from i0_cycle import FAKE_CODEX, PHASE_MD, PLAN_MD, SID, TASK, fake_tools, gate, git, spec
from i0_cycle import stack_step as run_stack
from i0_projects import Installed, install_project

pytestmark = pytest.mark.e2e  # real install.sh / make check (#68)

SPEC = f"docs/plan/phase-01-greetings/{SID}-greet.md"
ORACLE = f"tests/acceptance/test_{SID}.py"
ORACLE_BODY = (
    '"""Acceptance test of 1.1.1."""\n\nfrom demo.greet import greet\n\n\n'
    'def test_ac1_greets() -> None:\n    """AC1: greets by name."""\n'
    '    assert greet("Ana") == "Hello, Ana!"\n'
)
CODE = (
    '"""Greeting."""\n\n\ndef greet(name: str) -> str:\n'
    '    """Return a greeting for name."""\n    return f"Hello, {name}!"\n'
)
MAP = "progress/project_items"

# The fake codex of I0, plus the task-close gate (an approval carries its matrix).
MATRIX = (
    "\\n## Traceability\\n\\n| Point | Test | Status |\\n|---|---|---|\\n"
    "| goal: a greet function | tests/acceptance/test_1.1.1.py::test_ac1_greets | met |\\n"
)
CODEX = FAKE_CODEX.replace(
    "  code)",
    '  task-close) verdict "progress/task_close_$id.md" TASK_CLOSE_APPROVED\n'
    f"              printf '{MATRIX}' >> \"progress/task_close_$id.md\" ;;\n  code)",
)
WARN = re.compile(r"\[WARN\]\s+project-sync: .*make project-sync")

# gh: the PR verbs as I0's fake (no PR yet, create succeeds), the Project verbs on
# the in-memory GitHub of test_project_sync with its state in a JSON file. The mode
# file next to the state says how the Project side behaves: ok | fail | hang.
GH = """#!{python}
import json, sys, time
sys.path.insert(0, {tests!r})
sys.path.insert(0, {lib!r})
from pathlib import Path
from test_project_sync import FakeGitHub
state, mode_file = Path({state!r}), Path({state!r} + ".mode")
args = sys.argv[1:]
with open({log!r}, "a") as log:
    log.write(" ".join(args) + "\\n")
if args[:2] == ["pr", "view"]:
    sys.exit(1)
if args[:2] == ["pr", "create"]:
    sys.exit(0)
mode = mode_file.read_text().strip() if mode_file.exists() else "ok"
if mode == "fail":
    sys.stderr.write("HTTP 502: server error\\n")
    sys.exit(1)
if mode == "hang":
    time.sleep(30)
gh = FakeGitHub()
if state.exists():
    data = json.loads(state.read_text())
    gh.fields, gh.items, gh.seq = data["fields"], data["items"], data["seq"]
res = gh(sys.argv, 30.0)
state.write_text(json.dumps({{"fields": gh.fields, "items": gh.items, "seq": gh.seq}}))
sys.stdout.write(res.stdout)
sys.stderr.write(res.stderr)
sys.exit(res.returncode)
"""


class Cycle:
    """One installed project, its fakes and the gates' outputs."""

    def __init__(self, tmp: Path, project_toml: str) -> None:
        self.tmp = tmp
        self.project: Installed = install_project(tmp, "python")
        self.env = fake_tools(self.project, tmp, ORACLE, ORACLE_BODY, SPEC)
        bin_dir = Path(self.env["PATH"].split(":", 1)[0])
        (bin_dir / "codex").write_text(CODEX)
        self.state = tmp / "project_state.json"
        (bin_dir / "gh").write_text(
            GH.format(
                python=sys.executable,
                tests=str(TOOLKIT / "tests"),
                lib=str(TOOLKIT / "lib"),
                state=str(self.state),
                log=self.env["I0_GH_LOG"],
            )
        )
        (bin_dir / "gh").chmod(0o755)
        toml = self.project.root / "harness.toml"
        before = toml.read_text() if toml.exists() else ""
        toml.write_text(before + project_toml)
        git(self.project, "add", "harness.toml")
        git(self.project, "commit", "-qm", "config: mirror the plan")
        git(self.project, "push", "-q", "origin", "main")
        self.outputs: dict[str, str] = {}

    def mode(self, value: str) -> None:
        Path(str(self.state) + ".mode").write_text(value)

    def gate(self, *args: str) -> str:
        res = gate(self.project, self.env, *args)
        out = res.stdout + res.stderr
        assert res.returncode == 0, f"{' '.join(args)} failed (rc={res.returncode}):\n{out}"
        self.outputs[" ".join(args)] = out
        return out

    def write(self, rel: str, text: str) -> None:
        path = self.project.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def plan(self, status: str) -> None:
        self.write("docs/plan/PLAN.md", PLAN_MD)
        self.write("docs/plan/phase-01-greetings.md", PHASE_MD)
        self.write(SPEC, spec(["src/demo/greet.py"], ORACLE, status))
        res = self.project.make("plan")
        assert res.returncode == 0, res.stdout + res.stderr

    def items(self) -> dict[str, Any]:
        if not self.state.exists():
            return {}
        data: dict[str, Any] = json.loads(self.state.read_text())["items"]
        return data

    def by_plan_id(self) -> dict[str, dict[str, Any]]:
        return {str(i["values"].get("Plan ID")): i for i in self.items().values()}

    def committed(self) -> list[str]:
        return git(self.project, "show", "--name-only", "--format=", "HEAD").split()

    def gh_log(self) -> list[str]:
        return Path(self.env["I0_GH_LOG"]).read_text().splitlines()

    def run_until_close(self) -> None:
        run_stack(self.project, self.env)
        self.plan("pending")
        branch = self.project.run("python3", "harness/_harness.py", "branch", TASK)
        git(self.project, "switch", "-qc", branch.stdout.strip())
        self.gate("roadmap")
        self.gate("phase", "01")
        self.plan("in_progress")
        self.gate("plan", SID)
        self.write("src/demo/greet.py", CODE)
        self.gate("code", SID)


PROJECT = '\n[project]\nowner = "acme"\nnumber = 7\n'


def test_gates_mirror_the_plan_and_the_map_stays_local(tmp_path: Path) -> None:
    cycle = Cycle(tmp_path, PROJECT)
    cycle.run_until_close()
    for name in ("roadmap", "phase 01", f"plan {SID}", f"code {SID}"):
        assert "project-sync:" in cycle.outputs[name], cycle.outputs[name]
        assert not WARN.search(cycle.outputs[name]), cycle.outputs[name]
    items = cycle.by_plan_id()
    assert set(items) == {"01", "1.1", SID}  # the subtask is a row of its own
    assert items["1.1"]["values"]["Gate"] == f"code {SID}: APPROVED"
    assert items[SID]["values"]["Gate"] == f"code {SID}: APPROVED"
    assert items[SID]["values"]["Level"] == "Subtask"
    mapped = sorted(p.name for p in (cycle.project.root / MAP).glob("*.json"))
    assert len(mapped) == 3
    assert (cycle.project.root / MAP / ".gitignore").read_text() == "*\n"

    # the close is mirrored too: the card is up to date without waiting for a gate
    assert items[SID]["values"]["Status"] == "In progress"
    cycle.gate("doc", SID)
    assert "project-sync:" in cycle.outputs[f"doc {SID}"], cycle.outputs[f"doc {SID}"]
    closed = cycle.by_plan_id()
    assert closed[SID]["values"]["Status"] == "Done"
    assert closed["1.1"]["values"]["Subtasks"] == "1/1"
    assert not [f for f in cycle.committed() if f.startswith(MAP)]  # local, never committed
    assert git(cycle.project, "status", "--porcelain", "--untracked-files=all") == ""
    assert sorted(p.name for p in (cycle.project.root / MAP).glob("*.json")) == mapped
    assert any(ln.startswith("pr create") for ln in cycle.gh_log())

    # task-close: mirrored again (In review -> its gate); its writes wait for the next
    # close, like the task-close verdict itself.
    calls = len(cycle.gh_log())
    cycle.gate("task-close", TASK)
    assert "project-sync:" in cycle.outputs[f"task-close {TASK}"]
    assert any(ln.startswith("api graphql") for ln in cycle.gh_log()[calls:])
    check = cycle.project.make("check")
    assert check.returncode == 0, check.stdout + check.stderr


def test_a_failing_or_hanging_github_never_changes_a_gate(tmp_path: Path) -> None:
    cycle = Cycle(tmp_path, PROJECT + "timeout = 2\n")
    cycle.mode("fail")
    run_stack(cycle.project, cycle.env)
    cycle.plan("pending")
    branch = cycle.project.run("python3", "harness/_harness.py", "branch", TASK)
    git(cycle.project, "switch", "-qc", branch.stdout.strip())
    cycle.gate("roadmap")
    cycle.gate("phase", "01")
    cycle.plan("in_progress")
    cycle.gate("plan", SID)
    cycle.write("src/demo/greet.py", CODE)
    cycle.mode("hang")
    started = time.monotonic()
    cycle.gate("code", SID)
    assert time.monotonic() - started < 120  # one gh call bounded by [project] timeout
    for name in ("roadmap", "phase 01", f"plan {SID}", f"code {SID}"):
        out = cycle.outputs[name]
        assert WARN.search(out), out
        assert "[FAIL]" not in out
    assert "timed out" in cycle.outputs[f"code {SID}"]
    assert (cycle.project.root / f"progress/review_history/{SID}.md").is_file()
    assert not (cycle.project.root / MAP).exists()

    cycle.mode("fail")
    cycle.gate("doc", SID)
    assert WARN.search(cycle.outputs[f"doc {SID}"])  # a WARN: the close stands
    assert not [f for f in cycle.committed() if f.startswith(MAP)]
    assert git(cycle.project, "status", "--porcelain") == ""
    assert any(ln.startswith("pr create") for ln in cycle.gh_log())


def test_rejections_of_planning_gates_do_not_sync(tmp_path: Path) -> None:
    """Only an approved plan is mirrored; the code gate's every verdict is."""
    cycle = Cycle(tmp_path, PROJECT)
    run_stack(cycle.project, cycle.env)
    cycle.plan("pending")
    branch = cycle.project.run("python3", "harness/_harness.py", "branch", TASK)
    git(cycle.project, "switch", "-qc", branch.stdout.strip())
    cycle.env["I0_PHASE_VERDICT"] = "CHANGES_REQUESTED"
    codex = Path(cycle.env["PATH"].split(":", 1)[0]) / "codex"
    codex.write_text(
        CODEX.replace(
            'verdict "progress/phase_review_$id.md" PHASE_APPROVED',
            'verdict "progress/phase_review_$id.md" "${I0_PHASE_VERDICT:-PHASE_APPROVED}"',
        )
    )
    cycle.gate("roadmap")
    calls = len(cycle.gh_log())
    cycle.gate("phase", "01")
    assert "project-sync" not in cycle.outputs["phase 01"]
    assert len(cycle.gh_log()) == calls
    cycle.env.pop("I0_PHASE_VERDICT")
    cycle.gate("phase", "01")
    assert "project-sync:" in cycle.outputs["phase 01"]
    cycle.plan("in_progress")
    cycle.gate("plan", SID)
    cycle.write("src/demo/greet.py", CODE)
    cycle.env["I0_CODE_VERDICT"] = "CHANGES_REQUESTED"
    cycle.gate("code", SID)
    assert "project-sync:" in cycle.outputs[f"code {SID}"]
    assert cycle.by_plan_id()["1.1"]["values"]["Gate"] == f"code {SID}: CHANGES_REQUESTED"


def test_a_second_clone_never_moves_the_first_ones_task_back(tmp_path: Path) -> None:
    cycle = Cycle(tmp_path, PROJECT)
    cycle.run_until_close()
    cycle.gate("doc", SID)
    a = cycle.project
    branch = git(a, "branch", "--show-current").strip()
    git(a, "push", "-q", "origin", branch)
    before = cycle.by_plan_id()["1.1"]["values"]
    before_sub = cycle.by_plan_id()[SID]["values"]
    # the close was mirrored: its only subtask done, its PR open
    assert before["Status"] == "In review" and before["Gate"] == f"code {SID}: APPROVED"
    assert before_sub["Status"] == "Done"

    # B: another clone, its own branch, an older view of task 1.1 (nothing done yet)
    clone = tmp_path / "B"
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], env=cycle.env, check=True)
    b = Installed(a.kind, clone / a.root.relative_to(a.repo), clone, cycle.env)
    git(b, "checkout", "-q", "-b", "feat/other-work", f"origin/{branch}")
    res = subprocess.run(  # once per clone, and the human's: links are per machine
        ["make", "harness-link", f"HARNESS_HOME={TOOLKIT}"],
        cwd=b.root,
        env=human_env(cycle.env),
        text=True,
        capture_output=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    spec_file = b.root / SPEC
    spec_file.write_text(re.sub(r"- status: \S+", "- status: pending", spec_file.read_text()))
    res = b.make("plan")
    assert res.returncode == 0, res.stdout + res.stderr
    res = b.run("make", "-s", "--no-print-directory", "project-sync")
    assert res.returncode == 0, res.stdout + res.stderr
    assert cycle.by_plan_id()["1.1"]["values"] == before  # A's task: not B's to move back
    assert cycle.by_plan_id()[SID]["values"] == before_sub  # nor its subtask's row
    assert len(list((b.root / MAP).glob("*.json"))) == 3  # B's own memory, no duplicate card
    assert set(cycle.by_plan_id()) == {"01", "1.1", SID}
    assert git(b, "status", "--porcelain", "--untracked-files=all", "--", MAP) == ""
