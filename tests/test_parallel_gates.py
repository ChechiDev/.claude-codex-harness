"""The footprint of a line at its gates (parallel design, §1 and §2).

Every gate that can widen what a line touches first runs `_parallel_pair.py reserve <id>`:
the clash rules C4-C7 on the effective footprint of the line, and that same footprint in
origin, in one compare-and-swap. A clash writes nothing. The task gate also asks Codex
about the tasks the pair skips (`skipped <N.M>`).

Same world as test_parallel_pair: a bare origin, ana (1.3) and bea (1.5), each in a clone of
her own. Every test ends in `World.holds`: the refs and the registry of origin, the PRs of
the fake `gh`, and the branch, the tree and the ledger of both clones.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import replace
from pathlib import Path

import _contract
import _oracle
import _parallel
import _parallel_pair as pair
import _parallel_registry as registry
import pytest
from conftest import Plan
from test_parallel_kickoff import plan_at, snapshot, specs
from test_parallel_lock import FAIL_LINE, issue_specs, merge_close, still_paired
from test_parallel_pair import (
    A_BRANCH,
    B_BRANCH,
    BOTH,
    REF,
    RESERVED,
    World,
    crash_after,
    git,
    joined,
    once_before,
    registered,
    save,
    spec_with_migrates,
    template,
    world,
)
from test_parallel_registry import Crash

__all__ = ["joined", "registered", "template", "world"]  # fixtures of the module of the pair

A_FILE, B_FILE = "src/app/m131.py", "src/app/m151.py"
A_SPEC, B_SPEC = (f"docs/plan/phase-01-p01/{tid}.1-s.md" for tid in ("1.3", "1.5"))


def call(world: World, who: str, *args: str) -> tuple[int, str, str]:
    """`_parallel_pair.py <args>` in the clone of <who>, as a process of its own would."""
    root = world.clone(who).resolve()
    world.capsys.readouterr()
    before = _oracle.ROOT, _contract.ROOT
    _oracle.ROOT = _contract.ROOT = root
    try:
        with world.at(who):
            rc = pair.main(list(args))
    finally:
        _oracle.ROOT, _contract.ROOT = before
    out, err = world.capsys.readouterr()
    return rc, out, err


def reserves(world: World, who: str, line: str) -> None:
    rc, out, err = call(world, who, "reserve", line)
    assert (rc, err) == (0, ""), out
    assert re.fullmatch(r"\[OK\] +parallel: .+\n", out), out


def refuses(world: World, who: str, line: str, *words: str) -> str:
    """rc 1, every line is `[FAIL] parallel: <reason> → <action>`, and one has every word."""
    rc, out, err = call(world, who, "reserve", line)
    assert (rc, err) == (1, ""), out
    lines = out.splitlines()
    assert lines and all(FAIL_LINE.fullmatch(text) for text in lines), out
    assert any(all(word in text for word in words) for text in lines), out
    return out


def quiet(world: World, who: str, line: str) -> None:
    assert call(world, who, "reserve", line) == (0, "", "")


def oid(world: World) -> str:
    return git(world.origin, "for-each-ref", REF, "--format=%(objectname)")


def edit(root: Path, rel: str, old: str, new: str) -> None:
    """Change a spec and commit it, with the plan synced."""
    path = root / rel
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))
    res = Plan.run_py(plan_at(root), "sync_plan.py")
    assert res.returncode == 0, res.stdout + res.stderr
    save(root, f"re-plan {rel}")


def declare(world: World, who: str, spec: str, path: str) -> None:
    """One more file in the `files:` of <spec>."""
    edit(world.clone(who), spec, "- files:\n", f"- files:\n  - {path}\n")


@pytest.fixture
def ready(joined: World) -> World:
    """bea has written the specs of 1.5. Origin does not know yet: she joined without them."""
    specs(joined, "bea", "1.5")
    assert joined.entry("1.5").files == ()
    return joined


# ── what a gate publishes ────────────────────────────────────────────────────


@pytest.mark.parametrize("name", ["1.5", "1.5.1"])
def test_a_gate_publishes_the_footprint_of_its_line(ready: World, name: str) -> None:
    before = ready.registered()
    reserves(ready, "bea", name)
    after = ready.registered()
    assert before and after
    entry = after.line("1.5")
    assert entry and set(entry.files) == {B_FILE, B_SPEC}
    # Nothing else of the pair moved.
    mine = before.line("1.5")
    assert mine
    assert after == replace(before.with_line(replace(mine, files=entry.files)), at=after.at)
    still_paired(ready)


def test_what_was_changed_outside_its_files_counts(ready: World) -> None:
    bea = ready.clone("bea")
    (bea / "src/app").mkdir(parents=True)
    (bea / "src/app/committed.py").write_text("x = 1\n")
    save(bea, "by hand")
    (bea / "src/app/staged.py").write_text("x = 1\n")
    git(bea, "add", "src/app/staged.py")
    (bea / "src/app/loose.py").write_text("x = 1\n")
    (bea / "README.md").write_text("unstaged\n")
    git(bea, "add", "-N", "README.md")
    reserves(ready, "bea", "1.5.1")
    by_hand = {f"src/app/{name}.py" for name in ("committed", "staged", "loose")}
    assert set(ready.entry("1.5").files) == {B_FILE, B_SPEC, "README.md", *by_hand}
    git(bea, "reset", "-q", "--hard")
    git(bea, "clean", "-qfd")
    still_paired(ready)


def test_context_and_depends_go_with_the_files(ready: World) -> None:
    bea = ready.clone("bea")
    ready.merge("docs/notes.md", "x\n")
    text = (bea / B_SPEC).read_text()
    (bea / B_SPEC).write_text(text + "\n## Context\n- `docs/notes.md`\n")
    save(bea, "context")
    reserves(ready, "bea", "1.5")
    assert ready.entry("1.5").context == ("docs/notes.md",)
    still_paired(ready)


def test_a_wider_line_keeps_the_other_one_out_before_it_commits(ready: World) -> None:
    """The reservation of `files:` comes first: nobody else may take them meanwhile."""
    reserves(ready, "bea", "1.5")
    declare(ready, "bea", B_SPEC, "src/app/shared.py")
    reserves(ready, "bea", "1.5.1")
    assert "src/app/shared.py" in ready.entry("1.5").files
    declare(ready, "ana", A_SPEC, "src/app/shared.py")
    refuses(ready, "ana", "1.3.1", "1.3 and 1.5 both touch src/app/shared.py")
    still_paired(ready)


def test_a_narrower_line_frees_what_it_left(ready: World) -> None:
    declare(ready, "bea", B_SPEC, "src/app/shared.py")
    reserves(ready, "bea", "1.5")
    edit(ready.clone("bea"), B_SPEC, "  - src/app/shared.py\n", "")
    declare(ready, "ana", A_SPEC, "src/app/shared.py")
    refuses(ready, "ana", "1.3.1", "src/app/shared.py")
    reserves(ready, "bea", "1.5")
    reserves(ready, "ana", "1.3.1")
    still_paired(ready)


def test_the_same_footprint_is_not_written_again(ready: World) -> None:
    reserves(ready, "bea", "1.5")
    before, pushes = oid(ready), ready.pushes()
    reserves(ready, "bea", "1.5.1")
    assert (oid(ready), ready.pushes()) == (before, pushes)
    still_paired(ready)


def test_a_gate_writes_nothing_in_the_project(ready: World) -> None:
    before, head = snapshot(ready.clone("bea")), git(ready.clone("bea"), "rev-parse", "HEAD")
    reserves(ready, "bea", "1.5")
    after = snapshot(ready.clone("bea"))
    changed = {n for n in before.keys() | after.keys() if before.get(n) != after.get(n)}
    assert not {name for name in changed if not name.startswith(".git/")}
    assert git(ready.clone("bea"), "rev-parse", "HEAD") == head
    still_paired(ready)


def test_the_pr_of_the_pair_is_left_as_it_is(ready: World) -> None:
    entry = ready.entry("1.3")
    head = git(ready.clone("ana"), "rev-parse", "HEAD")
    pr = registry.PullRequest("1.3", entry.token, A_BRANCH, head, "pending")
    with ready.at("ana"):
        registry.update("1.3", "publish", lambda found: replace(found, pr=pr))
    reserves(ready, "bea", "1.5")
    declare(ready, "ana", A_SPEC, "src/app/more.py")
    reserves(ready, "ana", "1.3.1")
    found = ready.registered()
    assert found and found.pr == pr
    still_paired(ready)


# ── a clash: refused, explained, and nothing written ─────────────────────────


def clash_file(world: World) -> tuple[str, ...]:
    declare(world, "bea", B_SPEC, A_FILE)
    return "1.3 and 1.5 both touch", A_FILE


def clash_by_hand(world: World) -> tuple[str, ...]:
    bea = world.clone("bea")
    (bea / "src/app").mkdir(parents=True)
    (bea / A_FILE).write_text("x = 1\n")
    save(bea, "by hand")
    return "both touch", A_FILE


def clash_dependency(world: World) -> tuple[str, ...]:
    edit(world.clone("bea"), B_SPEC, "- depends: none", "- depends: 1.3.1")
    return "1.5 depends on 1.3.1", "other line"


def clash_context(world: World) -> tuple[str, ...]:
    path = world.clone("bea") / B_SPEC
    path.write_text(path.read_text() + f"\n## Context\n- `{A_FILE}`\n")
    save(world.clone("bea"), "context")
    return "Context of 1.5", A_FILE


def clash_migrates(world: World) -> tuple[str, ...]:
    spec_with_migrates(world, "bea", "1.5", B_BRANCH)
    return "1.5 has migrates:", "test_1.1.1.py"


def clash_global(world: World) -> tuple[str, ...]:
    declare(world, "bea", B_SPEC, "pyproject.toml")
    return "1.5 touches global paths", "pyproject.toml"


CLASHES = [
    *(clash_file, clash_by_hand, clash_dependency),
    *(clash_context, clash_migrates, clash_global),
]


@pytest.mark.parametrize("name", ["1.5", "1.5.1"])
@pytest.mark.parametrize("clash", CLASHES, ids=lambda clash: clash.__name__)
def test_a_clash_is_refused_and_writes_nothing(ready: World, clash: object, name: str) -> None:
    assert callable(clash)
    if clash is clash_dependency:  # the plan has to know the subtask it names
        spec = ready.clone("bea") / A_SPEC
        spec.write_text((ready.clone("ana") / A_SPEC).read_text())
    words = clash(ready)
    before, pushes = oid(ready), ready.pushes()
    refuses(ready, "bea", name, *words)
    assert (oid(ready), ready.pushes()) == (before, pushes)
    still_paired(ready)


def test_a_sealed_input_is_refused(ready: World) -> None:
    """C6: what is sealed for both lines is asked with both footprints."""
    asked: list[frozenset[str]] = []

    def sealed(paths: frozenset[str]) -> frozenset[str]:
        asked.append(paths)
        return frozenset({"tests/helpers.py"})

    ready.patch.setattr(_parallel, "sealed_among", sealed)
    declare(ready, "bea", B_SPEC, "tests/helpers.py")
    before = oid(ready)
    refuses(ready, "bea", "1.5", "1.5 touches sealed inputs", "tests/helpers.py")
    assert asked and {A_FILE, B_FILE} <= asked[0]
    assert oid(ready) == before
    still_paired(ready)


def test_a_dependency_on_a_skipped_task_is_refused(ready: World) -> None:
    specs(ready, "bea", "1.4")
    edit(ready.clone("bea"), B_SPEC, "- depends: none", "- depends: 1.4.1")
    refuses(ready, "bea", "1.5", "depends on 1.4.1", "skipped")
    still_paired(ready)


def test_the_other_line_reads_what_this_one_wants_to_change(ready: World) -> None:
    """Both ways: bea published that she reads a file, and ana widens to it."""
    path = ready.clone("bea") / B_SPEC
    ready.merge("docs/notes.md", "x\n")
    path.write_text(path.read_text() + "\n## Context\n- `docs/notes.md`\n")
    save(ready.clone("bea"), "context")
    reserves(ready, "bea", "1.5")
    declare(ready, "ana", A_SPEC, "docs/notes.md")
    refuses(ready, "ana", "1.3.1", "Context of 1.5", "docs/notes.md", "1.3 changes")
    still_paired(ready)


def test_a_re_plan_without_the_clash_goes_on(ready: World) -> None:
    clash_file(ready)
    refuses(ready, "bea", "1.5", "both touch")
    edit(ready.clone("bea"), B_SPEC, f"  - {A_FILE}\n", "")
    reserves(ready, "bea", "1.5")
    still_paired(ready)


# ── the other line is over ───────────────────────────────────────────────────


def test_a_line_closed_in_main_holds_nothing(ready: World) -> None:
    """Nobody fetched it here: the gate brings origin/main itself."""
    clash_by_hand(ready)
    refuses(ready, "bea", "1.5", "both touch")
    merge_close(ready, "1.3")
    reserves(ready, "bea", "1.5")
    still_paired(ready)


def test_an_abandoned_line_holds_nothing(ready: World) -> None:
    clash_by_hand(ready)
    ready.forget_branch("ana", A_BRANCH)
    ready.ok("bea", "release", "--abandon", "1.3")
    reserves(ready, "bea", "1.5")
    ready.holds("1.3 ana abandoned", "1.5 bea active", bea=("1.5",))


def test_a_place_that_nobody_has_taken_holds_nothing(registered: World) -> None:
    declare(registered, "ana", A_SPEC, "src/app/more.py")
    reserves(registered, "ana", "1.3")
    assert "src/app/more.py" in registered.entry("1.3").files
    registered.holds(*RESERVED, ana=("1.3",))


# ── two at a time ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("path", ["src/app/shared.py", "src/app/other.py"])
def test_of_two_that_widen_at_once_only_one_gets_the_file(ready: World, path: str) -> None:
    """ana's push lands between the read and the push of bea, who looks again."""
    declare(ready, "bea", B_SPEC, "src/app/shared.py")
    declare(ready, "ana", A_SPEC, path)
    once_before(ready, registry, "_push", lambda: reserves(ready, "ana", "1.3.1"))
    if path == "src/app/shared.py":
        refuses(ready, "bea", "1.5", "1.3 and 1.5 both touch src/app/shared.py")
        assert ready.entry("1.5").files == ()
    else:
        reserves(ready, "bea", "1.5")
        assert "src/app/shared.py" in ready.entry("1.5").files
    assert path in ready.entry("1.3").files
    still_paired(ready)


