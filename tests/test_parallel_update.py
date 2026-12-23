"""Bring origin/main into a line of the pair (step 10 of the parallel design, §4 and §3).

Same world as test_parallel_pair: ana (1.3) and bea (1.5), each in a clone of her own. ana's
task is closed and merged; bea updates. Every test looks at the commit, the tree and the git
dir of the clone that updates, at the other clone and at origin."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import _contract
import _guard
import _oracle
import _parallel_guard
import _parallel_ledger as ledger
import _parallel_lock
import _parallel_registry as registry
import _parallel_update as update
import pytest
import sync_plan
from conftest import TOOLKIT
from test_parallel_pair import (
    A_BRANCH,
    B_BRANCH,
    REGISTER,
    World,
    crash_after,
    git,
    save,
    template,
    world,
)
from test_parallel_publish import approve
from test_parallel_registry import Crash

__all__ = ["template", "world"]  # fixtures of the module of the pair

SPEC = "docs/plan/phase-01-p01/{0}-s.md"
NOTES = "docs/architecture.md"
STATE, LEFT = "harness-parallel-merge", "harness-parallel-merging"
HISTORY = "# Log\n\n<!--\n## DATE — Subtask <N.M.K>\n-->\n"
MARKS = re.compile(r"^(<{7}|>{7}|\|{7})", re.MULTILINE)


def entry(sid: str) -> str:
    return f"\n## 2026-12-23 — Subtask {sid}: s\n- **Layer:** domain\n- **Changes:** {sid}\n"


REAL_CHECK = update._check


class Checks:
    """In the place of `make check`: what it saw, and how it ends."""

    def __init__(self) -> None:
        self.heads: list[str] = []
        self.green = True
        self.also: Callable[[], object] = lambda: None

    def __call__(self) -> bool:
        self.heads.append(git(Path.cwd(), "rev-parse", "HEAD"))
        self.also()
        return self.green


@pytest.fixture
def check(world: World) -> Checks:
    found = Checks()
    world.patch.setattr(update, "_check", found)
    return found


REPOS = ("origin.git", "ana", "bea", "mate")


@pytest.fixture
def ready(world: World, check: Checks, tmp_path_factory: pytest.TempPathFactory) -> World:
    """1.3 is closed and merged in main. bea's 1.5 is done, in her branch, and origin/main
    here is still the old one. Made once, and copied for every other test."""
    kept = tmp_path_factory.getbasetemp() / "update-ready"
    if not kept.exists():
        world.ok("ana", *REGISTER)
        world.ok("bea", "join", "1.5")
        merge_the_lower(world)
        for name in REPOS:
            shutil.copytree(world.tmp / name, kept.with_suffix(".tmp") / name, symlinks=True)
        kept.with_suffix(".tmp").rename(kept)
        return world
    for name in REPOS:
        shutil.rmtree(world.tmp / name, ignore_errors=True)
        shutil.copytree(kept / name, world.tmp / name, symlinks=True)
    for name in REPOS[1:]:
        git(world.tmp / name, "remote", "set-url", "origin", str(world.origin))
    return world


def merge_the_lower(joined: World) -> None:
    base = {"progress/history.md": HISTORY, "progress/current.md": "none\n", NOTES: "a\nb\nc\n"}
    for rel, text in base.items():
        joined.merge(rel, text)
    for who in ("ana", "bea"):
        clone = joined.clone(who)
        git(clone, "pull", "-q", "--no-edit", "--no-rebase", "origin", "main")
    work(joined, "bea", "1.5.1")
    work(joined, "ana", "1.3.1")
    approve(joined, "1.3")
    save(joined.clone("ana"), "close 1.3")
    land(joined, A_BRANCH, "ana")


def work(world: World, who: str, sid: str) -> None:
    """The last subtask of a line, closed: spec, plan, code, history and session."""
    clone = world.clone(who)
    spec = clone / SPEC.format(sid)
    if not spec.exists():
        spec.parent.mkdir(exist_ok=True)
        text = (world.clone("ana") / SPEC.format("1.3.1")).read_text()
        spec.write_text(text.replace("1.3.1", sid).replace("131", sid.replace(".", "")))
    spec.write_text(spec.read_text().replace("status: in_progress", "status: done"))
    code = clone / f"src/app/m{sid.replace('.', '')}.py"
    code.parent.mkdir(parents=True, exist_ok=True)
    code.write_text("x = 1\n")
    with (clone / "progress/history.md").open("a") as log:
        log.write(entry(sid))
    (clone / "progress/current.md").write_text(f"{sid}\n")
    plan = ["python3", str(TOOLKIT / "lib/sync_plan.py")]
    subprocess.run(plan, cwd=clone, check=True, capture_output=True)
    save(clone, f"feat: it works [{sid}]")


def land(world: World, branch: str, who: str) -> None:
    """GitHub merges the PR of <branch>."""
    git(world.clone(who), "push", "-q", str(world.origin), f"{branch}:refs/heads/{branch}")
    mate = world.tmp / "mate"
    git(mate, "fetch", "-q", "origin")
    git(mate, "switch", "-q", "--detach", "origin/main")
    git(mate, "merge", "-q", "--no-ff", "-X", "theirs", "--no-edit", f"origin/{branch}")
    git(mate, "push", "-q", "origin", "HEAD:main")
    git(mate, "switch", "-q", "main")
    git(mate, "merge", "-q", "--ff-only", "origin/main")
    git(world.origin, "update-ref", "-d", f"refs/heads/{branch}")


def commit(world: World, rel: str, text: str | None, who: str = "bea") -> None:
    path = world.clone(who) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if text is None:
        path.unlink()
    else:
        path.write_text(text)
    save(world.clone(who), f"edit {rel}")


def clash(world: World, rel: str = NOTES) -> None:
    commit(world, rel, "a\nbea\nc\n")
    world.merge(rel, "a\nana\nc\n")


def run(world: World, *args: str, who: str = "bea", where: Path | None = None) -> tuple[int, str]:
    here = where or world.clone(who)
    world.capsys.readouterr()
    for module in (_oracle, _contract, _guard):
        world.patch.setattr(module, "ROOT", here.resolve())
    with world.at(who, here):
        rc = update.main(list(args))
    out, err = world.capsys.readouterr()
    return rc, out + err


def ok(world: World, *args: str, who: str = "bea") -> str:
    rc, out = run(world, *args, who=who)
    assert rc == 0, out
    return out


def fails(world: World, *args: str, who: str = "bea") -> str:
    rc, out = run(world, *args, who=who)
    assert rc == 1, out
    last = [line for line in out.splitlines() if line.startswith("[FAIL]")]
    assert last and all(re.fullmatch(r"\[FAIL\] +parallel: .+ → .+", line) for line in last), out
    return out


def at(world: World, rev: str = "HEAD", who: str = "bea") -> str:
    return git(world.clone(who), "rev-parse", rev)


def text(world: World, rel: str) -> str:
    return (world.clone("bea") / rel).read_text()


def git_file(world: World, name: str) -> Path:
    return world.clone("bea") / ".git" / name


def clean(world: World) -> None:
    """Nothing half done in the clone of bea."""
    clone = world.clone("bea")
    assert git(clone, "status", "--porcelain") == ""
    for name in (STATE, LEFT, "MERGE_HEAD", "MERGE_MSG", "index.lock"):
        assert not git_file(world, name).exists(), name


def updated(world: World, before: str) -> None:
    """bea's branch has main in one merge commit, with what is derived made again."""
    clone = world.clone("bea")
    clean(world)
    main = git(world.origin, "rev-parse", "main")
    assert git(clone, "log", "-1", "--format=%P").split() == [before, main]
    assert git(clone, "branch", "--show-current") == B_BRANCH
    res = subprocess.run(
        ["python3", str(TOOLKIT / "lib/sync_plan.py"), "--check"], cwd=clone, capture_output=True
    )
    assert res.returncode == 0, res.stdout
    assert not MARKS.search(text(world, "feature_list.json") + text(world, PLAN))
    records = ledger.parse(text(world, str(ledger.PATH)))
    assert [record.line for record in records] == ["1.3", "1.5"]
    assert text(world, "progress/current.md") == "1.5.1\n"
    history = text(world, "progress/history.md")
    assert history == HISTORY + entry("1.3.1") + entry("1.5.1")
    plan = text(world, "docs/plan/PLAN.md")
    assert "[x] [1.3.1" in plan and "[x] [1.5.1" in plan


