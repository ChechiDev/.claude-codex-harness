"""An issue as a line of the pair (step 13a/13b of the parallel design): its own claim, the
launcher, one leaf in progress per worktree, its publication and what gives it up.

Same world as test_parallel_pair.py: ana runs 1.3, and issue #14 is the other line, hers or
bea's. `install.sh` is the stub of test_parallel_launch.py and the fake `gh` keeps the issue
(labels, assignees, state). Every test ends in the state of origin, of GitHub and of the
worktrees.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import _contract
import _issue
import _oracle
import _parallel_launch as launch
import _parallel_ledger as ledger
import _parallel_pair as pair
import _parallel_publish as publish
import _parallel_registry as registry
import pytest
from conftest import TOOLKIT
from test_parallel_launch import calls, start_world
from test_parallel_pair import (
    A_BRANCH,
    B_BRANCH,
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

BRANCH = "fix/ISS-14-fix-thing"
HEADER = "docs/plan/issues/ISS-14-fix-thing.md"
CLAIM = "refs/tags/claim/ISS-14"
IN_PROGRESS = "status:in-progress"
QUEUED = {"state": "OPEN", "labels": ["bug", "priority:backlog"], "assignees": []}
TAKEN = {"state": "OPEN", "labels": ["bug", IN_PROGRESS]}
MINE = ("1.3 ana active", "ISS-14 ana active")
MINE_RESERVED = ("1.3 ana active", "ISS-14 ana reserved")
BOTH = ("1.3 ana active", "ISS-14 bea active")
RESERVED = ("1.3 ana active", "ISS-14 bea reserved")

ISSUE_GH = """#!/usr/bin/env python3
import json, os, sys

path = os.environ["FAKE_GH_STATE"]
state = json.loads(open(path).read())
args = sys.argv[1:]
me = os.environ["FAKE_GH_ME"]
issue, pulls = state["issue"], state.get("pulls", [])

def values(flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]

if state.get("fail"):
    sys.exit("gh: network down")
if args[:2] == ["pr", "list"]:
    heads = [p for p in pulls if p["state"] == "OPEN"] if "open" in args else []
    if values("--head"):
        heads = [p for p in heads if p["headRefName"] == values("--head")[0]]
    rows = [{f: p[f] for f in values("--json")[0].split(",")} for p in heads]
    print(json.dumps(rows + [{"headRefName": h} for h in state["prs"] if not values("--head")]))
elif args[:2] == ["pr", "view"]:
    found = [p for p in pulls if str(p["number"]) == args[2]]
    if not found:
        sys.exit("GraphQL: Could not resolve to a PullRequest with the number of " + args[2])
    print(json.dumps({f: found[0][f] for f in values("--json")[0].split(",")}))
elif args[:2] == ["api", "user"]:
    print(me)
elif args[:2] == ["label", "create"]:
    pass
elif args[:2] == ["issue", "view"]:
    print(json.dumps({
        "number": int(args[2]), "title": "Fix thing", "body": "",
        "url": "https://github.com/acme/app/issues/" + args[2], "state": issue["state"],
        "labels": [{"name": n} for n in issue["labels"]],
        "assignees": [{"login": a} for a in issue["assignees"]],
    }))
elif args[:2] == ["issue", "edit"]:
    if state.get("edit") == "fail":
        sys.exit("gh: 502")
    who = [me if a == "@me" else a for a in values("--remove-assignee")]
    issue["labels"] = [n for n in issue["labels"] if n not in values("--remove-label")]
    issue["labels"] += [n for n in values("--add-label") if n not in issue["labels"]]
    issue["assignees"] = [a for a in issue["assignees"] if a not in who]
    issue["assignees"] += [me for a in values("--add-assignee") if me not in issue["assignees"]]
    open(path, "w").write(json.dumps(state))
    if state.get("edit") == "lost":
        sys.exit("gh: timeout")
else:
    sys.exit("fake gh: unsupported " + " ".join(args))
"""


@pytest.fixture
def lane(start_world: World) -> World:
    """ana runs 1.3, #14 is in the queue, and bea is on main in her clone."""
    (start_world.tmp / "bin/gh").write_text(ISSUE_GH)
    start_world.gh(issue=QUEUED)
    start_world.forget_branch("bea", B_BRANCH)
    git(start_world.clone("bea"), "switch", "-q", "main")
    return start_world


@pytest.fixture
def for_bea(lane: World) -> World:
    ok(lane, "start", "ISS-14", "--for", "bea")
    return lane


def tree(world: World, who: str = "ana") -> Path:
    return world.tmp / f"{who}-ISS-14"


def run(world: World, *args: str, who: str = "ana") -> tuple[int, str]:
    world.capsys.readouterr()
    with world.at(who):
        rc = launch.main(list(args))
    out = world.capsys.readouterr()
    return rc, out.out + out.err


def ok(world: World, *args: str, who: str = "ana") -> str:
    rc, out = run(world, *args, who=who)
    assert rc == 0, out
    return out


def one_line_each(out: str) -> str:
    failed = [line for line in out.splitlines() if "[FAIL]" in line]
    assert failed, out
    for line in failed:
        assert re.fullmatch(r"\[FAIL\] +parallel: .+ → .+", line), out
    return out


