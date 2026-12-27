"""A `now` issue while a pair is open (step 13c of the parallel design, decision D5).

Same world as test_parallel_pair.py: ana (1.3) and bea (1.5), each in a clone of a bare
origin. ana is between two subtasks and starts issue #14 from her worktree: it takes the
place of 1.3, which waits until the issue is merged or given back. The fake `gh` keeps the
issue and the PRs. Every test ends in what origin, GitHub and the clones have.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import _config
import _contract
import _guard
import _issue
import _oracle
import _parallel
import _parallel_interrupt as interrupt
import _parallel_lock as lock
import _parallel_pair as pair
import _parallel_publish as publish
import _parallel_registry as registry
import _parallel_task as task
import _parallel_update as update
import pytest
from conftest import Plan
from test_parallel_issue import CLAIM, HEADER, IN_PROGRESS, ISSUE_GH, github, one_line_each
from test_parallel_kickoff import plan_at, write_specs
from test_parallel_lock import FAIL_LINE, finish, harness, merge_close, refused
from test_parallel_pair import (
    A_BRANCH,
    B_BRANCH,
    BOTH,
    REF,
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

IID = "ISS-14"
BRANCH = "fix/ISS-14-fix-thing"
SPEC = "docs/plan/issues/ISS-14-fix-thing/ISS-14.1-s.md"
CODE = "src/app/thing.py"
QUEUED = {"state": "OPEN", "labels": ["bug", "priority:now"], "assignees": []}
TAKEN = {"state": "OPEN", "labels": ["bug", IN_PROGRESS], "assignees": ["ana"]}


@pytest.fixture
def lane(joined: World) -> World:
    """ana is between two subtasks of 1.3, and #14 is in the queue as `now`."""
    (joined.tmp / "bin/gh").write_text(ISSUE_GH)
    joined.gh(issue=QUEUED)
    finish(joined, "ana", "1.3")
    return joined


@pytest.fixture
def paused(lane: World) -> World:
    issue_ok(lane, "start")
    return lane


def here(world: World, who: str, command: Callable[[], int]) -> tuple[int, str]:
    root = world.clone(who).resolve()
    for module in (_oracle, _contract, _guard):
        world.patch.setattr(module, "ROOT", root)
    world.capsys.readouterr()
    with world.at(who):
        rc = command()
    out = world.capsys.readouterr()
    return rc, out.out + out.err


def issue(world: World, verb: str, *args: str, who: str = "ana") -> tuple[int, str]:
    return here(world, who, lambda: _issue.main([verb, *(args or ("14",))]))


def issue_ok(world: World, verb: str, *args: str, who: str = "ana") -> str:
    rc, out = issue(world, verb, *args, who=who)
    assert rc == 0, out
    return out


def issue_fails(world: World, verb: str, *args: str, who: str = "ana") -> str:
    rc, out = issue(world, verb, *args, who=who)
    assert rc == 1, out
    return one_line_each(out)


def reserve(world: World, line: str, who: str = "ana") -> tuple[int, str]:
    return here(world, who, lambda: pair.main(["reserve", line]))


def release(world: World, *args: str, who: str = "ana") -> tuple[int, str]:
    return here(world, who, lambda: pair.main(["release", *args]))


def published(world: World, *args: str, who: str = "ana") -> tuple[int, str]:
    return here(world, who, lambda: publish.main(list(args)))


def held(world: World) -> registry.Interrupt | None:
    return world.entry("1.3").interrupt


def refs(world: World) -> set[str]:
    return set(git(world.origin, "for-each-ref", "--format=%(refname)").splitlines())


def oid(world: World) -> str:
    return git(world.origin, "rev-parse", REF)


def started(world: World) -> None:
    """bea is in the middle of the only subtask of 1.5."""
    write_specs(world.clone("bea"), "1.5", "in_progress")
    save(world.clone("bea"), "specs of 1.5")


def private(world: World, who: str = "ana") -> set[str]:
    """What this clone keeps of the issue: its claim and its token (not their lock files)."""
    names = {"harness-claim-ISS-14", "harness-parallel-ISS-14"}
    return {name for name in names if (world.clone(who) / ".git" / name).exists()}


def lines(world: World) -> tuple[str, ...]:
    found = world.registered()
    return tuple(f"{e.id} {e.owner} {e.state}" for e in found.lines) if found else ()


def is_paused(world: World) -> None:
    """#14 is in the place of 1.3: reserved, claimed, on its branch, with its header."""
    found = held(world)
    assert found and (found.id, found.branch) == (IID, BRANCH)
    assert lines(world) == BOTH
    assert world.entry("1.5").interrupt is None
    assert refs(world) == {"refs/heads/main", REF, CLAIM, *world.extra}
    token = git(world.origin, "cat-file", "-p", CLAIM).splitlines()[-1]
    assert token.startswith("ana ") and token.endswith(found.token)
    assert github(world) == TAKEN
    ana = world.clone("ana")
    assert git(ana, "branch", "--show-current") == BRANCH
    assert f"- interrupts: {A_BRANCH}\n" in (ana / HEADER).read_text()
    other_is_as_it_was(world)


def other_is_as_it_was(world: World) -> None:
    bea = world.clone("bea")
    assert git(bea, "branch", "--show-current") == B_BRANCH
    assert git(bea, "status", "--porcelain") == ""


def goes_on(world: World, issue_is: Any = None) -> None:
    """1.3 has its place again, and nothing is left of the issue in origin nor here."""
    assert held(world) is None
    assert git(world.clone("ana"), "branch", "--show-current") == A_BRANCH
    assert private(world) == set()
    assert github(world) == (issue_is or QUEUED)
    world.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def crashed(world: World, module: object, name: str, command: Callable[[], object]) -> None:
    with world.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, module, name)
        command()
    world.capsys.readouterr()


# ── start ────────────────────────────────────────────────────────────────────


def test_a_now_issue_takes_the_place_of_the_task(lane: World) -> None:
    issue_ok(lane, "start")
    is_paused(lane)