def untouched(world: World, before: str) -> None:
    clean(world)
    assert at(world) == before


def pair_is(world: World, *states: str) -> None:
    found = world.registered()
    assert [f"{e.id} {e.state}" for e in found.lines] == list(states) if found else not states


BOTH = ("1.3 active", "1.5 active")


# ── what is derived ──────────────────────────────────────────────────────────


def lock(world: World) -> list[_parallel_lock.Refusal]:
    found = world.registered()
    assert found
    with world.at("bea"):
        return _parallel_lock.close_lock_problems("1.5", found)


def test_only_derived_conflicts_are_solved_and_committed(ready: World, check: Checks) -> None:
    before, ana = at(ready), at(ready, who="ana")
    git(ready.clone("bea"), "fetch", "-q", "origin")
    assert lock(ready)
    out = ok(ready, "update")
    updated(ready, before)
    assert lock(ready) == []  # 1.5 may close now
    assert check.heads == [at(ready)], out  # after the commit
    assert at(ready, who="ana") == ana
    pair_is(ready, *BOTH)


def test_the_commit_has_no_attribution_and_is_no_stray(ready: World) -> None:
    ok(ready, "update")
    clone = ready.clone("bea")
    assert git(clone, "log", "-1", "--format=%B") == f"Merge origin/main into {B_BRANCH}"


