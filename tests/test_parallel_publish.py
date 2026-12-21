"""Publish a line of the pair (step 8c of the parallel design).

Same world as test_parallel_pair: a bare origin, ana (1.3) and bea (1.5), each in a clone of
her own with the pair joined. The fake `gh` here knows whole PRs (state and head), because
what frees the only PR of the pair is what GitHub says. Every test ends in `holds`: `pr` in
the registry of origin, the branches of origin, the PRs and the tree of both clones.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import _contract
import _oracle
import _parallel
import _parallel_lock
import _parallel_publish as publish
import _parallel_registry as registry
import _parallel_task
import _pr
import _verdict
import pytest
from conftest import TOOLKIT
from test_parallel_pair import (
    A_BRANCH,
    B_BRANCH,
    World,
    crash_after,
    git,
    joined,
    once_before,
    registered,
    save,
    template,
    world,
)
from test_parallel_registry import Crash

__all__ = ["joined", "registered", "template", "world"]  # fixtures of the module of the pair

FAKE_GH = """#!/usr/bin/env python3
import json, os, sys

path = os.environ["FAKE_GH_STATE"]
state = json.loads(open(path).read())
args = sys.argv[1:]
if state.get("fail"):
    sys.exit("gh: network down")
pulls = state.get("pulls", [])
if args[:2] == ["pr", "list"]:
    if "--head" in args:
        head = args[args.index("--head") + 1]
        pulls = [p for p in pulls if p["headRefName"] == head]
    if state.get("blind"):  # the list is late to show the PRs there are
        pulls = []
    if args[args.index("--state") + 1] == "open":
        pulls = [p for p in pulls if p["state"] == "OPEN"]
    fields = args[args.index("--json") + 1].split(",")
    print(json.dumps([{f: p[f] for f in fields} for p in pulls]))
elif args[:2] == ["pr", "view"]:
    if state.get("no_view"):
        sys.exit("HTTP 502")
    found = [p for p in pulls if str(p["number"]) == args[2]]
    if not found:
        sys.exit("GraphQL: Could not resolve to a PullRequest with the number of " + args[2])
    fields = args[args.index("--json") + 1].split(",")
    print(json.dumps({f: found[0][f] for f in fields}))
elif args[:2] == ["api", "user"]:
    print(os.environ["FAKE_GH_ME"])
else:
    sys.exit("fake gh: unsupported " + " ".join(args))
"""
WHO = {"1.3": ("ana", A_BRANCH), "1.5": ("bea", B_BRANCH)}


def trio(tid: str) -> list[str]:
    return [
        f"progress/review_history/{tid}.md",
        f"progress/task_close_{tid}.md",
        f"progress/verdict_task_close_{tid}.md.sha256",
    ]


MATRIX = """
## Traceability