def test_the_place_is_reserved_before_the_claim(lane: World) -> None:
    seen: list[tuple[registry.Interrupt | None, bool]] = []
    once_before(lane, _issue, "_push_claim", lambda: seen.append((held(lane), CLAIM in refs(lane))))
    issue_ok(lane, "start")
    ((found, claimed),) = seen
    assert found and not claimed
    is_paused(lane)


def test_start_again_changes_nothing(paused: World) -> None:
    before = git(paused.origin, "for-each-ref")
    issue_ok(paused, "start")
    assert git(paused.origin, "for-each-ref") == before
    is_paused(paused)


def test_the_task_is_the_paused_one_even_with_no_commit_of_its_own(lane: World) -> None:
    git(lane.clone("ana"), "reset", "-q", "--hard", "origin/main")
    issue_ok(lane, "start")
    is_paused(lane)


def test_the_leaf_of_the_other_line_in_the_same_clone_is_not_in_the_way(lane: World) -> None:
    """Both worktrees on one machine: 1.5 is in the middle of a subtask."""
    started(lane)
    git(lane.clone("ana"), "fetch", "-q", str(lane.clone("bea")), f"{B_BRANCH}:{B_BRANCH}")
    issue_ok(lane, "start")
    is_paused(lane)
    issue_ok(lane, "release")
    goes_on(lane)


def test_only_between_two_subtasks(joined: World) -> None:
    (joined.tmp / "bin/gh").write_text(ISSUE_GH)
    joined.gh(issue=QUEUED)
    assert "1.3.1" in issue_fails(joined, "start")
    goes_on(joined)


def test_uncommitted_changes_are_not_taken_to_the_issue(lane: World) -> None:
    (lane.clone("ana") / "README.md").write_text("half\n")
    assert "uncommitted" in issue_fails(lane, "start")
    assert held(lane) is None and CLAIM not in refs(lane)


def _no_token(world: World) -> str:
    git(world.tmp, "clone", "-q", str(world.origin), "carla")
    git(world.clone("carla"), "switch", "-q", "-c", A_BRANCH)
    return "carla"


def _same_person_other_clone(world: World) -> str:
    git(world.tmp, "clone", "-q", str(world.clone("ana")), "ana2")
    git(world.tmp / "ana2", "remote", "set-url", "origin", str(world.origin))
    return "ana2"


def _next(world: World) -> str:
    world.gh(issue={**QUEUED, "labels": ["bug", "priority:next"]})
    return "ana"


def _backlog(world: World) -> str:
    world.gh(issue={**QUEUED, "labels": ["bug", "priority:backlog"]})
    return "ana"


def _closed_task(world: World) -> str:
    merge_close(world, "1.3")
    return "ana"


def _other_paused(world: World) -> str:
    finish(world, "bea", "1.5")
    world.gh(issue=QUEUED)
    issue_ok(world, "start", "20", who="bea")
    world.gh(issue=QUEUED)
    return "ana"


def _third_claim(world: World) -> str:
    world.put("refs/tags/claim/task-1.4")
    return "ana"


@pytest.mark.parametrize(
    ("cause", "reason"),
    [
        (_no_token, "it has to pause a task"),
        (_same_person_other_clone, "it has to pause a task"),
        (_next, "third line"),
        (_backlog, "third line"),
        (_closed_task, "1.3 is closed in origin/main"),
        (_other_paused, "1.5 is paused by ISS-20"),
        (_third_claim, "1.4"),
    ],
)
def test_what_cannot_pause_a_task_writes_nothing(
    lane: World, cause: Callable[[World], str], reason: str
) -> None:
    from_ = {"ana2": "ana"}
    who = cause(lane)
    (lane.tmp / "machine-ana2").touch()
    before, on_github = git(lane.origin, "for-each-ref"), github(lane)
    root, person = lane.clone(who), from_.get(who, who)
    lane.capsys.readouterr()
    with lane.at(person, root):
        rc = _issue.main(["start", "14"])
    out = lane.capsys.readouterr()
    assert rc == 1 and reason in one_line_each(out.out + out.err)
    assert git(lane.origin, "for-each-ref") == before
    assert github(lane) == on_github and held(lane) is None
    assert git(root, "branch", "--list", BRANCH) == ""
    assert private(lane, who) == set()


def test_the_task_that_is_publishing_is_not_paused(lane: World) -> None:
    def publishing(found: registry.Registry) -> registry.Registry:
        entry = found.line("1.3")
        assert entry
        head = git(lane.clone("ana"), "rev-parse", "HEAD")
        pr = registry.PullRequest("1.3", entry.token, entry.branch, head, "pending")
        return replace(found, pr=pr)

    with lane.at("ana"):
        registry.update("1.3", "publish", publishing)
    assert "1.3 has the PR of the pair" in issue_fails(lane, "start")
    assert held(lane) is None and CLAIM not in refs(lane) and private(lane) == set()


START_STEPS = [
    (_issue, "_save_claim"),
    (registry, "adopt"),
    (interrupt, "pause"),
    (_issue, "_push_claim"),
    (_issue, "_look_again"),
    (_issue, "_claim_on_github"),
    (_issue, "_create_branch"),
    (_issue, "_create_header"),
]


@pytest.mark.parametrize(("module", "step"), START_STEPS, ids=[name for _, name in START_STEPS])
def test_start_goes_on_after_a_crash(lane: World, module: object, step: str) -> None:
    crashed(lane, module, step, lambda: issue(lane, "start"))
    issue_ok(lane, "start")
    is_paused(lane)


@pytest.mark.parametrize(("module", "step"), START_STEPS[:7], ids=[n for _, n in START_STEPS[:7]])
def test_release_undoes_a_start_that_crashed(lane: World, module: object, step: str) -> None:
    crashed(lane, module, step, lambda: issue(lane, "start"))
    issue(lane, "release")  # refused when the claim never got to origin: nothing to give back
    goes_on(lane)