# ── faults ───────────────────────────────────────────────────────────────────


def test_a_lost_answer_is_a_reservation_that_landed(ready: World) -> None:
    pushes = ready.pushes()
    ready.fault("lost")
    reserves(ready, "bea", "1.5")
    assert set(ready.entry("1.5").files) == {B_FILE, B_SPEC}
    assert ready.pushes() == pushes + 1  # it looked, and did not push again
    still_paired(ready)


def test_a_push_that_fails_once_is_done_again(ready: World) -> None:
    ready.fault("fail-once")
    reserves(ready, "bea", "1.5")
    assert set(ready.entry("1.5").files) == {B_FILE, B_SPEC}
    still_paired(ready)


def test_an_origin_that_takes_no_push_refuses_until_the_retry(ready: World) -> None:
    before = oid(ready)
    ready.fault("fail")
    refuses(ready, "bea", "1.5", "origin does not show the change")
    assert oid(ready) == before
    ready.heal()
    reserves(ready, "bea", "1.5")
    still_paired(ready)


@pytest.mark.parametrize("name", ["_make_tag", "_save", "_push", "_cache", "_settle"])
def test_it_goes_on_after_a_crash(ready: World, name: str) -> None:
    with ready.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, registry, name)
        call(ready, "bea", "reserve", "1.5")
    reserves(ready, "bea", "1.5")
    assert set(ready.entry("1.5").files) == {B_FILE, B_SPEC}
    assert ready.token("bea", "1.5") == ready.entry("1.5").token
    still_paired(ready)


