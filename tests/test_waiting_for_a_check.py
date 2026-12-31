"""How a session waits for a running check: on its lock, never on a process pattern."""

from __future__ import annotations

import fcntl
import os
import subprocess
from pathlib import Path

import pytest
from conftest import TOOLKIT, Project, bash_payload

DOCS = [TOOLKIT / "lib" / "WORKFLOW.md", TOOLKIT / "agents" / "implementer.md",
        TOOLKIT / "agents" / "leader.md"]  # fmt: skip
COMMAND = "make wait-check"


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_every_session_is_told_not_to_poll_processes(doc: Path) -> None:
    text = " ".join(doc.read_text().split())
    assert "Never write a wait loop" in text
    assert "`pgrep -f` matches its own command line" in text
    assert f"`{COMMAND}`" in text


def _wait(repo: Path, seconds: str) -> int:
    make = ["make", "-f", str(TOOLKIT / "lib" / "harness.mk"), "wait-check"]
    env = os.environ | {"HARNESS_CHECK_LOCK_TIMEOUT": seconds}
    return subprocess.run(make, cwd=repo, env=env, timeout=30).returncode


def test_the_command_waits_for_the_holder_of_the_check_lock(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    with (tmp_path / ".git" / "harness-check.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert _wait(tmp_path, "0.2") != 0
    assert _wait(tmp_path, "5") == 0


def test_the_guard_allows_the_wait(project: Project) -> None:
    res = project.run("guard_bash.sh", bash_payload(COMMAND))
    assert res.returncode == 0, res.stderr