def test_again_there_is_nothing_to_do(ready: World, check: Checks) -> None:
    ok(ready, "update")
    head = at(ready)
    assert "already" in ok(ready, "update")
    untouched(ready, head)
    assert len(check.heads) == 1


def test_no_local_setting_nor_hook_changes_the_merge(ready: World) -> None:
    clone, before = ready.clone("bea"), at(ready)
    settings = {"merge.ff": "only", "rerere.enabled": "true", "diff.external": "false"}
    for key, value in settings.items():
        git(clone, "config", key, value)
    for name in ("pre-merge-commit", "commit-msg", "pre-commit", "post-merge"):
        hook = clone / ".git/hooks" / name
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
    ok(ready, "update")
    updated(ready, before)


def test_the_name_of_the_project_is_kept(ready: World) -> None:
    """The file in conflict cannot be read, and it is where the name is."""
    names = {json.loads(text(ready, "feature_list.json"))["project"]}
    ok(ready, "update")
    assert {json.loads(text(ready, "feature_list.json"))["project"]} == names


PLAN = "docs/plan/PLAN.md"


def reworded(world: World, who: str, word: str) -> str:
    old = git(world.clone(who), "show", f"HEAD:{PLAN}")
    assert "## Vision\nv." in old
    return old.replace("## Vision\nv.", f"## Vision\n{word}")


@pytest.mark.parametrize("side", ["main", "bea"])
def test_the_text_of_the_plan_is_of_whoever_changed_it(ready: World, side: str) -> None:
    if side == "main":
        ready.merge(PLAN, reworded(ready, "ana", "new."))
    else:
        commit(ready, PLAN, reworded(ready, "bea", "new."))
    before = at(ready)
    ok(ready, "update")
    updated(ready, before)
    assert "## Vision\nnew." in text(ready, PLAN)


def test_a_file_only_one_side_has(ready: World) -> None:
    commit(ready, "progress/history.md", None)
    ready.merge("docs/new.md", "x\n")
    ok(ready, "update")
    assert text(ready, "progress/history.md") == HISTORY + entry("1.3.1")  # a log is not lost
    assert text(ready, "docs/new.md") == "x\n"


def test_a_red_check_after_the_commit_is_said_until_it_is_green(
    ready: World, check: Checks
) -> None:
    before = at(ready)
    check.green = False
    assert "make check" in fails(ready, "update")
    head = at(ready)
    assert git(ready.clone("bea"), "log", "-1", "--format=%P").split()[0] == before
    assert "make check" in fails(ready, "update")
    check.green = True
    ok(ready, "update")
    updated(ready, before)
    ok(ready, "update")
    assert check.heads == [head] * 3


# ── when there is nothing to update, or it cannot start ──────────────────────


def test_without_origin_or_pair_nothing_changes(ready: World, check: Checks) -> None:
    before = at(ready)
    ready.drop(registry.REF)
    assert "[SKIP]" in ok(ready, "update")
    git(ready.clone("bea"), "remote", "remove", "origin")
    assert "[SKIP]" in ok(ready, "update")
    untouched(ready, before)
    assert check.heads == []


def test_only_from_the_worktree_and_branch_of_the_line(ready: World) -> None:
    before = at(ready)
    git(ready.tmp, "clone", "-q", str(ready.origin), "carla")
    assert "1.3" in fails(ready, "update", who="carla")
    git(ready.clone("bea"), "switch", "-q", "-c", "other")
    assert B_BRANCH in fails(ready, "update")
    git(ready.clone("bea"), "switch", "-q", B_BRANCH)
    untouched(ready, before)


@pytest.mark.parametrize("rel", ["new.txt", NOTES])
def test_a_tree_with_changes_is_left_alone(ready: World, rel: str) -> None:
    before = at(ready)
    (ready.clone("bea") / rel).write_text("mine\n")
    assert rel in fails(ready, "update")
    assert (at(ready), text(ready, rel)) == (before, "mine\n")
    assert not git_file(ready, "MERGE_HEAD").exists()


def test_an_ignored_file_that_main_brings_is_not_overwritten(ready: World) -> None:
    commit(ready, ".gitignore", "local.cfg\n")
    mine = ready.clone("bea") / "local.cfg"
    mine.write_text("mine\n")
    ready.merge("local.cfg", "theirs\n")
    before = at(ready)
    assert "local.cfg" in fails(ready, "update")
    untouched(ready, before)
    assert mine.read_text() == "mine\n"
    mine.unlink()
    ok(ready, "update")
    assert mine.read_text() == "theirs\n"


@pytest.mark.parametrize(("local", "theirs"), [("x", "x/y.json"), ("x/y.json", "x")])
def test_an_ignored_file_in_the_way_of_a_directory(ready: World, local: str, theirs: str) -> None:
    commit(ready, ".gitignore", "x\n")
    mine = ready.clone("bea") / local
    mine.parent.mkdir(exist_ok=True)
    mine.write_text("mine\n")
    ready.merge(theirs, "theirs\n")
    before = at(ready)
    assert local in fails(ready, "update")
    untouched(ready, before)
    assert mine.read_text() == "mine\n"