def fails(world: World, *args: str, who: str = "ana") -> str:
    rc, out = run(world, *args, who=who)
    assert rc == 1, out
    return one_line_each(out)


def github(world: World) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((world.tmp / "gh.json").read_text())["issue"]
    return found


def refs(world: World) -> set[str]:
    return set(git(world.origin, "for-each-ref", "--format=%(refname)").splitlines())


def entries(world: World) -> tuple[str, ...]:
    found = world.registered()
    return tuple(f"{e.id} {e.owner} {e.state}" for e in found.lines) if found else ()


def claim_file(world: World, who: str = "ana") -> Path:
    return world.clone(who) / f".git/worktrees/{tree(world, who).name}/harness-claim-ISS-14"


def running(world: World, who: str = "ana", priority: str = "backlog") -> None:
    """The issue is ready to work: claimed by its worktree in origin and on GitHub, on its
    branch, with its header, and active in the pair."""
    new = tree(world, who)
    assert entries(world) == ("1.3 ana active", f"ISS-14 {who} active")
    assert refs(world) == {"refs/heads/main", REF, CLAIM, *world.extra}
    assert github(world) == {**TAKEN, "assignees": [who]}
    token = json.loads(claim_file(world, who).read_text())["token"]
    assert token.startswith(f"{who} ")
    assert git(world.origin, "cat-file", "-p", CLAIM).splitlines()[-1] == token
    assert git(new, "branch", "--show-current") == BRANCH == world.entry("ISS-14").branch
    # Its header and nothing else is new; the ledger is its only commit.
    assert git(new, "status", "--porcelain", "-uall") == f"?? {HEADER}"
    header = (new / HEADER).read_text()
    assert f"- priority: {priority}\n" in header and "interrupts" not in header
    assert git(new, "diff", "--name-only", "origin/main", "HEAD") == ledger.PATH.as_posix()
    (record,) = ledger.parse(git(new, "show", f"HEAD:{ledger.PATH}"))
    assert (record.line, record.other, record.skipped) == ("ISS-14", "1.3", ())
    assert (new / "harness").is_dir() and (new / ".claude/settings.json").is_file()
    # The line of the task goes on where it was.
    ana = world.clone("ana")
    assert git(ana, "branch", "--show-current") == A_BRANCH
    assert git(ana, "status", "--porcelain") == ""


def untouched(world: World, *lines: str, who: str = "ana", issue: Any = None) -> None:
    """No worktree, branch, claim nor change on GitHub: origin only has <lines>."""
    assert not tree(world, who).exists()
    clone = world.clone(who)
    assert git(clone, "branch", "--list", BRANCH) == ""
    assert git(clone, "worktree", "list").count("\n") == 0
    assert git(clone, "for-each-ref", "refs/tags") == ""
    assert entries(world) == lines
    assert refs(world) == {"refs/heads/main", *([REF] if lines else []), *world.extra}
    assert github(world) == (issue or QUEUED)


# ── start ────────────────────────────────────────────────────────────────────


def test_an_issue_starts_beside_the_task_in_progress(lane: World) -> None:
    out = ok(lane, "start", "ISS-14")
    running(lane)
    command = f"cd {tree(lane)} && claude --model sonnet --effort medium"
    assert command in out and "Work on issue ISS-14: Fix thing" in out


def test_a_now_issue_of_the_pair_interrupts_nothing(lane: World) -> None:
    lane.gh(issue={**QUEUED, "labels": ["bug", "priority:now"]})
    ok(lane, "start", "ISS-14")
    running(lane, priority="now")


def test_start_again_changes_nothing(lane: World) -> None:
    ok(lane, "start", "ISS-14")
    before = git(lane.origin, "for-each-ref"), git(tree(lane), "rev-parse", "HEAD")
    ok(lane, "start", "ISS-14")
    assert before == (git(lane.origin, "for-each-ref"), git(tree(lane), "rev-parse", "HEAD"))
    assert (lane.tmp / "installs").read_text().count("\n") == 1
    running(lane)


def test_start_again_after_its_pr_does_not_claim_it_again(lane: World) -> None:
    ok(lane, "start", "ISS-14")
    with lane.at("ana", tree(lane)):
        assert _issue.main(["cleanup", "14"]) == 0
    ok(lane, "start", "ISS-14")
    assert CLAIM not in refs(lane) and github(lane) == {**TAKEN, "assignees": ["ana"]}


def test_for_another_person_the_issue_is_only_reserved(lane: World) -> None:
    out = ok(lane, "start", "ISS-14", "--for", "bea")
    assert "make parallel-join T=ISS-14" in out
    untouched(lane, *RESERVED)


