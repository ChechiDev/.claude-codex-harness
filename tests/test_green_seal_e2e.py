"""The steps of a subtask share one green check of the same tree (real `make check`).

Implementer's Stop hook → code gate → its retries, and a close that is tried again; the
plan gate, which needs the evidence of its own run, never takes a saved one.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import LEAF_ID, TOOLKIT, Project, write_control
from i0_projects import install_project

pytestmark = pytest.mark.e2e

REUSED = "reused the green record"
Runs = Callable[[], int]


@pytest.fixture(autouse=True)
def no_outer_pytest_options(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI sets PYTEST_ADDOPTS; inherited, it makes the launcher warn and keep no seal."""
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


@pytest.fixture
def counted(project: Project, tmp_path: Path) -> Runs:
    """`make check` of the harness, with a `verify` that counts its runs and is red while
    <tmp>/red exists. check.sh is not the point here: its invariants are not set up, so a
    stand-in harness/ carries the real scripts and a green check.sh."""
    lib = tmp_path / "lib"
    lib.mkdir()
    for entry in (TOOLKIT / "lib").iterdir():
        if entry.name != "__pycache__":
            (lib / entry.name).symlink_to(entry)
    (lib / "check.sh").unlink()
    (lib / "check.sh").write_text("#!/bin/sh\necho invariants-marker\n")
    (lib / "check.sh").chmod(0o755)
    (lib / "run_check.sh").unlink()  # it finds its own directory: a copy, not a link
    (lib / "run_check.sh").write_text((TOOLKIT / "lib" / "run_check.sh").read_text())
    (project.root / "harness").unlink()
    (project.root / "harness").symlink_to(lib)
    counter = tmp_path / "runs.txt"
    project.write(
        "Makefile",
        f"verify:\n\t@echo run >> {counter}\n\t@echo verify-marker\n\t@test ! -e {tmp_path}/red\n"
        "env-check:\n\t@true\ninclude harness/harness.mk\n",
    )
    project.commit_all("makefile")
    write_control(project.root)
    return lambda: len(counter.read_text().splitlines()) if counter.exists() else 0


def _stop_command() -> str:
    for line in (TOOLKIT / "agents" / "implementer.md").read_text().splitlines():
        if line.strip().startswith("command: '"):
            return line.strip()[len("command: '") : -1].replace("''", "'")
    raise AssertionError("no Stop hook command")


def _stop(project: Project) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HARNESS_")}
    return subprocess.run(
        ["sh", "-c", _stop_command()],
        input=json.dumps({"hook_event_name": "SubagentStop", "stop_hook_active": False}),
        cwd=project.root,
        env={**env, "CLAUDE_PROJECT_DIR": str(project.root)},
        text=True,
        capture_output=True,
        check=False,
        timeout=120,
    )


def _gate(project: Project, *args: str, fresh: bool = False) -> subprocess.CompletedProcess[str]:
    env = {"HARNESS_FRESH_CHECK": "1"} if fresh else {}
    return project.run("review_with_codex.sh", None, *args, env=env)


def test_the_code_gate_takes_the_check_of_the_implementers_stop(
    project: Project, counted: Runs
) -> None:
    project.write(f"progress/impl_{LEAF_ID}.md", "# Report\n")
    assert _stop(project).returncode == 0
    assert counted() == 1
    gate = _gate(project, "code", LEAF_ID)
    assert counted() == 1, gate.stdout + gate.stderr
    assert REUSED in gate.stdout
    again = _gate(project, "code", LEAF_ID)  # Codex failed, the gate is run again
    assert counted() == 1, again.stdout + again.stderr
    forced = _gate(project, "code", LEAF_ID, fresh=True)
    assert counted() == 2, forced.stdout + forced.stderr
    assert REUSED not in forced.stdout


def test_a_change_after_the_stop_makes_the_code_gate_run_the_suite(
    project: Project, counted: Runs
) -> None:
    _stop(project)
    project.write("progress/current.md", "one more line\n")
    gate = _gate(project, "code", LEAF_ID)
    assert counted() == 2
    assert REUSED not in gate.stdout


