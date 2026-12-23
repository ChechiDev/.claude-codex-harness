"""The claim of a task at its kickoff (step 7c, decision D9 of the parallel design).

A task in the queue is not in origin until its PR, so another machine cannot see it: carla
starts 1.4 with no push while ana opens the pair 1.3 + 1.5 and there would be three lines.
Every kickoff with an `origin` writes `claim/task-N.M` and then lists the live lines again:
if there are more than two it takes its claim back and says no.

Same world as test_parallel_pair: a bare origin, ana (1.3 in progress) and bea, each in a
clone of her own, a fake `gh` and a `git` that fails or loses the answer of a push on demand.
bea is the one who kicks off 1.4 here. Every test ends in `holds`: the refs of origin, the
PRs, and the claim file and refs of both clones.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import _issue
import _parallel
import _parallel_task as task
import pytest
from test_parallel_pair import (
    REF,
    REGISTER,
    World,
    crash_after,
    git,
    once_before,
    registered,
    template,
    world,
)
from test_parallel_registry import Crash

__all__ = ["registered", "template", "world"]  # fixtures of the module of the pair

CLAIM = "refs/tags/claim/task-1.4"


def claim_of(who: str, tid: str = "1.4") -> str:
    return str(json.loads((Path(who) / f".git/harness-claim-task-{tid}").read_text())["token"])


def holds(world: World, *claims: str, pair: bool = False) -> None:
    """Origin has main, the claims (and the pair), and the refs the test put there itself;
    the PRs are the same; a clone has no tag at all (`git push --tags` can bring one back)."""
    refs = set(git(world.origin, "for-each-ref", "--format=%(refname)").splitlines())
    assert refs == {"refs/heads/main", *claims, *([REF] if pair else []), *world.extra}
    assert json.loads((world.tmp / "gh.json").read_text())["prs"] == world.prs
    for who in ("ana", "bea"):
        assert git(world.clone(who), "for-each-ref", "refs/tags") == "", who


def kickoff(world: World, tid: str = "1.4", who: str = "bea") -> tuple[int, str]:
    with world.at(who):
        rc = task.main(["claim", tid])
    return rc, world.capsys.readouterr().out


def release(world: World, tid: str = "1.4", who: str = "bea") -> tuple[int, str]:
    with world.at(who):
        rc = task.main(["release", tid])
    return rc, world.capsys.readouterr().out


def ok(world: World, *args: str) -> str:
    rc, out = kickoff(world, *args)
    assert rc == 0, out
    return out


def fails(world: World, *args: str) -> str:
    rc, out = kickoff(world, *args)
    assert rc == 1, out
    assert re.fullmatch(r"(\[FAIL\] +parallel: .+ → .+\n)+", out), out
    return out


def token_in_origin(world: World, tid: str = "1.4") -> str:
    return git(world.origin, "cat-file", "tag", f"refs/tags/claim/task-{tid}").splitlines()[-1]


# ── the claim ────────────────────────────────────────────────────────────────


def test_kickoff_publishes_one_claim_with_the_token_of_this_clone(world: World) -> None:
    assert re.fullmatch(r"\[OK\] +parallel: .+\n", ok(world))
    assert token_in_origin(world) == claim_of(str(world.clone("bea")))
    tagger = git(world.origin, "cat-file", "tag", CLAIM).splitlines()[3]
    assert "@localhost>" in tagger  # not the email of the user of git
    holds(world, CLAIM)


def test_kickoff_again_changes_nothing(world: World) -> None:
    ok(world)
    oid, token = git(world.origin, "rev-parse", CLAIM), claim_of(str(world.clone("bea")))
    ok(world)
    assert git(world.origin, "rev-parse", CLAIM) == oid
    assert claim_of(str(world.clone("bea"))) == token
    holds(world, CLAIM)


def test_without_an_origin_there_is_no_claim_and_no_error(world: World) -> None:
    git(world.clone("bea"), "remote", "remove", "origin")
    assert kickoff(world) == (0, "")
    assert not (world.clone("bea") / ".git/harness-claim-task-1.4").exists()
    holds(world)


def test_a_claim_of_somebody_else_for_the_same_task_is_refused(world: World) -> None:
    world.put(CLAIM)
    out = fails(world)
    assert "1.4" in out and "claimed" in out
    assert not (world.clone("bea") / ".git/harness-claim-task-1.4").exists()
    holds(world)  # theirs stays


def test_a_stale_claim_file_of_this_clone_is_not_the_claim_of_another_one(world: World) -> None:
    ok(world)
    world.drop(CLAIM)
    world.put(CLAIM)  # the same task, another clone, another token
    fails(world)
    assert not (world.clone("bea") / ".git/harness-claim-task-1.4").exists()
    holds(world)


def test_the_pair_and_the_claim_of_a_line_of_it_are_one_line(registered: World) -> None:
    fails(registered, "1.5")  # reserved for bea, who has not joined yet (step 9)
    holds(registered, pair=True)
    registered.ok("bea", "join", "1.5")
    ok(registered, "1.5")
    holds(registered, "refs/tags/claim/task-1.5", pair=True)


def test_two_lines_open_and_a_third_task_is_taken_back(registered: World) -> None:
    out = fails(registered)  # the pair 1.3 + 1.5 is two lines already
    assert "at most 2 lines" in out and "1.3" in out and "1.5" in out
    assert not (registered.clone("bea") / ".git/harness-claim-task-1.4").exists()
    holds(registered, pair=True)


def test_two_claims_and_a_third_one_is_taken_back(world: World) -> None:
    world.put("refs/tags/claim/ISS-9")
    world.put("refs/tags/claim/task-1.3")
    assert "at most 2 lines" in fails(world)
    holds(world)


def test_an_open_pr_is_a_line_too(world: World) -> None:
    world.put("refs/heads/feat/1.3-task-1-3")
    world.put("refs/tags/claim/ISS-9")
    world.gh(prs=["feat/1.3-task-1-3"])
    fails(world)
    holds(world)


def test_a_claim_of_the_other_line_written_while_we_were_looking(world: World) -> None:
    """The rival writes after our claim and before our listing: at least one of the two
    sees the other. Here the rival's two lines make three with ours."""

    def rival() -> None:
        world.put("refs/tags/claim/ISS-9")
        world.put("refs/tags/claim/task-1.3")

    once_before(world, _parallel, "read_origin", rival)
    fails(world)
    holds(world)