def test_herdr_opens_the_session_of_the_issue(lane: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HERDR_ENV", "1")
    ok(lane, "start", "ISS-14")
    ok(lane, "start", "ISS-14")
    create, command = calls(lane)
    assert create == f"tab create --cwd {tree(lane)} --label ISS-14 --no-focus"
    assert "Work on issue ISS-14" in command
    running(lane)


def _parked(world: World) -> None:
    world.gh(issue={**QUEUED, "labels": ["bug", "priority:next", "needs-info"]})


def _no_type(world: World) -> None:
    world.gh(issue={**QUEUED, "labels": ["priority:next"]})


def _claimed(world: World) -> None:
    world.put(CLAIM)


def _local_branch(world: World) -> None:
    git(world.clone("ana"), "branch", "fix/ISS-14-old-title", "origin/main")


def _origin_branch(world: World) -> None:
    world.put("refs/heads/fix/ISS-14-old-title")


def _open_task(world: World) -> None:
    ana = world.clone("ana")
    git(ana, "branch", "feat/1.2-task-1-2", "HEAD")


def _leaf_elsewhere(world: World) -> None:
    """A third branch of this clone with a leaf in progress, that is no task branch."""
    git(world.clone("ana"), "branch", "wip", A_BRANCH)


def _shared_services(world: World) -> None:
    (world.clone("ana") / "harness.toml").write_text("")
    save(world.clone("ana"), "shared")


@pytest.mark.parametrize(
    ("cause", "reason"),
    [
        (_parked, "is parked"),
        (_no_type, "exactly one type label"),
        (_claimed, "already claimed"),
        (_local_branch, "already has a branch (fix/ISS-14-old-title)"),
        (_origin_branch, "already has a branch (fix/ISS-14-old-title)"),
        (_open_task, "feat/1.2-task-1-2"),
        (_leaf_elsewhere, "1.3.1 on wip"),
        (_shared_services, "databases and ports"),
    ],
)
def test_what_cannot_start_makes_nothing(
    lane: World, cause: Callable[[World], None], reason: str
) -> None:
    cause(lane)
    issue = github(lane)
    assert reason in fails(lane, "start", "ISS-14")
    assert not tree(lane).exists() and not (lane.tmp / "installs").exists()
    assert entries(lane) == () and github(lane) == issue
    assert refs(lane) == {"refs/heads/main", *lane.extra}


@pytest.mark.parametrize(
    "name", ["ISS-", "ISS-1x", "ISS-14.1", "ISS-014", "iss-14", "14", "#14", "1.5.1"]
)
@pytest.mark.parametrize("verb", ["start", "join"])
def test_a_malformed_id_is_refused(lane: World, verb: str, name: str) -> None:
    rc, out = run(lane, verb, name)
    assert rc == 2 and "usage: make parallel-start" in out, out
    untouched(lane)


# ── a crash, or a step that fails ────────────────────────────────────────────

STEPS = [
    (launch, "_add_worktree"),
    (launch, "_install"),
    (pair, "register"),
    (_issue, "_save_claim"),
    (_issue, "_push_claim"),
    (_issue, "_claim_on_github"),
    (_issue, "_create_branch"),
    (_issue, "_create_header"),
    (_issue, "start"),
    (pair, "join"),
    (launch, "_open_session"),
]


@pytest.mark.parametrize(("module", "step"), STEPS, ids=[name for _, name in STEPS])
def test_a_crash_after_any_step_is_gone_on_with(lane: World, module: object, step: str) -> None:
    with lane.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, module, step)
        run(lane, "start", "ISS-14")
    lane.capsys.readouterr()
    ok(lane, "start", "ISS-14")
    running(lane)


def test_a_header_whose_step_was_not_noted_does_not_stop_the_retry(lane: World) -> None:
    real = _issue._done

    def done(n: int, claim: Any, name: str) -> None:
        if name == "header":
            raise Crash
        real(n, claim, name)

    with lane.patch.context() as patch, pytest.raises(Crash):
        patch.setattr(_issue, "_done", done)
        run(lane, "start", "ISS-14")
    ok(lane, "start", "ISS-14")
    running(lane)


def fault_from(world: World, patch: pytest.MonkeyPatch, module: Any, step: str, mode: str) -> None:
    """The pushes fail (or lose their answer) from <step> on."""
    real = getattr(module, step)

    def then(*args: Any, **kwargs: Any) -> Any:
        world.fault(mode)
        return real(*args, **kwargs)

    patch.setattr(module, step, then)


def test_a_claim_that_cannot_be_pushed_is_rolled_back(lane: World) -> None:
    with lane.patch.context() as patch:
        fault_from(lane, patch, _issue, "_push_claim", "fail")
        fails(lane, "start", "ISS-14")
    lane.heal()
    untouched(lane, *MINE_RESERVED)
    ok(lane, "start", "ISS-14")
    running(lane)


def test_a_claim_whose_answer_was_lost_did_land(lane: World) -> None:
    with lane.patch.context() as patch:
        fault_from(lane, patch, _issue, "_push_claim", "lost")
        ok(lane, "start", "ISS-14")
    lane.heal()
    running(lane)


def test_a_join_that_fails_gives_the_claim_back(lane: World) -> None:
    """The registry does not take the line: nobody has the issue any more."""

    def join(line: str, resumes: bool = False) -> int:
        raise registry.RegistryError("cannot reach origin", "run it again")

    with lane.patch.context() as patch:
        patch.setattr(pair, "join", join)
        assert "cannot reach origin" in fails(lane, "start", "ISS-14")
    untouched(lane, *MINE_RESERVED)
    ok(lane, "start", "ISS-14")
    running(lane)


