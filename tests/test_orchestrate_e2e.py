"""`make orchestrate` in a project that the real install.sh made. herdr and claude are fake;
make, the links, the guard's files and the program are the installed ones."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from conftest import TOOLKIT
from orchestrate_world import git, identify

pytestmark = pytest.mark.e2e

CLAUDE = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE/claude-args"
pwd > "$FAKE/claude-cwd"
env > "$FAKE/claude-env"
python3 harness/_orchestrate.py note 1.1 doubt "from the session" > "$FAKE/note" 2>&1
python3 harness/_orchestrate.py wait 1.1 > "$FAKE/wait" 2>&1
HERDR_PANE_ID=w9:p9 python3 harness/_orchestrate.py wait 1.1 > "$FAKE/other" 2>&1
exit 0
"""
HERDR = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE/herdr-calls"
echo '{"result": {}}'
"""
PLAN = {
    "phases": [{"id": "01", "title": "P", "status": "pending", "tasks": ["1.1"]}],
    "features": [
        {"id": "1.1", "title": "T", "phase": "01", "status": "pending", "subtasks": []}
    ],
}  # fmt: skip


@pytest.fixture
def installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A new project, installed, inside a herdr pane of the user."""
    identify(monkeypatch)
    for name in list(os.environ):
        if name.startswith(("CLAUDE", "HERDR_", "CODEX_")):
            monkeypatch.delenv(name)
    fake = tmp_path / "fake"
    fake.mkdir()
    for name, text in (("claude", CLAUDE), ("herdr", HERDR)):
        (fake / name).write_text(text)
        (fake / name).chmod(0o755)
    monkeypatch.setenv("FAKE", str(fake))
    monkeypatch.setenv("PATH", f"{fake}:{os.environ['PATH']}")
    root = tmp_path / "app"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    res = subprocess.run(
        ["bash", str(TOOLKIT / "install.sh"), str(root)], capture_output=True, text=True
    )
    assert res.returncode == 0, res.stdout + res.stderr
    (root / "feature_list.json").write_text(json.dumps(PLAN))
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "origin.git")
    git(root, "remote", "add", "origin", str(tmp_path / "origin.git"))
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "install")
    git(root, "push", "-q", "origin", "HEAD:main")
    git(root, "fetch", "-q")
    return root


def _make(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["make", "orchestrate"], cwd=root, capture_output=True, text=True)


def test_make_orchestrate_opens_the_agent_of_the_installed_project(
    installed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = _make(installed)
    assert refused.returncode != 0 and "not a pane of herdr" in refused.stdout
    fake = installed.parent / "fake"
    assert not (fake / "claude-args").exists()

    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p1")
    res = _make(installed)
    assert res.returncode == 0, res.stdout + res.stderr
    words = (fake / "claude-args").read_text().split("\n")
    asked = ["--agent", "orchestrator", "--model", "sonnet", "--effort", "medium"]
    assert words[:8] == [*asked, "--permission-mode", "auto"]
    assert (fake / "claude-cwd").read_text().strip() == str(installed)
    assert "MAKELEVEL" not in (fake / "claude-env").read_text()
    assert (installed / ".claude/agents/orchestrator.md").is_file()
    # What the session can do, and another one cannot.
    assert "[OK]" in (fake / "note").read_text()
    assert "has no session to wait for" in (fake / "wait").read_text()
    assert "only the orchestrator session" in (fake / "other").read_text()
    # Its record is no change of the project.
    assert (installed / ".git/harness-orchestrator/1.1.jsonl").is_file()
    assert "harness-orchestrator" not in git(installed, "status", "--porcelain")
