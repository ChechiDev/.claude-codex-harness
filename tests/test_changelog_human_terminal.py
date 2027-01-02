"""The changelog activation runs only from a human's terminal; the consolidation does not.

`activate --apply` (pushes, opens and merges a PR into the base branch) refuses without
a terminal on stdin or inside an agent session, even with `--yes`: a defence behind the
Bash guard against indirect calls (a Makefile recipe, a copy of the script). The
command itself is covered in test_changelog_activation_e2e.py. `consolidate --apply`
only edits the work tree and is also Codex's (the release), so it has no such check.
"""

from __future__ import annotations

import io
import subprocess
import sys

import pytest
from conftest import AGENT_ENV, TOOLKIT, Plan, human_env
from test_changelog_releases import _activate, _fragment

sys.path.insert(0, str(TOOLKIT / "lib"))
import _changelog  # noqa: E402
import _upgrade  # noqa: E402


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in AGENT_ENV:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(sys, "stdin", _Terminal())


def test_require_human_accepts_a_human_terminal(terminal: None) -> None:
    _changelog.require_human("the changelog activation")


def test_require_human_needs_a_terminal(terminal: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    with pytest.raises(_changelog.ChangelogError, match="your own terminal"):
        _changelog.require_human("the changelog activation")


@pytest.mark.parametrize("var", AGENT_ENV)
def test_require_human_refuses_an_agent_session(
    terminal: None, monkeypatch: pytest.MonkeyPatch, var: str
) -> None:
    """Even from a terminal."""
    monkeypatch.setenv(var, "1")
    with pytest.raises(_changelog.ChangelogError, match="agent session"):
        _changelog.require_human("the changelog activation")


def test_every_copy_of_the_list_is_the_same() -> None:
    """The Make recipes cannot import it: each one names the same variables."""
    assert set(_changelog.AGENT_ENV) == set(AGENT_ENV)
    condition = f'if [ -n "{"".join(f"$${{{var}:-}}" for var in _changelog.AGENT_ENV)}" ]'
    for rel in ("lib/harness.mk", "templates/Makefile", "templates-c/Makefile"):
        assert (TOOLKIT / rel).read_text().count(condition) == 1, rel
    assert _upgrade.GUARD.count(condition) == 1


@pytest.mark.parametrize("var", [None, *AGENT_ENV])
def test_consolidate_apply_needs_no_terminal(plan: Plan, var: str | None) -> None:
    _fragment(_activate(plan), "1.1")
    env = human_env()
    if var:
        env[var] = "1"
    res = subprocess.run(
        ["python3", str(TOOLKIT / "lib" / "_changelog.py"), "consolidate", "--apply"],
        cwd=plan.root,
        env=env,
        stdin=subprocess.DEVNULL,
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "A new thing. (1.1)" in (plan.root / "CHANGELOG.md").read_text()
    assert not (plan.root / "changelog.d" / "1.1.md").exists()
