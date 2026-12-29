"""The world of the orchestrator tests: a project with a plan and an origin, a clock that
does not wait and the panes of a herdr that is not there."""

from __future__ import annotations

import hashlib
import pickle
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import _pr
import _verdict
import pytest
from _orchestrate_herdr import State
from _orchestrate_store import Journal
from conftest import Plan

TID = "1.2"
BRANCH = "feat/1.2-task-1.2"
NOON = datetime(2026, 12, 29, 12, 0).astimezone()


def git(where: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


# The words of a session of ours, of any unit of the task: each has them in its prompt.
OURS = [
    word
    for unit in (TID, f"{TID}.1", f"{TID}.2")
    for word in f"claude python3 harness/_orchestrate.py note {unit} decision".split()
]


@dataclass
class FakeClock:
    """Time passes only when somebody waits; `events` happen on the way."""

    now_is: datetime = NOON
    slept: list[float] = field(default_factory=list)
    events: list[Callable[[], None]] = field(default_factory=list)

    def now(self) -> datetime:
        return self.now_is

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now_is += timedelta(seconds=seconds)
        assert len(self.slept) < 500, "it waits for ever"
        if self.events:
            self.events.pop(0)()


@dataclass
class FakePanes:
    """What herdr would say, and everything it was asked to do."""

    states: dict[str, State] = field(default_factory=dict)
    screens: dict[str, str] = field(default_factory=dict)
    args: list[str] | None = None  # what runs in a new pane; None: what it was told to run
    words: dict[str, list[str]] = field(default_factory=dict)  # what runs in a pane
    shells: set[str] = field(default_factory=set)  # the panes where only a shell is left
    others: list[str] = field(default_factory=list)
    on_run: State = State.WORKING
    did: list[tuple[str, ...]] = field(default_factory=list)

    def open_tab(self, label: str, cwd: Path) -> str:
        pane = f"w1:p{len(self.asked('open')) + 1}"  # herdr never uses an id again
        self.states[pane] = State.NO_AGENT
        self.did.append(("open", label, str(cwd)))
        return pane

    def run(self, pane: str, command: str) -> None:
        self.did.append(("run", pane, command))
        self.states[pane] = self.on_run
        told = command.split(" && ", 1)[-1].split()
        self.words[pane] = told if self.args is None else self.args

    def state(self, pane: str) -> State:
        return self.states.get(pane, State.GONE)

    def busy(self, cwd: Path) -> list[str]:
        return self.others

    def running(self, pane: str) -> list[str]:
        ended = self.states.get(pane) is State.NO_AGENT
        return [] if ended else self.words.get(pane, OURS)

    def at_shell(self, pane: str) -> bool:
        return pane in self.shells

    def read(self, pane: str) -> str:
        return self.screens.get(pane, "")

    def prompt(self, pane: str, text: str) -> None:
        self.did.append(("prompt", pane, text))

    def close(self, pane: str) -> None:
        self.did.append(("close", pane))
        self.states.pop(pane, None)

    def asked(self, what: str) -> list[tuple[str, ...]]:
        return [call for call in self.did if call[0] == what]


@dataclass
class Lab:
    """The project, on the branch of task 1.2, whose subtasks are 1.2.1 and 1.2.2."""

    plan: Plan
    panes: FakePanes
    clock: FakeClock

    @property
    def root(self) -> Path:
        return self.plan.root

    @property
    def journal(self) -> Journal:
        return Journal(TID)

    def head(self) -> str:
        return git(self.root, "rev-parse", "HEAD")

    def save(self, message: str) -> None:
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", message)

    def status(self, sid: str, status: str) -> None:
        self.plan.sub(sid, status)
        self.plan.sync()

    def close(self, sid: str) -> None:
        """What the close of a subtask leaves: done, in its own commit."""
        self.status(sid, "done")
        self.save(f"feat(x): work [{sid}]")

    def finish_subtasks(self) -> None:
        self.close(f"{TID}.1")
        self.close(f"{TID}.2")

    def seal_task(self) -> None:
        """What the task gate leaves once it approves the subtasks."""
        self.plan.verdict("task_review_1.2.md", "TASK_APPROVED")
        res = self.plan.run_py("_guard.py", "seal", "task", TID)
        assert res.returncode == 0, res.stdout + res.stderr

    def judge(self, token: str = "TASK_CLOSE_APPROVED") -> None:
        """What the task-close gate leaves: verdict, receipt and history."""
        rel = _verdict.verdict_path("task-close", TID)
        status = "met" if token == "TASK_CLOSE_APPROVED" else "gap"
        table = f"## Traceability\n\n| P | T | S |\n|---|---|---|\n| g | t | {status} |\n"
        data = f"# Close\n\n**Verdict:** {token}\n\n{table}".encode()
        Path(rel).write_bytes(data)
        line = _verdict.receipt_line(hashlib.sha256(data).hexdigest(), rel, "task-close")
        Path(_verdict.receipt_rel(rel)).write_bytes(line)
        assert _pr.record("task-close", TID, rel) == 0


def make_project(top: Path) -> Plan:
    """Phase 01 in the task flow: 1.1 closed, 1.2 kicked off, 1.3 with no specs."""
    git(top, "init", "-q", "--bare", "-b", "main", "origin.git")
    git(top, "clone", "-q", str(top / "origin.git"), "app")
    plan = Plan(top / "app")
    plan.phase("01", "1.1", "1.2", "1.3").approve_roadmap().sync()
    assert plan.run_py("_guard.py", "seal", "roadmap").returncode == 0
    plan.approve_phase("01")
    assert plan.run_py("_guard.py", "seal", "phase", "01").returncode == 0
    plan.verdict("task_close_1.1.md", "TASK_CLOSE_APPROVED")
    return plan


def identify(monkeypatch: pytest.MonkeyPatch) -> None:
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Some One")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "one@x")


@pytest.fixture(scope="session")
def lab_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Task 1.2 approved with two subtasks, on its branch, and nothing done."""
    top = tmp_path_factory.mktemp("orchestrate")
    with pytest.MonkeyPatch.context() as patch:
        identify(patch)
        found = Lab(make_project(top), FakePanes(), FakeClock())
        found.save("init")
        git(found.root, "push", "-q", "origin", "HEAD:main")
        git(found.root, "switch", "-q", "-c", BRANCH)
        found.plan.sub("1.2.1").sub("1.2.2", depends="1.2.1").sync()
        found.seal_task()
    (top / "plan.pickle").write_bytes(pickle.dumps(found.plan))
    return top


@pytest.fixture
def lab(lab_template: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lab:
    """A copy of the template for one test, which is its current directory."""
    identify(monkeypatch)
    shutil.copytree(lab_template, tmp_path, symlinks=True, dirs_exist_ok=True)
    plan: Plan = pickle.loads((tmp_path / "plan.pickle").read_bytes())
    plan.root = tmp_path / "app"
    git(plan.root, "remote", "set-url", "origin", str(tmp_path / "origin.git"))
    git(plan.root, "fetch", "-q")
    monkeypatch.chdir(plan.root)
    return Lab(plan, FakePanes(), FakeClock())