# ── faults ───────────────────────────────────────────────────────────────────


def test_a_push_that_fails_leaves_nothing_in_origin_and_can_be_run_again(world: World) -> None:
    world.fault("fail-once")
    fails(world)
    holds(world)
    ok(world)
    holds(world, CLAIM)


def test_a_lost_answer_of_the_push_is_a_claim_that_landed(world: World) -> None:
    world.fault("lost")
    ok(world)
    assert token_in_origin(world) == claim_of(str(world.clone("bea")))
    holds(world, CLAIM)


def test_a_lost_answer_and_another_clone_took_the_claim_first(world: World) -> None:
    world.fault("lost")
    once_before(world, task, "_publish", lambda: world.put(CLAIM))
    fails(world)
    holds(world)


@pytest.mark.parametrize("step", ["_save", "_publish"])
def test_a_crash_after_each_local_step_is_completed_by_the_next_run(
    world: World, step: str
) -> None:
    real = getattr(task, step)
    crash_after(world.patch, task, step)
    with pytest.raises(Crash):
        kickoff(world)
    world.patch.setattr(task, step, real)
    ok(world)
    assert token_in_origin(world) == claim_of(str(world.clone("bea")))
    holds(world, CLAIM)


def test_the_token_is_saved_before_the_push(world: World) -> None:
    seen: list[str] = []
    real = task._publish

    def peek(*args: object, **kwargs: object) -> None:
        seen.append(claim_of(str(world.clone("bea"))))
        real(*args, **kwargs)  # type: ignore[arg-type]

    world.patch.setattr(task, "_publish", peek)
    ok(world)
    assert seen == [token_in_origin(world)]


def test_a_crash_after_taking_it_back_leaves_no_claim_and_the_next_run_says_no_again(
    registered: World,
) -> None:
    real = task._withdraw
    crash_after(registered.patch, task, "_withdraw")
    with pytest.raises(Crash):
        kickoff(registered)
    registered.patch.setattr(task, "_withdraw", real)
    holds(registered, pair=True)
    fails(registered)
    holds(registered, pair=True)


