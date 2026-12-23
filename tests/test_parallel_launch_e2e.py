"""`make parallel-start` with the real install.sh (step 11a of the parallel design)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from conftest import TOOLKIT
from test_parallel_pair import (
    B_BRANCH,
    World,
    git,
    save,
    template,
    world,
)

__all__ = ["template", "world"]  # fixtures of the module of the pair
pytestmark = pytest.mark.e2e


def test_make_parallel_start_installs_the_harness_in_the_new_worktree(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path / "claude-home"))
    monkeypatch.delenv("HERDR_ENV", raising=False)
    monkeypatch.setenv("FAKE_GH_ME", "ana")
    tree = world.clone("ana")
    install = ["bash", str(TOOLKIT / "install.sh"), str(tree)]
    res = subprocess.run(install, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout + res.stderr
    save(tree, "install the harness")
    git(tree, "push", "-q", "origin", "HEAD:main")

    res = subprocess.run(
        ["make", "-f", "harness/harness.mk", "parallel-start", "T=1.5"],
        cwd=tree,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr

    new = tmp_path / "ana-1.5"
    assert git(new, "branch", "--show-current") == B_BRANCH
    assert git(new, "status", "--porcelain") == ""
    assert (new / "harness/_parallel_launch.py").is_file()
    assert (new / ".claude/settings.json").is_file()
    assert f"cd {new} && claude " in res.stdout
    world.holds("1.3 ana active", "1.5 ana active", ana=("1.3",))