def on_push(world: World, number: int, mode: str) -> None:
    """The push number <number> from now on fails, or its answer is lost."""
    real, seen = registry._git, []
    run = _issue._run

    def count(args: tuple[str, ...]) -> None:
        if "push" in args[:2]:
            seen.append(args)
            if len(seen) == number:
                world.fault(mode)

    def registry_git(*args: str, stdin: str | None = None) -> Any:
        count(args)
        return real(*args, stdin=stdin)

    def issue_run(*args: str) -> Any:
        count(args)
        return run(*args)

    world.patch.setattr(registry, "_git", registry_git)
    world.patch.setattr(_issue, "_run", issue_run)


@pytest.mark.parametrize("mode", ["lost", "fail-once", "fail"])
@pytest.mark.parametrize("number", [1, 2])
def test_start_goes_on_after_a_push_that_fails(lane: World, number: int, mode: str) -> None:
    on_push(lane, number, mode)
    rc, _ = issue(lane, "start")
    lane.heal()
    if rc:
        issue_ok(lane, "start")
    is_paused(lane)


@pytest.mark.parametrize("edit", ["fail", "lost"])
def test_start_goes_on_when_github_fails(lane: World, edit: str) -> None:
    lane.gh(edit=edit)
    issue_fails(lane, "start")
    assert held(lane)  # the claim is ours, so the place is too
    lane.gh(edit="")
    issue_ok(lane, "start")
    is_paused(lane)


def foreign_claim(world: World) -> None:
    """Somebody else claims the issue from another clone."""
    mate = world.tmp / "rival"
    git(world.tmp, "clone", "-q", str(world.origin), "rival")
    git(mate, "tag", "-a", "claim/ISS-14", "-m", "carla host 1", "origin/main")
    git(mate, "push", "-q", "origin", CLAIM)


@pytest.mark.parametrize("crash", ["", "_delete_own_claim", "restore"])
def test_a_lost_race_for_the_claim_gives_the_place_back(lane: World, crash: str) -> None:
    once_before(lane, _issue, "_push_claim", lambda: foreign_claim(lane))
    if crash:
        module = interrupt if crash == "restore" else _issue
        crashed(lane, module, crash, lambda: issue(lane, "start"))
    assert "claimed" in issue_fails(lane, "start")
    lane.extra.add(CLAIM)
    goes_on(lane)
    assert git(lane.origin, "cat-file", "-p", CLAIM).splitlines()[-1] == "carla host 1"


@pytest.mark.parametrize("mode", ["", "fail", "lost"])
def test_an_issue_taken_meanwhile_gives_the_place_back(lane: World, mode: str) -> None:
    taken = {**QUEUED, "state": "CLOSED"}

    def meanwhile() -> None:
        lane.gh(issue=taken)
        if mode:
            lane.fault(mode)

    once_before(lane, _issue, "_claim_on_github", meanwhile)
    issue_fails(lane, "start")
    lane.heal()
    issue_fails(lane, "start")
    goes_on(lane, taken)


# ── the paused task, and the other line ──────────────────────────────────────


def test_the_paused_task_goes_through_no_gate(paused: World) -> None:
    why = "1.3 is paused by ISS-14"
    before = git(paused.origin, "for-each-ref")
    refused(harness(paused, "ana", "task-ready", "1.3"), why)
    for where in (BRANCH, A_BRANCH):
        git(paused.clone("ana"), "stash", "-q", "-u") if where == A_BRANCH else None
        git(paused.clone("ana"), "switch", "-q", where)
        for name in ("1.3", "1.3.1"):
            refused(reserve(paused, name), why)
        refused(published(paused, "ready", "1.3"), why)
    refused(here(paused, "ana", lambda: update.main(["update"])), why)
    assert git(paused.origin, "for-each-ref") == before


def test_the_issue_and_its_task_are_one_line(paused: World) -> None:
    """Their claims are both in origin, and bea still kicks her own task off."""
    paused.put("refs/tags/claim/task-1.3")
    rc, out = here(paused, "bea", lambda: task.main(["claim", "1.5"]))
    assert rc == 0, out
    with paused.at("bea"):
        origin = _parallel.read_origin()
        branches = _parallel.Branches(_config.load(Path.cwd()))
        found = _parallel.live_lines(origin, branches)
    assert found == {"1.3": ["pair", "claim"], "1.5": ["pair", "claim"]}
    refused(harness(paused, "bea", "task-ready", "1.4"), "third line")


def test_nobody_else_starts_another_issue(paused: World) -> None:
    finish(paused, "bea", "1.5")
    paused.gh(issue=QUEUED)
    assert "1.3 is paused by ISS-14" in issue_fails(paused, "start", "20", who="bea")
    assert "refs/tags/claim/ISS-20" not in refs(paused)
    assert paused.entry("1.5").interrupt is None


# ── its footprint ────────────────────────────────────────────────────────────


def break_down(world: World, path: str = CODE, more: str = "", status: str = "pending") -> None:
    """The specs of the issue, committed in its branch."""
    root = world.clone("ana")
    (root / SPEC).parent.mkdir(parents=True, exist_ok=True)
    (root / SPEC).write_text(
        f"# ISS-14.1 Sub\n- status: {status}\n- layer: domain\n- depends: none\n"
        f"- files:\n  - {path}\n- acceptance:\n"
        f"  - AC1 | works | tests/acceptance/test_ISS-14.1.py::test_ac1_works\n{more}"
    )
    header = root / HEADER
    text = header.read_text().replace("- origin: \n", "- origin: 1.1\n")
    header.write_text(text.replace("- goal: \n", "- goal: g.\n"))
    res = Plan.run_py(plan_at(root), "sync_plan.py")
    assert res.returncode == 0, res.stdout + res.stderr
    save(root, "specs of ISS-14")