def test_a_withdrawal_that_cannot_reach_origin_is_finished_by_the_next_run(
    registered: World,
) -> None:
    def down() -> None:
        registered.fault("fail")

    once_before(registered, task, "_withdraw", down)
    out = fails(registered)
    assert "release" in out  # what to do about the claim that is still there
    assert git(registered.origin, "rev-parse", CLAIM)
    registered.heal()
    fails(registered)
    holds(registered, pair=True)


def test_origin_unreachable_is_a_fail_and_nothing_is_written(world: World) -> None:
    git(world.clone("bea"), "remote", "set-url", "origin", str(world.tmp / "nowhere.git"))
    fails(world)
    assert not (world.clone("bea") / ".git/harness-claim-task-1.4").exists()
    holds(world)


# ── release ──────────────────────────────────────────────────────────────────


def test_release_deletes_the_claim_and_what_this_clone_kept(world: World) -> None:
    ok(world)
    rc, out = release(world)
    assert rc == 0 and re.fullmatch(r"\[OK\] +parallel: .+\n", out)
    assert not (world.clone("bea") / ".git/harness-claim-task-1.4").exists()
    holds(world)


def test_release_when_the_task_is_closed_in_main_and_its_branch_is_gone(world: World) -> None:
    ok(world)
    world.close("1.4")
    git(world.clone("bea"), "fetch", "-q", "--no-tags", "origin")
    assert release(world)[0] == 0
    holds(world)


def test_release_again_or_with_no_claim_is_not_an_error(world: World) -> None:
    assert release(world)[0] == 0
    ok(world)
    assert release(world)[0] == 0
    assert release(world)[0] == 0
    holds(world)


def test_release_does_not_touch_the_claim_of_another_clone(world: World) -> None:
    ok(world)
    world.drop(CLAIM)
    world.put(CLAIM)
    assert release(world)[0] == 0  # ours is gone: what is left is not ours
    assert not (world.clone("bea") / ".git/harness-claim-task-1.4").exists()
    holds(world)


def test_release_of_a_claim_this_clone_never_made_is_refused(world: World) -> None:
    world.put(CLAIM)
    rc, out = release(world)
    assert rc == 1 and re.fullmatch(r"\[FAIL\] +parallel: .+ → .+\n", out)
    holds(world)


def test_release_with_no_origin_is_not_an_error(world: World) -> None:
    ok(world)
    git(world.clone("bea"), "remote", "remove", "origin")
    assert release(world) == (0, "")


@pytest.mark.parametrize("mode", ["fail-once", "lost"])
def test_release_with_a_push_that_fails_or_loses_the_answer(world: World, mode: str) -> None:
    ok(world)
    world.fault(mode)
    rc, _ = release(world)
    if mode == "fail-once":
        assert rc == 1
        assert git(world.origin, "rev-parse", CLAIM)
        assert release(world)[0] == 0
    else:
        assert rc == 0
    holds(world)


def test_release_after_a_crash_between_the_push_and_the_file(world: World) -> None:
    ok(world)
    real = task._withdraw
    crash_after(world.patch, task, "_withdraw")
    with pytest.raises(Crash):
        release(world)
    world.patch.setattr(task, "_withdraw", real)
    assert release(world)[0] == 0
    assert not (world.clone("bea") / ".git/harness-claim-task-1.4").exists()
    holds(world)


def test_the_claim_never_makes_three_lines_in_two_clones(world: World) -> None:
    """ana's pair would make the third line after bea's claim: whoever writes second sees
    the other. Run ana's register after bea's claim: it refuses and nothing is left over."""
    ok(world)
    out = world.fails("ana", *REGISTER)
    assert "1.4" in out
    holds(world, CLAIM)


# ── review of Codex ──────────────────────────────────────────────────────────


def test_a_plain_fetch_in_another_clone_brings_no_tag_so_push_tags_cannot_revive_it(
    world: World,
) -> None:
    ok(world)
    git(world.clone("ana"), "fetch", "-q", "origin")
    assert git(world.clone("ana"), "for-each-ref", "refs/tags") == ""
    release(world)
    git(world.clone("ana"), "push", "-q", "--tags", "origin")
    holds(world)


def test_if_the_lines_cannot_be_listed_the_claim_is_taken_back(world: World) -> None:
    def broken() -> object:
        raise _parallel.ParallelError("gh is down")

    world.patch.setattr(_parallel, "read_origin", broken)
    assert "gh is down" in fails(world)
    holds(world)


