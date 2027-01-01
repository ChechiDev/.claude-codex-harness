"""The permission to read, never write, the toolkit's skills/ and packs/ (Track 2, A5).

Claude Code allows a read through a link only if both the path asked for and the real file
are allowed. The path asked for is the same in every project: settings.json has it. The
real one is this machine's toolkit, so it goes in the .claude/settings.local.json of each
clone, out of git. A Read(...) rule never allows a write: the guards and the Edit(...) rules
of settings.json stay as they are (additionalDirectories would open both).

Here: the rules, which ones a file lacks and its text with them. _upgrade.py writes it
(make harness-link, install.sh) and _guard.py says when they are missing (make check).
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

LOCAL = ".claude/settings.local.json"
TEMPORARY = ".claude/.settings.local.json.tmp"  # one name: git is asked about it first
FOLDERS = ("skills", "packs")
PATTERN_CHARS = frozenset("*?[]{}!\\\n")  # in a rule they do not stand for themselves


class LocalSettingsError(ValueError):
    """The rules cannot be written or checked; the message says why."""


def rules(toolkit: Path) -> tuple[str, ...]:
    """`toolkit`: its real path, absolute (a rule spells the root of the disk `//`)."""
    if PATTERN_CHARS & set(str(toolkit)):
        raise LocalSettingsError(f"the path of the toolkit, {toolkit}, has characters of a pattern")
    return tuple(f"Read(/{toolkit}/{name}/**)" for name in FOLDERS)


def missing(root: Path, toolkit: Path) -> tuple[str, ...]:
    """The rules the local settings of `root` lack. Raises LocalSettingsError."""
    allow = _allow(_load(root))
    return tuple(rule for rule in rules(toolkit) if rule not in allow)


def add(root: Path, new: tuple[str, ...]) -> None:
    """Add them after what the file has, whole or not at all. Raises LocalSettingsError or
    OSError."""
    data = _load(root)
    allow = [*_allow(data), *new]
    data["permissions"] = {**data.get("permissions", {}), "allow": allow}
    _replace(root / LOCAL, root / TEMPORARY, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _load(root: Path) -> dict[str, Any]:
    path = root / LOCAL
    if path.is_symlink():
        raise LocalSettingsError("it is a link")
    try:
        data = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as exc:
        raise LocalSettingsError(f"it cannot be read: {exc}") from exc
    if not isinstance(data, dict):
        raise LocalSettingsError("it is not a JSON object")
    return data


def _allow(data: dict[str, Any]) -> list[Any]:
    permissions = data.get("permissions", {})
    allow = permissions.get("allow", []) if isinstance(permissions, dict) else None
    if not isinstance(allow, list):
        raise LocalSettingsError("its permissions.allow is not a list")
    return allow


def _replace(path: Path, tmp: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp.unlink(missing_ok=True)  # of a write that was killed
    tmp.touch(mode=0o600, exist_ok=False)  # it may have secrets (env)
    try:
        tmp.write_text(text, "utf-8")
        if path.exists():
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