def test_its_gate_publishes_its_footprint(paused: World) -> None:
    before = paused.entry("1.3").files, paused.entry("1.5").files
    break_down(paused)
    rc, out = harness(paused, "ana", "issue-ready", IID)
    assert "parallel" not in out
    for name in (IID, f"{IID}.1"):
        rc, out = reserve(paused, name)
        assert rc == 0, out
    found = held(paused)
    assert found and {CODE, SPEC, HEADER} == set(found.files)
    assert (paused.entry("1.3").files, paused.entry("1.5").files) == before
    assert git(paused.clone("ana"), "status", "--porcelain") == ""


@pytest.mark.parametrize(("path", "line"), [("src/app/m131.py", "1.3"), ("src/app/m151.py", "1.5")])
def test_it_shares_no_file_with_either_line(lane: World, path: str, line: str) -> None:
    started(lane)
    assert reserve(lane, "1.5", who="bea")[0] == 0
    issue_ok(lane, "start")
    break_down(lane, path)
    before = oid(lane)
    refused(reserve(lane, IID), f"{line} and ISS-14 both touch {path}")
    refused(harness(lane, "ana", "issue-ready", IID), IID, line, path)
    assert oid(lane) == before


def test_the_other_line_takes_none_of_its_files(paused: World) -> None:
    break_down(paused)
    assert reserve(paused, IID)[0] == 0
    started(paused)
    root = paused.clone("bea")
    spec = root / "docs/plan/phase-01-p01/1.5.1-s.md"
    spec.write_text(spec.read_text().replace("src/app/m151.py", CODE))
    assert Plan.run_py(plan_at(root), "sync_plan.py").returncode == 0
    save(root, "wider")
    refused(reserve(paused, "1.5.1", who="bea"), f"1.5 and ISS-14 both touch {CODE}")
    assert paused.entry("1.5").files == ()


@pytest.mark.parametrize("path", ["docs/architecture.md", "docs/conventions.md"])
def test_the_shared_docs_are_of_everybody(lane: World, path: str) -> None:
    for who, line in (("ana", "1.3"), ("bea", "1.5")):
        root = lane.clone(who)
        (root / path).write_text(f"{who}\n")
        save(root, path)
        if who == "bea":
            started(lane)
        assert reserve(lane, line, who=who)[0] == 0
        assert path in lane.entry(line).files
    issue_ok(lane, "start")
    break_down(lane, path, f"\n## Context\n- `{path}`\n")
    assert "parallel" not in harness(lane, "ana", "issue-ready", IID)[1]
    rc, out = reserve(lane, IID)
    assert rc == 0, out


def test_a_global_path_is_refused(paused: World) -> None:
    break_down(paused, "pyproject.toml")
    refused(reserve(paused, IID), "ISS-14 touches global paths: pyproject.toml")


def test_without_origin_its_gates_refuse(paused: World) -> None:
    break_down(paused)
    git(paused.clone("ana"), "remote", "set-url", "origin", str(paused.tmp / "nowhere"))
    refused(reserve(paused, f"{IID}.1"), "cannot reach origin")


def test_from_another_branch_it_is_not_the_issue(paused: World) -> None:
    break_down(paused)
    git(paused.clone("ana"), "switch", "-q", "--detach")
    refused(reserve(paused, IID), BRANCH, "detached HEAD")


# ── release ──────────────────────────────────────────────────────────────────


def test_release_gives_the_task_its_place_back(paused: World) -> None:
    issue_ok(paused, "release")
    goes_on(paused)
    rc, out = reserve(paused, "1.3")
    assert rc == 0, out
    issue_ok(paused, "start")
    is_paused(paused)


def test_the_task_waits_until_the_claim_is_seen_gone(paused: World) -> None:
    seen: list[bool] = []
    once_before(paused, interrupt, "restore", lambda: seen.append(CLAIM in refs(paused)))
    issue_ok(paused, "release")
    assert seen == [False]
    goes_on(paused)


RELEASE_STEPS = [
    (_issue, "_release_branch"),
    (_issue, "_release_github"),
    (interrupt, "restore"),
    (registry, "forget"),
]


@pytest.mark.parametrize(("module", "step"), RELEASE_STEPS, ids=[n for _, n in RELEASE_STEPS])
def test_release_goes_on_after_a_crash(paused: World, module: object, step: str) -> None:
    crashed(paused, module, step, lambda: issue(paused, "release"))
    issue_ok(paused, "release")
    goes_on(paused)


@pytest.mark.parametrize("mode", ["lost", "fail-once", "fail"])
@pytest.mark.parametrize("number", [1, 2])
def test_release_goes_on_after_a_push_that_fails(paused: World, number: int, mode: str) -> None:
    on_push(paused, number, mode)
    rc, out = issue(paused, "release")
    paused.heal()
    if rc:
        one_line_each(out)
        issue_ok(paused, "release")
    goes_on(paused)


def test_release_with_work_changes_nothing(paused: World) -> None:
    break_down(paused)
    assert "would lose work" in issue_fails(paused, "release")
    is_paused(paused)


# ── its PR ───────────────────────────────────────────────────────────────────


def finished(world: World) -> None:
    """The only subtask of the issue is done, in a branch that has the main of now."""
    break_down(world, status="done")
    code = world.clone("ana") / CODE
    code.parent.mkdir(parents=True, exist_ok=True)
    code.write_text("x = 1\n")
    save(world.clone("ana"), "feat: it works [ISS-14.1]")


def opened(world: World) -> None:
    """The PR step of the gate: reserve, push, create, say it, and drop the claim."""
    rc, out = published(world, "ready", IID, BRANCH)
    assert rc == 0, out
    head = git(world.clone("ana"), "rev-parse", "HEAD")
    assert f"{head} pending" in out
    git(world.clone("ana"), "push", "-q", "origin", f"{head}:refs/heads/{BRANCH}")
    world.extra.add(f"refs/heads/{BRANCH}")
    assert published(world, "creating", IID)[0] == 0
    row = {"headRefName": BRANCH, "state": "OPEN", "isCrossRepository": False, "number": 7}
    world.gh(pulls=[row])
    rc, out = published(world, "seen", IID, "7")
    assert rc == 0, out
    issue_ok(world, "cleanup")