def test_an_ignored_file_where_this_branch_deleted_one(ready: World) -> None:
    title = "x\n"
    commit(ready, "local.cfg", title)
    ready.merge("local.cfg", title)
    ok(ready, "update")
    commit(ready, "local.cfg", None)
    commit(ready, ".gitignore", "local.cfg\n")
    mine = ready.clone("bea") / "local.cfg"
    mine.write_text("mine\n")
    ready.merge("local.cfg", "theirs\n")
    before = at(ready)
    assert "local.cfg" in fails(ready, "update")
    untouched(ready, before)
    assert mine.read_text() == "mine\n"


def test_a_directory_that_main_makes_a_file(ready: World) -> None:
    ready.merge("x/y.json", "old\n")
    ok(ready, "update")
    mate = ready.tmp / "mate"
    git(mate, "rm", "-q", "x/y.json")
    git(mate, "commit", "-qm", "gone")
    ready.merge("x", "new\n")
    ok(ready, "update")
    assert text(ready, "x") == "new\n"


def test_origin_that_does_not_answer(ready: World) -> None:
    before, clone = at(ready), ready.clone("bea")
    git(clone, "remote", "set-url", "origin", str(ready.tmp / "gone.git"))
    assert "cannot reach origin" in fails(ready, "update")
    git(clone, "remote", "set-url", "origin", str(ready.origin))
    untouched(ready, before)


def test_a_merge_somebody_else_started_is_not_touched(ready: World) -> None:
    clash(ready)
    clone = ready.clone("bea")
    git(clone, "fetch", "-q", "origin")
    subprocess.run(["git", "merge", "origin/main"], cwd=clone, capture_output=True)
    before = git(clone, "status", "--porcelain")
    for args in (("update",), ("show",), ("approved", "0" * 40)):
        assert "git merge --abort" in fails(ready, *args)
    assert git(clone, "status", "--porcelain") == before
    assert not git_file(ready, STATE).exists()


def test_two_at_once(ready: World) -> None:
    before = at(ready)
    with ready.at("bea"), update._only_one():
        assert "running" in fails(ready, "update")
    untouched(ready, before)


# ── conflicts that need a person ─────────────────────────────────────────────


def stopped(world: World, *paths: str) -> None:
    """The merge is half done, everything derived is solved, and the guard opens <paths>."""
    clone = world.clone("bea").resolve()
    state = json.loads(git_file(world, STATE).read_text())
    assert (state["v"], state["head"]) == (1, at(world))
    assert state["merge_head"] == at(world, "MERGE_HEAD") == git(world.origin, "rev-parse", "main")
    assert set(state["paths"]) == set(paths)
    left = _parallel_guard.unmerged(clone)
    assert set(left) <= set(paths)
    look = _parallel_guard.look(clone)
    parked = look.parked() if look else None
    assert parked and (parked.why, parked.paths) == ("", frozenset(paths))
    assert look and _parallel_guard.left_by_merge(look)
    assert not MARKS.search(text(world, "feature_list.json") + text(world, PLAN))
    assert text(world, "progress/current.md") == "1.5.1\n"


def test_a_code_conflict_stops_with_the_merge_half_done(ready: World, check: Checks) -> None:
    clash(ready)
    before = at(ready)
    out = fails(ready, "update")
    assert NOTES in out and "SHOW=1" in out
    stopped(ready, NOTES)
    state = git_file(ready, STATE).read_text()
    assert NOTES in fails(ready, "update")  # says it again
    stopped(ready, NOTES)
    assert git_file(ready, STATE).read_text() == state
    assert (at(ready), check.heads) == (before, [])
    pair_is(ready, *BOTH)


def test_an_abort_by_the_human_starts_over(ready: World) -> None:
    clash(ready)
    before = at(ready)
    fails(ready, "update")
    git(ready.clone("bea"), "merge", "--abort")
    fails(ready, "update")
    stopped(ready, NOTES)
    git(ready.clone("bea"), "merge", "--abort")
    git(ready.clone("bea"), "revert", "--no-edit", "HEAD")
    before = at(ready)
    ok(ready, "update")
    updated(ready, before)


SEALED = (
    SPEC.format("1.2.1"),
    "docs/plan/phase-01-p01.md",
    "docs/plan/issues/ISS-4-x.md",
    "docs/stack.md",
    "tests/acceptance/test_1.2.1.py",
    "progress/acceptance_1.2.1.sha256",
    "progress/plan_task_1.2.sha256",
    "tests/conftest.py",
    "pyproject.toml",
    "harness.toml",
)


@pytest.mark.parametrize("rel", SEALED)
def test_a_sealed_conflict_undoes_the_merge(ready: World, check: Checks, rel: str) -> None:
    clash(ready, rel)
    clash(ready)
    before = at(ready)
    out = fails(ready, "update")
    assert rel in out and NOTES not in out
    assert "re-plan" in out and "make parallel-update" in out
    untouched(ready, before)
    assert check.heads == []
    pair_is(ready, *BOTH)