| Point | Test | Status |
|---|---|---|
| goal | t.py::test_x | met |
"""


def approve(
    world: World, tid: str, verdict: str = "TASK_CLOSE_APPROVED", matrix: str = MATRIX
) -> None:
    """What the task-close gate leaves in the tree: verdict, receipt and history."""
    who, _ = WHO[tid]
    with world.at(who):
        rel = _verdict.verdict_path("task-close", tid)
        data = f"# Task close\n\n**Verdict:** {verdict}\n{matrix}".encode()
        Path(rel).write_bytes(data)
        line = _verdict.receipt_line(hashlib.sha256(data).hexdigest(), rel, "task-close")
        Path(_verdict.receipt_rel(rel)).write_bytes(line)
        assert _pr.record("task-close", tid, rel) == 0


def run(world: World, command: str, tid: str, *more: str) -> tuple[int, str, str]:
    who, _ = WHO[tid]
    world.capsys.readouterr()
    world.patch.setattr(_oracle, "ROOT", world.clone(who).resolve())
    world.patch.setattr(_contract, "ROOT", world.clone(who).resolve())
    with world.at(who):
        rc = publish.main([command, tid, *more])
    out, err = world.capsys.readouterr()
    return rc, out.strip(), err


def ok(world: World, command: str, tid: str, *more: str) -> str:
    rc, out, err = run(world, command, tid, *more)
    assert rc == 0, err
    return out


def fails(world: World, command: str, tid: str, *more: str) -> str:
    rc, out, err = run(world, command, tid, *more)
    assert (rc, out) == (1, ""), err
    assert re.fullmatch(r"(\[FAIL\] +parallel: .+ → .+\n)+", err), err
    return err


def head(world: World, tid: str) -> str:
    return git(world.clone(WHO[tid][0]), "rev-parse", "HEAD")


def pull(world: World, tid: str, state: str = "OPEN", oid: str = "", **more: Any) -> None:
    """A PR of the branch of <tid>, on top of the ones there are."""
    data = json.loads((world.tmp / "gh.json").read_text())
    made: dict[str, Any] = {
        "headRefName": WHO[tid][1],
        "headRefOid": oid or head(world, tid),
        "state": state,
    }
    made |= {"isCrossRepository": False, "number": len(data.get("pulls", [])) + 1, **more}
    world.gh(pulls=[*data.get("pulls", []), made])


def opens(world: World, tid: str) -> None:
    """gh creates the PR of <tid> and the gate says it."""
    pull(world, tid)
    ok(world, "seen", tid, str(len(pulls(world))))


def ends(world: World, state: str) -> None:
    data = json.loads((world.tmp / "gh.json").read_text())
    data["pulls"][-1]["state"] = state
    world.gh(pulls=data["pulls"])


def pulls(world: World) -> list[tuple[str, str]]:
    data = json.loads((world.tmp / "gh.json").read_text())
    return [(p["headRefName"], p["state"]) for p in data.get("pulls", [])]


def holds(world: World, pr: tuple[str, str] | None, *extra: str, number: int = 1) -> None:
    """Origin has the pair, its two lines active, `pr` (line, state) with the exact head,
    branch and token of its line (<number> when it is open), and no ref nobody asked for.
    No clone has anything left in its tree."""
    found = world.registered()
    assert found and [line.state for line in found.lines] == ["active", "active"]
    if pr is None:
        assert found.pr is None
    else:
        tid, state = pr
        who, branch = WHO[tid]
        assert found.pr == registry.PullRequest(
            *(tid, world.token(who, tid), branch, head(world, tid), state),
            number=number if state == "open" else None,
        )
    refs = set(git(world.origin, "for-each-ref", "--format=%(refname)").splitlines())
    assert refs == {"refs/heads/main", registry.REF, *extra}
    for who in ("ana", "bea"):
        assert git(world.clone(who), "status", "--porcelain") == "", who
        assert git(world.clone(who), "for-each-ref", "refs/tags") == "", who


@pytest.fixture
def ready(joined: World) -> World:
    """Both tasks closed and committed. The lock between them has its own tests."""
    (joined.tmp / "bin/gh").write_text(FAKE_GH)
    joined.patch.setattr(publish, "close_lock_problems", lambda line, found: [])
    for tid in WHO:
        approve(joined, tid)
        assert ok(joined, "publish", tid) == tid
    return joined


# ── publish: the commit of the trio ──────────────────────────────────────────


def test_publish_commits_exactly_the_trio(joined: World) -> None:
    before = head(joined, "1.3")
    approve(joined, "1.3")
    assert ok(joined, "publish", "1.3") == "1.3"  # what the gate opens the PR of
    ana = joined.clone("ana")
    assert git(ana, "rev-parse", "HEAD^") == before
    assert git(ana, "diff", "--name-only", "HEAD^", "HEAD").splitlines() == trio("1.3")
    assert git(ana, "log", "-1", "--format=%s") == "chore(parallel): close task 1.3 [1.3]"
    assert "Co-Authored-By" not in git(ana, "log", "-1", "--format=%B")
    holds(joined, None)


def test_publish_again_commits_nothing(joined: World) -> None:
    approve(joined, "1.3")
    ok(joined, "publish", "1.3")
    done = head(joined, "1.3")
    assert ok(joined, "publish", "1.3") == "1.3"
    assert head(joined, "1.3") == done
    holds(joined, None)


@pytest.mark.parametrize("text", ["[git]\nauto_pr = false\n", "[pr]\nauto = false\n"])
def test_without_auto_pr_it_only_commits(joined: World, text: str) -> None:
    ana = joined.clone("ana")
    with (ana / "harness.toml").open("a") as out:
        out.write(text)
    save(ana, "config")
    approve(joined, "1.3")
    assert ok(joined, "publish", "1.3") == ""
    assert git(ana, "diff", "--name-only", "HEAD^", "HEAD").splitlines() == trio("1.3")
    holds(joined, None)


def test_publish_leaves_the_rest_of_the_tree_and_the_index_alone(joined: World) -> None:
    ana = joined.clone("ana")
    approve(joined, "1.3")
    (ana / "staged.txt").write_text("x\n")
    git(ana, "add", "staged.txt")
    (ana / "loose.txt").write_text("x\n")
    ok(joined, "publish", "1.3")
    assert git(ana, "diff", "--name-only", "HEAD^", "HEAD").splitlines() == trio("1.3")
    assert git(ana, "status", "--porcelain").splitlines() == ["A  staged.txt", "?? loose.txt"]


@pytest.mark.parametrize("step", ["read-tree", "commit-tree", "update-ref"])
def test_a_switch_of_branch_never_gets_the_close_on_the_other(joined: World, step: str) -> None:
    ana, before = joined.clone("ana"), head(joined, "1.3")
    git(ana, "branch", "elsewhere")
    approve(joined, "1.3")
    real = publish._git
    done: list[str] = []

    def switches(*args: str, index: str = "") -> str:
        if args[0] == step and not done:
            done.append(step)
            git(ana, "switch", "-q", "elsewhere")
        return real(*args, index=index)

    joined.patch.setattr(publish, "_git", switches)
    run(joined, "publish", "1.3")
    assert done and git(ana, "rev-parse", "elsewhere") == before


@pytest.mark.parametrize("matrix", ["", MATRIX.replace("met", "gap"), MATRIX.replace("met", "?")])
def test_an_approval_that_the_gate_would_not_accept(joined: World, matrix: str) -> None:
    before = head(joined, "1.3")
    approve(joined, "1.3", matrix=matrix)
    assert "matrix" in fails(joined, "publish", "1.3")
    assert head(joined, "1.3") == before


@pytest.mark.parametrize(
    ("step", "own"),
    [
        *(("read-tree", True), ("add", True), ("write-tree", True)),
        *(("commit-tree", False), ("add", False), ("update-ref", False)),
    ],
)
def test_publish_goes_on_after_a_crash(joined: World, step: str, own: bool) -> None:
    """<own>: the step works on the index of the commit, not on that of the worktree."""
    ana = joined.clone("ana")
    approve(joined, "1.3")
    (ana / "staged.txt").write_text("of a person\n")
    git(ana, "add", "staged.txt")
    before, real = head(joined, "1.3"), publish._git

    def dies(*args: str, index: str = "") -> str:
        out = real(*args, index=index)
        if (args[0], bool(index)) == (step, own):
            raise Crash
        return out

    with joined.patch.context() as patch, pytest.raises(Crash):
        patch.setattr(publish, "_git", dies)
        run(joined, "publish", "1.3")
    assert ok(joined, "publish", "1.3") == "1.3"
    assert git(ana, "rev-parse", "HEAD^") == before
    assert git(ana, "diff", "--name-only", "HEAD^", "HEAD").splitlines() == trio("1.3")
    assert git(ana, "status", "--porcelain") == "A  staged.txt"
    git(ana, "rm", "-q", "-f", "staged.txt")
    holds(joined, None)


def rejected(world: World) -> None:
    approve(world, "1.3", "CHANGES_REQUESTED")


def edited(world: World) -> None:
    approve(world, "1.3")
    with (world.clone("ana") / trio("1.3")[1]).open("a") as out:
        out.write("one more line\n")


def no_receipt(world: World) -> None:
    approve(world, "1.3")
    (world.clone("ana") / trio("1.3")[2]).unlink()


def no_history(world: World) -> None:
    approve(world, "1.3")
    (world.clone("ana") / trio("1.3")[0]).unlink()


def cut_history(world: World) -> None:
    """The gate died while it was writing the round of the approval."""
    approve(world, "1.3")
    path = world.clone("ana") / trio("1.3")[0]
    path.write_text(path.read_text().rpartition("| goal")[0])


@pytest.mark.parametrize(
    ("spoil", "why"),
    [
        (lambda world: None, "TASK_CLOSE_APPROVED"),
        (rejected, "TASK_CLOSE_APPROVED"),
        (edited, "receipt"),
        (no_receipt, "receipt"),
        (no_history, "review history"),
        (cut_history, "review history"),
    ],
)
def test_publish_needs_a_whole_approved_close(joined: World, spoil: Any, why: str) -> None:
    before = head(joined, "1.3")
    spoil(joined)
    assert why in fails(joined, "publish", "1.3")
    assert head(joined, "1.3") == before


def test_an_executable_file_is_not_committed(joined: World) -> None:
    approve(joined, "1.3")
    before = head(joined, "1.3")
    path = joined.clone("ana") / trio("1.3")[0]
    path.chmod(0o755)
    assert "chmod 644" in fails(joined, "publish", "1.3")
    assert head(joined, "1.3") == before
    path.chmod(0o644)
    ok(joined, "publish", "1.3")
    holds(joined, None)


def test_publish_on_another_branch_commits_nothing(joined: World) -> None:
    approve(joined, "1.3")
    git(joined.clone("ana"), "switch", "-q", "-c", "other")
    assert A_BRANCH in fails(joined, "publish", "1.3")
    assert git(joined.clone("ana"), "log", "-1", "--format=%s") != "chore(parallel): close"


@pytest.mark.parametrize(
    ("name", "script"),
    [
        ("pre-commit", "echo x > extra.txt && git add extra.txt"),
        ("pre-commit", "git rm -q --cached progress/review_history/1.3.md"),
        ("commit-msg", 'echo changed > "$1"'),
    ],
)
def test_no_hook_changes_the_commit_of_the_close(joined: World, name: str, script: str) -> None:
    approve(joined, "1.3")
    ana, before = joined.clone("ana"), head(joined, "1.3")
    hook = ana / ".git/hooks" / name
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\n{script}\n")
    hook.chmod(0o755)
    ok(joined, "publish", "1.3")
    assert git(ana, "rev-parse", "HEAD^") == before
    assert git(ana, "diff", "--name-only", "HEAD^", "HEAD").splitlines() == trio("1.3")
    assert git(ana, "log", "-1", "--format=%s") == "chore(parallel): close task 1.3 [1.3]"
    holds(joined, None)


def test_what_git_stores_is_what_is_checked(joined: World) -> None:
    """The history differs from HEAD only in what git normalizes: that is not a change."""
    ana = joined.clone("ana")
    approve(joined, "1.3")
    text = (ana / trio("1.3")[0]).read_text()
    git(ana, "add", trio("1.3")[0])
    git(ana, "commit", "-qm", "the history alone")
    git(ana, "config", "core.autocrlf", "input")
    (ana / trio("1.3")[0]).write_bytes(text.replace("\n", "\r\n").encode())
    before = head(joined, "1.3")
    assert "three files" in fails(joined, "publish", "1.3")
    assert head(joined, "1.3") == before


def test_the_receipt_is_of_the_bytes_that_git_stores(joined: World) -> None:
    ana, before = joined.clone("ana"), head(joined, "1.3")
    approve(joined, "1.3")
    (ana / ".git/info/attributes").write_text("progress/task_close_*.md filter=crlf\n")
    git(ana, "config", "filter.crlf.clean", "sed '1s/$/\\r/'")
    assert "receipt" in fails(joined, "publish", "1.3")
    assert head(joined, "1.3") == before


def test_a_local_replacement_adds_nothing_to_the_commit(joined: World) -> None:
    """This clone sees its HEAD through `git replace`; the others will not."""
    ana, before = joined.clone("ana"), head(joined, "1.3")
    (ana / "extra.txt").write_text("x\n")
    save(ana, "extra")
    git(ana, "replace", before, head(joined, "1.3"))
    git(ana, "--no-replace-objects", "reset", "-q", "--hard", before)
    approve(joined, "1.3")
    ok(joined, "publish", "1.3")
    changed = git(ana, "--no-replace-objects", "diff", "--name-only", before, "HEAD")
    assert changed.splitlines() == trio("1.3")


def test_a_commit_of_somebody_else_is_never_undone(joined: World) -> None:
    approve(joined, "1.3")
    ok(joined, "publish", "1.3")
    ana = joined.clone("ana")
    (ana / "extra.txt").write_text("x\n")
    git(ana, "add", "-A")
    git(ana, "commit", "-q", "--amend", "--no-edit")
    amended = head(joined, "1.3")
    ok(joined, "publish", "1.3")
    assert head(joined, "1.3") == amended


def test_publish_gives_back_the_claim_that_a_crash_left(joined: World) -> None:
    """The gate died between the approval and the release of claim/task-1.3."""
    tag = "refs/tags/claim/task-1.3"
    with joined.at("ana"):
        assert _parallel_task.main(["claim", "1.3"]) == 0
    assert git(joined.origin, "for-each-ref", tag)
    approve(joined, "1.3")
    ok(joined, "publish", "1.3")
    assert not git(joined.origin, "for-each-ref", tag)


def test_the_same_approval_again_is_nothing_new(joined: World) -> None:
    approve(joined, "1.3")
    ok(joined, "publish", "1.3")
    done = head(joined, "1.3")
    approve(joined, "1.3")
    approve(joined, "1.3")
    assert ok(joined, "publish", "1.3") == "1.3"
    assert head(joined, "1.3") == done
    holds(joined, None)


def test_a_crash_while_the_history_goes_back_is_recovered(joined: World) -> None:
    approve(joined, "1.3")
    ok(joined, "publish", "1.3")
    done, history = head(joined, "1.3"), joined.clone("ana") / trio("1.3")[0]
    approve(joined, "1.3")
    again = history.read_bytes()

    def dies(*args: object) -> None:
        raise Crash

    with joined.patch.context() as patch, pytest.raises(Crash):
        patch.setattr(os, "rename", dies)
        patch.setattr(os, "replace", dies)
        run(joined, "publish", "1.3")
    assert history.read_bytes() == again
    assert ok(joined, "publish", "1.3") == "1.3"
    assert head(joined, "1.3") == done
    holds(joined, None)


def test_a_crash_while_a_round_is_recorded_keeps_the_rounds_before(joined: World) -> None:
    approve(joined, "1.3", "CHANGES_REQUESTED")
    folder = joined.clone("ana") / "progress/review_history"
    history = folder / "1.3.md"
    before = history.read_bytes()

    def dies(*args: object) -> None:
        raise Crash

    with joined.patch.context() as patch, pytest.raises(Crash):
        patch.setattr(os, "rename", dies)
        approve(joined, "1.3")
    assert history.read_bytes() == before
    approve(joined, "1.3")
    assert history.read_bytes().startswith(before)
    rounds = re.findall(r"^## Round (\d+): task-close gate, (\S+)", history.read_text(), re.M)
    assert rounds == [("1", "CHANGES_REQUESTED"), ("2", "TASK_CLOSE_APPROVED")]
    assert ok(joined, "publish", "1.3") == "1.3"  # and nothing else is left in the tree
    holds(joined, None)


def test_a_rejected_round_before_the_same_approval_is_not_lost(joined: World) -> None:
    approve(joined, "1.3")
    ok(joined, "publish", "1.3")
    done = head(joined, "1.3")
    approve(joined, "1.3", "CHANGES_REQUESTED")
    approve(joined, "1.3")
    path = joined.clone("ana") / trio("1.3")[0]
    text = path.read_text()
    assert trio("1.3")[0] in fails(joined, "publish", "1.3")
    assert (head(joined, "1.3"), path.read_text()) == (done, text)


# ── no pair: as before ───────────────────────────────────────────────────────


@pytest.mark.parametrize("command", ["ready", "publish", "opened", "drop"])
def test_without_a_pair_nothing_changes(world: World, command: str) -> None:
    before = head(world, "1.3")
    assert run(world, command, "1.3") == (0, "", "")
    world.holds()
    git(world.clone("ana"), "remote", "remove", "origin")
    assert run(world, command, "1.3") == (0, "", "")
    assert head(world, "1.3") == before


def test_a_task_that_never_was_in_a_pair_closes_without_network(world: World) -> None:
    git(world.clone("ana"), "remote", "set-url", "origin", str(world.tmp / "gone.git"))
    assert run(world, "publish", "1.3") == (0, "", "")
    assert "cannot reach origin" in fails(world, "ready", "1.3")


def test_bad_arguments(world: World) -> None:
    with world.at("ana"):
        assert publish.main(["ready"]) == publish.main(["push", "1.3"]) == 2
        assert publish.main(["publish", "ISS-3"]) == 2


# ── ready: the only PR of the pair ───────────────────────────────────────────


def test_ready_reserves_the_exact_head(ready: World) -> None:
    assert ok(ready, "ready", "1.3") == f"{head(ready, '1.3')} pending"
    holds(ready, ("1.3", "pending"))


def test_the_other_line_waits_while_it_is_pending_or_open(ready: World) -> None:
    ok(ready, "ready", "1.3")
    assert "1.3" in fails(ready, "ready", "1.5")
    holds(ready, ("1.3", "pending"))
    pull(ready, "1.3")
    ok(ready, "seen", "1.3", "1")
    assert "1.3" in fails(ready, "ready", "1.5")
    holds(ready, ("1.3", "open"))


def test_two_at_once_from_two_clones_leave_one(ready: World) -> None:
    """bea reserves between the read and the push of ana."""

    def rival() -> None:
        ok(ready, "ready", "1.5")
        ready.patch.setattr(_oracle, "ROOT", ready.clone("ana").resolve())
        ready.patch.setattr(_contract, "ROOT", ready.clone("ana").resolve())

    once_before(ready, registry, "_push", rival)
    assert "1.5" in fails(ready, "ready", "1.3")
    holds(ready, ("1.5", "pending"))


def test_ready_publishes_the_footprint_the_line_has_now(ready: World) -> None:
    ana = ready.clone("ana")
    (ana / "src/app").mkdir(parents=True, exist_ok=True)
    (ana / "src/app/late.py").write_text("x = 1\n")
    save(ana, "late")
    ok(ready, "ready", "1.3")
    assert "src/app/late.py" in ready.entry("1.3").files
    holds(ready, ("1.3", "pending"))


def test_ready_again_after_more_commits_moves_the_head(ready: World) -> None:
    ok(ready, "ready", "1.3")
    pull(ready, "1.3")
    ok(ready, "seen", "1.3", "1")
    (ready.clone("ana") / "README.md").write_text("more\n")
    save(ready.clone("ana"), "more")
    assert ok(ready, "ready", "1.3") == f"{head(ready, '1.3')} open"
    holds(ready, ("1.3", "open"))


# ── ready: what it refuses ───────────────────────────────────────────────────


def test_a_task_publishes_only_with_its_close_committed(joined: World) -> None:
    (joined.tmp / "bin/gh").write_text(FAKE_GH)
    assert "1.3" in fails(joined, "ready", "1.3")
    holds(joined, None)
    approve(joined, "1.3")
    assert "review_with_codex.sh pr 1.3" in fails(joined, "ready", "1.3")
    ok(joined, "publish", "1.3")
    ok(joined, "ready", "1.3")
    holds(joined, ("1.3", "pending"))


def test_the_lock_of_the_pair_decides_before_the_pr(ready: World) -> None:
    seen = []

    def lock(line: str, found: registry.Registry) -> list[_parallel.Refusal]:
        seen.append((line, found.line("1.3") is not None))
        return [_parallel.Refusal("the lower one is open", "wait")]

    ready.patch.setattr(publish, "close_lock_problems", lock)
    assert "the lower one is open → wait" in fails(ready, "ready", "1.5")
    assert seen == [("1.5", True)]
    holds(ready, None)


def test_the_higher_task_waits_for_the_merge_of_the_lower_one(ready: World) -> None:
    """With the real lock: the verdict and the receipt of 1.3 have to be in main."""
    ready.patch.setattr(publish, "close_lock_problems", _parallel_lock.close_lock_problems)
    assert "it closes before 1.5" in fails(ready, "ready", "1.5")
    holds(ready, None)
    ok(ready, "ready", "1.3")
    opens(ready, "1.3")
    git(ready.origin, "fetch", "-q", str(ready.clone("ana")), f"{A_BRANCH}:main")
    ends(ready, "MERGED")
    bea = ready.clone("bea")  # the conflict of the ledger is for `update` (step 10)
    git(bea, "pull", "-q", "--no-edit", "--no-rebase", "-X", "ours", "origin", "main")
    ok(ready, "ready", "1.5")
    holds(ready, ("1.5", "pending"))


def test_head_must_have_the_main_of_origin_now(ready: World) -> None:
    ready.merge("other.txt", "main moved on\n")
    assert "origin/main" in fails(ready, "ready", "1.3")
    holds(ready, None)
    git(ready.clone("ana"), "merge", "-q", "--no-edit", "origin/main")
    ok(ready, "ready", "1.3")
    holds(ready, ("1.3", "pending"))


def test_a_clash_with_the_other_line_is_refused(ready: World) -> None:
    for who in ("ana", "bea"):
        path = ready.clone(who) / "src/app/both.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x = 1\n")
        save(ready.clone(who), "both")
    ok(ready, "ready", "1.5")
    ok(ready, "drop", "1.5")
    assert "src/app/both.py" in fails(ready, "ready", "1.3")
    holds(ready, None)


def test_a_global_path_in_the_real_diff_is_refused(ready: World) -> None:
    (ready.clone("ana") / "pyproject.toml").write_text("[project]\n")
    save(ready.clone("ana"), "global")
    assert "pyproject.toml" in fails(ready, "ready", "1.3")
    holds(ready, None)


def test_only_the_clone_with_the_token_publishes(ready: World) -> None:
    (ready.clone("ana") / ".git/harness-parallel-1.3").unlink()
    assert "1.3" in fails(ready, "ready", "1.3")
    found = ready.registered()
    assert found and found.pr is None


def test_the_id_of_another_task_does_not_publish_a_branch_of_the_pair(ready: World) -> None:
    with ready.at("ana"):
        assert publish.main(["ready", "1.4"]) == 1
    assert "1.3" in ready.capsys.readouterr().err
    git(ready.clone("ana"), "switch", "-q", "-c", "elsewhere")
    with ready.at("ana"):
        assert publish.main(["ready", "1.4"]) == 0
    git(ready.clone("ana"), "switch", "-q", A_BRANCH)
    holds(ready, None)


@pytest.mark.parametrize("command", ["publish", "ready", "opened", "drop"])
def test_one_attempt_of_a_line_at_a_time(ready: World, command: str) -> None:
    ok(ready, "ready", "1.3")
    path = ready.clone("ana") / ".git/harness-parallel-1.3.pr"
    with path.open("a") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        assert "running" in fails(ready, command, "1.3")
    holds(ready, ("1.3", "pending"))
    if command == "opened":
        pull(ready, "1.3")
    ok(ready, command, "1.3")


def test_an_unreadable_origin_or_github_refuses(ready: World) -> None:
    ready.gh(fail=True)
    fails(ready, "ready", "1.3")
    holds(ready, None)
    ready.gh(fail=False)
    git(ready.clone("ana"), "remote", "set-url", "origin", str(ready.tmp / "gone.git"))
    assert "cannot reach origin" in fails(ready, "ready", "1.3")
    git(ready.clone("ana"), "remote", "set-url", "origin", str(ready.origin))
    holds(ready, None)


def test_a_line_closed_in_main_has_nothing_to_publish(ready: World) -> None:
    ready.close("1.3")
    git(ready.clone("ana"), "fetch", "-q", "origin")
    git(ready.clone("ana"), "merge", "-q", "-X", "ours", "--no-edit", "origin/main")
    assert "closed in origin/main" in fails(ready, "ready", "1.3")
    found = ready.registered()
    assert found and found.pr is None


# ── what frees the PR ────────────────────────────────────────────────────────


def test_gh_failed_after_creating_it_and_the_owner_finds_it_open(ready: World) -> None:
    ok(ready, "ready", "1.3")
    pull(ready, "1.3")
    assert ok(ready, "ready", "1.3") == f"{head(ready, '1.3')} open"
    holds(ready, ("1.3", "open"))


def test_only_the_owner_says_that_a_pending_pr_is_open(ready: World) -> None:
    """Marked by the other line and closed meanwhile, it would be free while its owner,
    who reserved it as pending, still creates one."""
    ok(ready, "ready", "1.3")
    pull(ready, "1.3")
    fails(ready, "ready", "1.5")
    holds(ready, ("1.3", "pending"))


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_an_open_pr_is_over_once_merged_or_closed(ready: World, state: str) -> None:
    ok(ready, "ready", "1.3")
    opens(ready, "1.3")
    ends(ready, state)
    ok(ready, "ready", "1.5")
    holds(ready, ("1.5", "pending"))


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_a_pr_of_the_same_head_does_not_free_a_pending_one(ready: World, state: str) -> None:
    """It may be older, or go to another branch: the owner is about to create its own."""
    pull(ready, "1.3", state)
    ok(ready, "ready", "1.3")
    fails(ready, "ready", "1.5")
    holds(ready, ("1.3", "pending"))


def test_a_pending_pr_is_over_when_its_line_is_closed_in_main(ready: World) -> None:
    ok(ready, "ready", "1.3")
    ready.close("1.3")
    git(ready.clone("bea"), "pull", "-q", "--no-edit", "--no-rebase", "origin", "main")
    ok(ready, "ready", "1.5")
    holds(ready, ("1.5", "pending"))


def test_a_close_that_main_loses_while_ready_looks_at_github_proves_nothing(ready: World) -> None:
    ok(ready, "ready", "1.3")
    before = git(ready.origin, "rev-parse", "main")
    ready.close("1.3")
    git(ready.clone("bea"), "pull", "-q", "--no-edit", "--no-rebase", "origin", "main")

    def goes_back() -> None:
        git(ready.origin, "update-ref", "refs/heads/main", before)

    once_before(ready, publish, "_open_number", goes_back)
    assert "is publishing" in fails(ready, "ready", "1.5")
    holds(ready, ("1.3", "pending"))


def test_a_merge_while_ready_looks_at_github_is_seen(ready: World) -> None:
    """The PR of 1.3 merges after bea fetched main and before she asks GitHub."""
    ok(ready, "ready", "1.3")
    pull(ready, "1.3")
    ok(ready, "seen", "1.3", "1")

    def merges() -> None:
        ready.merge("other.txt", "the work of 1.3\n")
        ready.gh(pulls=[])
        pull(ready, "1.3", "MERGED")

    once_before(ready, publish, "_open_number", merges)
    assert "HEAD does not have origin/main" in fails(ready, "ready", "1.5")
    holds(ready, ("1.3", "open"))


def test_drop_after_gh_was_asked_to_create_it_needs_a_person(ready: World) -> None:
    """The answer of gh was lost and GitHub shows nothing yet: that proves nothing."""
    ok(ready, "ready", "1.3")
    ok(ready, "creating", "1.3")
    assert "drop 1.3 none" in fails(ready, "drop", "1.3")
    assert ok(ready, "ready", "1.3").endswith(" pending")  # nor does a retry forget it
    assert "drop 1.3 none" in fails(ready, "drop", "1.3")
    fails(ready, "ready", "1.5")
    holds(ready, ("1.3", "pending"))
    pull(ready, "1.3")
    assert "is open" in fails(ready, "drop", "1.3", "none")
    holds(ready, ("1.3", "open"))


def test_a_person_says_that_there_is_no_pr_and_the_next_one_starts_clean(ready: World) -> None:
    ok(ready, "ready", "1.3")
    ok(ready, "creating", "1.3")
    ok(ready, "drop", "1.3", "none")
    holds(ready, None)
    ok(ready, "ready", "1.3")
    ok(ready, "drop", "1.3")
    holds(ready, None)


def test_a_wrong_number_has_a_way_out(ready: World) -> None:
    ok(ready, "ready", "1.3")
    fails(ready, "seen", "1.3", "999")
    fails(ready, "drop", "1.3")
    ok(ready, "drop", "1.3", "none")
    holds(ready, None)
    ok(ready, "ready", "1.3")
    fails(ready, "seen", "1.3", "999")
    opens(ready, "1.3")  # the right one
    holds(ready, ("1.3", "open"))


def test_none_does_not_free_a_pr_that_nobody_can_look_at(ready: World) -> None:
    """gh said #1, origin did not record it, and now the PR does not load."""
    ok(ready, "ready", "1.3")
    pull(ready, "1.3")
    ready.gh(blind=True, no_view=True)
    fails(ready, "seen", "1.3", "1")
    assert "gh pr view failed" in fails(ready, "drop", "1.3", "none")
    holds(ready, ("1.3", "pending"))
    ready.gh(no_view=False)
    assert "is open" in fails(ready, "drop", "1.3", "none")
    holds(ready, ("1.3", "open"))