def test_an_unreachable_origin_refuses_a_line_of_the_pair(ready: World) -> None:
    bea = ready.clone("bea")
    git(bea, "remote", "set-url", "origin", str(ready.tmp / "gone.git"))
    refuses(ready, "bea", "1.5", "cannot reach origin")
    git(bea, "remote", "set-url", "origin", str(ready.origin))
    still_paired(ready)


def test_a_registry_that_cannot_be_read_refuses(ready: World) -> None:
    git(ready.origin, "update-ref", REF, "refs/heads/main")
    refuses(ready, "bea", "1.5", "cannot read the registry")
    refuses(ready, "bea", "1.4", "cannot read the registry")  # nor is anything free


# ── only the worktree of the line ────────────────────────────────────────────


def test_another_branch_or_worktree_is_not_the_line(ready: World) -> None:
    git(ready.clone("bea"), "switch", "-q", "-c", "feat/1.5-again")
    refuses(ready, "bea", "1.5", B_BRANCH, "git switch")
    git(ready.clone("bea"), "switch", "-q", B_BRANCH)
    refuses(ready, "ana", "1.5.1", "bea", "token")
    still_paired(ready)


def test_a_reserved_line_waits_for_its_join(registered: World) -> None:
    refuses(registered, "bea", "1.5", "reserved for bea", "join 1.5")
    registered.holds(*RESERVED, ana=("1.3",))