def fresh(world: World, *args: str) -> subprocess.CompletedProcess[str]:
    """In a process of its own: nothing of an earlier harness.toml is remembered."""
    clone = world.clone("bea")
    with world.at("bea"):
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(clone)}
        command = ["python3", "-B", str(TOOLKIT / "lib/_parallel_update.py"), *args]
        return subprocess.run(command, cwd=clone, env=env, capture_output=True, text=True)


def test_a_configuration_in_conflict_next_to_another_file(ready: World) -> None:
    clash(ready, "harness.toml")
    commit(ready, "src/app/x.py", "x = 1\n")
    ready.merge("src/app/x.py", "x = 2\n")
    before = at(ready)
    res = fresh(ready, "update")
    assert res.returncode == 1 and "harness.toml" in res.stdout, res.stdout + res.stderr
    assert "sealed" in res.stdout and "Traceback" not in res.stderr
    untouched(ready, before)


@pytest.mark.parametrize("more", [True, False])
def test_a_merged_configuration_that_cannot_be_read(ready: World, more: bool) -> None:
    """Each side is right, git merges them, and the same table is there twice."""
    old = text(ready, "harness.toml")
    middle = "".join(f"# {n}\n" for n in range(9))
    commit(ready, "harness.toml", f"{old}{middle}")
    ready.merge("harness.toml", f"{old}{middle}")
    git(ready.clone("bea"), "pull", "-q", "--no-rebase", "-X", "ours", "origin", "main")
    commit(ready, "harness.toml", f"[pr]\nauto = true\n{old}{middle}")
    ready.merge("harness.toml", f"{old}{middle}[pr]\nauto = false\n")
    if more:
        clash(ready, "src/app/x.py")
    before = at(ready)
    res = fresh(ready, "update")
    assert res.returncode == 1 and "harness.toml" in res.stdout, res.stdout + res.stderr
    untouched(ready, before)


@pytest.mark.parametrize("who", ["ana", "bea"])
def test_a_session_file_that_one_side_deleted(ready: World, who: str) -> None:
    """Ours, also when ours is none."""
    rel = "progress/current.md"
    if who == "bea":
        commit(ready, rel, None)
    else:
        mate = ready.tmp / "mate"
        git(mate, "rm", "-q", rel)
        git(mate, "commit", "-qm", "gone")
        git(mate, "push", "-q", "origin", "HEAD:main")
    ok(ready, "update")
    clean(ready)
    assert (ready.clone("bea") / rel).exists() == (who == "ana")


@pytest.mark.parametrize("who", ["ana", "bea"])
def test_the_ledger_that_only_one_side_has(ready: World, who: str) -> None:
    rel = str(ledger.PATH)
    if who == "bea":
        commit(ready, rel, None)
        ready.merge(rel, git(ready.origin, "show", f"main:{rel}") + "\n\n")
    else:
        mate = ready.tmp / "mate"
        git(mate, "rm", "-q", rel)
        git(mate, "commit", "-qm", "gone")
        git(mate, "push", "-q", "origin", "HEAD:main")
    ok(ready, "update")
    clean(ready)
    lines = [record.line for record in ledger.parse(text(ready, rel))]
    assert lines == ["1.3" if who == "bea" else "1.5"]


def test_a_branch_with_merge_options_still_stops(ready: World) -> None:
    clash(ready)
    git(ready.clone("bea"), "config", f"branch.{B_BRANCH}.mergeOptions", "-Xours --squash")
    assert NOTES in fails(ready, "update")
    stopped(ready, NOTES)


def test_two_texts_of_the_plan_undo_the_merge(ready: World) -> None:
    ready.merge(PLAN, reworded(ready, "ana", "theirs."))
    commit(ready, PLAN, reworded(ready, "bea", "mine."))
    before = at(ready)
    assert PLAN in fails(ready, "update")
    untouched(ready, before)


def test_a_merged_plan_that_cannot_be_read_undoes_the_merge(ready: World) -> None:
    """Each side is right; together they have the same subtask twice."""
    spec = text(ready, SPEC.format("1.5.1")).replace("1.5.1", "1.5.2")
    commit(ready, SPEC.format("1.5.2"), spec)
    ready.merge("docs/plan/phase-01-p01/1.5.2-other.md", spec)
    before = at(ready)
    assert "1.5.2" in fails(ready, "update")
    untouched(ready, before)


# ── SHOW=1 ───────────────────────────────────────────────────────────────────

RE_PRINT = re.compile(r"APPROVED=([0-9a-f]{40})\b")


@pytest.fixture
def parked(ready: World) -> World:
    clash(ready)
    fails(ready, "update")
    return ready


def solve(world: World, rel: str = NOTES, body: str = "a\nboth\nc\n") -> None:
    (world.clone("bea") / rel).write_text(body)


