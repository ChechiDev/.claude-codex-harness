"""The kickoff out of order (step 9 of the parallel design, §3).

Two different questions, with two different sources:

* `task-ready` **admits**: a task goes before an earlier one that is not closed only while
  it is a line of the live pair in origin, asked from the branch it registered and from the
  worktree that has its token. What the ledger says never admits anything.
* `validate` **explains**, offline: specs written out of order are right when the committed
  ledger has a record of that task that covers every earlier task still open.

After the pair the queue is the one of always: every earlier task closed, so the gaps are
done in order. Same world as test_parallel_pair; the tests with an origin end in
`World.holds` (refs and registry of origin, PRs of `gh`, both clones).
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

import _harness
import _parallel_ledger as ledger
import _parallel_pair as pair
import _parallel_registry as registry
import _parallel_task as task
import pytest
from conftest import SPEC, Plan
from test_parallel_fila import _finished_task, _spec, _task_flow
from test_parallel_lock import (
    carla,
    gate,
    harness,
    merge_close,
    refused,
    reviewed,
    silent,
    still_paired,
)
from test_parallel_pair import (
    A_BRANCH,
    B_BRANCH,
    REF,
    RESERVED,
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

CLAIM_3, CLAIM_5 = "refs/tags/claim/task-1.3", "refs/tags/claim/task-1.5"
OK_LINE = "feature_list.json valid"


def plan_at(root: Path) -> Plan:
    """The plan of a clone that is already there."""
    plan = Plan.__new__(Plan)
    plan.root = root
    return plan


def write_specs(root: Path, tid: str, status: str = "pending") -> None:
    sid = f"{tid}.1"
    folder = root / "docs/plan/phase-01-p01"
    folder.mkdir(exist_ok=True)
    text = SPEC.format(sid=sid, status=status, depends="none", slug=sid.replace(".", ""))
    (folder / f"{sid}-s.md").write_text(text)
    res = plan_at(root).run_py("sync_plan.py")
    assert res.returncode == 0, res.stdout + res.stderr


def specs(world: World, who: str, tid: str) -> None:
    """The kickoff of <tid>: its specs, committed in the branch of <who>."""
    write_specs(world.clone(who), tid)
    save(world.clone(who), f"specs of {tid}")


def claim(world: World, who: str, tid: str) -> tuple[int, str]:
    with world.at(who):
        rc = task.main(["claim", tid])
    return rc, world.capsys.readouterr().out


def valid(world: World, who: str) -> None:
    rc, out = harness(world, who, "validate")
    assert rc == 0, out
    assert OK_LINE in out


@pytest.fixture
def ready(joined: World) -> World:
    """Both lines have their specs; 1.2 and 1.4 are still pending."""
    specs(joined, "ana", "1.3")
    specs(joined, "bea", "1.5")
    return joined


# ── a live line of the pair is admitted ──────────────────────────────────────


def test_both_lines_are_admitted_over_the_tasks_they_skip(ready: World) -> None:
    for who, tid in (("ana", "1.3"), ("bea", "1.5")):
        silent(harness(ready, who, "task-ready", tid))
        valid(ready, who)
    still_paired(ready)


def test_the_whole_kickoff_leaves_two_lines(ready: World) -> None:
    for who, tid in (("ana", "1.3"), ("bea", "1.5")):
        silent(harness(ready, who, "task-ready", tid))
        rc, out = claim(ready, who, tid)
        assert rc == 0, out
    ready.extra |= {CLAIM_3, CLAIM_5}
    still_paired(ready)


@pytest.mark.parametrize(("mode", "rc"), [("fail", 1), ("lost", 0)])
def test_a_claim_that_fails_is_finished_by_the_retry(ready: World, mode: str, rc: int) -> None:
    ready.fault(mode)
    assert claim(ready, "bea", "1.5")[0] == rc
    ready.heal()
    if rc:
        still_paired(ready)  # nothing was left in origin
    silent(harness(ready, "bea", "task-ready", "1.5"))
    assert claim(ready, "bea", "1.5")[0] == 0
    ready.extra.add(CLAIM_5)
    still_paired(ready)


def test_a_line_goes_on_when_the_other_one_is_abandoned(ready: World) -> None:
    ready.forget_branch("ana", A_BRANCH)
    ready.ok("bea", "release", "--abandon", "1.3")
    silent(harness(ready, "bea", "task-ready", "1.5"))
    valid(ready, "bea")
    ready.holds("1.3 ana abandoned", "1.5 bea active", bea=("1.5",))


def snapshot(root: Path) -> dict[str, bytes]:
    """Every file of the clone, git's own included."""
    files = (p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in files}