# ── out of the pair nothing changes ──────────────────────────────────────────


@pytest.mark.parametrize("name", ["1.4", "1.4.1", "ISS-9", "ISS-9.1"])
def test_a_line_out_of_the_pair_reserves_nothing(ready: World, name: str) -> None:
    before = oid(ready)
    quiet(ready, "bea", name)
    assert oid(ready) == before
    still_paired(ready)


def test_without_a_pair_it_says_and_writes_nothing(world: World) -> None:
    before = snapshot(world.clone("ana"))
    for name in ("1.3", "1.3.1"):
        quiet(world, "ana", name)
    assert snapshot(world.clone("ana")) == before
    assert world.pushes() == 0
    world.holds()


def test_without_a_pair_an_unreachable_origin_stops_nobody(world: World) -> None:
    """A worktree with no token was never a line of a pair: the queue goes on as always."""
    git(world.clone("ana"), "remote", "set-url", "origin", str(world.tmp / "gone.git"))
    quiet(world, "ana", "1.3.1")
    git(world.clone("ana"), "remote", "set-url", "origin", str(world.origin))
    world.holds()


def test_without_an_origin_or_a_repository_there_is_nothing_to_do(
    joined: World, tmp_path: Path
) -> None:
    git(joined.clone("bea"), "remote", "remove", "origin")
    quiet(joined, "bea", "1.5.1")
    (joined.tmp / "plain").mkdir()
    joined.patch.setenv("GIT_CEILING_DIRECTORIES", str(joined.tmp))
    with joined.at("bea", joined.tmp / "plain"):
        assert pair.main(["reserve", "1.5.1"]) == 0
    assert joined.capsys.readouterr() == ("", "")