def shown(world: World) -> str:
    found = RE_PRINT.search(ok(world, "show"))
    assert found
    return found.group(1)


def test_show_prints_the_whole_index_and_its_print(parked: World) -> None:
    solve(parked)
    before = at(parked)
    out = ok(parked, "show")
    assert "+both" in out and "+++ b/src/app/m131.py" in out  # the resolution, and the rest
    tree = git(parked.clone("bea"), "write-tree")
    assert all(oid in out for oid in (tree, before, at(parked, "MERGE_HEAD")))
    assert RE_PRINT.search(out)
    assert ok(parked, "show") == out
    assert at(parked) == before
    stopped(parked, NOTES)


def test_show_works_without_network(parked: World) -> None:
    solve(parked)
    git(parked.clone("bea"), "remote", "set-url", "origin", str(parked.tmp / "gone.git"))
    shown(parked)


@pytest.mark.parametrize("args", [("show",), ("approved", "0" * 40)])
def test_without_a_stopped_merge(ready: World, args: tuple[str, ...]) -> None:
    before = at(ready)
    assert "make parallel-update" in fails(ready, *args)
    untouched(ready, before)


def test_show_refuses_what_is_not_solved(parked: World) -> None:
    assert NOTES in fails(parked, "show")
    solve(parked, body="a\n<<<<<<< HEAD\nbea\nc\n")
    assert NOTES in fails(parked, "show")
    solve(parked, body="a\nbea\n=======\nana\nc\n")
    assert NOTES in fails(parked, "show")
    assert _parallel_guard.unmerged(parked.clone("bea"))


def test_a_separator_next_to_a_heading_that_was_there(ready: World) -> None:
    title = "Title\n=======\na\nb\nc\n"
    commit(ready, NOTES, title)  # the same text in both, and then main is in this branch
    ready.merge(NOTES, title)
    ok(ready, "update")
    commit(ready, NOTES, "Title\n=======\na\nbea\nc\n")
    ready.merge(NOTES, "Title\n=======\na\nana\nc\n")
    fails(ready, "update")
    solve(ready, body="Title\n=======\na\nbea\n=======\nana\nc\n")
    assert NOTES in fails(ready, "show")
    solve(ready, body="Title\n=======\na\nboth\nc\n")
    shown(ready)


def test_a_heading_that_only_one_side_keeps(ready: World) -> None:
    title = "Title\n=======\na\nb\nc\n"
    commit(ready, NOTES, title)
    ready.merge(NOTES, title)
    ok(ready, "update")
    commit(ready, NOTES, "a\nb\nc\n")
    ready.merge(NOTES, "Title\n=======\nana\nb\nc\n")
    fails(ready, "update")
    solve(ready, body="Title\n=======\nana\nb\nc\n")
    shown(ready)


def test_a_separator_of_another_width(ready: World) -> None:
    commit(ready, ".gitattributes", f"{NOTES} conflict-marker-size=9\n")
    clash(ready)
    fails(ready, "update")
    solve(ready, body=f"a\nbea\n{'=' * 9}\nana\nc\n")
    assert NOTES in fails(ready, "show")
    solve(ready)
    shown(ready)


def test_a_file_solved_by_deleting_it(parked: World, check: Checks) -> None:
    (parked.clone("bea") / NOTES).unlink()
    before = at(parked)
    assert shown(parked) == shown(parked)
    ok(parked, "approved", shown(parked))
    assert not (parked.clone("bea") / NOTES).exists()
    updated(parked, before)


def test_a_file_main_deleted_that_comes_back_ignored(ready: World, check: Checks) -> None:
    ready.merge("gen.py", "x\n")
    ok(ready, "update")
    commit(ready, ".gitignore", "gen.py\n")
    commit(ready, NOTES, "a\nbea\nc\n")
    mate = ready.tmp / "mate"
    git(mate, "rm", "-q", "gen.py")
    git(mate, "commit", "-qm", "gone")
    ready.merge(NOTES, "a\nana\nc\n")
    fails(ready, "update")
    solve(ready)
    good, before, checks = shown(ready), at(ready), len(check.heads)
    solve(ready, "gen.py", "back\n")
    assert "gen.py" in fails(ready, "approved", good)
    (ready.clone("bea") / "gen.py").unlink()
    check.also = lambda: solve(ready, "gen.py", "back\n")
    assert "gen.py" in fails(ready, "approved", good)
    assert (at(ready), len(check.heads)) == (before, checks + 1)
    out = fails(ready, "approved", good)
    assert "moves it away" in out
    (ready.clone("bea") / "gen.py").unlink()
    check.also = lambda: None
    ok(ready, "approved", shown(ready))


def test_a_deleted_file_that_comes_back_ignored(ready: World, check: Checks) -> None:
    clash(ready)
    commit(ready, ".gitignore", f"{NOTES}\n")
    fails(ready, "update")
    (ready.clone("bea") / NOTES).unlink()
    good, before = shown(ready), at(ready)
    solve(ready)
    assert NOTES in fails(ready, "approved", good)
    assert (at(ready), check.heads) == (before, [])