@pytest.mark.parametrize("down", [True, False])
def test_the_end_of_a_noted_pr_proves_nothing(ready: World, down: bool) -> None:
    """#1 is an old one, said by mistake: the PR of now is #2, which nobody sees yet."""
    pull(ready, "1.3", "CLOSED")
    ok(ready, "ready", "1.3")
    ok(ready, "creating", "1.3")
    pull(ready, "1.3")
    ready.gh(blind=True, fail=down)
    fails(ready, "seen", "1.3", "1")
    ready.gh(fail=False)
    assert "drop 1.3 none" in fails(ready, "drop", "1.3")
    assert ok(ready, "ready", "1.3").endswith(" pending")
    assert "drop 1.3 none" in fails(ready, "drop", "1.3")
    holds(ready, ("1.3", "pending"))
    ready.gh(blind=False)
    ok(ready, "opened", "1.3")
    holds(ready, ("1.3", "open"), number=2)


def test_the_list_does_not_put_another_pr_in_place_of_the_one_gh_said(ready: World) -> None:
    """gh said #2, which does not load, and the list still shows #1."""
    ok(ready, "ready", "1.3")
    pull(ready, "1.3")
    ready.gh(no_view=True)
    fails(ready, "seen", "1.3", "2")
    fails(ready, "opened", "1.3")
    fails(ready, "drop", "1.3", "none")
    holds(ready, ("1.3", "pending"))
    fails(ready, "seen", "1.3", "1")
    ok(ready, "opened", "1.3")
    holds(ready, ("1.3", "open"))