def test_a_claim_that_cannot_be_given_back_is_kept(lane: World) -> None:
    def join(line: str, resumes: bool = False) -> int:
        lane.gh(edit="fail")
        raise registry.RegistryError("cannot reach origin", "run it again")

    with lane.patch.context() as patch:
        patch.setattr(pair, "join", join)
        out = fails(lane, "start", "ISS-14")
    assert "kept" in out and tree(lane).is_dir()
    assert CLAIM in refs(lane) and claim_file(lane).exists()
    lane.gh(edit="")
    ok(lane, "start", "ISS-14")
    running(lane)


def test_github_down_after_the_claim_is_finished_by_the_retry(lane: World) -> None:
    lane.gh(edit="fail")
    fails(lane, "start", "ISS-14")
    lane.gh(edit="")
    assert github(lane) == QUEUED
    ok(lane, "start", "ISS-14")
    running(lane)


def test_an_edit_whose_answer_was_lost_is_finished_by_the_retry(lane: World) -> None:
    lane.gh(edit="lost")
    fails(lane, "start", "ISS-14")
    lane.gh(edit="")
    ok(lane, "start", "ISS-14")
    running(lane)


def test_an_issue_that_somebody_claims_meanwhile_is_theirs(lane: World) -> None:
    once_before(lane, _issue, "_push_claim", lambda: lane.put(CLAIM))
    assert "claimed" in fails(lane, "start", "ISS-14")
    untouched(lane, *MINE_RESERVED)
    assert CLAIM in lane.extra


def test_a_third_line_that_appears_meanwhile_is_seen(lane: World) -> None:
    """The place goes back and the worktree is kept with the claim, for the retry."""
    third = "refs/tags/claim/ISS-9"
    once_before(lane, pair, "join", lambda: lane.put(third))
    out = fails(lane, "start", "ISS-14")
    assert "ISS-9 is already open (claim)" in out and "is kept" in out
    assert entries(lane) == MINE_RESERVED
    assert refs(lane) == {"refs/heads/main", REF, CLAIM, third} and claim_file(lane).exists()
    git(lane.origin, "update-ref", "-d", third)
    lane.extra.clear()
    ok(lane, "start", "ISS-14")
    running(lane)


def test_a_priority_that_changes_during_the_start_does_not_stop_it(lane: World) -> None:
    labels = ["bug", "priority:next"]
    once_before(
        lane, _issue, "_claim_on_github", lambda: lane.gh(issue={**QUEUED, "labels": labels})
    )
    ok(lane, "start", "ISS-14")
    running(lane, priority="next")


# ── join, on another machine ─────────────────────────────────────────────────


def test_bea_joins_the_issue_in_her_clone(for_bea: World) -> None:
    out = ok(for_bea, "join", "ISS-14", who="bea")
    running(for_bea, "bea")
    assert for_bea.entry("ISS-14").host != for_bea.entry("1.3").host
    assert f"cd {tree(for_bea, 'bea')} && claude" in out
    ok(for_bea, "join", "ISS-14", who="bea")
    running(for_bea, "bea")


def test_the_issue_of_bea_is_only_hers(for_bea: World) -> None:
    assert "reserved for bea" in fails(for_bea, "join", "ISS-14")
    untouched(for_bea, *RESERVED)
    # Nor by the usual start of the lane, which would leave her a claimed issue.
    git(for_bea.tmp, "clone", "-q", str(for_bea.origin), "carla")
    with for_bea.at("carla"):
        assert _issue.main(["start", "14"]) == 1
    out = for_bea.capsys.readouterr()
    assert "ISS-14 is the line of bea" in one_line_each(out.out + out.err)
    untouched(for_bea, *RESERVED)


def test_an_issue_that_cannot_start_any_more_makes_nothing(for_bea: World) -> None:
    closed = {**QUEUED, "state": "CLOSED"}
    for_bea.gh(issue=closed)
    assert "issue #14 is closed" in fails(for_bea, "join", "ISS-14", who="bea")
    assert not (for_bea.tmp / "installs").exists()
    untouched(for_bea, *RESERVED, who="bea", issue=closed)


@pytest.mark.parametrize(
    ("module", "step"), [s for s in STEPS if s[1] != "register"], ids=lambda v: str(v)[:20]
)
def test_a_crash_of_the_join_is_gone_on_with(for_bea: World, module: object, step: str) -> None:
    with for_bea.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, module, step)
        run(for_bea, "join", "ISS-14", who="bea")
    for_bea.capsys.readouterr()
    ok(for_bea, "join", "ISS-14", who="bea")
    running(for_bea, "bea")


def test_a_join_push_that_fails_is_rolled_back(for_bea: World) -> None:
    real = pair.join

    def join(line: str, resumes: bool = False) -> int:
        with for_bea.patch.context() as patch:
            patch.setattr(
                registry, "_push", lambda *_: subprocess.CompletedProcess([], 128, "", "x")
            )
            return real(line, resumes)

    with for_bea.patch.context() as patch:
        patch.setattr(pair, "join", join)
        fails(for_bea, "join", "ISS-14", who="bea")
    untouched(for_bea, *RESERVED, who="bea")
    ok(for_bea, "join", "ISS-14", who="bea")
    running(for_bea, "bea")


# ── a task beside a running issue ────────────────────────────────────────────