def merged(world: World) -> None:
    """The human merges the PR, and GitHub closes the issue."""
    mate = world.tmp / "merger"
    git(world.tmp, "clone", "-q", str(world.origin), "merger")
    git(mate, "merge", "-q", "--no-ff", "--no-edit", f"origin/{BRANCH}")
    git(mate, "push", "-q", "origin", "HEAD:main")
    data = json.loads((world.tmp / "gh.json").read_text())
    data["pulls"][0]["state"] = "MERGED"
    world.gh(pulls=data["pulls"], issue={**TAKEN, "state": "CLOSED"})


def test_its_pr_is_the_only_one_of_the_pair(paused: World) -> None:
    finished(paused)
    opened(paused)
    found = paused.registered()
    assert found and found.pr
    assert (found.pr.id, found.pr.branch, found.pr.number) == (IID, BRANCH, 7)
    assert held(paused) and CLAIM not in refs(paused)
    finish(paused, "bea", "1.5")
    paused.patch.setattr(publish, "close_lock_problems", lambda line, found: [])
    paused.patch.setattr(publish, "_require_committed", lambda tid: None)
    refused(published(paused, "ready", "1.5", who="bea"), "ISS-14 (ana) has the open PR")
    merged(paused)
    git(paused.clone("bea"), "pull", "-q", "--no-edit", "--no-rebase", "origin", "main")
    rc, out = published(paused, "ready", "1.5", who="bea")
    assert rc == 0, out


def test_it_waits_for_the_pr_of_the_other_line(paused: World) -> None:
    finished(paused)
    row = {"headRefName": B_BRANCH, "state": "OPEN", "isCrossRepository": False, "number": 3}
    paused.gh(pulls=[row])
    refused(published(paused, "ready", IID, BRANCH), "1.5 (bea) has the open PR of the pair")
    found = paused.registered()
    assert found and found.pr is None


def test_its_pr_waits_for_its_last_subtask(paused: World) -> None:
    break_down(paused)
    refused(published(paused, "ready", IID, BRANCH), "ISS-14.1 pending")


def test_cleanup_leaves_the_task_paused_also_after_a_crash(paused: World) -> None:
    finished(paused)
    real = _issue._git_ok

    def dies(*args: str) -> None:
        real(*args)
        if args[0] == "push":
            raise Crash

    with paused.patch.context() as patch, pytest.raises(Crash):
        patch.setattr(_issue, "_git_ok", dies)
        issue(paused, "cleanup")
    issue_ok(paused, "cleanup")
    assert held(paused) and CLAIM not in refs(paused)
    assert not (paused.clone("ana") / ".git/harness-claim-ISS-14").exists()


# ── resume ───────────────────────────────────────────────────────────────────


@pytest.fixture
def done(paused: World) -> World:
    finished(paused)
    opened(paused)
    merged(paused)
    return paused


def resumed(world: World) -> None:
    goes_on(world, {**TAKEN, "state": "CLOSED"})
    rc, out = reserve(world, "1.3")
    assert rc == 0, out


@pytest.mark.parametrize("args", [(), ("14",)])
def test_the_task_goes_on_after_the_merge(done: World, args: tuple[str, ...]) -> None:
    rc, out = here(done, "ana", lambda: _issue.main(["resume", *args]))
    assert rc == 0 and "make parallel-update" in out, out
    resumed(done)
    again, out = here(done, "ana", lambda: _issue.main(["resume", *args]))
    assert again == 0 and "make parallel-update" in out, out
    resumed(done)
    done.patch.setattr(update, "_check", lambda: True)
    rc, out = here(done, "ana", lambda: update.main(["update"]))
    assert rc == 0, out
    assert (done.clone("ana") / CODE).is_file()
    assert "no interrupted task" in issue_fails(done, "resume")


@pytest.mark.parametrize("stage", ["started", "open", "half"])
def test_before_the_merge_the_task_stays_paused(paused: World, stage: str) -> None:
    if stage == "open":
        finished(paused)
        opened(paused)
    if stage == "half":  # merged by hand with a subtask open
        break_down(paused)
        head = git(paused.clone("ana"), "rev-parse", "HEAD")
        git(paused.clone("ana"), "push", "-q", "origin", f"{head}:refs/heads/main")
    if stage == "started":
        (paused.clone("ana") / HEADER).unlink()
    before = git(paused.origin, "for-each-ref")
    assert "ISS-14 is not closed in origin/main" in issue_fails(paused, "resume")
    assert git(paused.origin, "for-each-ref") == before and held(paused)
    assert git(paused.clone("ana"), "branch", "--show-current") == BRANCH


@pytest.mark.parametrize("step", ["restore", "_switch_to_task", "forget"])
def test_resume_goes_on_after_a_crash(done: World, step: str) -> None:
    module = {"restore": interrupt, "forget": registry}.get(step, _issue)
    crashed(done, module, step, lambda: issue(done, "resume"))
    issue_ok(done, "resume")
    resumed(done)


@pytest.mark.parametrize("mode", ["lost", "fail"])
def test_resume_goes_on_after_a_push_that_fails(done: World, mode: str) -> None:
    done.fault(mode)
    rc, out = issue(done, "resume")
    done.heal()
    if rc:
        one_line_each(out)
        assert held(done)
        issue_ok(done, "resume")
    resumed(done)


def test_resume_takes_a_claim_that_the_pr_left(paused: World) -> None:
    """The PR step could not drop it: it would count as a third line."""
    finished(paused)
    with paused.patch.context() as patch:
        patch.setattr(_issue, "cleanup", lambda n: 0)
        opened(paused)
    merged(paused)
    assert CLAIM in refs(paused)
    issue_ok(paused, "resume")
    resumed(paused)


