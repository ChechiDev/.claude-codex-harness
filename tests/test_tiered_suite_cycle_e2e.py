"""The way out of a red task-close in a tiered suite, on an installed throwaway project.

Task 1.1 is closed: greet(). Subtask 1.2.1 adds hi() and breaks greet(), which only the
tests of task 1.1 see: its steps are green and it closes. The full suite of the PR and of
the task-close is red. Only then does the task gate of 1.2 run the tests of its task
alone, so the subtask that repairs it can be approved, built and closed, and the
task-close, whole again, is green. The same way out serves a break that only an e2e test
sees: `make test` leaves it out, so the PR opens and the task-close, which runs it, is red.
Codex and gh are the fakes of i0_cycle; in the task gate and the task-close this Codex never
approves over a red check.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import TOOLKIT, write_control
from i0_cycle import FAKE_CODEX, fake_tools, gate, git, stack_step
from i0_projects import Installed, install_project

pytestmark = pytest.mark.e2e

PHASE = "docs/plan/phase-01-greetings.md"
PHASE_MD = (
    "# Phase 01 — Greetings\n- goal: say hello.\n\n"
    "## 1.1 Greeting\n- layer: domain\n- goal: a greet function.\n\n"
    "## 1.2 Informal greeting\n- layer: domain\n- goal: greet with Hi.\n"
)
CODE = "src/demo/greet.py"
RECORD = ".git/harness-gate-runs/task-close-red_1.2"
WHAT_PARTIAL_IS = "This check is partial by design"

MATRIX = (
    "\\n## Traceability\\n\\n| Point | Test | Status |\\n|---|---|---|\\n"
    "| goal | tests/acceptance/test_1.2.1.py::test_ac1_works | met |\\n"
)
# It approves on a green run (the first or the counterfactual one). A red task-close names
# each failed test, and the task gate wants every one of them named by an open spec.
GATES = r"""green() { printf '%s\n' "$prompt" | grep -q '^exit code 0, full output in'; }
failed() {
  log="$(printf '%s\n' "$prompt" | grep '^exit code' | head -1 | sed 's/.* in \(.*\)\.$/\1/')"
  grep -oE '^FAILED [^: ]+' "$log" | cut -d' ' -f2 | sort -u
}
covered() {
  for t in $(sed -n 's/^| broken: \([^ ]*\) .*/\1/p' progress/task_close_"$id".md 2>/dev/null); do
    grep -lF "$t" $(grep -l '^- status: pending' docs/plan/phase-01-greetings/"$id".*.md) \
      >/dev/null || return 1
  done
}
case "$phase" in
  task)
    out="progress/task_review_$id.md"
    if green && covered; then verdict "$out" TASK_APPROVED
    else verdict "$out" CHANGES_REQUESTED; fi ;;
  task-close)
    out="progress/task_close_$id.md"
    if green || [ -n "${I0_BLIND:-}" ]; then
      verdict "$out" TASK_CLOSE_APPROVED; printf 'MATRIX' >> "$out"
    else
      verdict "$out" CHANGES_REQUESTED
      failed | sed 's/.*/| broken: & | & | gap |/' >> "$out"
    fi ;;