def test_after_the_release_the_line_goes_on_alone(ready: World) -> None:
    ready.drop(REF)
    quiet(ready, "bea", "1.5")
    ready.holds(ana=("1.3",), bea=("1.5",))


# ── an issue in the pair ─────────────────────────────────────────────────────


@pytest.mark.parametrize("path", ["src/app/fix.py", A_FILE])
def test_the_issue_of_the_pair_publishes_its_footprint_too(world: World, path: str) -> None:
    world.ok("ana", "register", "1.3", "ISS-14", "--for", "bea")
    git(world.clone("bea"), "switch", "-q", "-c", "fix/ISS-14-fix-thing")
    world.ok("bea", "join", "ISS-14")
    issue_specs(world, "bea", path)
    if path == A_FILE:
        for name in ("ISS-14", "ISS-14.1"):
            refuses(world, "bea", name, "1.3 and ISS-14 both touch", A_FILE)
        assert world.entry("ISS-14").files == ()
    else:
        reserves(world, "bea", "ISS-14")
        assert path in world.entry("ISS-14").files
    world.holds("1.3 ana active", "ISS-14 bea active", ana=("1.3",), bea=("ISS-14",))


# ── the tasks the pair skips ─────────────────────────────────────────────────


def test_the_task_gate_asks_about_every_skipped_task(ready: World) -> None:
    plan = ready.clone("bea") / "docs/plan"
    [phase] = plan.glob("phase-01-*.md")
    text = phase.read_text()
    assert text.count("- goal:") > 5
    head, _, tail = text.partition("## 1.4 ")
    phase.write_text(f"{head}## 1.4 {tail.replace('- goal: ', '- goal: the login page and ', 1)}")
    assert Plan.run_py(plan_at(ready.clone("bea")), "sync_plan.py").returncode == 0
    rc, out, err = call(ready, "bea", "skipped", "1.5")
    assert (rc, err) == (0, "")
    assert re.search(r"^ +- 1\.2 .+: .+$", out, re.M), out
    assert re.search(r"^ +- 1\.4 .+: the login page and .+$", out, re.M), out
    assert not re.search(r"^ +- 1\.(1|3|5) ", out, re.M), out
    assert "## Skipped tasks" in out and "CHANGES_REQUESTED" in out
    git(ready.clone("bea"), "checkout", "-q", ".")
    still_paired(ready)