def test_nor_when_github_does_not_know_the_one_gh_said_yet(ready: World) -> None:
    """#2 is so new that its number does not resolve, and the list still shows #1."""
    ok(ready, "ready", "1.3")
    ok(ready, "creating", "1.3")
    pull(ready, "1.3")
    fails(ready, "seen", "1.3", "2")
    for command, more in (("opened", []), ("ready", []), ("drop", ["none"])):
        assert "is #2, and GitHub lists #1" in fails(ready, command, "1.3", *more), command
    holds(ready, ("1.3", "pending"))
    ends(ready, "CLOSED")
    pull(ready, "1.3")
    ok(ready, "opened", "1.3")
    holds(ready, ("1.3", "open"), number=2)


def test_a_replaced_main_does_not_free_the_pr(ready: World) -> None:
    """The clone of bea sees through `git replace` a main that has 1.3 closed."""
    ok(ready, "ready", "1.3")
    bea = ready.clone("bea")
    git(bea, "fetch", "-q", "origin")
    main, mine = git(bea, "rev-parse", "origin/main"), head(ready, "1.5")
    git(bea, "fetch", "-q", str(ready.clone("ana")), A_BRANCH)
    git(bea, "replace", main, "FETCH_HEAD")
    with ready.at("bea"):
        res = subprocess.run(
            [sys.executable, str(TOOLKIT / "lib/_parallel_publish.py"), "ready", "1.5"],
            cwd=bea,
            text=True,
            capture_output=True,
            check=False,
        )
    assert res.returncode == 1, res.stderr
    assert "1.3 (ana) is publishing" in res.stderr, res.stderr
    git(bea, "replace", "-d", main)
    assert head(ready, "1.5") == mine
    holds(ready, ("1.3", "pending"))


