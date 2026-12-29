"""The PR of a task on GitHub: its CI, one new run of what failed, and its merge.

One answer of `gh pr view` has the head commit and the checks together, so a green is
always of a known commit; the merge names that commit too.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import _config
from _orchestrate_base import Halt, one_line

__all__ = ["Check", "Ci", "PullRequest", "merge", "rerun", "view"]

TIMEOUT: Final = 120
FIELDS: Final = (
    "number,state,headRefOid,baseRefName,url,isCrossRepository,isDraft,mergeStateStatus,"
    "statusCheckRollup"
)
NO_PR: Final = "no pull requests found"
PASSED: Final = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})
WAITING: Final = frozenset({"", "PENDING", "EXPECTED"})
RE_RUN: Final = re.compile(r"/actions/runs/(\d+)(?:/|$)")


class Ci(StrEnum):
    """What the checks of a PR say together."""

    NONE = "none"
    PENDING = "pending"
    GREEN = "green"
    RED = "red"


@dataclass(frozen=True, slots=True)
class Check:
    """One check: its name, how it ended ("" while it runs) and its page."""

    name: str
    result: str
    url: str


@dataclass(frozen=True, slots=True)
class PullRequest:
    """The PR of a branch, as GitHub has it at one moment."""

    number: int
    state: str
    head: str
    base: str
    url: str
    merge_state: str
    checks: tuple[Check, ...]

    @property
    def ci(self) -> Ci:
        """What its checks say. One that never passed anything is not green.

        Returns:
            The result; red only once nothing runs any more.
        """
        results = {check.result for check in self.checks}
        if not results:
            return Ci.NONE
        if results & WAITING:
            return Ci.PENDING
        if results - PASSED:
            return Ci.RED
        return Ci.GREEN if "SUCCESS" in results else Ci.NONE

    @property
    def failed(self) -> tuple[Check, ...]:
        """The checks that ended badly.

        Returns:
            Those checks.
        """
        return tuple(c for c in self.checks if c.result not in PASSED | WAITING)


def _program() -> str:
    """The `gh` of the project, the one its PR step uses."""
    return _config.load(Path.cwd()).gh


def _gh(*args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            [_program(), *args], capture_output=True, text=True, check=False, timeout=TIMEOUT
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Halt(f"gh {args[0]} failed: {one_line(str(exc))}", "look at the PR") from exc


def _require(res: subprocess.CompletedProcess[str], what: str) -> None:
    if res.returncode != 0:
        said = one_line(res.stderr or res.stdout)
        raise Halt(f"gh {what} failed: {said}", "look at the PR on GitHub")


def _check(raw: dict[str, Any]) -> Check:
    """A check run has a status and a conclusion; a commit status, only a state."""
    if "state" in raw:
        result = str(raw["state"])
    else:
        result = str(raw["conclusion"] or "") if raw["status"] == "COMPLETED" else ""
    name = one_line(str(raw.get("name") or raw.get("context") or "?"))
    return Check(name, result, str(raw.get("detailsUrl") or raw.get("targetUrl") or ""))


def _parse(text: str) -> PullRequest:
    try:
        raw = json.loads(text)
        own = not raw["isCrossRepository"]
        found = PullRequest(
            number=int(raw["number"]),
            state=str(raw["state"]),
            head=str(raw["headRefOid"]),
            base=str(raw["baseRefName"]),
            url=str(raw["url"]),
            merge_state="DRAFT" if raw["isDraft"] else str(raw["mergeStateStatus"]),
            checks=tuple(_check(check) for check in raw["statusCheckRollup"] or ()),
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise Halt("gh pr view gave an answer that is not a PR", "look at the PR") from exc
    if not own:
        raise Halt(f"PR #{found.number} comes from a fork", "look at the PR on GitHub")
    return found


def view(which: str) -> PullRequest | None:
    """A PR.

    Args:
        which: its number, or its branch.
    Returns:
        The PR, or None when GitHub says there is none.
    """
    res = _gh("pr", "view", which, "--json", FIELDS)
    if res.returncode != 0 and NO_PR in res.stderr:
        return None
    _require(res, "pr view")
    return _parse(res.stdout)


def rerun(pr: PullRequest) -> bool:
    """Run the failed jobs of GitHub Actions again.

    Args:
        pr: the PR.
    Returns:
        False when some failed check is not of GitHub Actions.
    """
    runs = [RE_RUN.search(check.url) for check in pr.failed]
    if not runs or not all(runs):
        return False
    for run in sorted({found.group(1) for found in runs if found}):
        _require(_gh("run", "rerun", run, "--failed"), "run rerun")
    return True


def merge(pr: PullRequest) -> None:
    """Merge the PR with a merge commit, only if its head is still the one that was green.

    Args:
        pr: the PR.
    """
    res = _gh("pr", "merge", str(pr.number), "--merge", "--match-head-commit", pr.head)
    _require(res, "pr merge")