def test_task_ready_and_validate_write_nothing(ready: World) -> None:
    before, origin = snapshot(ready.clone("bea")), snapshot(ready.origin)
    silent(harness(ready, "bea", "task-ready", "1.5"))
    valid(ready, "bea")
    after = snapshot(ready.clone("bea"))
    # The copy of the registry that every read refreshes, which nothing decides on.
    changed = {n for n in before.keys() | after.keys() if before.get(n) != after.get(n)}
    changed -= {".git/FETCH_HEAD", f".git/{registry.CACHE}"}
    assert not {name for name in changed if not name.startswith(".git/objects/")}
    assert snapshot(ready.origin) == origin
    still_paired(ready)


# ── any other one is not ─────────────────────────────────────────────────────


def test_another_branch_is_not_the_line(ready: World) -> None:
    git(ready.clone("bea"), "switch", "-q", "-c", "feat/1.5-again")
    refused(harness(ready, "bea", "task-ready", "1.5"), B_BRANCH, "feat/1.5-again", "git switch")
    git(ready.clone("bea"), "switch", "-q", "--detach")
    refused(harness(ready, "bea", "task-ready", "1.5"), B_BRANCH, "git switch")
    git(ready.clone("bea"), "switch", "-q", B_BRANCH)
    silent(harness(ready, "bea", "task-ready", "1.5"))
    still_paired(ready)


def test_the_same_branch_without_the_token_is_not_the_line(ready: World) -> None:
    carla(ready)
    root = ready.clone("carla")
    git(root, "fetch", "-q", str(ready.clone("bea")), B_BRANCH)
    git(root, "switch", "-q", "-c", B_BRANCH, "FETCH_HEAD")  # with specs and ledger
    valid(ready, "carla")
    refused(harness(ready, "carla", "task-ready", "1.5"), "bea", "token")
    still_paired(ready)


def test_another_worktree_of_the_same_clone_is_not_the_line(ready: World) -> None:
    root, linked = ready.clone("bea"), ready.tmp / "linked"
    git(root, "switch", "-q", "--detach")
    git(root, "worktree", "add", "-q", str(linked), B_BRANCH)
    with ready.at("bea", linked):
        rc = _harness.main(["task-ready", "1.5"])
    refused((rc, ready.capsys.readouterr().out), "token")
    git(root, "worktree", "remove", str(linked))
    git(root, "switch", "-q", B_BRANCH)
    still_paired(ready)


def test_a_line_in_order_needs_its_token_too(world: World) -> None:
    """1.2 is next in the queue, and it is the line of bea: ana cannot kick it off."""
    git(world.clone("bea"), "switch", "-q", "-c", "feat/1.2-task-1-2")
    world.ok("bea", "register", "1.2", "1.3", "--for", "ana")
    specs(world, "bea", "1.2")
    silent(harness(world, "bea", "task-ready", "1.2"))
    git(world.clone("ana"), "switch", "-q", "-c", "feat/1.2-task-1-2", "origin/main")
    specs(world, "ana", "1.2")
    refused(harness(world, "ana", "task-ready", "1.2"), "1.2", "bea", "token")
    world.holds("1.2 bea active", "1.3 ana reserved", bea=("1.2",))


@pytest.mark.parametrize("tid", ["1.2", "1.4"])
def test_a_skipped_task_is_a_third_line_while_the_pair_lives(ready: World, tid: str) -> None:
    carla(ready)
    specs(ready, "carla", tid)
    refused(harness(ready, "carla", "task-ready", tid), tid, "third line")
    still_paired(ready)


def test_a_reserved_line_waits_for_its_join(registered: World) -> None:
    specs(registered, "bea", "1.5")
    refused(harness(registered, "bea", "task-ready", "1.5"), "reserved for bea", "join 1.5")
    registered.holds(*RESERVED, ana=("1.3",))
    registered.ok("bea", "join", "1.5")
    silent(harness(registered, "bea", "task-ready", "1.5"))
    still_paired(registered)