def test_creating_needs_the_reservation(ready: World) -> None:
    fails(ready, "creating", "1.3")
    ok(ready, "ready", "1.5")
    fails(ready, "creating", "1.3")
    holds(ready, ("1.5", "pending"))


def test_ready_is_for_the_branch_that_will_be_pushed(ready: World) -> None:
    """Of the gate of 1.4, outside the pair, that started on the branch of 1.3."""
    git(ready.clone("ana"), "switch", "-q", "-c", "elsewhere")
    with ready.at("ana"):
        assert publish.main(["ready", "1.4", A_BRANCH]) == 1
        assert A_BRANCH in ready.capsys.readouterr().err
        assert publish.main(["ready", "1.4", "elsewhere"]) == 0
    git(ready.clone("ana"), "switch", "-q", A_BRANCH)
    fails(ready, "ready", "1.3", "elsewhere")
    holds(ready, None)
    ok(ready, "ready", "1.3", A_BRANCH)
    holds(ready, ("1.3", "pending"))


@pytest.mark.parametrize("state", [None, "", "DRAFT"])
def test_a_state_that_says_nothing_frees_nothing(ready: World, state: str | None) -> None:
    ok(ready, "ready", "1.3")
    opens(ready, "1.3")
    data = json.loads((ready.tmp / "gh.json").read_text())
    ready.gh(blind=True, pulls=[data["pulls"][0] | {"state": state}])
    assert "PR #1" in fails(ready, "ready", "1.5")
    assert "PR #1" in fails(ready, "drop", "1.3")
    holds(ready, ("1.3", "open"))