""".replace("MATRIX", MATRIX)
CAREFUL_CODEX = FAKE_CODEX.replace('case "$phase" in\n', GATES, 1)
REFERENCE = (
    "---\nid: 1.1.1\ndate: 2026-12-27\nalias: greet\ntags: [t]\n---\n"
    "<!-- section: concept -->\n<!-- section: planning -->\n<!-- section: execution -->\n"
    "<!-- section: problems -->\n<!-- section: files -->\n"
)


def _spec_path(sid: str) -> str:
    return f"docs/plan/phase-01-greetings/{sid}-greet.md"


def _oracle(sid: str, name: str, expected: str) -> str:
    return (
        f'"""Acceptance test of {sid}."""\n\nfrom demo.greet import {name}\n\n\n'
        'def test_ac1_works() -> None:\n    """AC1: works."""\n'
        f'    assert {name}("Ana") == "{expected}"\n'
    )


def _code(greeting: str, *, informal: bool = True) -> str:
    text = (
        '"""Greeting."""\n\n\ndef greet(name: str) -> str:\n'
        f'    """Return a greeting for name."""\n    return f"{greeting}"\n'
    )
    if informal:
        text += (
            "\n\ndef hi(name: str) -> str:\n"
            '    """Return an informal greeting for name."""\n    return f"Hi, {name}!"\n'
        )
    return text


GOOD, BROKEN = "Hello, {name}!", "Hello {name}"
# Green for every test but the e2e one, which greets nobody.
BROKEN_FLOW = "Hello, {name or 'you'}!"
FLOW = "tests/e2e/test_flow.py"
FLOW_TEST = (
    '"""The whole flow."""\n\nimport pytest\n\nfrom demo.greet import greet\n\n\n'
    "@pytest.mark.e2e\ndef test_nobody() -> None:\n"
    '    """Nobody is greeted."""\n    assert greet("") == "Hello, !"\n'
)
WHAT_LEFT_OUT_IS = "the tests that `make test` leaves out"


def _stop_command() -> str:
    for line in (TOOLKIT / "agents/implementer.md").read_text().splitlines():
        if line.strip().startswith("command: '"):
            return line.strip()[len("command: '") : -1].replace("''", "'")
    raise AssertionError("no Stop hook command")


@dataclass
class Cycle:
    project: Installed
    env: dict[str, str]

    def write(self, rel: str, text: str) -> None:
        path = self.project.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def ok(self, res: subprocess.CompletedProcess[str], what: str) -> str:
        out = res.stdout + res.stderr
        assert res.returncode == 0, f"{what} failed (rc={res.returncode}):\n{out}"
        return out

    def verdict(self, name: str, token: str, extra: str = "") -> None:
        self.write(f"progress/{name}", f"# Review\n\n**Verdict:** {token}\n{extra}")

    def token(self, name: str) -> str:
        return (
            (self.project.root / "progress" / name).read_text().split("**Verdict:** ")[1].split()[0]
        )

    def seal(self, *what: str) -> None:
        self.ok(self.project.run("python3", "harness/_guard.py", "seal", *what), f"seal {what}")

    def spec(self, sid: str, status: str, why: str = "") -> None:
        self.write(
            _spec_path(sid),
            f"# {sid} Greet\n- status: {status}\n- layer: domain\n- depends: none\n"
            f"- files:\n  - {CODE}\n- acceptance:\n"
            f"  - AC1 | works | tests/acceptance/test_{sid}.py::test_ac1_works\n"
            f"\n## Description\n{why}\n",
        )
        self.ok(self.project.make("plan"), f"make plan ({sid} {status})")

    def gate(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        return gate(self.project, {**self.env, **env}, *args)

    def prompt(self, phase: str) -> str:
        return Path(f"{self.env['I0_LOG']}.prompt.{phase}").read_text()

    def recorded(self) -> str:
        return (self.project.root / RECORD).read_text().strip()

    def head(self) -> str:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=self.project.root, text=True, capture_output=True,
            check=True,
        ).stdout.strip()  # fmt: skip

    def stop(self, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["sh", "-c", _stop_command()], input='{"stop_hook_active": false}', text=True,
            cwd=self.project.root, env={**self.env, **env}, capture_output=True, check=False,
            timeout=600,
        )  # fmt: skip

    def subtask(self, sid: str, oracle: str, code: str, why: str = "") -> str:
        """The whole cycle of a subtask whose task is approved; the output of its close."""
        self.spec(sid, "in_progress", why)
        env = {
            "I0_ACCEPTANCE": f"tests/acceptance/test_{sid}.py",
            "I0_ACCEPTANCE_BODY": oracle,
            "I0_SPEC": _spec_path(sid),
        }
        self.ok(self.gate("plan", sid, **env), f"plan gate {sid}")
        # The first one of a task has no test to choose yet: the full suite.
        assert (WHAT_PARTIAL_IS in self.prompt("plan")) == (sid != "1.2.1")
        self.write(CODE, code)
        self.ok(self.stop(**env), f"stop hook {sid}")
        out = self.ok(self.gate("code", sid, **env), f"code gate {sid}")
        assert "reused the green record: this partial check" in out
        assert WHAT_PARTIAL_IS in self.prompt("code")
        out = self.ok(self.gate("doc", sid, **env), f"close {sid}")
        assert WHAT_PARTIAL_IS in self.prompt("doc")
        assert git(self.project, "log", "-1", "--format=%s").endswith(f"[{sid}]")
        return out


def _task_11_closed(cycle: Cycle) -> None:
    cycle.write("docs/plan/PLAN.md", "# Project plan\n\n## Vision\nA tiny greeting library.\n")
    cycle.write(PHASE, PHASE_MD)
    cycle.ok(cycle.project.make("plan"), "make plan")
    cycle.verdict("roadmap_review.md", "ROADMAP_APPROVED")
    cycle.seal("roadmap")
    cycle.verdict("phase_review_01.md", "PHASE_APPROVED")
    cycle.seal("phase", "01")
    cycle.spec("1.1.1", "done")
    cycle.verdict("task_review_1.1.md", "TASK_APPROVED")
    cycle.seal("task", "1.1")
    cycle.write("tests/acceptance/test_1.1.1.py", _oracle("1.1.1", "greet", "Hello, Ana!"))
    cycle.write(CODE, _code(GOOD, informal=False))
    cycle.verdict("plan_review_1.1.1.md", "PLAN_APPROVED")
    cycle.verdict("review_1.1.1.md", "APPROVED")
    cycle.write("docs/reference/1.1.1-greet.md", REFERENCE)
    cycle.seal("1.1.1")
    cycle.verdict("task_close_1.1.md", "TASK_CLOSE_APPROVED", MATRIX.replace("\\n", "\n"))


def _started(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, flow: bool = False) -> Cycle:
    """Task 1.1 closed (with an e2e test: flow) and the breakdown of 1.2 approved."""
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    project = install_project(tmp_path, "python")
    env = fake_tools(project, tmp_path, "", "", "")
    env["I0_PR_OWNER"] = "1.2"
    (tmp_path / "fakebin/codex").write_text(CAREFUL_CODEX)
    gh = tmp_path / "fakebin/gh"
    gh.write_text(
        gh.read_text().replace(
            'if [ "$1 $2" = "pr view" ]',
            'if [ "$1 $2" = "pr list" ]; then echo "[]"; exit 0; fi\nif [ "$1 $2" = "pr view" ]',
            1,
        )
    )
    cycle = Cycle(project, env)
    stack_step(project, env)
    _task_11_closed(cycle)
    if flow:
        cycle.write(FLOW, FLOW_TEST)
    git(project, "add", "-A")
    git(project, "commit", "-qm", "task 1.1 done")
    git(project, "push", "-q", "origin", "main")
    branch = project.run("python3", "harness/_harness.py", "branch", "1.2").stdout.strip()
    git(project, "switch", "-qc", branch)
    cycle.spec("1.2.1", "pending")
    cycle.ok(cycle.gate("task", "1.2"), "task gate 1.2")
    assert WHAT_PARTIAL_IS not in cycle.prompt("task")  # a kickoff: the full suite
    return cycle


@pytest.fixture
def cycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cycle:
    """Task 1.2 with its first subtask closed and greet(), of task 1.1, broken."""
    cycle = _started(tmp_path, monkeypatch)
    out = cycle.subtask("1.2.1", _oracle("1.2.1", "hi", "Hi, Ana!"), _code(BROKEN))
    assert "is red after the close commit" in out and "task-close 1.2" in out
    assert not (tmp_path / "gh.log.body").exists()
    assert "task-close 1.2" in cycle.ok(cycle.project.make("status"), "make status")
    return cycle


def test_a_red_task_close_has_a_way_out(cycle: Cycle, tmp_path: Path) -> None:
    cycle.ok(cycle.gate("task-close", "1.2"), "task-close 1.2 (red)")
    assert cycle.token("task_close_1.2.md") == "CHANGES_REQUESTED"
    assert WHAT_PARTIAL_IS not in cycle.prompt("task-close")
    assert cycle.recorded() == cycle.head()
    broken = "tests/acceptance/test_1.1.1.py"
    assert (
        f"| broken: {broken} |" in (cycle.project.root / "progress/task_close_1.2.md").read_text()
    )

    cycle.spec("1.2.2", "pending", "Something else.")
    cycle.ok(cycle.gate("task", "1.2"), "task gate 1.2 (no repair)")
    assert cycle.token("task_review_1.2.md") == "CHANGES_REQUESTED"
    why = f"Repairs {broken}."
    cycle.spec("1.2.2", "pending", why)
    cycle.ok(cycle.gate("task", "1.2"), "task gate 1.2 (the repair)")
    assert cycle.token("task_review_1.2.md") == "TASK_APPROVED"
    assert WHAT_PARTIAL_IS in cycle.prompt("task")
    assert "task-close of 1.2 was red" in cycle.prompt("task")

    out = cycle.subtask("1.2.2", _oracle("1.2.2", "greet", "Hello, Ana!"), _code(GOOD), why)
    assert "PR opened for task 1.2" in out  # the full suite, green again
    assert (tmp_path / "gh.log.body").exists()
    cycle.ok(cycle.gate("task-close", "1.2"), "task-close 1.2 (green)")
    assert cycle.token("task_close_1.2.md") == "TASK_CLOSE_APPROVED"
    assert WHAT_PARTIAL_IS not in cycle.prompt("task-close")
    assert cycle.recorded() == "green"


def test_without_a_red_task_close_the_task_gate_is_full(cycle: Cycle) -> None:
    cycle.spec("1.2.2", "pending")
    cycle.ok(cycle.gate("task", "1.2"), "task gate 1.2")
    assert WHAT_PARTIAL_IS not in cycle.prompt("task")
    assert cycle.token("task_review_1.2.md") == "CHANGES_REQUESTED"


def test_a_break_only_an_e2e_test_sees_has_the_same_way_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cycle = _started(tmp_path, monkeypatch, flow=True)
    out = cycle.subtask("1.2.1", _oracle("1.2.1", "hi", "Hi, Ana!"), _code(BROKEN_FLOW))
    assert "PR opened for task 1.2" in out  # as before: `make test` does not run it

    # In manual mode the human runs the reviewer and accepts its verdict.
    write_control(cycle.project.root)
    manual = cycle.ok(cycle.gate("task-close", "1.2"), "task-close 1.2 (manual)")
    assert "do not write the receipt of an approval" in manual
    (cycle.project.root / "harness.toml").unlink()

    # A reviewer that approves over a red e2e test is not believed: nothing later runs it.
    blind = cycle.gate("task-close", "1.2", I0_BLIND="1")
    assert blind.returncode != 0 and "approval is refused" in blind.stdout + blind.stderr
    assert not (cycle.project.root / "progress/task_close_1.2.md").exists()
    assert "task-close 1.2" in cycle.ok(cycle.project.make("status"), "make status")

    cycle.ok(cycle.gate("task-close", "1.2"), "task-close 1.2 (red)")
    assert cycle.token("task_close_1.2.md") == "CHANGES_REQUESTED"
    assert WHAT_LEFT_OUT_IS in cycle.prompt("task-close")
    verdict = (cycle.project.root / "progress/task_close_1.2.md").read_text()
    assert f"| broken: {FLOW} |" in verdict
    assert cycle.recorded() == cycle.head()
    assert "fix the gaps of task 1.2" in cycle.ok(cycle.project.make("status"), "make status")

    why = f"Repairs {FLOW}."
    cycle.spec("1.2.2", "pending", why)
    cycle.ok(cycle.gate("task", "1.2"), "task gate 1.2 (the repair)")
    assert cycle.token("task_review_1.2.md") == "TASK_APPROVED"
    assert WHAT_PARTIAL_IS in cycle.prompt("task")
    oracle = _oracle("1.2.2", "greet", "Hello, !").replace('greet("Ana")', 'greet("")')
    cycle.subtask("1.2.2", oracle, _code(GOOD), why)
    for phase in ("task", "plan", "code", "doc"):
        assert WHAT_LEFT_OUT_IS not in cycle.prompt(phase)

    cycle.ok(cycle.gate("task-close", "1.2"), "task-close 1.2 (green)")
    assert cycle.token("task_close_1.2.md") == "TASK_CLOSE_APPROVED"
    assert WHAT_LEFT_OUT_IS in cycle.prompt("task-close")
    assert cycle.recorded() == "green"
