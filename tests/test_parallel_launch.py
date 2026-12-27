"""`make parallel-start` (step 11a of the parallel design): check, worktree, install,
register, branch, join and session, on one machine.

Same world as test_parallel_pair.py: ana runs 1.3 and starts 1.5 next to it. `install.sh`
is a stub here (the real one is in test_parallel_launch_e2e.py). Every test ends in the
state of origin, the fake `gh` and both worktrees.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import _parallel_launch as launch
import _parallel_ledger as ledger
import _parallel_pair as pair
import _parallel_registry as registry
import pytest
from conftest import TOOLKIT
from test_parallel_pair import (
    B_BRANCH,
    MACHINES,
    REF,
    World,
    crash_after,
    git,
    save,
    template,
    world,
)
from test_parallel_registry import Crash

__all__ = ["template", "world"]  # fixtures of the module of the pair

FAKE_INSTALL = """#!/bin/sh
printf '%s\\n' "$*" >> "{tmp}/installs"
env | grep '^PYTHON' > "{tmp}/install-env"
mode=$(cat "{tmp}/install-mode" 2>/dev/null)
case "$mode" in
  fail) echo "uv sync: no network" >&2; exit 1 ;;
  bare) exit 0 ;;
  no-settings) ln -sfn "{lib}" "$1/harness" ;;
  *) ln -sfn "{lib}" "$1/harness"
     mkdir -p "$1/.claude"; echo '{{}}' > "$1/.claude/settings.json" ;;