def test_resume_of_another_issue_is_refused(paused: World) -> None:
    assert "ISS-14" in issue_fails(paused, "resume", "20")
    is_paused(paused)


def test_after_the_merge_an_update_says_to_resume(done: World) -> None:
    refused(here(done, "ana", lambda: update.main(["update"])), "issue.sh resume")
    assert held(done)


def test_its_branch_is_updated_from_main(paused: World) -> None:
    finished(paused)
    paused.merge("src/app/m151.py", "x = 1\n")
    refused(published(paused, "ready", IID, BRANCH), "HEAD does not have origin/main")
    paused.patch.setattr(update, "_check", lambda: True)
    rc, out = here(paused, "ana", lambda: update.main(["update"]))
    assert rc == 0, out
    assert git(paused.clone("ana"), "branch", "--show-current") == BRANCH
    assert (paused.clone("ana") / "src/app/m151.py").is_file()
    rc, out = published(paused, "ready", IID, BRANCH)
    assert rc == 0, out


# ── given up from anywhere ───────────────────────────────────────────────────


def test_an_issue_with_work_is_given_up_once_its_branch_is_gone(paused: World) -> None:
    """Its PR was closed without a merge: the claim went, and nobody will merge it."""
    finished(paused)
    opened(paused)
    refused(release(paused, "--abandon", IID), f"branch {BRANCH} is still here")
    refused(release(paused, "--abandon", IID, who="bea"), "has an open PR")
    paused.gh(pulls=[])
    git(paused.clone("ana"), "switch", "-q", A_BRANCH)
    git(paused.clone("ana"), "branch", "-qD", BRANCH)
    refused(release(paused, "--abandon", IID), "still in origin")
    paused.drop(f"refs/heads/{BRANCH}")
    assert held(paused)
    rc, out = release(paused, "--abandon", IID)
    assert rc == 0, out
    goes_on(paused, {**QUEUED, "labels": ["bug", "priority:next"]})


@pytest.mark.parametrize("crash", ["", "_give_claim_up"])
def test_any_clone_gives_up_the_issue_of_a_lost_worktree(paused: World, crash: str) -> None:
    for who in ("ana", "bea"):
        refused(release(paused, "--abandon", "1.3", who=who), "1.3 is paused by ISS-14")
    git(paused.clone("ana"), "stash", "-q", "-u")
    git(paused.clone("ana"), "switch", "-q", A_BRANCH)
    git(paused.clone("ana"), "branch", "-qD", BRANCH)
    if crash:
        crashed(paused, pair, crash, lambda: release(paused, "--abandon", IID, who="bea"))
        assert held(paused)
    rc, out = release(paused, "--abandon", IID, who="bea")
    assert rc == 0, out
    assert held(paused) is None and CLAIM not in refs(paused) and lines(paused) == BOTH
    assert github(paused) == {**QUEUED, "labels": ["bug", "priority:next"]}
    # What her clone still has of it stops nothing.
    rc, out = reserve(paused, "1.3")
    assert rc == 0, out


def test_an_issue_given_up_from_another_clone_goes_no_further(paused: World) -> None:
    """ana's worktree does not know: without its place the issue would be a third line."""
    finished(paused)
    rc, out = release(paused, "--abandon", IID, who="bea")
    assert rc == 0, out
    before = git(paused.origin, "for-each-ref")
    for command in (reserve(paused, IID), published(paused, "ready", IID, BRANCH)):
        refused(command, "ISS-14 was given up")
    assert git(paused.origin, "for-each-ref") == before


def test_only_the_owner_of_the_task_pauses_it(lane: World) -> None:
    """ana's worktree has the token of the task, and gh is logged in as carla there: nobody
    could tell later whose issue it was."""
    before = git(lane.origin, "for-each-ref")
    with lane.at("carla", lane.clone("ana")):
        rc = _issue.main(["start", "14"])
    out = lane.capsys.readouterr()
    assert rc == 1 and "1.3 is of ana, not of carla" in one_line_each(out.out + out.err)
    assert git(lane.origin, "for-each-ref") == before and github(lane) == QUEUED
    assert private(lane) == set()


def test_nor_does_another_login_go_on_with_its_start(lane: World) -> None:
    crashed(lane, _issue, "_look_again", lambda: issue(lane, "start"))
    once_before(lane, _issue, "_claim_on_github", lambda: (_ for _ in ()).throw(Crash()))
    with pytest.raises(Crash):  # the claim is in origin, and GitHub does not say it yet
        issue(lane, "start")
    lane.capsys.readouterr()
    with lane.at("carla", lane.clone("ana")):
        rc = _issue.main(["start", "14"])
    out = lane.capsys.readouterr()
    assert rc == 1 and "ISS-14 is of ana, not of carla" in one_line_each(out.out + out.err)
    assert github(lane) == QUEUED
    issue_ok(lane, "start")
    is_paused(lane)


def test_giving_it_up_again_after_it_worked_is_not_a_failure(paused: World) -> None:
    finished(paused)
    for _ in range(2):
        rc, out = release(paused, "--abandon", IID, who="bea")
        assert rc == 0, out
    assert held(paused) is None and lines(paused) == BOTH


def rival_gives_up(world: World) -> None:
    """bea gives #14 up while ana is in the middle of its start."""
    rc, out = release(world, "--abandon", IID, who="bea")
    assert rc == 0, out


def nothing_of_the_issue(world: World) -> None:
    assert held(world) is None and CLAIM not in refs(world) and lines(world) == BOTH
    now = github(world)
    assert now["assignees"] == [] and IN_PROGRESS not in now["labels"]
    assert len([label for label in now["labels"] if label.startswith("priority:")]) == 1
    ana = world.clone("ana")
    assert git(ana, "branch", "--list", BRANCH) == "" and private(world) == set()
    assert git(ana, "branch", "--show-current") == A_BRANCH
    assert git(ana, "status", "--porcelain") == ""