@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("rel", ["src/app/m131.py", "new.txt", "feature_list.json"])
def test_nothing_but_the_conflicts_may_change(parked: World, rel: str, staged: bool) -> None:
    solve(parked)
    good = shown(parked)
    solve(parked, rel, "mine\n")
    if staged:
        git(parked.clone("bea"), "add", rel)
    before = at(parked)
    for args in (("show",), ("approved", good)):
        assert rel in fails(parked, *args)
    assert at(parked) == before


# ── APPROVED=<print> ─────────────────────────────────────────────────────────


def test_what_was_approved_is_what_is_committed(parked: World, check: Checks) -> None:
    solve(parked)
    good, before = shown(parked), at(parked)
    tree = git(parked.clone("bea"), "write-tree")
    ok(parked, "approved", good)
    updated(parked, before)
    assert at(parked, "HEAD^{tree}") == tree
    assert text(parked, NOTES) == "a\nboth\nc\n"
    assert check.heads == [before]  # before the commit
    pair_is(parked, *BOTH)
    ok(parked, "update")
    assert check.heads == [before]


def test_a_conflict_solved_as_this_branch_had_it(parked: World) -> None:
    solve(parked, body="a\nbea\nc\n")
    before = at(parked)
    ok(parked, "approved", shown(parked))
    updated(parked, before)
    assert text(parked, NOTES) == "a\nbea\nc\n"


def refuses(world: World, print_: str) -> str:
    """Not committed, and still open for another resolution."""
    before = at(world)
    out = fails(world, "approved", print_)
    assert at(world) == before
    stopped(world, NOTES)
    return out


def test_another_print_commits_nothing(parked: World, check: Checks) -> None:
    solve(parked)
    assert "SHOW=1" in refuses(parked, "0" * 40)  # never shown
    good = shown(parked)
    assert "SHOW=1" in refuses(parked, "0" * 40)
    solve(parked, body="a\nlater\nc\n")
    assert "SHOW=1" in refuses(parked, good)  # not staged
    git(parked.clone("bea"), "add", NOTES)
    assert "SHOW=1" in refuses(parked, good)
    assert check.heads == []


def test_a_red_check_commits_nothing_and_can_be_solved_again(parked: World, check: Checks) -> None:
    solve(parked)
    check.green, before = False, at(parked)
    assert "make check" in refuses(parked, shown(parked))
    check.green = True
    solve(parked, body="a\nbetter\nc\n")
    ok(parked, "approved", shown(parked))
    updated(parked, before)


def test_a_check_that_changes_the_tree_commits_nothing(parked: World, check: Checks) -> None:
    solve(parked)
    good = shown(parked)
    check.also = lambda: solve(parked, body="a\nformatted\nc\n")
    refuses(parked, good)


def test_a_merge_that_ends_during_the_check_is_not_committed(parked: World, check: Checks) -> None:
    solve(parked)
    good, before = shown(parked), at(parked)
    check.also = lambda: git(parked.clone("bea"), "merge", "--quit")
    fails(parked, "approved", good)
    assert at(parked) == before


def test_a_broken_seal_commits_nothing(parked: World, check: Checks) -> None:
    solve(parked)
    good = shown(parked)
    parked.patch.setattr(_guard, "check_seals", lambda: 1)
    assert "seal" in refuses(parked, good)
    assert check.heads == []


def test_a_plan_out_of_sync_commits_nothing(parked: World, check: Checks) -> None:
    solve(parked)
    good = shown(parked)
    parked.patch.setattr(sync_plan, "main", lambda _: 1)
    assert "plan" in refuses(parked, good)
    assert check.heads == []


def test_no_variable_replaces_the_check(ready: World, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, str]] = []

    def launched(_: list[str], env: dict[str, str], check: bool) -> object:
        seen.append(env)
        return subprocess.CompletedProcess([], 0)

    names = ("HARNESS_CHECK_CMD", "HARNESS_ASSUME_APPROVED", "MAKEFLAGS", "MFLAGS", "APPROVED")
    for name in names:
        monkeypatch.setenv(name, "true")
    monkeypatch.setattr(update.subprocess, "run", launched)  # type: ignore[attr-defined]
    assert REAL_CHECK()
    assert not set(names) & set(seen[0])


# ── deaths and lost answers ──────────────────────────────────────────────────

STEPS = (
    *(("_save_left", 1), ("_merge", 1), ("_solve_derived", 1), ("_tree_without", 1)),
    *(("_save_left", 2), ("_point", 1), ("_forget_merge", 1)),
)


def crash_at(patch: pytest.MonkeyPatch, step: str, call: int) -> None:
    """Die right after the <call>th time that <step> is done."""
    real, calls = getattr(update, step), iter(range(1, call + 1))

    def dies(*args: object, **more: object) -> object:
        done = real(*args, **more)
        if next(calls, call) == call:
            raise Crash
        return done

    patch.setattr(update, step, dies)