esac
[ "$mode" = dirty ] && echo changed >> "$1/harness.toml"
exclude=$(git -C "$1" rev-parse --git-path info/exclude)
mkdir -p "$(dirname "$exclude")"
printf 'harness\\n.claude/settings.json\\n' >> "$exclude"
"""

FAKE_HERDR = """#!/bin/sh
printf '%s\\n' "$*" >> "{tmp}/herdr-calls"
[ -e "{tmp}/herdr-run-fail" ] && [ "$1 $2" = "pane run" ] && exit 1
[ -e "{tmp}/herdr-fail" ] && {{ echo "herdr: no server" >&2; exit 1; }}
[ "$1 $2" = "tab create" ] && echo '{{"result":{{"root_pane":{{"pane_id":"w1:p9"}}}}}}'
exit 0
"""

ACTIVE = ("1.3 ana active", "1.5 ana active")
RESERVED_MINE = ("1.3 ana active", "1.5 ana reserved")


@pytest.fixture
def start_world(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    tmp = world.tmp
    for name, text in (("fake_install.sh", FAKE_INSTALL), ("herdr", FAKE_HERDR)):
        (tmp / "bin" / name).write_text(text.format(tmp=tmp, lib=TOOLKIT / "lib"))
        (tmp / "bin" / name).chmod(0o755)
    monkeypatch.setattr(launch, "INSTALL", tmp / "bin/fake_install.sh")
    monkeypatch.delenv("HERDR_ENV", raising=False)
    monkeypatch.delenv("HERDR_WORKSPACE_ID", raising=False)
    return world


def wt(world: World) -> Path:
    return world.tmp / "ana-1.5"


def start(world: World, *args: str, who: str = "ana") -> tuple[int, str]:
    with world.at(who):
        rc = launch.main(["start", *(args or ("1.5",))])
    return rc, world.capsys.readouterr().out


def ok(world: World, *args: str) -> str:
    rc, out = start(world, *args)
    assert rc == 0, out
    return out


def fails(world: World, *args: str, who: str = "ana") -> str:
    rc, out = start(world, *args, who=who)
    assert rc == 1, out
    failed = [line for line in out.splitlines() if "[FAIL]" in line]
    assert failed, out
    for line in failed:
        assert re.fullmatch(r"\[FAIL\] +parallel: .+ → .+", line), out
    return out


def nothing_started(world: World) -> None:
    """No worktree, no branch of 1.5 and no registry."""
    assert not wt(world).exists()
    assert git(world.clone("ana"), "branch", "--list", B_BRANCH) == ""
    assert git(world.clone("ana"), "worktree", "list").count("\n") == 0
    world.holds()


def undone(world: World, *lines: str) -> None:
    """Rolled back: the worktree and its branch are gone; origin keeps <lines>."""
    assert not wt(world).exists()
    assert git(world.clone("ana"), "branch", "--list", B_BRANCH) == ""
    world.holds(*lines, ana=("1.3",) if lines else ())


def started(world: World) -> None:
    tree = wt(world)
    assert git(tree, "branch", "--show-current") == B_BRANCH
    assert git(tree, "status", "--porcelain") == ""
    assert (tree / "harness").is_dir() and (tree / ".claude/settings.json").is_file()
    records = json.loads(git(tree, "show", "HEAD:progress/parallel.json"))["records"]
    assert [r["line"] for r in records] == ["1.5"]
    assert git(tree, "merge-base", "--is-ancestor", "origin/main", "HEAD") == ""
    mine = world.entry("1.5")
    assert mine.branch == B_BRANCH and mine.host == world.entry("1.3").host
    intent = world.clone("ana") / ".git/worktrees/ana-1.5/harness-parallel-1.5"
    assert mine.token in intent.read_text()
    world.holds(*ACTIVE, ana=("1.3",))


def test_start_leaves_the_line_ready_to_work(start_world: World) -> None:
    out = ok(start_world)
    started(start_world)
    command = f"cd {wt(start_world)} && claude --model sonnet --effort medium"
    assert command in out  # no herdr: what to open by hand


def test_start_again_changes_nothing(start_world: World) -> None:
    ok(start_world)
    oid = git(start_world.origin, "rev-parse", REF)
    heads = [git(tree, "rev-parse", "HEAD") for tree in (start_world.clone("ana"), wt(start_world))]
    (wt(start_world) / "notes.txt").write_text("work in progress")
    ok(start_world)
    assert git(start_world.origin, "rev-parse", REF) == oid
    assert heads == [
        git(tree, "rev-parse", "HEAD") for tree in (start_world.clone("ana"), wt(start_world))
    ]
    assert (start_world.tmp / "installs").read_text().count("\n") == 1
    (wt(start_world) / "notes.txt").unlink()
    started(start_world)


@pytest.mark.parametrize("person", ["bea", "ANA"])
def test_for_another_person_only_reserves(start_world: World, person: str) -> None:
    out = ok(start_world, "1.5", "--for", person)
    if person == "ANA":
        return started(start_world)
    assert "bea" in out and "parallel-join T=1.5" in out
    assert not wt(start_world).exists()
    start_world.holds("1.3 ana active", "1.5 bea reserved", ana=("1.3",))


# ── refused before anything is made ──────────────────────────────────────────


def test_what_the_check_refuses_makes_nothing(start_world: World) -> None:
    start_world.gh(prs=["feat/1.4-task-1-4"])
    assert "open PR" in fails(start_world)
    nothing_started(start_world)


def test_shared_services_are_refused_before_the_worktree(start_world: World) -> None:
    (start_world.clone("ana") / "harness.toml").write_text("")
    save(start_world.clone("ana"), "shared")
    assert "databases and ports" in fails(start_world)
    nothing_started(start_world)


def test_it_runs_in_the_worktree_of_the_line_in_progress(start_world: World) -> None:
    git(start_world.clone("ana"), "switch", "-q", "--detach")
    assert "worktree of the line in progress" in fails(start_world)
    nothing_started(start_world)


@pytest.mark.parametrize("line", ["ISS-", "ISS-14.1", "iss-14", "1.5.1"])
def test_a_malformed_line_is_refused(start_world: World, line: str) -> None:
    """An issue itself does start: test_parallel_issue.py."""
    rc, _ = start(start_world, line)
    assert rc == 2
    nothing_started(start_world)


def test_a_fetch_that_fails_makes_nothing(start_world: World) -> None:
    git(start_world.clone("ana"), "remote", "set-url", "origin", str(start_world.tmp / "gone"))
    assert "cannot reach origin" in fails(start_world)
    git(start_world.clone("ana"), "remote", "set-url", "origin", str(start_world.origin))
    nothing_started(start_world)


def test_a_path_in_the_way_is_left_alone(start_world: World) -> None:
    wt(start_world).mkdir()
    (wt(start_world) / "mine.txt").write_text("keep")
    assert "move it away" in fails(start_world)
    assert (wt(start_world) / "mine.txt").read_text() == "keep"
    start_world.holds()


def test_a_worktree_with_changes_is_not_installed_over(start_world: World) -> None:
    ana = start_world.clone("ana")
    git(ana, "worktree", "add", "-q", "--detach", str(wt(start_world)), "origin/main")
    (wt(start_world) / "feature_list.json").write_text("mine")
    assert "uncommitted changes" in fails(start_world)
    assert (wt(start_world) / "feature_list.json").read_text() == "mine"
    assert not (start_world.tmp / "installs").exists()
    start_world.holds()


def test_a_worktree_with_commits_of_its_own_is_left_alone(start_world: World) -> None:
    ana = start_world.clone("ana")
    git(ana, "worktree", "add", "-q", "--detach", str(wt(start_world)), "origin/main")
    (wt(start_world) / "mine.txt").write_text("keep")
    save(wt(start_world), "unpublished")
    head = git(wt(start_world), "rev-parse", "HEAD")
    assert "commits of its own" in fails(start_world)
    assert git(wt(start_world), "rev-parse", "HEAD") == head
    start_world.holds()


def test_install_gets_no_python_variables(
    start_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONPATH", "/somewhere")
    monkeypatch.setenv("PYTHONSTARTUP", "/somewhere")
    ok(start_world)
    assert (start_world.tmp / "install-env").read_text() == ""


@pytest.mark.parametrize(("record", "lang"), [("templates-c", " --lang c"), ("templates", "")])
def test_the_harness_is_installed_with_the_templates_of_the_project(
    start_world: World, record: str, lang: str
) -> None:
    ana = start_world.clone("ana")
    (ana / ".harness").mkdir(exist_ok=True)
    (ana / ".harness/templates.json").write_text(json.dumps({"set": record}))
    save(ana, "record")
    git(ana, "push", "-q", "origin", "HEAD:main")
    ok(start_world)
    assert (start_world.tmp / "installs").read_text() == f"{wt(start_world)}{lang}\n"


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
def test_a_bad_install_is_rolled_back(start_world: World, mode: str, reason: str) -> None:
    (start_world.tmp / "install-mode").write_text(mode)
    assert reason in fails(start_world)
    nothing_started(start_world)
    (start_world.tmp / "install-mode").unlink()
    ok(start_world)
    started(start_world)


def test_a_register_push_that_fails_is_rolled_back(start_world: World) -> None:
    start_world.fault("fail")
    fails(start_world)
    start_world.heal()
    nothing_started(start_world)
    ok(start_world)
    started(start_world)


def fault_at_join(world: World, patch: pytest.MonkeyPatch, mode: str) -> None:
    real = pair.join

    def join(line: str, resumes: bool = False) -> int:
        world.fault(mode)
        return real(line, resumes)

    patch.setattr(pair, "join", join)


def test_a_join_push_that_fails_keeps_only_the_reservation(
    start_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = pair.join
    with monkeypatch.context() as patch:
        fault_at_join(start_world, patch, "fail")
        fails(start_world)
    assert pair.join is real
    start_world.heal()
    undone(start_world, *RESERVED_MINE)
    ok(start_world)
    started(start_world)


@pytest.mark.parametrize("push", ["register", "join"])
def test_a_lost_answer_is_a_push_that_landed(
    start_world: World, monkeypatch: pytest.MonkeyPatch, push: str
) -> None:
    if push == "register":
        start_world.fault("lost")
    else:
        fault_at_join(start_world, monkeypatch, "lost")
    ok(start_world)
    started(start_world)


def test_with_our_token_in_origin_the_worktree_stays(
    start_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise registry.RegistryError("disk full", "free space")

    with monkeypatch.context() as patch:
        real = pair.join

        def join(line: str, resumes: bool = False) -> int:
            patch.setattr(ledger, "commit", broken)
            return real(line, resumes)

        patch.setattr(pair, "join", join)
        out = fails(start_world)
    assert "disk full" in out and "kept" in out
    assert wt(start_world).is_dir() and start_world.entry("1.5").state == "provisional"
    ok(start_world)
    started(start_world)


def test_without_an_answer_from_origin_the_worktree_stays(
    start_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def join(line: str, resumes: bool = False) -> int:
        git(start_world.clone("ana"), "remote", "set-url", "origin", "/nowhere")
        raise registry.RegistryError("cannot reach origin", "run it again")

    with monkeypatch.context() as patch:
        patch.setattr(pair, "join", join)
        assert "kept" in fails(start_world)
    git(start_world.clone("ana"), "remote", "set-url", "origin", str(start_world.origin))
    assert wt(start_world).is_dir()
    ok(start_world)
    started(start_world)


@pytest.mark.parametrize(
    ("module", "step"),
    [
        (launch, "_add_worktree"),
        (launch, "_install"),
        (pair, "register"),
        (launch, "_switch"),
        (pair, "join"),
        (launch, "_open_session"),
    ],
)
def test_a_crash_after_any_step_is_gone_on_with(
    start_world: World, monkeypatch: pytest.MonkeyPatch, module: object, step: str
) -> None:
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, module, step)
        start(start_world)
    start_world.capsys.readouterr()
    ok(start_world)
    started(start_world)


def test_a_branch_left_behind_is_brought_up_to_main(
    start_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, pair, "register")
        start(start_world)
    start_world.capsys.readouterr()
    git(start_world.clone("ana"), "branch", "--no-track", B_BRANCH, "origin/main")
    start_world.merge("README.md", "main moved on\n")
    ok(start_world)
    assert (wt(start_world) / "README.md").read_text() == "main moved on\n"
    started(start_world)


# ── herdr ────────────────────────────────────────────────────────────────────


def calls(world: World) -> list[str]:
    log = world.tmp / "herdr-calls"
    return log.read_text().splitlines() if log.exists() else []


def test_herdr_opens_the_session_once(start_world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    ok(start_world)
    create, run = calls(start_world)
    assert create == f"tab create --cwd {wt(start_world)} --label 1.5 --no-focus --workspace w1"
    assert run.startswith(f"pane run w1:p9 cd {wt(start_world)} && claude --model sonnet")
    out = ok(start_world)
    assert len(calls(start_world)) == 2 and "may be running" in out and "claude --model" in out
    started(start_world)


def test_a_herdr_that_fails_says_what_to_open(
    start_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HERDR_ENV", "1")
    (start_world.tmp / "herdr-fail").touch()
    out = ok(start_world)
    assert "[WARN]" in out and "claude --model" in out
    started(start_world)


def test_an_unanswered_launch_is_not_repeated(
    start_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HERDR_ENV", "1")
    (start_world.tmp / "herdr-run-fail").touch()
    out = ok(start_world)
    assert "[WARN]" in out and "look at the tab" in out
    (start_world.tmp / "herdr-run-fail").unlink()
    again = ok(start_world)
    assert "may be running" in again and "look at the tab" in again
    assert len(calls(start_world)) == 2
    started(start_world)


# ── two runs at the same time ────────────────────────────────────────────────

RIVAL = """
import sys, time
sys.path[:0] = {path!r}
from pathlib import Path
import _issue
import _parallel_launch as launch
import _parallel_registry as registry
registry.MACHINE_ID_FILES = (Path({machine!r}),)
_issue.GH, launch.INSTALL = {gh!r}, Path({install!r})
if {pause!r}:
    real = launch._install
    def install(*args):
        real(*args)
        Path({tmp!r}, "rival-inside").touch()
        while not Path({tmp!r}, "first-done").exists():
            time.sleep(0.02)
    launch._install = install