@pytest.mark.parametrize("step", ["update", "commit"])
def test_a_join_that_died_does_not_admit_until_it_ends(registered: World, step: str) -> None:
    with registered.patch.context() as patch:
        crash_after(patch, registry if step == "update" else ledger, step)
        with pytest.raises(Crash):
            registered.run("bea", "join", "1.5")
    assert registered.entry("1.5").state == "provisional"
    specs(registered, "bea", "1.5")
    refused(harness(registered, "bea", "task-ready", "1.5"), "provisional", "join 1.5")
    registered.ok("bea", "join", "1.5")
    silent(harness(registered, "bea", "task-ready", "1.5"))
    valid(registered, "bea")
    still_paired(registered)


def test_an_abandoned_line_is_admitted_again_only_by_its_new_join(ready: World) -> None:
    ready.ok("ana", "release", "--abandon", "1.5")  # bea still has the branch and the token
    refused(harness(ready, "bea", "task-ready", "1.5"), "1.5 was abandoned", "join 1.5")
    ready.holds("1.3 ana active", "1.5 bea abandoned", ana=("1.3",), bea=("1.5",))
    ready.ok("bea", "join", "1.5")
    silent(harness(ready, "bea", "task-ready", "1.5"))
    valid(ready, "bea")
    still_paired(ready)


def test_the_token_of_an_older_attempt_does_not_admit(ready: World) -> None:
    ready.ok("ana", "release", "--abandon", "1.5")
    carla(ready)
    git(ready.clone("carla"), "switch", "-q", "--no-track", "-c", B_BRANCH, "origin/main")
    ready.ok("carla", "join", "1.5")
    specs(ready, "carla", "1.5")
    refused(harness(ready, "bea", "task-ready", "1.5"), "carla", "token")
    silent(harness(ready, "carla", "task-ready", "1.5"))
    ready.holds("1.3 ana active", "1.5 carla active", ana=("1.3",), bea=("1.5",))


def test_a_released_pair_admits_nothing_though_the_ledger_explains_it(ready: World) -> None:
    ready.drop(REF)
    for who, tid in (("ana", "1.3"), ("bea", "1.5")):
        valid(ready, who)
        refused(harness(ready, who, "task-ready", tid), tid, "1.2", "not in origin")
    ready.holds(ana=("1.3",), bea=("1.5",))


def test_a_line_whose_record_is_lost_gets_it_back_from_its_join(ready: World) -> None:
    root = ready.clone("bea")
    git(root, "rm", "-q", ledger.PATH.as_posix())
    save(root, "without the ledger")
    refused(harness(ready, "bea", "task-ready", "1.5"), "1.5", "1.2", "parallel.json", "join")
    assert harness(ready, "bea", "validate")[0] == 1
    ready.ok("bea", "join", "1.5")
    silent(harness(ready, "bea", "task-ready", "1.5"))
    valid(ready, "bea")
    still_paired(ready)


def test_the_record_of_another_attempt_does_not_admit(ready: World) -> None:
    """The live line needs its own record: an older pair may have skipped more."""
    path = ready.clone("bea") / ledger.PATH
    (mine,) = ledger.parse(path.read_text())
    old = replace(mine, attempt=str(uuid.uuid4()))
    path.write_text(ledger.render([replace(mine, skipped=()), old]))
    refused(harness(ready, "bea", "task-ready", "1.5"), "1.5", "1.2", "parallel.json")
    valid(ready, "bea")  # as history it is right
    git(ready.clone("bea"), "checkout", "-q", "--", str(ledger.PATH))
    still_paired(ready)


def test_a_task_paired_with_an_issue_keeps_its_turn(world: World) -> None:
    """Only a pair of two tasks skips something."""
    specs(world, "ana", "1.3")
    world.ok("ana", "register", "1.3", "ISS-14", "--for", "bea")
    refused(harness(world, "ana", "task-ready", "1.3"), "1.3", "1.2")
    rc, out = harness(world, "ana", "validate")
    assert rc == 1 and "task 1.2 is not TASK_CLOSE_APPROVED" in out
    world.holds("1.3 ana active", "ISS-14 bea reserved", ana=("1.3",))


def test_without_origin_nobody_is_admitted_but_the_plan_is_valid(ready: World) -> None:
    git(ready.clone("bea"), "remote", "set-url", "origin", str(ready.tmp / "gone.git"))
    refused(harness(ready, "bea", "task-ready", "1.5"), "cannot reach origin")
    valid(ready, "bea")
    git(ready.clone("bea"), "remote", "set-url", "origin", str(ready.origin))
    still_paired(ready)


