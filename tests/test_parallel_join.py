"""`make parallel-join` (step 11b of the parallel design): the second line on another
machine, or again on the same one: check, worktree, install, branch, join and session.

Same world as test_parallel_launch.py: ana has reserved 1.5 for bea, who is on main in
their own clone, on their own machine.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import _parallel_launch as launch
import _parallel_ledger as ledger
import _parallel_pair as pair
import _parallel_registry as registry
import pytest
from conftest import TOOLKIT
from test_parallel_launch import (
    Rival,
    calls,
    fault_at_join,
    ok,
    start_world,
    wt,
)
from test_parallel_pair import (
    B_BRANCH,
    MACHINES,
    REF,
    World,
    crash_after,
    git,
    once_before,
    save,
    template,
    world,
)
from test_parallel_registry import Crash

__all__ = ["start_world", "template", "world"]  # fixtures

RESERVED = ("1.3 ana active", "1.5 bea reserved")
BOTH = ("1.3 ana active", "1.5 bea active")


@pytest.fixture
def join_world(start_world: World) -> World:
    ok(start_world, "1.5", "--for", "bea")
    start_world.forget_branch("bea", B_BRANCH)
    git(start_world.clone("bea"), "switch", "-q", "main")
    return start_world


def tree(world: World) -> Path:
    return world.tmp / "bea-1.5"


def join(world: World, *args: str, who: str = "bea") -> tuple[int, str]:
    with world.at(who):
        rc = launch.main(["join", *(args or ("1.5",))])
    return rc, world.capsys.readouterr().out


def joins(world: World, who: str = "bea") -> str:
    rc, out = join(world, who=who)
    assert rc == 0, out
    return out


def refused(world: World, who: str = "bea") -> str:
    rc, out = join(world, who=who)
    assert rc == 1, out
    failed = [line for line in out.splitlines() if "[FAIL]" in line]
    assert failed, out
    for line in failed:
        assert re.fullmatch(r"\[FAIL\] +parallel: .+ → .+", line), out
    return out


def nothing_made(world: World) -> None:
    """No worktree and no branch of 1.5 in the clone of bea; origin keeps the reservation."""
    assert not tree(world).exists()
    assert git(world.clone("bea"), "branch", "--list", B_BRANCH) == ""
    assert git(world.clone("bea"), "worktree", "list").count("\n") == 0
    world.holds(*RESERVED, ana=("1.3",))


def joined(world: World, who: str = "bea") -> None:
    new = world.tmp / f"{who}-1.5"
    assert git(new, "branch", "--show-current") == B_BRANCH
    assert git(new, "status", "--porcelain") == ""
    assert (new / "harness").is_dir() and (new / ".claude/settings.json").is_file()
    records = json.loads(git(new, "show", "HEAD:progress/parallel.json"))["records"]
    assert records[-1]["line"] == "1.5"
    assert git(new, "merge-base", "--is-ancestor", "origin/main", "HEAD") == ""
    mine = world.entry("1.5")
    assert (mine.owner, mine.state, mine.branch) == (who, "active", B_BRANCH)
    with world.at(who):
        assert mine.host == registry.host_id()
    intent = world.clone(who) / f".git/worktrees/{who}-1.5/harness-parallel-1.5"
    assert mine.token in intent.read_text()


def test_join_leaves_the_line_ready_to_work(join_world: World) -> None:
    out = joins(join_world)
    joined(join_world)
    assert f"cd {tree(join_world)} && claude --model sonnet --effort medium" in out
    assert join_world.entry("1.5").host != join_world.entry("1.3").host
    join_world.holds(*BOTH, ana=("1.3",))


def test_join_again_changes_nothing(join_world: World) -> None:
    joins(join_world)
    oid = git(join_world.origin, "rev-parse", REF)
    head = git(tree(join_world), "rev-parse", "HEAD")
    (tree(join_world) / "notes.txt").write_text("work in progress")
    joins(join_world)
    assert git(join_world.origin, "rev-parse", REF) == oid
    assert git(tree(join_world), "rev-parse", "HEAD") == head
    assert (join_world.tmp / "installs").read_text().count("\n") == 1


def test_an_abandoned_line_is_done_again_on_the_same_machine(start_world: World) -> None:
    ok(start_world)
    ana = start_world.clone("ana")
    git(ana, "worktree", "remove", "--force", str(wt(start_world)))
    git(ana, "branch", "-qD", B_BRANCH)
    start_world.ok("ana", "release", "--abandon", "1.5")
    joins(start_world, who="ana")
    joined(start_world, who="ana")
    start_world.holds("1.3 ana active", "1.5 ana active", ana=("1.3",))


# ── refused before anything is made ──────────────────────────────────────────


def test_shared_services_refuse_the_same_machine(
    join_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(MACHINES, "bea", MACHINES["ana"])
    bea = join_world.clone("bea")
    (bea / "harness.toml").write_text("")
    save(bea, "shared")
    assert "databases and ports" in refused(join_world)
    assert not (join_world.tmp / "installs").exists()
    nothing_made(join_world)


def test_a_line_of_another_person_is_refused(join_world: World) -> None:
    assert "reserved for bea" in refused(join_world, who="ana")
    assert not (join_world.tmp / "ana-1.5").exists()
    join_world.holds(*RESERVED, ana=("1.3",))


def test_a_line_taken_by_another_clone_is_refused(join_world: World) -> None:
    joins(join_world)
    out = refused(join_world, who="ana")
    assert "already taken by bea" in out
    assert "give it up: make parallel-release ABANDON=1.5" in out
    assert not (join_world.tmp / "ana-1.5").exists()


def test_without_a_pair_there_is_nothing_to_join(start_world: World) -> None:
    assert "registers the pair first" in refused(start_world)
    assert not tree(start_world).exists()


@pytest.mark.parametrize("args", [("ISS-14.1",), ("ISS-",), ("1.5", "--for", "bea"), ("x",)])
def test_bad_arguments(join_world: World, args: tuple[str, ...]) -> None:
    rc, _ = join(join_world, *args)
    assert rc == 2
    nothing_made(join_world)


@pytest.mark.parametrize("tag", [False, True])
def test_the_commits_of_an_abandoned_attempt_are_not_joined_again(
    start_world: World, tag: bool
) -> None:
    ok(start_world)
    if tag:  # a tag of the same name must not stand for the branch
        git(start_world.clone("ana"), "tag", B_BRANCH, "origin/main")
    start_world.forget_branch("bea", B_BRANCH)
    start_world.ok("bea", "release", "--abandon", "1.5")  # ana's worktree is not seen there
    head = git(wt(start_world), "rev-parse", "HEAD")
    rc, out = join(start_world, who="ana")
    assert rc == 1 and "commits of its own" in out, out
    assert git(wt(start_world), "rev-parse", "HEAD") == head
    assert start_world.entry("1.5").state == "abandoned"


def test_an_attempt_abandoned_while_it_is_resumed_is_not_taken_again(start_world: World) -> None:
    ok(start_world)
    start_world.forget_branch("bea", B_BRANCH)
    abandon = ("release", "--abandon", "1.5")
    once_before(start_world, pair, "join", lambda: start_world.ok("bea", *abandon))
    rc, out = join(start_world, who="ana")
    assert rc == 1 and "not yours any more" in out, out
    assert start_world.entry("1.5").state == "abandoned"


@pytest.mark.parametrize("tag", [False, True])
def test_a_rollback_keeps_a_branch_that_was_there(
    join_world: World, monkeypatch: pytest.MonkeyPatch, tag: bool
) -> None:
    bea = join_world.clone("bea")
    git(bea, "branch", "--no-track", B_BRANCH, "origin/main")
    if tag:  # git then shortens the name of the branch to heads/<branch>
        git(bea, "tag", B_BRANCH, "origin/main")
    fault_at_join(join_world, monkeypatch, "fail")
    refused(join_world)
    join_world.heal()
    assert not tree(join_world).exists()
    assert git(bea, "branch", "--list", B_BRANCH).strip() == B_BRANCH
    if tag:
        git(bea, "tag", "-d", B_BRANCH)
    join_world.holds(*RESERVED, ana=("1.3",))


# ── failures after the worktree: rollback only without our token in origin ───


@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("fail", "install.sh failed"),
        ("bare", "no harness/"),
        ("no-settings", "no .claude/settings.json"),
        ("dirty", "harness.toml"),
    ],
)
def test_a_bad_install_is_rolled_back(join_world: World, mode: str, reason: str) -> None:
    (join_world.tmp / "install-mode").write_text(mode)
    assert reason in refused(join_world)
    nothing_made(join_world)
    (join_world.tmp / "install-mode").unlink()
    joins(join_world)
    joined(join_world)


def test_a_join_push_that_fails_is_rolled_back(
    join_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        fault_at_join(join_world, patch, "fail")
        refused(join_world)
    join_world.heal()
    nothing_made(join_world)
    joins(join_world)
    joined(join_world)


def test_a_lost_answer_is_a_join_that_landed(
    join_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    fault_at_join(join_world, monkeypatch, "lost")
    joins(join_world)
    joined(join_world)


def test_with_our_token_in_origin_the_worktree_stays(
    join_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise registry.RegistryError("disk full", "free space")

    with monkeypatch.context() as patch:
        patch.setattr(ledger, "commit", broken)
        out = refused(join_world)
    assert "disk full" in out and "kept" in out
    assert tree(join_world).is_dir() and join_world.entry("1.5").state == "provisional"
    joins(join_world)
    joined(join_world)


@pytest.mark.parametrize(
    ("module", "step"),
    [
        (launch, "_add_worktree"),
        (launch, "_install"),
        (launch, "_switch"),
        (pair, "join"),
        (launch, "_open_session"),
    ],
)
def test_a_crash_after_any_step_is_gone_on_with(
    join_world: World, monkeypatch: pytest.MonkeyPatch, module: object, step: str
) -> None:
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, module, step)
        join(join_world)
    join_world.capsys.readouterr()
    joins(join_world)
    joined(join_world)
    join_world.holds(*BOTH, ana=("1.3",))


def test_a_rollback_does_not_take_the_worktree_of_a_join_beside_it(
    join_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    rivals: list[Rival] = []
    real = launch._install

    def install(project_tree: Path, project: Path) -> None:
        real(project_tree, project)
        rivals.append(Rival(join_world, "bea", ["join", "1.5"], pause=True))
        rivals[0].meet()
        raise registry.RegistryError("disk full", "free space")

    with monkeypatch.context() as patch:
        patch.setattr(launch, "_install", install)
        refused(join_world)
    rivals[0].end()
    joined(join_world)


def test_herdr_opens_the_session_once(join_world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HERDR_ENV", "1")
    joins(join_world)
    out = joins(join_world)
    assert len(calls(join_world)) == 2 and "may be running" in out


# ── make ─────────────────────────────────────────────────────────────────────


def make(world: World, *args: str) -> subprocess.CompletedProcess[str]:
    bea = world.clone("bea")
    if not (bea / "harness").is_symlink():
        (bea / "harness").symlink_to(TOOLKIT / "lib")
        (bea / ".git/info/exclude").write_text("harness\n")
    return subprocess.run(
        ["make", "-f", "harness/harness.mk", "parallel-join", *args],
        cwd=bea,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "args",
    [(), ("T=",), ("T=1.5; touch hacked",), ("T=ISS-3.1",), ("T=ISS-",), ("T=1.5", "FOR=bea")],
)
def test_make_refuses_bad_variables(join_world: World, args: tuple[str, ...]) -> None:
    res = make(join_world, *args)
    assert res.returncode != 0 and "make parallel-join T=N.M" in res.stderr, res.stderr
    assert not (join_world.clone("bea") / "hacked").exists()
