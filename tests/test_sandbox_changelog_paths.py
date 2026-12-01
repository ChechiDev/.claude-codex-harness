"""Bash sandbox and the changelog paths (docs/design/I3c-sandbox.md).

In an activated project Claude never writes CHANGELOG.md or changelog.d/. The toolkit
settings cannot deny them statically: an unactivated project's own changelog stays
writable. So the doctor check asks for them only once the project is activated and
the sandbox is on, and says how to add them (the project's settings.local.json).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import _sandbox_check as sc
from conftest import TOOLKIT
from test_i3c_sandbox import _host, _kinds, _project, _text, _write

DENY = {"sandbox": {"filesystem": {"denyWrite": ["./CHANGELOG.md", "./changelog.d"]}}}


def _findings(tmp_path: Path, changelog: bool, local: dict[str, Any] | None = None) -> str:
    root = _project(tmp_path, local)
    user_file = _write(tmp_path / "home/.claude/settings.json", {})
    managed_file = _write(tmp_path / "etc/managed-settings.json", {})
    eff = sc.effective(sc.load_sources(root, user_file, managed_file))
    report = sc.findings(eff, _host(), changelog=changelog)
    assert _kinds(report) <= {"OK", "WARN"}
    return _text(report)


def test_an_activated_project_needs_the_changelog_paths_denied(tmp_path: Path) -> None:
    text = _findings(tmp_path, changelog=True)
    assert "[WARN]" in text and "./CHANGELOG.md" in text and "./changelog.d" in text
    assert "settings.local.json" in text


def test_the_paths_added_locally_satisfy_the_check(tmp_path: Path) -> None:
    text = _findings(tmp_path, changelog=True, local=DENY)
    assert "[WARN]" not in text and "[OK]" in text
    assert "./CHANGELOG.md" in text


def test_an_unactivated_project_needs_nothing_more(tmp_path: Path) -> None:
    text = _findings(tmp_path, changelog=False)
    assert "[WARN]" not in text and "CHANGELOG" not in text


def test_the_toolkit_settings_do_not_deny_the_changelog_statically() -> None:
    """A static entry would block an unactivated project's own changelog."""
    deny = json.loads((TOOLKIT / "settings.json").read_text())["sandbox"]["filesystem"]
    assert not {"./CHANGELOG.md", "./changelog.d"} & set(deny["denyWrite"])


def test_the_doctor_reads_the_activation_from_the_project(tmp_path: Path) -> None:
    root = _project(tmp_path)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    _write(root / ".harness/changelog.json", {"finished": []})
    home = tmp_path / "home"
    _write(home / ".claude/settings.json", {})
    res = subprocess.run(
        [sys.executable, "-B", str(TOOLKIT / "lib/_sandbox_check.py")],
        cwd=root,
        env={"PATH": "/usr/bin:/bin", "HOME": str(home), "NO_COLOR": "1"},
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "./CHANGELOG.md" in res.stdout and "[WARN]" in res.stdout