@pytest.fixture
def no_task(lane: World) -> World:
    """ana has no task in progress."""
    ana = lane.clone("ana")
    git(ana, "switch", "-q", "--detach", "origin/main")
    git(ana, "branch", "-qD", A_BRANCH)
    git(ana, "switch", "-q", "-C", "main", "origin/main")
    return lane


@pytest.fixture
def issue_first(no_task: World) -> World:
    """ana has started #14 alone, by the lane."""
    with no_task.at("ana"):
        assert _issue.main(["start", "14"]) == 0
    save(no_task.clone("ana"), "header of #14")
    return no_task


def test_the_next_task_starts_beside_a_running_issue(issue_first: World) -> None:
    ok(issue_first, "start", "1.2")
    assert entries(issue_first) == ("ISS-14 ana active", "1.2 ana active")
    assert refs(issue_first) == {"refs/heads/main", REF, CLAIM}
    new = issue_first.tmp / "ana-1.2"
    assert git(new, "branch", "--show-current") == "feat/1.2-task-1-2"
    assert git(issue_first.clone("ana"), "branch", "--show-current") == BRANCH


def test_only_the_next_task_goes_beside_an_issue(issue_first: World) -> None:
    """Out of its turn it could never kick off: only a pair of tasks skips others (D7)."""
    assert "1.2" in fails(issue_first, "start", "1.5")
    assert not (issue_first.tmp / "ana-1.5").exists()
    assert entries(issue_first) == () and refs(issue_first) == {"refs/heads/main", CLAIM}


def test_an_issue_that_pauses_a_task_opens_no_pair(issue_first: World) -> None:
    path = issue_first.clone("ana") / ".git/harness-claim-ISS-14"
    path.write_text(json.dumps({**json.loads(path.read_text()), "interrupts": A_BRANCH}))
    assert A_BRANCH in fails(issue_first, "start", "1.2")
    assert entries(issue_first) == () and refs(issue_first) == {"refs/heads/main", CLAIM}


# ── one leaf in progress per worktree ────────────────────────────────────────


def spec(where: Path, sid: str, folder: str, status: str = "in_progress") -> None:
    path = where / folder / f"{sid}-s.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"# {sid} Sub\n- status: {status}\n- layer: domain\n- depends: none\n- files:\n"
        f"  - src/app/i{sid[-1]}.py\n- acceptance:\n"
        f"  - AC1 | works | tests/acceptance/test_{sid}.py::test_ac1_works\n"
    )
    plan = ["python3", str(TOOLKIT / "lib/sync_plan.py")]
    subprocess.run(plan, cwd=where, check=True, capture_output=True)


def valid(where: Path) -> str:
    command = ["python3", str(TOOLKIT / "lib/_harness.py"), "validate"]
    res = subprocess.run(command, cwd=where, capture_output=True, text=True, check=False)
    return res.stdout + res.stderr


def in_progress(where: Path) -> str:
    command = ["python3", str(TOOLKIT / "lib/_harness.py"), "in-progress-id"]
    return subprocess.run(command, cwd=where, capture_output=True, text=True, check=True).stdout


def test_each_worktree_has_its_own_leaf_in_progress_and_only_one(lane: World) -> None:
    ok(lane, "start", "ISS-14")
    folder = HEADER.removesuffix(".md")
    spec(tree(lane), "ISS-14.1", folder)
    assert in_progress(lane.clone("ana")) == "1.3.1\n"
    assert in_progress(tree(lane)) == "ISS-14.1\n"
    for where in (lane.clone("ana"), tree(lane)):
        assert "max 1" not in valid(where)
    spec(tree(lane), "ISS-14.2", folder)
    assert "2 leaves in in_progress (max 1): ISS-14.1, ISS-14.2" in valid(tree(lane))
    assert "max 1" not in valid(lane.clone("ana"))


# ── the line cannot be given back by the lane ────────────────────────────────


def test_a_line_of_the_pair_is_not_released_by_the_lane(lane: World) -> None:
    ok(lane, "start", "ISS-14")
    with lane.at("ana", tree(lane)):
        assert _issue.main(["release", "14"]) == 1
    out = lane.capsys.readouterr()
    assert "make parallel-release ABANDON=ISS-14" in one_line_each(out.out + out.err)
    running(lane)


# ── abandon ──────────────────────────────────────────────────────────────────


def give_up(world: World, who: str = "ana") -> None:
    """What a person deletes before a line is abandoned."""
    git(world.clone(who), "worktree", "remove", "--force", str(tree(world, who)))
    git(world.clone(who), "branch", "-qD", BRANCH)


def abandon(world: World, who: str = "ana") -> tuple[int, str]:
    return world.run(who, "release", "--abandon", "ISS-14")


REQUEUED = {"state": "OPEN", "labels": ["bug", "priority:next"], "assignees": []}


def given_up(world: World, issue: dict[str, Any] | None = None) -> None:
    assert entries(world)[1].endswith("abandoned")
    assert refs(world) == {"refs/heads/main", REF, *world.extra}
    assert github(world) == (issue or REQUEUED)
    for who in ("ana", "bea"):
        assert git(world.clone(who), "for-each-ref", "refs/tags") == "", who


@pytest.fixture
def abandoned(lane: World) -> World:
    """ana's own issue, whose worktree and branch she has deleted."""
    ok(lane, "start", "ISS-14")
    give_up(lane)
    return lane