def test_validate_never_asks_origin(ready: World) -> None:
    def asked() -> None:
        raise AssertionError("validate read the registry")

    ready.patch.setattr(registry, "read", asked)
    ready.patch.setattr(registry, "_remote_oid", asked)
    valid(ready, "bea")


# ── the claim looks again after it is written ────────────────────────────────


def test_a_claim_meets_the_pair_that_took_its_task_meanwhile(world: World) -> None:
    """carla passed `task-ready` in the queue; before her claim, bea pairs that task. By
    identity they are two lines, and they are two people on one."""
    carla(world)
    specs(world, "carla", "1.2")
    silent(harness(world, "carla", "task-ready", "1.2"))
    git(world.clone("bea"), "switch", "-q", "-c", "feat/1.2-task-1-2")

    def rival() -> None:
        with world.at("bea"):
            assert pair.main(["register", "1.2", "1.3", "--for", "ana"]) == 0

    once_before(world, task, "_publish", rival)
    refused(claim(world, "carla", "1.2"), "1.2", "bea", "token")
    world.holds("1.2 bea active", "1.3 ana reserved", bea=("1.2",))
    assert claim(world, "bea", "1.2")[0] == 0


CLAIM_2 = "refs/tags/claim/task-1.2"


def test_a_task_that_another_clone_kicked_off_is_not_registered(world: World) -> None:
    """The same meeting, the other way round: the claim of carla was there first."""
    carla(world)
    specs(world, "carla", "1.2")
    assert claim(world, "carla", "1.2")[0] == 0
    world.extra.add(CLAIM_2)
    git(world.clone("bea"), "switch", "-q", "-c", "feat/1.2-task-1-2")
    out = world.fails("bea", "register", "1.2", "1.3", "--for", "ana")
    assert "1.2" in out and "claimed in origin by another clone" in out
    world.holds()  # the pair was taken back
    silent(harness(world, "carla", "task-ready", "1.2"))
    assert claim(world, "carla", "1.2")[0] == 0


def test_a_reserved_task_that_another_clone_claimed_is_not_joined(registered: World) -> None:
    registered.put(CLAIM_5)
    assert "claimed in origin by another clone" in registered.fails("bea", "join", "1.5")
    registered.holds(*RESERVED, ana=("1.3",))
    registered.drop(CLAIM_5)
    registered.ok("bea", "join", "1.5")
    still_paired(registered)


def test_the_own_claim_does_not_stop_the_pair(world: World) -> None:
    git(world.clone("bea"), "switch", "-q", "-c", "feat/1.2-task-1-2")
    specs(world, "bea", "1.2")
    assert claim(world, "bea", "1.2")[0] == 0
    world.extra.add(CLAIM_2)
    world.ok("bea", "register", "1.2", "1.3", "--for", "ana")
    silent(harness(world, "bea", "task-ready", "1.2"))
    assert claim(world, "bea", "1.2")[0] == 0
    world.holds("1.2 bea active", "1.3 ana reserved", bea=("1.2",))


# ── the real gate ────────────────────────────────────────────────────────────


@pytest.mark.e2e
def test_the_gate_approves_a_line_out_of_order_and_claims_it(ready: World) -> None:
    res = gate(ready, "bea", "task", "1.5", token="TASK_APPROVED", kind="task_review")
    assert res.returncode == 0, res.stdout + res.stderr
    assert reviewed(ready)
    assert harness(ready, "bea", "verdict", "progress/task_review_1.5.md")[1] == "TASK_APPROVED\n"
    valid(ready, "bea")
    ready.extra.add(CLAIM_5)
    still_paired(ready)


@pytest.mark.e2e
def test_the_gate_refuses_a_released_line_before_the_reviewer(ready: World) -> None:
    ready.drop(REF)
    res = gate(ready, "bea", "task", "1.5", token="TASK_APPROVED", kind="task_review")
    refused((res.returncode, res.stdout), "1.5", "not in origin")
    assert not reviewed(ready)
    ready.holds(ana=("1.3",), bea=("1.5",))


# ── after the pair: the gaps, in order ───────────────────────────────────────