@pytest.mark.parametrize("other", [{"headRefName": "elsewhere"}, {"isCrossRepository": True}])
def test_the_same_number_of_another_repository_frees_nothing(
    ready: World, other: dict[str, Any]
) -> None:
    """gh looks at another repository (GH_REPO): its #1 is closed."""
    ok(ready, "ready", "1.3")
    opens(ready, "1.3")
    data = json.loads((ready.tmp / "gh.json").read_text())
    ready.gh(pulls=[data["pulls"][0] | {"state": "CLOSED"} | other])
    assert "PR #1" in fails(ready, "ready", "1.5")
    assert "PR #1" in fails(ready, "drop", "1.3")
    holds(ready, ("1.3", "open"))


def test_a_branch_with_a_long_history_of_prs_still_publishes(ready: World) -> None:
    for _ in range(100):
        pull(ready, "1.3", "CLOSED")
    ok(ready, "ready", "1.3")
    fails(ready, "ready", "1.5")
    ok(ready, "drop", "1.3")
    ok(ready, "ready", "1.5")
    holds(ready, ("1.5", "pending"))


def test_an_open_pr_that_only_its_number_shows_still_holds(ready: World) -> None:
    """The list of GitHub is late; the PR itself is not."""
    ok(ready, "ready", "1.3")
    ready.gh(blind=True)
    opens(ready, "1.3")
    assert "open" in fails(ready, "ready", "1.5")
    assert ok(ready, "ready", "1.3").endswith(" open")
    assert "is open" in fails(ready, "drop", "1.3")
    holds(ready, ("1.3", "open"))


