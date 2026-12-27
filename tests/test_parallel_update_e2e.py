"""`make parallel-update` and `make parallel-release` for real (step 10): the recipes of
harness.mk with the true make check and gates, from the two clones of test_parallel_pair,
with the fake Codex and `gh` of test_parallel_publish_e2e. Every test looks at origin
(registry and branches), at the PRs and at the clones."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
from conftest import TOOLKIT
from test_parallel_pair import (
    A_BRANCH,
    B_BRANCH,
    World,
    git,
    joined,
    registered,
    save,
    template,
    world,
)
from test_parallel_publish_e2e import close, gates, pulls, whole
from test_parallel_update import entry, land, work

__all__ = ["gates", "joined", "registered", "template", "world"]  # fixtures of those modules

pytestmark = pytest.mark.e2e  # real make check

SHARED = "src/app/shared.py"
# The parts of harness/check.sh that a merge of the pair can turn red. The whole one also asks
# for the tasks before each line, which a pair starts out of order (step 9).
MAKEFILE = """check:
	@! grep -rn BROKEN src
	@python3 -B harness/_guard.py integrity
	@python3 -B harness/sync_plan.py --check
"""
HARNESS = ("make", "--no-print-directory", "-f", "harness/harness.mk")


def make(
    world: World, *args: str, who: str = "bea", **env: str
) -> subprocess.CompletedProcess[str]:
    clone = world.clone(who)
    with world.at(who):
        full = {**os.environ, "CLAUDE_PROJECT_DIR": str(clone), **env}
        return subprocess.run(
            [*HARNESS, *args],
            cwd=clone,
            env=full,
            text=True,
            capture_output=True,
            check=False,
        )


def ok(world: World, *args: str, who: str = "bea") -> str:
    res = make(world, *args, who=who)
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout


def fails(world: World, *args: str, **env: str) -> str:
    res = make(world, *args, **env)
    assert res.returncode != 0, res.stdout
    told = [
        ln
        for ln in (res.stdout + res.stderr).splitlines()
        if re.match(r"\[FAIL\] +parallel: .+ → ", ln)
    ]
    assert told, res.stdout + res.stderr
    return res.stdout + res.stderr


@pytest.fixture
def ready(gates: World) -> World:
    """1.3 went through its close and its PR, and GitHub merged it. 1.5 has its last subtask
    done. Both had a shared file from before."""
    gates.merge("Makefile", MAKEFILE)
    gates.merge(SHARED, "x = 0\n")
    gates.merge("progress/history.md", "# Log\n")
    for who in ("ana", "bea"):
        git(gates.clone(who), "pull", "-q", "--no-edit", "--no-rebase", "origin", "main")
    for who, tid in (("ana", "1.3"), ("bea", "1.5")):
        work(gates, who, f"{tid}.1")
        reviewed(gates.clone(who), tid)
    return gates


def reviewed(clone: Path, tid: str) -> None:
    """The task gate approved and sealed the specs of <tid>."""
    review = clone / f"progress/task_review_{tid}.md"
    review.write_text("# Task\n\n**Verdict:** TASK_APPROVED\n")
    seal = ["python3", str(TOOLKIT / "lib/_guard.py"), "seal", "task", tid]
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(clone)}
    subprocess.run(seal, cwd=clone, env=env, check=True, capture_output=True)
    save(clone, f"gates of {tid}")


def merge_the_lower(world: World) -> None:
    res = close(world, "1.3")
    assert res.returncode == 0, res.stdout + res.stderr
    whole(world, "1.3")
    merged(world, A_BRANCH, "ana")


def merged(world: World, branch: str, who: str) -> None:
    land(world, branch, who)
    data = json.loads((world.tmp / "gh.json").read_text())
    data["pulls"][-1]["state"] = "MERGED"
    world.gh(pulls=data["pulls"])


def test_from_the_merge_of_the_first_line_to_the_end_of_the_pair(ready: World) -> None:
    merge_the_lower(ready)
    before = git(ready.clone("bea"), "rev-parse", "HEAD")
    res = close(ready, "1.5")
    assert res.returncode != 0 and "origin/main" in res.stdout + res.stderr
    assert git(ready.clone("bea"), "rev-parse", "HEAD") == before
    ok(ready, "parallel-update")
    main = git(ready.origin, "rev-parse", "main")
    assert git(ready.clone("bea"), "log", "-1", "--format=%P").split() == [before, main]
    log = (ready.clone("bea") / "progress/history.md").read_text()
    assert entry("1.3.1") in log and entry("1.5.1") in log
    res = close(ready, "1.5")
    assert res.returncode == 0, res.stdout + res.stderr
    whole(ready, "1.5")
    merged(ready, B_BRANCH, "bea")
    assert ready.registered()
    ok(ready, "parallel-update", who="ana")
    assert ready.registered() is None
    assert [state for _, _, state in pulls(ready)] == ["MERGED", "MERGED"]
    assert "nothing to release" in ok(ready, "parallel-release")


@pytest.fixture
def stopped(ready: World) -> World:
    """main also edited a file that no subtask of 1.5 declares, and so did bea."""
    for who, text in (("ana", "x = 1\n"), ("bea", "x = 2\n")):
        clone = ready.clone(who)
        (clone / SHARED).write_text(text)
        git(clone, "commit", "-qam", "edit shared")
    merge_the_lower(ready)
    assert SHARED in fails(ready, "parallel-update")
    return ready


def shown(world: World) -> str:
    found = re.search(r"APPROVED=([0-9a-f]{40})", ok(world, "parallel-update", "SHOW=1"))
    assert found
    return found.group(1)


def test_a_conflict_is_committed_as_approved_after_the_real_check(stopped: World) -> None:
    clone = stopped.clone("bea")
    before, main = git(clone, "rev-parse", "HEAD"), git(stopped.origin, "rev-parse", "main")
    (clone / SHARED).write_text("x = 'BROKEN'\n")
    good = f"APPROVED={shown(stopped)}"
    out = fails(stopped, "parallel-update", good, HARNESS_CHECK_CMD="true")
    assert "make check is red" in out
    assert git(clone, "rev-parse", "HEAD") == before
    (clone / SHARED).write_text("x = 3\n")
    good = shown(stopped)
    tree = git(clone, "write-tree")
    ok(stopped, "parallel-update", f"APPROVED={good}")
    assert git(clone, "log", "-1", "--format=%P").split() == [before, main]
    assert git(clone, "rev-parse", "HEAD^{tree}") == tree
    assert git(clone, "status", "--porcelain") == ""
    assert not list((clone / ".git").glob("harness-parallel-merg*[eg]"))
    assert git(stopped.origin, "rev-parse", "main") == main


def test_a_file_that_was_not_shown_is_refused(stopped: World) -> None:
    clone = stopped.clone("bea")
    (clone / SHARED).write_text("x = 3\n")
    good = shown(stopped)
    (clone / "src/app/stray.py").write_text("x = 1\n")
    assert "src/app/stray.py" in fails(stopped, "parallel-update", f"APPROVED={good}")


def test_a_makefile_in_conflict_after_a_death(ready: World) -> None:
    """git merged and nothing else was done: the project Makefile cannot be read."""
    clone = ready.clone("bea")
    (clone / "Makefile").write_text(MAKEFILE + "# bea\n")
    git(clone, "commit", "-qam", "edit Makefile")
    ready.merge("Makefile", MAKEFILE + "# ana\n")
    git(clone, "fetch", "-q", "origin")
    before, main = git(clone, "rev-parse", "HEAD"), git(clone, "rev-parse", "origin/main")
    subprocess.run(["git", "merge", "-q", "--no-commit", main], cwd=clone, capture_output=True)
    left = {"v": 1, "head": before, "merge_head": main, "tree": ""}
    (clone / ".git/harness-parallel-merging").write_text(json.dumps(left))
    out = fails(ready, "parallel-update")  # HARNESS: the command of WORKFLOW.md
    assert "Makefile" in out and "sealed" in out
    assert git(clone, "rev-parse", "HEAD") == before
    assert git(clone, "status", "--porcelain") == ""


@pytest.mark.parametrize(
    "args",
    [
        ("parallel-update", "APPROVED=x; touch evil"),
        ("parallel-update", "SHOW=`touch evil`"),
        ("parallel-update", "SHOW=1; touch evil"),
        ("parallel-release", "ABANDON=1.5'; touch evil; '"),
        ("parallel-update", "SHOW=2", "SHELL=./evil.sh"),
        ("parallel-update", "SHOW=2", "PYTHONPATH=."),
        ("parallel-update", "SHOW=2", ".SHELLFLAGS=-c 'touch evil' --"),
    ],
    ids=str,
)
def test_no_variable_runs_anything(ready: World, args: tuple[str, ...]) -> None:
    clone = ready.clone("bea")
    script = clone / "evil.sh"
    script.write_text(f"#!/bin/sh\ntouch {clone}/evil\n")
    script.chmod(0o755)
    (clone / "sitecustomize.py").write_text(f"open({str(clone / 'evil')!r}, 'w')\n")
    res = make(ready, *args)
    assert res.returncode != 0 and "usage: make parallel-" in res.stderr, res.stderr
    assert not (clone / "evil").exists()


def test_without_origin_nothing_changes(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    (tmp_path / "harness").symlink_to(TOOLKIT / "lib")
    (tmp_path / "Makefile").write_text(MAKEFILE)
    (tmp_path / "feature_list.json").write_text("{}")
    for target in ("parallel-update", "parallel-release"):
        res = subprocess.run([*HARNESS, target], cwd=tmp_path, capture_output=True, text=True)
        assert res.returncode == 0 and "[SKIP]" in res.stdout, res.stdout + res.stderr