def test_a_skipped_task_that_is_closed_now_is_not_asked_about(ready: World) -> None:
    merge_close(ready, "1.2")
    git(ready.clone("bea"), "fetch", "-q", "--no-tags", "origin")
    out = call(ready, "bea", "skipped", "1.5")[1]
    assert "1.4" in out and "- 1.2" not in out
    still_paired(ready)


def test_a_pair_that_skips_nothing_adds_nothing(world: World) -> None:
    for tid in ("1.2", "1.4"):
        merge_close(world, tid)
    for who in ("ana", "bea"):
        git(world.clone(who), "pull", "-q", "--no-edit", "--no-rebase", "origin", "main")
    world.ok("ana", "register", "1.3", "1.5", "--for", "bea")
    world.ok("bea", "join", "1.5")
    assert call(world, "bea", "skipped", "1.5") == (0, "", "")
    world.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_without_a_pair_nothing_is_skipped(world: World) -> None:
    assert call(world, "ana", "skipped", "1.3") == (0, "", "")
    git(world.clone("ana"), "remote", "remove", "origin")
    assert call(world, "ana", "skipped", "1.3") == (0, "", "")


def test_what_cannot_be_read_is_not_an_empty_list(ready: World) -> None:
    """Its answer goes in a prompt: the refusal is on stderr."""
    bea = ready.clone("bea")
    git(bea, "remote", "set-url", "origin", str(ready.tmp / "gone.git"))
    rc, out, err = call(ready, "bea", "skipped", "1.5")
    assert (rc, out) == (1, "") and FAIL_LINE.fullmatch(err.strip()), err
    git(bea, "remote", "set-url", "origin", str(ready.origin))
    still_paired(ready)


@pytest.mark.parametrize(
    "args",
    [("reserve",), ("reserve", "x"), ("reserve", "1.5.1.1"), ("skipped",), ("skipped", "1.5.1")],
)
def test_the_command_line(world: World, args: tuple[str, ...]) -> None:
    rc, out, err = call(world, "ana", *args)
    assert (rc, out) == (2, "") and "usage:" in err
    world.holds()


def test_a_local_replacement_does_not_hide_a_change(ready: World) -> None:
    """As a process: git is asked for the history that the other clones see."""
    clash_by_hand(ready)
    bea = ready.clone("bea")
    tree = git(bea, "rev-parse", "HEAD~1^{tree}")
    clean = git(bea, "commit-tree", "-p", "HEAD~1", "-m", "clean", tree)
    git(bea, "replace", "HEAD", clean)
    git(bea, "rm", "-q", "--cached", A_FILE)
    (bea / A_FILE).unlink()
    git(bea, "read-tree", "HEAD")
    with ready.at("bea"):
        res = subprocess.run(
            ["python3", str(Path(pair.__file__)), "reserve", "1.5"],
            cwd=bea,
            text=True,
            capture_output=True,
            check=False,
        )
    assert res.returncode == 1 and A_FILE in res.stdout, res.stdout + res.stderr
    git(bea, "replace", "-d", git(bea, "rev-parse", "HEAD"))
    git(bea, "reset", "-q", "--hard")
    still_paired(ready)