def test_a_created_pr_that_origin_did_not_record_is_not_forgotten(ready: World) -> None:
    """gh said #1, origin was down and the list is late: nobody frees the reservation."""
    ok(ready, "ready", "1.3")
    pull(ready, "1.3")
    ready.gh(blind=True)
    git(ready.clone("ana"), "remote", "set-url", "origin", str(ready.tmp / "gone.git"))
    fails(ready, "seen", "1.3", "1")
    git(ready.clone("ana"), "remote", "set-url", "origin", str(ready.origin))
    holds(ready, ("1.3", "pending"))
    assert "is open" in fails(ready, "drop", "1.3")
    holds(ready, ("1.3", "open"))
    ends(ready, "CLOSED")
    assert ok(ready, "ready", "1.3").endswith(" pending")
    ok(ready, "drop", "1.3")  # #1 is over: nothing remembers it any more
    holds(ready, None)


def test_a_created_pr_that_nobody_could_check_is_not_forgotten(ready: World) -> None:
    ok(ready, "ready", "1.3")
    pull(ready, "1.3")
    ready.gh(fail=True)
    fails(ready, "seen", "1.3", "1")
    ready.gh(fail=False, blind=True)
    assert ok(ready, "ready", "1.3").endswith(" open")
    holds(ready, ("1.3", "open"))


@pytest.mark.parametrize(
    "other", [{"state": "CLOSED"}, {"headRefName": "elsewhere"}, {"isCrossRepository": True}]
)
def test_opened_takes_only_an_open_pr_of_its_branch(ready: World, other: dict[str, Any]) -> None:
    pull(ready, "1.3", **other)
    ok(ready, "ready", "1.3")
    assert "#1" in fails(ready, "seen", "1.3", "1")
    holds(ready, ("1.3", "pending"))
    opens(ready, "1.3")
    assert "#1" in fails(ready, "seen", "1.3", "1")
    holds(ready, ("1.3", "open"), number=2)
    ready.gh(blind=True)
    fails(ready, "ready", "1.5")
    holds(ready, ("1.3", "open"), number=2)


def test_a_line_merged_while_ready_looks_at_its_own_pr_is_over(ready: World) -> None:
    ok(ready, "ready", "1.3")
    opens(ready, "1.3")
    real, calls = publish._open_number, []

    def merges(branch: str, pr: registry.PullRequest | None) -> int:
        calls.append(branch)
        if calls == [B_BRANCH, A_BRANCH]:  # after the first look at main
            git(ready.origin, "fetch", "-q", str(ready.clone("ana")), f"{A_BRANCH}:main")
            ends(ready, "MERGED")
        return real(branch, pr)

    ready.patch.setattr(publish, "_open_number", merges)
    assert "closed in origin/main" in fails(ready, "ready", "1.3")
    found = ready.registered()
    assert found and found.pr and found.pr.state == "open"


def test_an_open_pr_of_the_other_line_counts_without_the_registry(ready: World) -> None:
    pull(ready, "1.3")
    assert "1.3" in fails(ready, "ready", "1.5")
    holds(ready, None)


def test_a_fork_with_the_same_branch_name_does_not_count(ready: World) -> None:
    pull(ready, "1.3", isCrossRepository=True)
    ok(ready, "ready", "1.5")
    holds(ready, ("1.5", "pending"))


# ── opened and drop ──────────────────────────────────────────────────────────


def test_only_its_owner_drops_a_pending_pr(ready: World) -> None:
    ok(ready, "ready", "1.3")
    fails(ready, "drop", "1.5")
    holds(ready, ("1.3", "pending"))
    ok(ready, "drop", "1.3")
    holds(ready, None)
    ok(ready, "drop", "1.3")
    ok(ready, "ready", "1.5")
    holds(ready, ("1.5", "pending"))


def test_drop_keeps_a_pr_that_exists(ready: World) -> None:
    ok(ready, "ready", "1.3")
    pull(ready, "1.3")
    assert "open" in fails(ready, "drop", "1.3")
    holds(ready, ("1.3", "open"))