@pytest.mark.parametrize(
    "step", ["_push_claim", "_claim_on_github", "_create_branch", "_create_header"]
)
def test_a_start_that_was_given_up_meanwhile_undoes_itself(lane: World, step: str) -> None:
    """Without its place the issue would be a third line."""
    once_before(lane, _issue, step, lambda: rival_gives_up(lane))
    with lane.at("ana"):
        rc = _issue.main(["start", "14"])
    out = lane.capsys.readouterr()
    assert rc == 1, out
    assert "ISS-14 was given up" in out.err
    nothing_of_the_issue(lane)


@pytest.mark.parametrize("until", ["_claim_on_github", "_create_branch", ""])
def test_giving_up_sees_a_claim_that_lands_meanwhile(lane: World, until: str) -> None:
    """bea saw no claim yet; ana writes it before bea writes in the registry."""
    crashed(lane, interrupt, "pause", lambda: issue(lane, "start"))

    def starts() -> None:
        """The process of ana goes on: what it had reserved is still its own attempt."""
        with lane.at("ana"), lane.patch.context() as same:
            same.setattr(_issue, "reconcile", _issue._load_claim)
            if until:
                with lane.patch.context() as patch, pytest.raises(Crash):
                    crash_after(patch, _issue, until)
                    _issue.main(["start", "14"])
            else:
                assert _issue.main(["start", "14"]) == 0

    once_before(lane, registry, "update", starts)
    rc, out = release(lane, "--abandon", IID, who="bea")
    assert rc == 0, out
    assert held(lane) is None and CLAIM not in refs(lane) and lines(lane) == BOTH
    assert github(lane)["assignees"] == [] and IN_PROGRESS not in github(lane)["labels"]
    refused(reserve(lane, IID), "ISS-14 was given up")


def test_a_start_goes_no_further_once_it_is_being_given_up(lane: World) -> None:
    """ana has seen her place after her claim; bea has already put the issue in the queue."""

    def stops() -> None:
        raise Crash

    with pytest.raises(Crash):
        once_before(lane, _issue, "_claim_on_github", stops)
        issue(lane, "start")
    answers: list[int] = []
    give_up = pair._give_claim_up

    def then_ana_goes_on(*args: Any) -> None:
        give_up(*args)
        with lane.at("ana"), lane.patch.context() as same:
            same.setattr(_issue, "reconcile", _issue._load_claim)
            answers.append(_issue.main(["start", "14"]))

    lane.patch.setattr(pair, "_give_claim_up", then_ana_goes_on)
    rc, out = release(lane, "--abandon", IID, who="bea")
    assert rc == 0 and answers == [1] and "ISS-14 was given up" in out, out
    nothing_of_the_issue(lane)


@pytest.mark.parametrize("command", ["ready", "creating"])
def test_no_pr_is_opened_once_it_is_being_given_up(paused: World, command: str) -> None:
    """bea has seen no branch and no PR in origin, and ana was about to push."""
    finished(paused)
    if command == "creating":
        assert published(paused, "ready", IID, BRANCH)[0] == 0
    look, answers = pair._left_behind, []

    def then_ana_publishes(*args: Any, **kwargs: Any) -> Any:
        found = look(*args, **kwargs)
        with paused.at("ana"), paused.patch.context() as hers:
            for module in (_oracle, _contract, _guard):
                hers.setattr(module, "ROOT", paused.clone("ana").resolve())
            answers.append(publish.main([command, IID, *([BRANCH] * (command == "ready"))]))
        return found

    paused.patch.setattr(pair, "_left_behind", then_ana_publishes)
    rc, out = release(paused, "--abandon", IID, who="bea")
    assert rc == 0 and answers == [1] and "ISS-14 is being given up" in out, out
    found = paused.registered()
    assert found and found.pr is None and held(paused) is None


def test_a_refused_give_up_leaves_the_issue_as_it_was(paused: World) -> None:
    finished(paused)
    opened(paused)
    before = paused.registered()
    refused(release(paused, "--abandon", IID, who="bea"), "still in origin")
    after = paused.registered()
    assert before and after and (after.lines, after.pr) == (before.lines, before.pr)


def test_a_give_up_that_crashed_is_ended_by_the_same_command(paused: World) -> None:
    """With the branch still there the second run refuses, and the issue goes on."""
    finished(paused)
    crashed(paused, pair, "_left_behind", lambda: release(paused, "--abandon", IID, who="bea"))
    refused(reserve(paused, IID), "ISS-14 is being given up", f"ABANDON={IID}")
    refused(release(paused, "--abandon", IID), f"branch {BRANCH} is still here")
    rc, out = reserve(paused, IID)
    assert rc == 0, out


def test_a_merged_issue_is_given_up_too(done: World) -> None:
    """The worktree is lost after the merge: nobody can run `resume`."""
    rc, out = release(done, "--abandon", IID, who="bea")
    assert rc == 0, out
    assert held(done) is None
    assert github(done) == {**TAKEN, "state": "CLOSED"}


def test_the_pair_is_not_released_with_a_paused_task(paused: World) -> None:
    for tid in ("1.3", "1.5"):
        merge_close(paused, tid)
    refused(release(paused, who="bea"), "1.3 is paused by ISS-14")
    assert lines(paused) == BOTH and held(paused)


# ── with no pair ─────────────────────────────────────────────────────────────


def alone(world: World) -> None:
    (world.tmp / "bin/gh").write_text(ISSUE_GH)
    world.gh(issue=QUEUED)
    finish(world, "ana", "1.3")


