"""The untracked files the close of a subtask will refuse are named when it starts.

Seen in a real project: a folder of the user's images blocked a close with the work already
done. `make status` and the plan gate now warn, with the rule of the close itself. They
only warn: neither the close nor an exit code changes.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import _close_scope as cs
import pytest
from conftest import LEAF_ID, TOOLKIT, Plan, Project
from test_review_with_codex import _manual_run

DRONES = ("assets/drones/a.png", "assets/drones/b.png")
SPEC = "docs/plan/phase-01-p01/1.1.1-s.md"
SIBLING = "docs/plan/phase-01-p01/1.1.2-s.md"
WARNING = "[WARN]  the close of 1.1.1 will refuse"
EXCLUDE = ".git/info/exclude"


def _git(root: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    res = subprocess.run(["git", *who, *args], cwd=root, check=True, capture_output=True, text=True)
    return res.stdout


def _write(root: Path, *rels: str, text: str = "x\n") -> None:
    for rel in rels:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _leaf(*files: str, **extra: Any) -> dict[str, Any]:
    return {"id": "1.1.1", "phase": "01", "issue": "", "files": list(files), "spec": SPEC, **extra}


def _cli(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOLKIT / "lib/_close_scope.py"), *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, "README.md", ".gitignore")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "init")
    return tmp_path


@pytest.fixture
def started(plan: Plan) -> Plan:
    """An approved phase, all committed: 1.1.1 is the next subtask to start."""
    _git(plan.root, "init", "-q", "-b", "main")
    plan.phase("01", "1.1").sub("1.1.1").sub("1.1.2", depends="1.1.1").approve_roadmap()
    return _committed(plan.approve_phase("01"))


def _committed(plan: Plan) -> Plan:
    plan.sync()
    _git(plan.root, "add", "-A")
    _git(plan.root, "commit", "-qm", "plan")
    return plan


def _status(plan: Plan, *args: str) -> str:
    res = plan.run_py("plan_status.py", *args)
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout


# ── the rule: the one of the close ───────────────────────────────────────────


def test_it_names_what_the_close_refuses_and_only_the_untracked(repo: Path) -> None:
    _write(repo, *DRONES, "src/a.py", "tests/unit/test_a.py", SPEC)
    _write(repo, "README.md", text="changed\n")
    leaf = _leaf("src/a.py")
    assert cs.refused_untracked(repo, "1.1.1", leaf) == DRONES
    assert set(cs.check(repo, "1.1.1", leaf).disallowed) == {*DRONES, "README.md"}


def test_a_staged_new_file_is_not_untracked(repo: Path) -> None:
    _write(repo, *DRONES)
    _git(repo, "add", DRONES[0])
    assert cs.refused_untracked(repo, "1.1.1", _leaf()) == (DRONES[1],)


def test_each_way_out_that_the_warning_names_satisfies_the_close(repo: Path) -> None:
    """Commit them, ignore them out of the tree, or declare each exact path."""
    _write(repo, *DRONES)
    assert cs.check(repo, "1.1.1", _leaf(*DRONES)).ok
    assert not cs.check(repo, "1.1.1", _leaf("assets/drones/")).ok  # a folder admits nothing
    _write(repo, EXCLUDE, text="/assets/\n")
    assert cs.check(repo, "1.1.1", _leaf()).ok
    _write(repo, EXCLUDE, text="")
    _git(repo, "add", "assets")
    _git(repo, "commit", "-qm", "assets")
    assert cs.check(repo, "1.1.1", _leaf()).ok


def test_a_changed_gitignore_blocks_the_close_until_it_is_committed(repo: Path) -> None:
    """Why the warning says that a .gitignore has to be committed too."""
    _write(repo, *DRONES)
    _write(repo, ".gitignore", text="/assets/\n")
    assert cs.check(repo, "1.1.1", _leaf()).disallowed == (".gitignore",)


def test_the_specs_of_a_breakdown_not_sealed_yet_are_not_named(repo: Path) -> None:
    """The close admits them by its seal, which does not exist yet: not a stray file."""
    _write(repo, SPEC, SIBLING, "docs/plan/phase-02-p02/2.1.1-s.md")
    assert cs.refused_untracked(repo, "1.1.1", _leaf()) == ("docs/plan/phase-02-p02/2.1.1-s.md",)
    _write(repo, "progress/plan_task_1.1.sha256", text=f"{'0' * 64}  {SPEC}\n")
    assert SIBLING in cs.refused_untracked(repo, "1.1.1", _leaf())


@pytest.mark.parametrize(
    "name", ["notes.txt", "notes.md", "1.2.1-s.md", "1.1.2.3-s.md", "deep/1.1.2-s.md"]
)
def test_no_seal_will_admit_anything_else_in_that_folder(repo: Path, name: str) -> None:
    stray = f"docs/plan/phase-01-p01/{name}"
    _write(repo, SPEC, stray)
    assert cs.refused_untracked(repo, "1.1.1", _leaf()) == (stray,)


# ── the text ─────────────────────────────────────────────────────────────────


def test_the_text_counts_a_folder_and_says_what_to_do(repo: Path) -> None:
    _write(repo, *DRONES, "notes.txt")
    (warning,) = cs.untracked_warnings(repo, "1.1.1", _leaf())
    lines = warning.splitlines()
    assert lines[0] == (
        "the close of 1.1.1 will refuse 3 untracked file(s) that are not in its manifest: "
        "2 files in 'assets/drones/', 'notes.txt'"
    )
    text = " ".join(lines[1:])
    for way in ("commit", "info/exclude", ".gitignore", "files:", "exact path"):
        assert way in text


def test_plan_accounting_gets_the_advice_of_the_close(repo: Path) -> None:
    """Never told to ignore a verdict: the close asks for a plan commit of the human."""
    _write(repo, "progress/task_review_2.1.md")
    text = " ".join(cs.untracked_warnings(repo, "1.1.1", _leaf()))
    assert cs.ADVICE_PLAN_COMMIT in text
    assert "info/exclude" not in text


@pytest.mark.parametrize(
    "path",
    [
        ":/other/a.txt",
        "progress/project_items/foo.json",
        "progress/project_items",
        "assets/image#1.png",
        "assets/two\nlines.png",
    ],
)
def test_files_is_not_offered_where_it_admits_nothing(repo: Path, path: str) -> None:
    """Outside the project, in the map of the Project, or a name that a spec cannot hold."""
    sub = repo / "app"
    _write(sub, "README.md")
    _write(sub, path) if not path.startswith(":/") else _write(repo, path[2:])
    _git(sub, "add", "README.md")
    _write(sub, "a.txt")
    texts = cs.untracked_warnings(sub, "1.1.1", _leaf())
    assert ["files:" in text for text in texts] == [True, False]
    assert repr(path) in texts[1]


def test_files_is_not_offered_for_a_repository_inside_the_project(repo: Path) -> None:
    """Git names it with a final slash, which no files: entry keeps."""
    _git(repo, "init", "-q", "vendor/tool")
    _write(repo, "vendor/tool/a.c")
    assert not cs.check(repo, "1.1.1", _leaf("vendor/tool/")).ok
    (text,) = cs.untracked_warnings(repo, "1.1.1", _leaf())
    assert "'vendor/tool/'" in text
    assert "files:" not in text


@pytest.mark.parametrize("stalled", ["status", "cat-file"])
def test_a_git_that_never_answers_is_said(
    repo: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    stalled: str,
) -> None:
    """Whichever git of the rule stalls: a filter, a fetch of a partial clone."""
    fake = tmp_path_factory.mktemp("bin") / "git"
    real = shutil.which("git")
    fake.write_text(
        f'#!/bin/sh\n[ "$1" = {stalled} ] && exec sleep 60\nexec {real} "$@"\n', encoding="utf-8"
    )
    fake.chmod(0o755)
    _write(repo, *DRONES)
    monkeypatch.setenv("PATH", f"{fake.parent}:{os.environ['PATH']}")
    monkeypatch.setattr(cs, "UNTRACKED_TIMEOUT", 1.0)
    _assert_it_gives_up(repo, _leaf())


@pytest.mark.parametrize(
    "fifo",
    ["plan_phase_01.sha256", "task_migrations_1.1.json", "oracle_migrations/1.1.1.json"],
)
def test_a_record_that_never_answers_is_said(
    repo: Path, monkeypatch: pytest.MonkeyPatch, fifo: str
) -> None:
    oracle = "tests/acceptance/test_1.0.1.py"
    snapshot, text = "progress/task_migrations_1.1.json", f'{{"1.1.1": ["{oracle}"]}}'
    if not fifo.startswith("task_"):
        digest = hashlib.sha256(text.encode()).hexdigest()
        _write(repo, snapshot, text=text)
        _write(repo, "progress/plan_task_1.1.sha256", text=f"{digest}  {snapshot}\n")
    if fifo.startswith("plan_"):
        (repo / "progress/plan_task_1.1.sha256").unlink()
    (repo / "progress" / fifo).parent.mkdir(parents=True, exist_ok=True)
    os.mkfifo(repo / "progress" / fifo)
    _write(repo, *DRONES)
    monkeypatch.setattr(cs, "UNTRACKED_TIMEOUT", 1.0)
    _assert_it_gives_up(repo, _leaf(migrates=[oracle]))


def _assert_it_gives_up(repo: Path, leaf: dict[str, Any]) -> None:
    before = signal.getsignal(signal.SIGALRM)
    began = time.monotonic()
    (text,) = cs.untracked_warnings(repo, "1.1.1", leaf)
    assert text.startswith("cannot tell which untracked files")
    assert time.monotonic() - began < 30
    assert signal.getsignal(signal.SIGALRM) == before
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)


def test_a_surprise_is_said_and_stops_nothing(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> tuple[str, ...]:
        raise RecursionError

    monkeypatch.setattr(cs, "refused_untracked", fail)
    (text,) = cs.untracked_warnings(repo, "1.1.1", _leaf())
    assert text.startswith("cannot tell which untracked files the close of 1.1.1 will refuse")


def test_a_long_list_is_cut_and_a_name_cannot_write_on_the_terminal(repo: Path) -> None:
    _write(repo, *(f"d{n}/x\x1b[2J.txt" for n in range(9)))
    first = cs.untracked_warnings(repo, "1.1.1", _leaf())[0].splitlines()[0]
    assert "9 untracked" in first
    assert first.endswith("and 4 more")
    assert "\x1b" not in first


def test_nothing_to_say_without_strays_or_without_git(repo: Path, tmp_path: Path) -> None:
    assert cs.untracked_warnings(repo, "1.1.1", _leaf()) == []
    plain = tmp_path.parent / f"{tmp_path.name}-plain"
    plain.mkdir()
    assert cs.untracked_warnings(plain, "1.1.1", _leaf()) == []


# ── make status ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("args", [[], ["--by-area"]], ids=["status", "status-area"])
def test_status_warns_before_the_next_subtask_starts(started: Plan, args: list[str]) -> None:
    started.config('[[areas]]\nname = "App"\npaths = ["src/**"]\n')
    _committed(started)
    clean = _status(started, *args)
    assert "[WARN]" not in clean
    _write(started.root, *DRONES)
    out = _status(started, *args)
    assert WARNING in out
    assert out.index("start subtask 1.1.1") > out.index(WARNING)
    added = [line for line in out.splitlines() if line not in clean.splitlines()]
    assert [line for line in out.splitlines() if line not in added] == clean.splitlines()


def test_status_warns_of_the_subtask_in_progress(started: Plan) -> None:
    started.sub("1.1.1", "in_progress")
    _committed(started)
    _write(started.root, *DRONES, "src/app/m111.py")
    out = _status(started)
    assert f"{WARNING} 2 untracked" in out
    assert "m111" not in out


def test_status_warns_of_an_issue_subtask(started: Plan) -> None:
    started.issue(7).isub("ISS-7.1").approve_issue(7)
    _committed(started)
    _write(started.root, *DRONES)
    assert "the close of ISS-7.1 will refuse 2 untracked" in _status(started)


def test_status_says_nothing_while_no_subtask_is_next(plan: Plan) -> None:
    _git(plan.root, "init", "-q", "-b", "main")
    plan.phase("01", "1.1").sub("1.1.1").approve_roadmap()
    _committed(plan)  # the phase gate is still pending
    _write(plan.root, *DRONES)
    assert "[WARN]" not in _status(plan)


def test_the_plan_as_data_does_not_change(started: Plan) -> None:
    before = _status(started, "--json")
    _write(started.root, *DRONES)
    assert _status(started, "--json") == before


# ── the command and the plan gate ────────────────────────────────────────────


def test_the_command_only_warns(started: Plan) -> None:
    assert _cli(started.root, "untracked", "1.1.1").stderr == ""
    _write(started.root, *DRONES)
    res = _cli(started.root, "untracked", "1.1.1")
    assert (res.returncode, res.stdout) == (0, "")
    assert res.stderr.startswith(WARNING)
    assert _cli(started.root, "check", "1.1.1").returncode == 1  # the close is as strict


@pytest.mark.parametrize(
    "command",
    [["_close_scope.py", "untracked", "1.1.1"], ["plan_status.py"]],
    ids=["gate", "status"],
)
def test_no_git_status_of_the_warning_locks_the_index(
    started: Plan, tmp_path_factory: pytest.TempPathFactory, command: list[str]
) -> None:
    """The time limit kills git: with the lock taken, index.lock would stay behind."""
    fake = tmp_path_factory.mktemp("bin") / "git"
    seen = fake.parent / "seen"
    fake.write_text(
        f'#!/bin/sh\n[ "$1" = status ] && echo "locks=$GIT_OPTIONAL_LOCKS" >>{seen}\n'
        f'exec {shutil.which("git")} "$@"\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "GIT_OPTIONAL_LOCKS"}
    subprocess.run(
        [sys.executable, str(TOOLKIT / "lib" / command[0]), *command[1:]],
        cwd=started.root,
        env={**env, "PATH": f"{fake.parent}:{env['PATH']}"},
        capture_output=True,
        check=True,
    )
    assert set(seen.read_text("utf-8").split()) == {"locks=0"}


@pytest.mark.e2e
def test_the_plan_gate_warns_and_goes_on(project: Project) -> None:
    quiet = _manual_run(project, "plan", LEAF_ID, HARNESS_CHECK_CMD="true")
    project.write(DRONES[0], "x")
    res = _manual_run(project, "plan", LEAF_ID, HARNESS_CHECK_CMD="true")
    assert res.returncode == quiet.returncode == 0, res.stdout + res.stderr
    assert "will refuse" not in quiet.stdout + quiet.stderr
    assert f"the close of {LEAF_ID} will refuse 1 untracked file(s)" in res.stderr