def test_drop_of_an_open_pr_needs_the_proof_that_it_ended(ready: World) -> None:
    ok(ready, "ready", "1.3")
    opens(ready, "1.3")
    before = json.loads((ready.tmp / "gh.json").read_text())["pulls"]
    ready.gh(pulls=[])
    assert "gh pr view failed" in fails(ready, "drop", "1.3")
    assert "gh pr view failed" in fails(ready, "ready", "1.3")  # nor does it become pending
    holds(ready, ("1.3", "open"))
    ready.gh(pulls=before)
    ends(ready, "CLOSED")
    ok(ready, "drop", "1.3")
    holds(ready, None)


def test_ready_after_the_open_pr_was_closed_starts_a_new_one(ready: World) -> None:
    ok(ready, "ready", "1.3")
    opens(ready, "1.3")
    ends(ready, "CLOSED")
    assert ok(ready, "ready", "1.3").endswith(" pending")  # not an earlier attempt
    holds(ready, ("1.3", "pending"))
    fails(ready, "ready", "1.5")


def test_a_crash_before_the_push_does_not_tie_the_pr_to_its_new_head(ready: World) -> None:
    """The PR is open at A, the line reserves it for B and dies before pushing, and a
    person closes it at A: it ended, whatever its head."""
    ok(ready, "ready", "1.3")
    pull(ready, "1.3")
    ok(ready, "seen", "1.3", "1")
    old = head(ready, "1.3")
    (ready.clone("ana") / "README.md").write_text("more\n")
    save(ready.clone("ana"), "more")
    ok(ready, "ready", "1.3")
    holds(ready, ("1.3", "open"))
    ready.gh(pulls=[])
    pull(ready, "1.3", "CLOSED", oid=old)
    ok(ready, "ready", "1.5")
    holds(ready, ("1.5", "pending"))


def test_an_older_pr_of_the_same_head_proves_nothing(ready: World) -> None:
    """#1 is closed; #2 is open at the same commit, and the list does not show it yet."""
    pull(ready, "1.3", "CLOSED")
    ok(ready, "ready", "1.3")
    ready.gh(blind=True)
    opens(ready, "1.3")
    fails(ready, "ready", "1.5")
    fails(ready, "drop", "1.3")
    holds(ready, ("1.3", "open"), number=2)
    ends(ready, "CLOSED")
    ok(ready, "ready", "1.5")
    holds(ready, ("1.5", "pending"))


def test_opened_finds_the_number_that_gh_did_not_say(ready: World) -> None:
    ok(ready, "ready", "1.3")
    assert "no open PR" in fails(ready, "opened", "1.3")
    holds(ready, ("1.3", "pending"))
    pull(ready, "1.3", number=7)
    ok(ready, "opened", "1.3")
    holds(ready, ("1.3", "open"), number=7)


@pytest.mark.parametrize(
    ("state", "number"),
    [("open", None), ("pending", 3), ("open", 0), ("open", True), ("open", "3")],
)
def test_a_pr_whose_number_does_not_fit_its_state_is_not_read(state: str, number: object) -> None:
    line = registry.Line("task", "1.3", "b", "ana", "a" * 12, "x")
    other = registry.Line("task", "1.5", "c", "bea", "a" * 12, "y")
    raw = {"id": "1.3", "token": "0" * 8 + "-0000" * 3 + "-" + "0" * 12, "branch": "b"}
    with pytest.raises(ValueError, match="bad number"):
        registry._parse_pr(
            {**raw, "head": "a" * 40, "state": state, "number": number}, (line, other)
        )


def test_a_stale_main_does_not_stand_for_the_end_of_the_pr(ready: World) -> None:
    """This clone still sees a close that origin/main lost; the PR is open."""
    ok(ready, "ready", "1.3")
    ready.gh(blind=True)
    opens(ready, "1.3")
    before = git(ready.origin, "rev-parse", "main")
    ready.close("1.3")
    git(ready.clone("ana"), "fetch", "-q", "origin")
    git(ready.origin, "update-ref", "refs/heads/main", before)
    assert "the PR of 1.3 is open" in fails(ready, "drop", "1.3")
    holds(ready, ("1.3", "open"))


def test_drop_with_github_down_keeps_it_pending(ready: World) -> None:
    ok(ready, "ready", "1.3")
    ready.gh(fail=True)
    fails(ready, "drop", "1.3")
    holds(ready, ("1.3", "pending"))


def test_opened_without_a_reservation_is_refused(ready: World) -> None:
    fails(ready, "opened", "1.3")
    holds(ready, None)


# ── faults ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("fault", ["lost", "fail-once"])
def test_a_lost_or_failed_push_still_reserves_once(ready: World, fault: str) -> None:
    ready.fault(fault)
    assert ok(ready, "ready", "1.3") == f"{head(ready, '1.3')} pending"
    holds(ready, ("1.3", "pending"))
    ready.fault(fault)
    opens(ready, "1.3")
    holds(ready, ("1.3", "open"))


def test_an_origin_that_takes_no_push_reserves_nothing(ready: World) -> None:
    ready.fault("fail")
    fails(ready, "ready", "1.3")
    holds(ready, None)
    ready.heal()
    ok(ready, "ready", "1.3")
    holds(ready, ("1.3", "pending"))


@pytest.mark.parametrize("name", ["_save", "_push", "_settle"])
@pytest.mark.parametrize("command", ["ready", "opened", "drop"])
def test_every_command_goes_on_after_a_crash(ready: World, command: str, name: str) -> None:
    if command != "ready":
        ok(ready, "ready", "1.3")
    if command == "opened":
        pull(ready, "1.3")
    with ready.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, registry, name)
        run(ready, command, "1.3")
    ok(ready, command, "1.3")
    states = {"ready": ("1.3", "pending"), "opened": ("1.3", "open"), "drop": None}
    holds(ready, states[command])


def test_abandoning_the_line_frees_the_pr(ready: World) -> None:
    ok(ready, "ready", "1.3")
    ready.forget_branch("ana", A_BRANCH)
    rc, out = ready.run("bea", "release", "--abandon", "1.3")
    assert rc == 0, out
    ok(ready, "ready", "1.5")
    found = ready.registered()
    assert found and found.pr and (found.pr.id, found.pr.state) == ("1.5", "pending")