def test_an_abandoned_issue_goes_back_to_the_queue(abandoned: World) -> None:
    rc, out = abandon(abandoned)
    assert rc == 0, out
    assert "PRIORITY=" in out  # the one it had went with its worktree
    given_up(abandoned)
    ok(abandoned, "join", "ISS-14")  # and it can be done again
    running(abandoned, priority="next")


def test_the_issue_of_another_person_is_given_up_from_here(for_bea: World) -> None:
    ok(for_bea, "join", "ISS-14", who="bea")
    give_up(for_bea, "bea")
    rc, out = abandon(for_bea)
    assert rc == 0, out
    assert entries(for_bea) == ("1.3 ana active", "ISS-14 bea abandoned")
    assert refs(for_bea) == {"refs/heads/main", REF}
    assert github(for_bea) == REQUEUED


def test_what_is_still_here_stops_it_before_github(lane: World) -> None:
    ok(lane, "start", "ISS-14")
    rc, out = abandon(lane)
    assert rc == 1 and "worktree" in out and BRANCH in out
    running(lane)


def test_the_claim_of_a_start_that_failed_is_given_up_too(lane: World) -> None:
    """The place went back to reserved, and the worktree with the claim was kept."""
    third = "refs/tags/claim/ISS-9"
    once_before(lane, pair, "join", lambda: lane.put(third))
    assert "is kept" in fails(lane, "start", "ISS-14")
    assert entries(lane) == MINE_RESERVED and CLAIM in refs(lane)
    give_up(lane)
    rc, out = abandon(lane)
    assert rc == 0, out
    given_up(lane)


@pytest.mark.parametrize("who", ["ana", "bea"])
def test_the_claim_of_a_join_that_died_is_given_up_too(abandoned: World, who: str) -> None:
    """The line is done again, maybe by another person, who dies between claim and place."""
    assert abandon(abandoned)[0] == 0
    with abandoned.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, _issue, "start")
        run(abandoned, "join", "ISS-14", who=who)
    assert CLAIM in refs(abandoned) and github(abandoned)["assignees"] == [who]
    give_up(abandoned, who)
    rc, out = abandon(abandoned, who)
    assert rc == 0, out
    given_up(abandoned)
    ok(abandoned, "join", "ISS-14")
    running(abandoned, priority="next")


@pytest.mark.parametrize("command", [("release",), ("release", "--abandon", "1.3")])
def test_the_pair_stays_while_an_abandoned_issue_is_done_again(
    abandoned: World, command: tuple[str, ...]
) -> None:
    """bea dies between her claim and her place, and the task ends (or is given up)."""
    assert abandon(abandoned)[0] == 0
    with abandoned.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, _issue, "start")
        run(abandoned, "join", "ISS-14", who="bea")
    if command == ("release",):
        abandoned.close("1.3")
    else:
        git(abandoned.clone("ana"), "switch", "-q", "--detach")
        git(abandoned.clone("ana"), "branch", "-qD", A_BRANCH)
    rc, out = abandoned.run("ana", *command)
    assert rc == 1 and "bea has the claim of ISS-14" in one_line_each(out)
    assert entries(abandoned) == ("1.3 ana active", "ISS-14 ana abandoned")
    assert CLAIM in refs(abandoned)
    give_up(abandoned, "bea")
    assert abandon(abandoned, "bea")[0] == 0
    assert abandoned.run("ana", *command)[0] == 0
    assert refs(abandoned) == {"refs/heads/main", *abandoned.extra}
    assert github(abandoned) == REQUEUED


def test_a_join_that_died_half_way_beside_an_abandoned_task_is_given_up(for_bea: World) -> None:
    """bea's place is provisional and ana's task is over. Once her worktree is gone, so is
    the only thing that could give the claim back by the lane."""
    with for_bea.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, pair, "_take")
        run(for_bea, "join", "ISS-14", who="bea")
    git(for_bea.clone("ana"), "switch", "-q", "--detach")
    git(for_bea.clone("ana"), "branch", "-qD", A_BRANCH)
    assert for_bea.run("ana", "release", "--abandon", "1.3")[0] == 0
    assert entries(for_bea) == ("1.3 ana abandoned", "ISS-14 bea provisional")
    git(for_bea.clone("bea"), "worktree", "remove", "--force", str(tree(for_bea, "bea")))
    before = git(for_bea.origin, "for-each-ref")
    rc, out = abandon(for_bea)  # ana's machine cannot see what is left on bea's
    assert rc == 1 and "bea gives it up there" in one_line_each(out)
    assert git(for_bea.origin, "for-each-ref") == before
    rc, out = abandon(for_bea, "bea")
    assert rc == 1 and BRANCH in one_line_each(out)
    git(for_bea.clone("bea"), "branch", "-qD", BRANCH)
    assert abandon(for_bea, "bea")[0] == 0
    assert refs(for_bea) == {"refs/heads/main"} and github(for_bea) == REQUEUED