raise SystemExit(launch.main({argv!r}))
"""


class Rival:
    """Another process that runs the launcher in the same clone."""

    def __init__(self, world: World, who: str, argv: list[str], pause: bool) -> None:
        self.tmp = world.tmp
        machine = self.tmp / "machine-rival"
        machine.write_text(MACHINES[who])
        code = RIVAL.format(
            path=sys.path,
            machine=str(machine),
            gh=str(self.tmp / "bin/gh"),
            install=str(launch.INSTALL),
            tmp=str(self.tmp),
            pause=pause,
            argv=argv,
        )
        with (self.tmp / "rival.log").open("w") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-u", "-c", code],
                cwd=world.clone(who),
                env={**os.environ, "FAKE_GH_ME": who},
                stdout=log,
                stderr=subprocess.STDOUT,
            )

    def output(self) -> str:
        return (self.tmp / "rival.log").read_text()

    def meet(self) -> None:
        """Until it is over, inside its own preparation, or waiting for this one."""
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self.process.poll() is not None or (self.tmp / "rival-inside").exists():
                return
            if "waiting for another run" in self.output():
                return
            time.sleep(0.02)
        raise AssertionError(self.output())

    def end(self) -> None:
        (self.tmp / "first-done").touch()
        try:
            rc = self.process.wait(timeout=60)
        finally:
            self.process.kill()
        assert rc == 0, self.output()


def test_a_rollback_does_not_take_the_worktree_of_a_run_beside_it(
    start_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    rivals: list[Rival] = []
    real = launch._install

    def install(*args: Any) -> None:
        real(*args)
        rivals.append(Rival(start_world, "ana", ["start", "1.5"], pause=True))
        rivals[0].meet()
        raise registry.RegistryError("disk full", "free space")

    with monkeypatch.context() as patch:
        patch.setattr(launch, "_install", install)
        fails(start_world)
    rivals[0].end()
    started(start_world)


def test_two_retries_open_one_session(start_world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    ok(start_world)
    monkeypatch.setenv("HERDR_ENV", "1")
    rivals: list[Rival] = []
    real = launch._new_tab

    def new_tab(*args: Any) -> str:
        rivals.append(Rival(start_world, "ana", ["start", "1.5"], pause=False))
        rivals[0].meet()
        return real(*args)

    monkeypatch.setattr(launch, "_new_tab", new_tab)
    ok(start_world)
    rivals[0].end()
    assert [call.split()[:2] for call in calls(start_world)] == [["tab", "create"], ["pane", "run"]]
    assert "may be running" in rivals[0].output()


# ── make ─────────────────────────────────────────────────────────────────────


def make(world: World, *args: str) -> subprocess.CompletedProcess[str]:
    tree = world.clone("ana")
    if not (tree / "harness").is_symlink():
        (tree / "harness").symlink_to(TOOLKIT / "lib")
        (tree / ".git/info/exclude").write_text("harness\n")
    return subprocess.run(
        ["make", "-f", "harness/harness.mk", "parallel-start", *args],
        cwd=tree,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "args",
    [(), ("T=",), ("T=1.5; touch hacked",), ("T=1.5", "FOR=a b"), ("T=1.5", "FOR=--x")],
)
def test_make_refuses_bad_variables(start_world: World, args: tuple[str, ...]) -> None:
    res = make(start_world, *args)
    assert res.returncode != 0 and "usage: make parallel-start" in res.stderr, res.stderr
    assert not (start_world.clone("ana") / "hacked").exists()


def test_make_reads_the_variables(start_world: World) -> None:
    res = make(start_world, "T=1.5", "FOR=bea", "SHELL=/bin/false")
    assert res.returncode == 0, res.stdout + res.stderr
    assert start_world.entry("1.5").owner == "bea"
