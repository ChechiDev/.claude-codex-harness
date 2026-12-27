"""`make parallel-join` with the real install.sh (step 11b of the parallel design)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import _parallel_pair as pair
import pytest
from conftest import TOOLKIT
from test_parallel_pair import (
    B_BRANCH,
    REGISTER,
    World,
    git,
    save,
    template,
    world,
)

__all__ = ["template", "world"]  # fixtures of the module of the pair
pytestmark = pytest.mark.e2e


def test_make_parallel_join_installs_the_harness_in_the_new_worktree(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path / "claude-home"))
    monkeypatch.delenv("HERDR_ENV", raising=False)
    ana = world.clone("ana")
    install = ["bash", str(TOOLKIT / "install.sh"), str(ana)]
    res = subprocess.run(install, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout + res.stderr
    save(ana, "install the harness")
    git(ana, "push", "-q", "origin", "HEAD:main")
    with world.at("ana"):
        assert pair.main(list(REGISTER)) == 0

    bea = world.clone("bea")
    world.forget_branch("bea", B_BRANCH)
    git(bea, "fetch", "-q", "origin")
    git(bea, "switch", "-q", "main")
    git(bea, "merge", "-q", "--ff-only", "origin/main")
    subprocess.run(["bash", str(TOOLKIT / "install.sh"), str(bea)], check=True)

    res = subprocess.run(
        ["make", "-f", "harness/harness.mk", "parallel-join", "T=1.5"],
        cwd=bea,
        env={**os.environ, "FAKE_GH_ME": "bea"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr

    new = tmp_path / "bea-1.5"
    assert git(new, "branch", "--show-current") == B_BRANCH
    assert git(new, "status", "--porcelain") == ""
    assert (new / ".claude/settings.json").is_file()
    assert f"cd {new} && claude " in res.stdout
    assert world.entry("1.5").state == "active"