def test_with_no_pair_the_lane_is_as_before(world: World) -> None:
    alone(world)
    assert "parallel" not in issue_ok(world, "start")
    ana = world.clone("ana")
    claim = json.loads((ana / ".git/harness-claim-ISS-14").read_text())
    assert set(claim) == {
        *("token", "priority", "start_branch", "interrupts", "branch", "header", "base"),
        *("issue", "steps", "header_sha"),
    }
    assert claim["steps"] == ["tag", "github", "branch", "header"]
    assert private(world) == {"harness-claim-ISS-14"}
    assert refs(world) == {"refs/heads/main", CLAIM}
    break_down(world)
    assert reserve(world, IID) == (0, "")
    git(ana, "push", "-q", "origin", "HEAD:main")
    issue_ok(world, "cleanup")
    out = issue_ok(world, "resume")
    assert f"resumed task branch {A_BRANCH} (updated from origin/main)" in out
    assert git(ana, "merge-base", "--is-ancestor", "origin/main", "HEAD") == ""
    assert refs(world) == {"refs/heads/main"}


@pytest.mark.parametrize("earlier", [False, True])
def test_with_no_pair_resume_needs_no_more_network_than_before(world: World, earlier: bool) -> None:
    """Origin goes down as soon as main was fetched. The worktree may have the token of an
    <earlier> pair, which another clone released."""
    alone(world)
    if earlier:
        with world.at("ana"):
            registry.adopt("1.3", "0" * 32)
    issue_ok(world, "start")
    break_down(world)
    ana = world.clone("ana")
    git(ana, "push", "-q", "origin", "HEAD:main")
    issue_ok(world, "cleanup")
    fetch = _issue._fetch

    def then_down() -> None:
        fetch()
        git(ana, "remote", "set-url", "origin", str(world.tmp / "nowhere"))

    world.patch.setattr(_issue, "_fetch", then_down)
    assert f"resumed task branch {A_BRANCH}" in issue_ok(world, "resume")


def test_release_of_no_claim_needs_no_more_network_than_before(world: World) -> None:
    """The worktree has the token of an earlier pair, and origin goes down after the claim
    was looked for."""
    alone(world)
    with world.at("ana"):
        registry.adopt("1.3", "0" * 32)
    look = _issue.reconcile

    def then_down(n: int) -> Any:
        found = look(n)
        git(world.clone("ana"), "remote", "set-url", "origin", str(world.tmp / "nowhere"))
        return found

    world.patch.setattr(_issue, "reconcile", then_down)
    rc, out = issue(world, "release")
    assert (rc, out) == (1, "[FAIL]  issue #14 is not claimed from this working copy\n")


def test_with_no_pair_start_reads_the_registry_as_often_as_before(world: World) -> None:
    """Twice before it looks at the tree; the worktree has the token of an earlier pair."""
    alone(world)
    with world.at("ana"):
        registry.adopt("1.3", "0" * 32)
    (world.clone("ana") / "README.md").write_text("half\n")
    read, reads = registry.read, []

    def counted() -> Any:
        reads.append(1)
        return read()

    with world.patch.context() as patch:
        patch.setattr(registry, "read", counted)
        patch.setattr(lock, "pair_is_open", lambda: False)  # only how the answer reads
        assert "uncommitted" in issue(world, "start")[1]
    assert len(reads) == 2


def test_with_no_origin_the_answers_are_as_before(world: World) -> None:
    alone(world)
    git(world.clone("ana"), "remote", "remove", "origin")
    for verb in ("start", "resume"):
        rc, out = issue(world, verb)
        assert rc == 1 and "[FAIL]" in out and "cannot reach origin" in out
        assert "parallel" not in out


# ── the message in origin ────────────────────────────────────────────────────


@pytest.mark.parametrize("origin", ["none", "down"])
def test_a_pair_that_is_over_words_no_answer(paused: World, origin: str) -> None:
    """The clone still has the token of its line and the last registry that it read."""
    issue_ok(paused, "release")
    paused.drop(REF)
    ana = paused.clone("ana")
    if origin == "none":
        git(ana, "remote", "remove", "origin")
    else:
        git(ana, "remote", "set-url", "origin", str(paused.tmp / "nowhere"))
    # `release` always asked the pair first, and says so when it cannot.
    for verb in ("start", "resume") if origin == "down" else ("start", "release", "resume"):
        rc, out = issue(paused, verb)
        assert rc == 1 and out.startswith("[FAIL]") and "parallel" not in out, out


def test_a_clone_out_of_the_pair_gets_the_same_kind_of_answer(paused: World) -> None:
    out = issue_fails(paused, "start", who=_no_token(paused))
    assert "already claimed by ana" in out and FAIL_LINE.search(out)


def test_what_is_not_an_interrupt_is_not_read(paused: World) -> None:
    raw = git(paused.origin, "cat-file", "tag", REF).split("\n\n", 1)[1]
    good = json.loads(raw)
    registry._parse(raw)

    def broken(**changes: Any) -> str:
        data = json.loads(raw)
        data["lines"][0]["interrupt"] = {**good["lines"][0]["interrupt"], **changes}
        return json.dumps(data)

    twice = json.loads(raw)
    second = {**good["lines"][0]["interrupt"], "id": "ISS-20", "branch": "fix/ISS-20-x"}
    twice["lines"][1]["interrupt"] = {**second, "token": good["lines"][1]["token"]}
    reserved = json.loads(raw)
    reserved["lines"][0].update(state="abandoned")
    for text in (
        broken(id="1.4"),
        broken(token="x"),
        broken(branch=B_BRANCH),
        broken(token=good["lines"][0]["token"]),
        broken(files="src"),
        broken(more=1),
        json.dumps(twice),
        json.dumps(reserved),
    ):
        with pytest.raises((ValueError, TypeError)):
            registry._parse(text)


def test_the_answer_of_a_process_is_one_line(paused: World) -> None:
    """The real command, as issue.sh runs it."""
    root = Path(_issue.__file__).parent
    res = subprocess.run(
        ["python3", str(root / "_issue.py"), "resume"],
        cwd=paused.clone("ana"),
        env={**os.environ, "HARNESS_GH": str(paused.tmp / "bin/gh"), "FAKE_GH_ME": "ana"},
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 1 and res.stdout == ""
    assert re.fullmatch(r"\[FAIL\] +parallel: .+ → .+\n", res.stderr), res.stderr