def linked_issue(world: World) -> Path:
    """#14 started by the lane in a linked worktree, and a register that died half way."""
    where = tree(world)
    git(world.clone("ana"), "worktree", "add", "-q", "--detach", str(where), "origin/main")
    with world.at("ana", where):
        assert _issue.main(["start", "14"]) == 0
    save(where, "header of #14")
    with world.patch.context() as patch, pytest.raises(Crash), world.at("ana", where):
        crash_after(patch, registry, "create")
        pair.main(["register", "ISS-14", "1.2", "--for", "bea"])
    assert entries(world) == ("ISS-14 ana provisional", "1.2 bea reserved")
    return where


def test_a_running_issue_goes_on_alone_when_its_pair_did_not_start(no_task: World) -> None:
    where = linked_issue(no_task)
    assert abandon(no_task)[0] == 0
    assert refs(no_task) == {"refs/heads/main", CLAIM}
    assert github(no_task) == {**TAKEN, "assignees": ["ana"]}
    assert git(where, "branch", "--show-current") == BRANCH


def test_a_running_issue_that_is_gone_is_given_up_with_its_pair(no_task: World) -> None:
    linked_issue(no_task)
    give_up(no_task)
    # The file of another attempt does not count as the claim that origin has.
    (no_task.clone("ana") / ".git/harness-claim-ISS-14").write_text('{"token": "ana old 1"}')
    rc, out = abandon(no_task)
    assert rc == 0, out
    assert refs(no_task) == {"refs/heads/main"} and github(no_task) == REQUEUED


def test_the_claim_of_bea_on_her_reserved_issue_is_hers(for_bea: World) -> None:
    """She has started it in her clone and has not joined yet: ana cannot see her work."""
    with for_bea.at("bea"):
        assert _issue.main(["start", "14"]) == 0
    rc, out = abandon(for_bea)
    assert rc == 1 and "bea has the claim of ISS-14" in one_line_each(out)
    assert entries(for_bea) == RESERVED
    assert CLAIM in refs(for_bea) and github(for_bea) == {**TAKEN, "assignees": ["bea"]}
    assert git(for_bea.clone("bea"), "branch", "--show-current") == BRANCH


@pytest.mark.parametrize("edit", ["fail", "lost"])
def test_github_down_keeps_the_line_for_the_retry(abandoned: World, edit: str) -> None:
    abandoned.gh(edit=edit)
    rc, out = abandon(abandoned)
    assert rc == 1, out
    one_line_each(out)
    assert entries(abandoned) == MINE and CLAIM in refs(abandoned)
    abandoned.gh(edit="")
    assert abandon(abandoned)[0] == 0
    given_up(abandoned)


@pytest.mark.parametrize("mode", ["fail", "lost"])
def test_a_push_that_fails_is_finished_by_the_retry(abandoned: World, mode: str) -> None:
    abandoned.fault(mode)
    rc, out = abandon(abandoned)
    abandoned.heal()
    if rc:
        one_line_each(out)
        assert abandon(abandoned)[0] == 0
    given_up(abandoned)


@pytest.mark.parametrize("step", ["_requeue", "_delete_own_claim", "give_up"])
def test_a_crash_of_the_abandon_is_finished_by_the_retry(abandoned: World, step: str) -> None:
    with abandoned.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, _issue, step)
        abandon(abandoned)
    abandoned.capsys.readouterr()
    assert abandon(abandoned)[0] == 0
    given_up(abandoned)


def test_an_issue_closed_on_github_stays_closed(abandoned: World) -> None:
    closed = {**TAKEN, "state": "CLOSED", "assignees": ["ana"]}
    abandoned.gh(issue=closed)
    assert abandon(abandoned)[0] == 0
    given_up(abandoned, closed)


def test_an_issue_of_somebody_else_on_github_is_left_alone(abandoned: World) -> None:
    theirs = {**TAKEN, "assignees": ["carla"]}
    abandoned.gh(issue=theirs)
    rc, out = abandon(abandoned)
    assert rc == 0 and "carla" in out, out
    given_up(abandoned, theirs)


def test_an_issue_whose_pr_was_closed_goes_back_to_the_queue(lane: World) -> None:
    """Its claim went when the PR opened: GitHub is all that is left of it."""
    ok(lane, "start", "ISS-14")
    with lane.at("ana", tree(lane)):
        assert _issue.main(["cleanup", "14"]) == 0
    give_up(lane)
    assert abandon(lane)[0] == 0
    given_up(lane)


# ── its PR, one at a time (13b) ──────────────────────────────────────────────


def close_leaf(world: World, who: str = "ana") -> None:
    """The only subtask of the issue, closed and committed."""
    new = tree(world, who)
    spec(new, "ISS-14.1", HEADER.removesuffix(".md"), "done")
    (new / "src/app").mkdir(parents=True, exist_ok=True)
    (new / "src/app/i1.py").write_text("x = 1\n")
    save(new, "fix: it works [ISS-14.1]")


def published(world: World, command: str, *more: str) -> tuple[int, str, str]:
    new = tree(world)
    world.capsys.readouterr()
    for module in (_oracle, _contract):
        world.patch.setattr(module, "ROOT", new.resolve())
    with world.at("ana", new):
        rc = publish.main([command, "ISS-14", *more])
    out, err = world.capsys.readouterr()
    return rc, out.strip(), err


def reserved_pr(world: World) -> tuple[str, str] | None:
    found = world.registered()
    assert found
    return (found.pr.id, found.pr.state) if found.pr else None