@pytest.mark.parametrize(("step", "call"), STEPS)
def test_a_death_after_each_step_of_the_derived_merge(
    ready: World, check: Checks, step: str, call: int
) -> None:
    before = at(ready)
    with ready.patch.context() as patch:
        crash_at(patch, step, call)
        with pytest.raises(Crash):
            run(ready, "update")
    ok(ready, "update")
    updated(ready, before)
    assert check.heads == [at(ready)]


@pytest.mark.parametrize(("step", "call"), [*STEPS[:-2], ("_save_state", 1)])
def test_a_death_after_each_step_before_it_stops(ready: World, step: str, call: int) -> None:
    clash(ready)
    with ready.patch.context() as patch:
        crash_at(patch, step, call)
        with pytest.raises(Crash):
            run(ready, "update")
    assert NOTES in fails(ready, "update")
    stopped(ready, NOTES)


@pytest.mark.parametrize("step", ["_point", "_forget_merge"])
def test_a_death_around_the_approved_commit(parked: World, step: str) -> None:
    solve(parked)
    good, before = shown(parked), at(parked)
    with parked.patch.context() as patch:
        crash_after(patch, update, step)
        with pytest.raises(Crash):
            run(parked, "approved", good)
    ok(parked, "update")
    updated(parked, before)


def lost_lookup(world: World, name: str, since: str, rc: int) -> None:
    """git fails once, when it is asked what <name> is after the <since> step."""
    real, done = registry._git, {"since": False, "failed": False}

    def git_(*args: str, **more: Any) -> subprocess.CompletedProcess[str]:
        if done["since"] and not done["failed"] and args[-1] == f"{name}^{{commit}}":
            done["failed"] = True
            return subprocess.CompletedProcess(args, rc, "", "fatal: cannot read")
        res = real(*args, **more)
        done["since"] = done["since"] or since in args
        return res

    world.patch.setattr(registry, "_git", git_)


@pytest.mark.parametrize("rc", [128, 1])
@pytest.mark.parametrize(
    ("name", "since"), [("HEAD", "merge-base"), ("MERGE_HEAD", "--no-ff"), ("MERGE_HEAD", "fetch")]
)
def test_a_lookup_that_fails_once(ready: World, name: str, since: str, rc: int) -> None:
    before = at(ready)
    lost_lookup(ready, name, since, rc)
    run(ready, "update")
    ok(ready, "update")
    updated(ready, before)


def test_a_death_before_the_abort_of_a_sealed_conflict(ready: World) -> None:
    clash(ready, "docs/stack.md")
    before = at(ready)
    with ready.patch.context() as patch:
        crash_after(patch, update, "_merge")
        with pytest.raises(Crash):
            run(ready, "update")
    assert "docs/stack.md" in fails(ready, "update")
    untouched(ready, before)


# ── release ──────────────────────────────────────────────────────────────────


def finish_both(world: World) -> None:
    ok(world, "update")
    approve(world, "1.5")
    save(world.clone("bea"), "close 1.5")
    land(world, B_BRANCH, "bea")


def test_a_line_that_is_over_has_nothing_to_update(ready: World) -> None:
    before = at(ready, who="ana")
    assert "1.5" in ok(ready, "update", who="ana")
    assert at(ready, who="ana") == before
    pair_is(ready, *BOTH)


@pytest.mark.parametrize("name", ["update", "release"])
@pytest.mark.parametrize("who", ["ana", "bea", "carla"])
def test_anybody_releases_a_pair_that_is_over(ready: World, name: str, who: str) -> None:
    finish_both(ready)
    if who == "carla":
        git(ready.tmp, "clone", "-q", str(ready.origin), "carla")
    ok(ready, name, who=who)
    pair_is(ready)
    ok(ready, name, who=who)


@pytest.mark.parametrize("mode", ["fail", "lost", "fail-once"])
def test_a_release_whose_push_fails(ready: World, mode: str) -> None:
    finish_both(ready)
    ready.fault(mode)
    run(ready, "update")
    ready.heal()
    ok(ready, "update")
    pair_is(ready)


def test_a_pair_with_an_open_line_is_not_released(ready: World) -> None:
    assert "1.5" in fails(ready, "release")
    pair_is(ready, *BOTH)


def test_abandon(world: World) -> None:
    world.ok("ana", *REGISTER)
    ok(world, "release", "1.5", who="ana")
    pair_is(world, "1.3 active", "1.5 abandoned")


@pytest.mark.parametrize(
    "args",
    [(), ("x",), ("approved",), ("approved", "x"), ("approved", "0" * 39), ("show", "1"),
     ("release", "x; y"), ("release", "--abandon")],
    ids=str,
)  # fmt: skip
def test_usage(ready: World, args: tuple[str, ...]) -> None:
    before = at(ready)
    assert run(ready, *args)[0] == 2
    untouched(ready, before)