def land(world: World, who: str, tid: str, *files: str) -> None:
    """The merge of the PR of <tid>: its specs, its record and its close, in main."""
    root = world.clone(who)
    write_specs(root, tid, "done")
    save(root, f"feat: close [{tid}.1]")
    git(root, "fetch", "-q", "origin")
    theirs = git(root, "show", f"HEAD:{ledger.PATH}")
    if git(root, "ls-tree", "--name-only", "origin/main", "--", str(ledger.PATH)):
        theirs = ledger.union(theirs, git(root, "show", f"origin/main:{ledger.PATH}"))
    world.merge(str(ledger.PATH), theirs)
    spec = f"docs/plan/phase-01-p01/{tid}.1-s.md"
    world.merge(spec, (root / spec).read_text())
    world.merge(f"progress/task_review_{tid}.md", "# Task\n\n**Verdict:** TASK_APPROVED\n")
    merge_close(world, tid)
    assert plan_at(world.tmp / "mate").run_py("sync_plan.py").returncode == 0
    mate = world.tmp / "mate"
    world.merge("feature_list.json", (mate / "feature_list.json").read_text())


def test_after_the_pair_the_gaps_go_in_order(ready: World) -> None:
    land(ready, "ana", "1.3")
    land(ready, "bea", "1.5")
    ready.ok("ana", "release")
    carla(ready)
    valid(ready, "carla")  # 1.3 and 1.5 went before 1.2 and 1.4: the ledger says why
    specs(ready, "carla", "1.4")
    refused(harness(ready, "carla", "task-ready", "1.4"), "1.4", "1.2", "not TASK_CLOSE_APPROVED")
    refused(harness(ready, "carla", "validate"), "1.4", "1.2")
    git(ready.clone("carla"), "reset", "-q", "--hard", "origin/main")
    specs(ready, "carla", "1.2")
    silent(harness(ready, "carla", "task-ready", "1.2"))
    valid(ready, "carla")
    plan_at(ready.clone("carla")).verdict("task_close_1.2.md", "TASK_CLOSE_APPROVED")
    specs(ready, "carla", "1.4")
    silent(harness(ready, "carla", "task-ready", "1.4"))
    valid(ready, "carla")
    ready.holds(ana=("1.3",), bea=("1.5",))


# ── validate, offline ────────────────────────────────────────────────────────

SIX = ("1.1", "1.2", "1.3", "1.4", "1.5", "1.6")


def record(line: str, other: str, *skipped: str) -> ledger.Record:
    return ledger.Record(line, other, f"feat/{line}-x", str(uuid.uuid4()), skipped)


def put(plan: Plan, records: Iterable[ledger.Record]) -> None:
    (plan.root / ledger.PATH).write_text(ledger.render(records))