def pull(branch: str, number: int, state: str = "OPEN") -> dict[str, Any]:
    more = {"isCrossRepository": False, "number": number}
    return {"headRefName": branch, "state": state, **more}


def test_the_issue_reserves_the_only_pr_of_the_pair(lane: World) -> None:
    ok(lane, "start", "ISS-14")
    close_leaf(lane)
    head = git(tree(lane), "rev-parse", "HEAD")
    assert published(lane, "ready", BRANCH)[:2] == (0, f"{head} pending")
    assert reserved_pr(lane) == ("ISS-14", "pending")
    assert "src/app/i1.py" in lane.entry("ISS-14").files
    lane.gh(pulls=[pull(BRANCH, 1)])
    assert published(lane, "seen", "1")[0] == 0
    assert reserved_pr(lane) == ("ISS-14", "open")


def test_the_issue_waits_for_the_open_pr_of_the_task(lane: World) -> None:
    ok(lane, "start", "ISS-14")
    close_leaf(lane)
    lane.gh(pulls=[pull(A_BRANCH, 1)])
    rc, _, err = published(lane, "ready", BRANCH)
    assert rc == 1 and "1.3 (ana) has the open PR of the pair" in one_line_each(err)
    assert reserved_pr(lane) is None


def test_an_issue_that_is_not_finished_is_not_published(lane: World) -> None:
    ok(lane, "start", "ISS-14")
    save(tree(lane), "header")
    rc, _, err = published(lane, "ready", BRANCH)
    assert rc == 1 and "ISS-14 has no subtasks" in one_line_each(err)
    spec(tree(lane), "ISS-14.1", HEADER.removesuffix(".md"))
    save(tree(lane), "specs")
    rc, _, err = published(lane, "ready", BRANCH)
    assert rc == 1 and "ISS-14.1" in one_line_each(err)
    assert reserved_pr(lane) is None


def test_only_what_is_committed_as_done_counts(lane: World) -> None:
    """The PR has the commit, not what the tree says."""
    ok(lane, "start", "ISS-14")
    spec(tree(lane), "ISS-14.1", HEADER.removesuffix(".md"))
    save(tree(lane), "specs")
    spec(tree(lane), "ISS-14.1", HEADER.removesuffix(".md"), "done")
    rc, _, err = published(lane, "ready", BRANCH)
    assert rc == 1 and "ISS-14.1 in_progress" in one_line_each(err)
    assert reserved_pr(lane) is None


def test_the_issue_needs_main_inside_before_its_pr(lane: World) -> None:
    ok(lane, "start", "ISS-14")
    close_leaf(lane)
    lane.merge("README.md", "main moved on\n")
    rc, _, err = published(lane, "ready", BRANCH)
    assert rc == 1 and "make parallel-update" in one_line_each(err)
    assert reserved_pr(lane) is None


# ── without a pair ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("origin", [True, False])
def test_without_a_pair_the_lane_is_as_before(lane: World, origin: bool) -> None:
    bea = lane.clone("bea")
    if not origin:
        git(bea, "remote", "remove", "origin")
    with lane.at("bea"):
        rc = _issue.main(["start", "14"])
    out = "".join(lane.capsys.readouterr())
    assert "parallel" not in out
    if not origin:
        assert rc == 1 and "cannot reach origin" in out
        return
    assert rc == 0, out
    claim = json.loads((bea / ".git/harness-claim-ISS-14").read_text())
    assert sorted(claim) == sorted(
        ("token", "priority", "start_branch", "interrupts", "branch", "header", "base")
        + ("issue", "steps", "header_sha")
    )
    tag = git(lane.origin, "cat-file", "-p", CLAIM)
    assert tag.partition("\n\n")[2] == claim["token"]
    with lane.at("bea"):
        assert _issue.main(["release", "14"]) == 0
    assert git(bea, "branch", "--show-current") == "main" and github(lane) == QUEUED
    assert refs(lane) == {"refs/heads/main"}


# ── make ─────────────────────────────────────────────────────────────────────


def make(world: World, target: str, *args: str, who: str) -> subprocess.CompletedProcess[str]:
    where = world.clone(who)
    if not (where / "harness").is_symlink():
        (where / "harness").symlink_to(TOOLKIT / "lib")
        (where / ".git/info/exclude").write_text("harness\n")
    command = ["make", "-f", "harness/harness.mk", target, *args]
    return subprocess.run(command, cwd=where, capture_output=True, text=True, check=False)


def test_make_reserves_an_issue(lane: World) -> None:
    with lane.at("ana"):
        res = make(lane, "parallel-start", "T=ISS-14", "FOR=bea", who="ana")
    assert res.returncode == 0, res.stdout + res.stderr
    untouched(lane, *RESERVED)


@pytest.mark.parametrize("target", ["parallel-start", "parallel-join"])
@pytest.mark.parametrize("value", ["ISS-", "ISS-14.1", "ISS-14; touch hacked", "14"])
def test_make_refuses_a_malformed_issue(lane: World, target: str, value: str) -> None:
    res = make(lane, target, f"T={value}", who="ana")
    assert res.returncode != 0 and "usage: make parallel-start" in res.stderr, res.stderr
    assert not (lane.clone("ana") / "hacked").exists()
    untouched(lane)
