"""`make status` with a pair of parallel lines: both lines, their branch and state.

Same world as test_parallel_pair.py: ana runs 1.3 and pairs it with 1.5, for bea.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import _parallel_registry as registry
import plan_status
import pytest
from test_parallel_pair import (
    A_BRANCH,
    B_BRANCH,
    REF,
    World,
    git,
    joined,
    registered,
    template,
    world,
)

__all__ = ["joined", "registered", "template", "world"]  # fixtures


def status(world: World, who: str = "ana", *args: str) -> str:
    with world.at(who):
        rc = plan_status.main(list(args))
    out = world.capsys.readouterr().out
    assert rc == 0, out
    return out


def parallel(out: str) -> list[str]:
    """The `Parallel` line and the indented ones under it."""
    lines = out.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("Parallel ")), None)
    if start is None:
        return []
    block = [lines[start]]
    for line in lines[start + 1 :]:
        if not line.startswith(" " * 11):
            break
        block.append(line)
    return [line[11:] for line in block]


def as_before(world: World, who: str = "ana") -> str:
    """The output of `make status` as it was, without anything about pairs."""
    with world.patch.context() as patch:
        patch.setattr(plan_status, "_parallel_lines", lambda: [])
        return status(world, who)


def unplug(world: World, who: str = "ana") -> None:
    git(world.clone(who), "remote", "set-url", "origin", str(world.tmp / "nowhere.git"))


def test_without_a_pair_the_output_is_the_same(world: World) -> None:
    assert status(world) == as_before(world)


def test_without_origin_the_output_is_the_same(world: World) -> None:
    git(world.clone("ana"), "remote", "remove", "origin")
    assert status(world) == as_before(world)


def test_offline_and_never_in_a_pair_says_nothing(world: World) -> None:
    unplug(world)
    assert status(world) == as_before(world)


@pytest.mark.parametrize("args", [(), ("--by-area",)])
def test_the_pair_shows_both_lines(registered: World, args: tuple[str, ...]) -> None:
    (registered.clone("ana") / "harness.toml").write_text(
        (registered.clone("ana") / "harness.toml").read_text()
        + '\n[[areas]]\nname = "core"\npaths = ["src/**"]\n'
    )
    assert parallel(status(registered, "ana", *args)) == [
        f"1.3 · ana · {A_BRANCH} · active",
        f"1.5 · bea · {B_BRANCH} · reserved (not joined)",
    ]


def test_a_clone_that_never_touched_the_pair_sees_it(registered: World) -> None:
    assert len(parallel(status(registered, "bea"))) == 2


def refs(world: World, who: str) -> str:
    return git(world.clone(who), "for-each-ref")


@pytest.mark.parametrize("who", ["ana", "bea"])
def test_status_writes_no_ref(joined: World, who: str) -> None:
    git(joined.clone(who), "update-ref", "-d", registry.CACHE)
    before = refs(joined, who)
    assert len(parallel(status(joined, who))) == 2
    assert refs(joined, who) == before


def test_status_only_reads(joined: World) -> None:
    out = status(joined)
    assert parallel(out)[1] == f"1.5 · bea · {B_BRANCH} · active"
    joined.holds("1.3 ana active", "1.5 bea active", ana=("1.3",), bea=("1.5",))


def test_an_abandoned_line_and_a_closed_one(registered: World) -> None:
    registered.forget_branch("bea", B_BRANCH)
    registered.ok("ana", "release", "--abandon", "1.5")
    registered.close("1.3")
    assert parallel(status(registered))[0].endswith("active")  # origin/main not fetched yet
    git(registered.clone("ana"), "fetch", "-q", "origin")
    assert parallel(status(registered)) == [
        f"1.3 · ana · {A_BRANCH} · closed in origin/main",
        f"1.5 · bea · {B_BRANCH} · abandoned",
    ]


def test_a_released_pair_is_gone(registered: World) -> None:
    status(registered, "bea")
    registered.close("1.3")
    registered.close("1.5")
    registered.ok("ana", "release")
    assert status(registered, "bea") == as_before(registered, "bea")


def test_a_paused_task_names_its_issue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # no repository: nothing says that the line is closed
    issue = registry.Interrupt("ISS-4", "fix/iss-4", "t")
    entry = registry.Line("task", "1.3", "feat/1.3", "ana", None, "t", interrupt=issue)
    assert plan_status._line_state(entry) == "paused by ISS-4 (fix/iss-4)"
    assert plan_status._line_state(replace(entry, interrupt=None)) == "active"


def test_offline_with_a_pair_it_says_it_cannot_know(registered: World) -> None:
    unplug(registered)
    out = status(registered)
    assert parallel(out) == ["unknown: cannot reach origin"]
    assert out.replace("Parallel   unknown: cannot reach origin\n", "") == as_before(registered)


def test_an_unreadable_registry_is_said(registered: World) -> None:
    git(registered.origin, "update-ref", REF, "refs/heads/main")
    assert parallel(status(registered))[0].startswith("unknown: ")


def test_a_fetch_that_fails_is_said(registered: World) -> None:
    def ask(*args: str) -> str | None:
        return None if args[0] == "fetch" else real(*args)

    real = plan_status._ask_origin
    registered.patch.setattr(plan_status, "_ask_origin", ask)
    assert parallel(status(registered, "bea")) == ["unknown: cannot read the pair in origin"]


def test_an_origin_that_does_not_answer_is_not_waited_for(registered: World) -> None:
    registered.patch.setattr(plan_status, "ORIGIN_TIMEOUT", 0.0)
    assert parallel(status(registered)) == ["unknown: cannot reach origin"]


def test_a_configured_refmap_writes_no_ref(registered: World) -> None:
    mapping = "+refs/harness/*:refs/mapped/*"
    git(registered.clone("bea"), "config", "--add", "remote.origin.fetch", mapping)
    before = refs(registered, "bea")
    assert len(parallel(status(registered, "bea"))) == 2
    assert refs(registered, "bea") == before


def test_a_remote_name_that_is_not_utf8_does_not_break_it(world: World) -> None:
    config = world.clone("ana") / ".git/config"
    config.write_bytes(config.read_bytes() + b'[remote "\xff"]\n\turl = /nowhere\n')
    assert parallel(status(world)) == []


def test_a_plan_of_main_that_cannot_be_read_does_not_break_it(registered: World) -> None:
    def broken(line: str) -> bool:
        raise AttributeError("'NoneType' object has no attribute 'get'")

    registered.patch.setattr("_parallel.closed_in_main", broken)
    assert parallel(status(registered))[0].endswith("active")