def ask(plan: Plan, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    with contextlib.chdir(plan.root):
        rc = _harness.main(list(args))
    return rc, capsys.readouterr().out


@pytest.fixture
def six(plan: Plan) -> Plan:
    """Phase 01 in the task flow, with no repository: 1.1 closed, 1.2-1.6 pending."""
    _task_flow(plan, *SIX)
    _finished_task(plan, "1.1")
    return plan


PAIR = (record("1.3", "1.5", "1.2", "1.4"), record("1.5", "1.3", "1.2", "1.4"))


@pytest.mark.parametrize(
    "records",
    [
        PAIR,
        PAIR[1:],  # the branch of 1.5 has only its own record
        (record("1.5", "1.4", "1.2", "1.3"),),  # the other member is enough for 1.4
        (record("1.5", "1.2"), *PAIR),  # an older pair that says less
    ],
)
def test_the_record_of_a_task_explains_its_specs(
    six: Plan, capsys: pytest.CaptureFixture[str], records: tuple[ledger.Record, ...]
) -> None:
    _spec(six, "1.5.1")
    put(six, records)
    rc, out = ask(six, capsys, "validate")
    assert rc == 0, out


@pytest.mark.parametrize(
    "records",
    [
        (),
        PAIR[:1],  # the record of the other line is not its own
        (record("1.5", "1.3", "1.4"),),  # nobody skipped 1.2
        (record("1.5", "1.2", "1.4"),),  # nor 1.3
        (record("1.5", "1.2", "1.3"), record("1.5", "1.4")),  # no pair had it all
        (record("1.6", "1.3", "1.2", "1.4", "1.5"),),
        (record("1.5", "ISS-14"),),
    ],
)
def test_specs_that_no_record_explains_are_out_of_order(
    six: Plan, capsys: pytest.CaptureFixture[str], records: tuple[ledger.Record, ...]
) -> None:
    _spec(six, "1.5.1")
    put(six, records)
    rc, out = ask(six, capsys, "validate")
    assert rc == 1
    assert "task 1.5 has subtask specs before its kickoff: task 1.4 is not" in out


def test_the_ledger_explains_the_history_not_the_state(
    six: Plan, capsys: pytest.CaptureFixture[str]
) -> None:
    """It opens the order, not the task gate."""
    _spec(six, "1.5.1", "in_progress")
    put(six, PAIR)
    rc, out = ask(six, capsys, "validate")
    assert rc == 1 and "1.5.1 is in_progress but task 1.5 is not TASK_APPROVED" in out
    assert "TASK_CLOSE_APPROVED" not in out


def test_the_ledger_alone_never_admits(six: Plan, capsys: pytest.CaptureFixture[str]) -> None:
    _spec(six, "1.5.1")
    put(six, PAIR)
    refused(ask(six, capsys, "task-ready", "1.5"), "1.5", "1.2", "not in origin")


def test_the_gaps_of_a_pair_are_done_in_order(
    six: Plan, capsys: pytest.CaptureFixture[str]
) -> None:
    """1.3 and 1.5 closed, 1.2 and 1.4 pending: 1.2, then 1.4, then 1.6."""
    put(six, PAIR)
    _finished_task(six, "1.3")
    _finished_task(six, "1.5")
    assert ask(six, capsys, "validate")[0] == 0
    for tid, first in (("1.6", "1.2"), ("1.4", "1.2")):
        _spec(six, f"{tid}.1")
        refused(ask(six, capsys, "task-ready", tid), tid, first)
        refused(ask(six, capsys, "validate"), tid, first)
        (six.root / f"docs/plan/phase-01-p01/{tid}.1-s.md").unlink()
        del six.specs[f"{tid}.1"]
    six.sync()
    for tid in ("1.2", "1.4", "1.6"):
        _spec(six, f"{tid}.1")
        silent(ask(six, capsys, "task-ready", tid))
        assert ask(six, capsys, "validate")[0] == 0
        _finished_task(six, tid)
    assert ask(six, capsys, "validate")[0] == 0


@pytest.mark.parametrize("text", ["{", '{"v": 9, "records": []}', "<<<<<<< ours\n"])
def test_a_broken_ledger_matters_only_out_of_order(
    six: Plan, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    (six.root / ledger.PATH).write_text(text)
    _spec(six, "1.2.1")
    assert ask(six, capsys, "validate")[0] == 0
    _spec(six, "1.5.1")
    refused(ask(six, capsys, "validate"), "progress/parallel.json cannot be read")
    refused(ask(six, capsys, "task-ready", "1.5"), "progress/parallel.json cannot be read")


# ── where the pair does not reach ────────────────────────────────────────────


def _whole_phase(plan: Plan, sealed: bool) -> None:
    """A phase broken down whole: legacy (sealed with its specs) or never sealed."""
    plan.phase("01", "1.1", "1.2", "1.3")
    for tid in ("1.1", "1.2", "1.3"):
        plan.sub(f"{tid}.1")
    plan.approve_roadmap().approve_phase("01").sync()
    if sealed:
        res = plan.run_py("_guard.py", "seal", "phase", "01")
        assert res.returncode == 0, res.stdout + res.stderr
        (plan.root / _harness.legacy_record("01")).write_text('{"tasks_done": []}')


@pytest.mark.parametrize(("sealed", "rc"), [(True, 1), (False, 0)])
def test_a_phase_broken_down_whole_ignores_the_ledger(
    plan: Plan, capsys: pytest.CaptureFixture[str], sealed: bool, rc: int
) -> None:
    _whole_phase(plan, sealed)
    assert ask(plan, capsys, "validate")[0] == 0  # specs without a kickoff are right there
    plan.sub("1.3.1", "in_progress").sync()
    before = ask(plan, capsys, "validate")
    assert before[0] == rc
    assert ("task 1.3 started but task 1.2 is not TASK_CLOSE_APPROVED" in before[1]) == bool(rc)
    put(plan, [record("1.3", "1.2", "1.1")])
    assert ask(plan, capsys, "validate") == before


# ── what the ledger records as skipped ───────────────────────────────────────


def test_the_record_covers_what_this_branch_cannot_prove_closed(world: World) -> None:
    """1.2 is closed in main, and the branch of ana does not have that merge yet."""
    merge_close(world, "1.2")
    specs(world, "ana", "1.3")
    world.ok("ana", "register", "1.3", "1.5", "--for", "bea")
    valid(world, "ana")
    silent(harness(world, "ana", "task-ready", "1.3"))
    world.holds(*RESERVED, ana=("1.3",))