def test_release_deletes_only_the_claim_it_checked(world: World) -> None:
    ok(world)
    mine = git(world.origin, "rev-parse", CLAIM)

    def rival() -> None:  # another clone swaps the claim between our check and our delete
        world.drop(CLAIM)
        world.put(CLAIM)

    real = task._remote
    calls: list[int] = []

    def seen(tid: str) -> tuple[str, str] | None:
        found = real(tid)
        calls.append(1)
        if len(calls) == 2:  # the check inside _withdraw
            rival()
        return found

    world.patch.setattr(task, "_remote", seen)
    release(world)
    assert git(world.origin, "rev-parse", CLAIM) != mine  # the rival's claim stands
    assert git(world.origin, "rev-parse", "-q", "--verify", CLAIM)


def test_a_push_url_that_is_another_repository_is_refused(world: World) -> None:
    git(world.clone("bea"), "remote", "set-url", "--push", "origin", str(world.tmp / "other.git"))
    assert "pushes go to" in fails(world)
    holds(world)


def test_an_unreadable_token_file_is_never_taken_for_no_claim(world: World) -> None:
    ok(world)
    (world.clone("bea") / ".git/harness-claim-task-1.4").write_text("not json")
    assert "unreadable" in fails(world)
    assert release(world)[0] == 1
    holds(world, CLAIM)


def test_release_with_no_origin_keeps_the_token(world: World) -> None:
    ok(world)
    git(world.clone("bea"), "remote", "remove", "origin")
    release(world)
    assert (world.clone("bea") / ".git/harness-claim-task-1.4").exists()


def test_a_claim_that_held_its_place_is_not_taken_back_by_a_later_failed_run(
    world: World,
) -> None:
    ok(world)  # confirmed: room was found

    def broken() -> object:
        raise _parallel.ParallelError("gh is down")

    world.patch.setattr(_parallel, "read_origin", broken)
    assert "gh is down" in fails(world)
    holds(world, CLAIM)  # the task is in progress: its claim stays


def test_a_third_line_that_shows_up_later_does_not_take_a_confirmed_claim_back(
    world: World,
) -> None:
    ok(world)
    world.put("refs/tags/claim/ISS-9")
    world.put("refs/tags/claim/task-1.3")
    assert "at most 2 lines" in fails(world)
    holds(world, CLAIM)


def test_a_claim_that_cannot_be_read_is_not_taken_for_somebody_elses(world: World) -> None:
    ok(world)
    real = _issue.git

    def blind(*args: str) -> str | None:
        return None if args[:2] == ("cat-file", "-p") else real(*args)

    world.patch.setattr(_issue, "git", blind)
    assert "cannot read" in fails(world)
    assert (world.clone("bea") / ".git/harness-claim-task-1.4").exists()
    holds(world, CLAIM)


def test_two_commands_of_one_task_in_one_clone_take_turns(world: World) -> None:
    started = threading.Event()
    with world.at("bea"):

        def run() -> None:
            started.set()
            task.claim("1.4")

        runner = threading.Thread(target=run)
        with task._locked("1.4"):
            runner.start()
            started.wait()
            runner.join(0.5)
            assert runner.is_alive()  # waiting for the lock
        runner.join(30)
        assert not runner.is_alive()
    holds(world, CLAIM)


def test_a_claim_gone_from_origin_is_confirmed_again_not_trusted_from_the_old_file(
    world: World,
) -> None:
    ok(world)  # confirmed
    world.drop(CLAIM)  # a release that died before it forgot the file
    world.put("refs/tags/claim/ISS-9")
    world.put("refs/tags/claim/task-1.3")
    fails(world)
    holds(world)  # not left behind as a third line


def test_the_worktrees_of_a_clone_share_one_claim_and_one_token(world: World) -> None:
    other = world.tmp / "bea-second"
    git(world.clone("bea"), "worktree", "add", "-q", "--detach", str(other), "origin/main")
    ok(world)
    token = claim_of(str(world.clone("bea")))
    with world.at("bea", other):
        assert task.main(["claim", "1.4"]) == 0
    world.capsys.readouterr()
    assert token_in_origin(world) == token  # the same claim, not a second token
    assert not (other / ".git").is_dir()
    holds(world, CLAIM)