def test_the_plan_gate_always_runs_the_check(project: Project, counted: Runs) -> None:
    _stop(project)
    for runs in (2, 3):
        gate = _gate(project, "plan", LEAF_ID)
        assert counted() == runs, gate.stdout + gate.stderr
        assert REUSED not in gate.stdout


def test_a_red_stop_goes_back_with_the_output_of_verify(
    project: Project, counted: Runs, tmp_path: Path
) -> None:
    (tmp_path / "red").touch()
    res = _stop(project)
    assert res.returncode == 2
    assert "verify-marker" in res.stderr
    assert "invariants-marker" in res.stderr


def test_a_project_with_its_own_check_keeps_make_verify_in_the_stop(
    project: Project, counted: Runs, tmp_path: Path
) -> None:
    """Its `check` may hold less than `verify`: the hook must not check less than before."""
    text = (project.root / "Makefile").read_text()
    project.write("Makefile", text.replace("include harness/harness.mk\n", "check:\n\t@true\n"))
    (tmp_path / "red").touch()
    res = _stop(project)
    assert res.returncode == 2, res.stdout
    assert "make verify is red" in res.stderr
    assert counted() == 1


@pytest.mark.parametrize("own", ["check:\n\t@true\n", "check: verify\n"])
def test_a_redefined_check_does_not_cover_verify(project: Project, counted: Runs, own: str) -> None:
    text = (project.root / "Makefile").read_text()
    assert project.run("run_check.sh", None, "--covers-verify").returncode == 0
    project.write("Makefile", text + own)
    assert project.run("run_check.sh", None, "--covers-verify").returncode == 1
    assert counted() == 0


def test_a_red_direct_check_voids_the_green_record(
    project: Project, counted: Runs, tmp_path: Path
) -> None:
    _stop(project)
    record = project.root / ".git" / "harness-check.ok"
    assert record.is_file()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HARNESS_", "MAKE"))}
    subprocess.run(["make", "check"], cwd=project.root, env=env, check=True, capture_output=True)
    assert record.is_file()
    (tmp_path / "red").touch()
    subprocess.run(["make", "check"], cwd=project.root, env=env, check=False, capture_output=True)
    assert not record.exists()
    assert not record.with_suffix(".log").exists()


def test_a_close_that_is_tried_again_does_not_repeat_the_suite(
    project: Project, counted: Runs
) -> None:
    project.set_leaf("done")
    project.write(f"progress/close_{LEAF_ID}.msg", f"feat: user entity [{LEAF_ID}]\n")
    project.set_verdict("code", "APPROVED", with_gate_record=True)
    anchors = ("concept", "planning", "execution", "problems", "files")
    project.write(
        f"docs/reference/{LEAF_ID}-user-entity.md",
        f"---\nid: {LEAF_ID}\ndate: d\nalias: a\ntags: t\n---\n"
        + "".join(f"<!-- section: {name} -->\n" for name in anchors),
    )
    project.write("stray.txt", "outside the manifest\n")  # the close stops after its check
    first = _gate(project, "close", LEAF_ID)
    assert counted() == 1, first.stdout + first.stderr
    assert first.returncode != 0
    second = _gate(project, "close", LEAF_ID)
    assert counted() == 1, second.stdout + second.stderr
    assert REUSED in second.stdout


def test_an_installed_python_project_reuses_its_green_check(tmp_path: Path) -> None:
    """Nothing of a real install (links to the toolkit, virtualenv) keeps the run from
    being reused, and a change in the code runs it again."""
    installed = install_project(tmp_path, "python")

    def check() -> str:
        res = installed.run("bash", "harness/run_check.sh", "--record", "--reuse")
        assert res.returncode == 0, res.stdout + res.stderr
        return res.stdout

    covers = installed.run("bash", "harness/run_check.sh", "--covers-verify")
    assert covers.returncode == 0, covers.stdout + covers.stderr
    check()  # the first run may still create the virtualenv
    check()
    assert REUSED in check()
    (installed.root / "tests" / "test_more.py").write_text("def test_more() -> None:\n    pass\n")
    assert REUSED not in check()
    assert REUSED in check()
