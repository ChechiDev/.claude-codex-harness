"""What a live pair forbids (step 8 of the parallel design): the lock of task-close, the
PR that waits for it (D2), and the gates and lines that stay closed meanwhile (C8, D5).

Same world as test_parallel_pair: a bare origin, ana (1.3) and bea (1.5), each in a clone
and on a machine of her own, a fake `gh`, and a `git` whose pushes fail on demand. Every
test ends in `World.holds`: the refs and the registry of origin, the PRs of `gh`, and the
branch, the tree and the committed ledger of both clones.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import _contract
import _harness
import _issue
import _oracle
import _parallel
import _parallel_lock as lock
import _parallel_registry as registry
import _parallel_task as task
import _pr
import _verdict
import pytest
from conftest import TOOLKIT, Plan
from test_parallel_pair import (
    A_BRANCH,
    B_BRANCH,
    BOTH,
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

CLOSE = "# Close\n\n**Verdict:** TASK_CLOSE_APPROVED\n"
FAIL_LINE = re.compile(r"\[FAIL\] +parallel: .+ → .+")
CLAIM_3 = "refs/tags/claim/task-1.3"


def finish(world: World, who: str, tid: str) -> None:
    """The only subtask of <tid> is done and committed in the branch of <who>."""
    root = world.clone(who)
    spec = root / f"docs/plan/phase-01-p01/{tid}.1-s.md"
    if spec.exists():
        spec.write_text(spec.read_text().replace("in_progress", "done"))
    else:
        spec.parent.mkdir(exist_ok=True)
        text = "# {0}.1 Sub\n- status: done\n- layer: domain\n- depends: none\n- files:\n"
        text += "  - src/app/m{1}.py\n- acceptance:\n"
        text += "  - AC1 | works | tests/acceptance/test_{0}.1.py::test_ac1_works\n"
        spec.write_text(text.format(tid, tid.replace(".", "")))
    res = Plan.run_py(_Rooted(root), "sync_plan.py")  # type: ignore[arg-type]
    assert res.returncode == 0, res.stdout + res.stderr
    save(root, f"feat: close [{tid}.1]")


class _Rooted:
    def __init__(self, root: Path) -> None:
        self.root = root


def receipt(tid: str, text: str = CLOSE) -> str:
    digest = hashlib.sha256(text.encode()).hexdigest()
    path = f"progress/task_close_{tid}.md"
    return _verdict.receipt_line(digest, path, "task-close").decode()


def approve_here(world: World, who: str, tid: str) -> None:
    """The verdict and the receipt that the task-close gate leaves in the tree."""
    root = world.clone(who) / "progress"
    (root / f"task_close_{tid}.md").write_text(CLOSE)
    (root / f"verdict_task_close_{tid}.md.sha256").write_text(receipt(tid))


def merge_close(world: World, tid: str) -> None:
    world.merge(f"progress/task_close_{tid}.md", CLOSE)
    world.merge(f"progress/verdict_task_close_{tid}.md.sha256", receipt(tid))


def update_from_main(world: World, who: str) -> None:
    git(world.clone(who), "fetch", "-q", "--no-tags", "origin")
    git(world.clone(who), "merge", "-q", "--no-edit", "origin/main")


def harness(world: World, who: str, *args: str) -> tuple[int, str]:
    with world.at(who):
        rc = _harness.main(list(args))
    return rc, world.capsys.readouterr().out


def refused(result: tuple[int, str], *words: str) -> None:
    """rc 1, and a `[FAIL] parallel: <reason> → <action>` line that has every word."""
    rc, out = result
    lines = [line for line in out.splitlines() if FAIL_LINE.fullmatch(line)]
    assert rc == 1, out
    assert any(all(word in line for word in words) for line in lines), out


def silent(result: tuple[int, str]) -> None:
    rc, out = result
    assert rc == 0, out
    assert "parallel" not in out


def still_paired(world: World) -> None:
    world.holds(*BOTH, ana=("1.3",), bea=("1.5",))


@pytest.fixture
def finished(joined: World) -> World:
    """Both tasks have every subtask done: only their task-close is left."""
    finish(joined, "ana", "1.3")
    finish(joined, "bea", "1.5")
    return joined


# ── the lock of task-close ───────────────────────────────────────────────────


def test_the_higher_task_waits_for_the_close_of_the_lower_one(finished: World) -> None:
    result = harness(finished, "bea", "task-close-ready", "1.5")
    refused(result, "1.3 (ana) is not TASK_CLOSE_APPROVED in origin/main", "merge")
    still_paired(finished)


def test_the_lower_task_closes_first_without_waiting(finished: World) -> None:
    silent(harness(finished, "ana", "task-close-ready", "1.3"))
    still_paired(finished)


def test_the_higher_task_closes_after_the_merge_and_the_update(finished: World) -> None:
    merge_close(finished, "1.3")
    result = harness(finished, "bea", "task-close-ready", "1.5")
    refused(result, "does not have origin/main", "make parallel-update")
    update_from_main(finished, "bea")
    silent(harness(finished, "bea", "task-close-ready", "1.5"))
    still_paired(finished)


def test_a_cherry_pick_of_the_close_is_not_the_merge(finished: World) -> None:
    merge_close(finished, "1.3")
    bea = finished.clone("bea")
    git(bea, "fetch", "-q", "--no-tags", "origin")
    git(bea, "cherry-pick", "origin/main~1", "origin/main")
    assert (bea / "progress/task_close_1.3.md").read_text() == CLOSE
    refused(harness(finished, "bea", "task-close-ready", "1.5"), "does not have origin/main")
    still_paired(finished)


def test_main_that_moved_after_the_update_has_to_be_merged_again(finished: World) -> None:
    merge_close(finished, "1.3")
    update_from_main(finished, "bea")
    finished.merge("docs/other.md", "x\n")  # nobody has fetched it here
    refused(harness(finished, "bea", "task-close-ready", "1.5"), "does not have origin/main")
    still_paired(finished)


@pytest.mark.parametrize(
    ("text", "seal"),
    [
        ("# Close\n\n**Verdict:** CHANGES_REQUESTED\n", None),
        ("# Close\n\n**Verdict:** CHANGES_REQUESTED\n\n**Verdict:** TASK_CLOSE_APPROVED\n", None),
        ("# Close\n\nTASK_CLOSE_APPROVED\n", None),
        (CLOSE, ""),
        (CLOSE, receipt("1.3", "another text")),
        (CLOSE, receipt("1.5")),
        (CLOSE, receipt("1.3").replace("task-close", "code")),
        (CLOSE + "\nedited after the gate\n", receipt("1.3")),
    ],
)
def test_only_an_approval_with_its_receipt_in_main_opens_it(
    finished: World, text: str, seal: str | None
) -> None:
    finished.merge("progress/task_close_1.3.md", text)
    if seal != "":
        path = "progress/verdict_task_close_1.3.md.sha256"
        finished.merge(path, receipt("1.3", text) if seal is None else seal)
    update_from_main(finished, "bea")
    refused(harness(finished, "bea", "task-close-ready", "1.5"), "1.3 (ana)")
    still_paired(finished)


@pytest.mark.parametrize("which", ["verdict", "receipt"])
def test_a_symlink_in_main_is_not_a_verdict_nor_a_receipt(finished: World, which: str) -> None:
    """git gives the target of a link as its content: it could spell the right line."""
    merge_close(finished, "1.3")
    mate = finished.tmp / "mate"
    verdict, seal = mate / "progress/task_close_1.3.md", mate / lock.receipt_of("1.3")
    link, text = (verdict, CLOSE) if which == "verdict" else (seal, receipt("1.3"))
    blob = git(mate, "hash-object", "-w", str(link))
    rel = link.relative_to(mate).as_posix()
    git(mate, "update-index", "--cacheinfo", f"120000,{blob},{rel}")
    git(mate, "commit", "-qm", "a link")
    git(mate, "push", "-q", "origin", "HEAD:main")
    update_from_main(finished, "bea")
    assert git(mate, "show", f"HEAD:{rel}") == text.strip()
    refused(harness(finished, "bea", "task-close-ready", "1.5"), "1.3 (ana)")
    git(finished.clone("bea"), "reset", "-q", "--hard")
    still_paired(finished)


def test_a_graft_is_not_a_merge(finished: World) -> None:
    """A local file can tell git that a commit has other parents."""
    merge_close(finished, "1.3")
    bea = finished.clone("bea")
    git(bea, "fetch", "-q", "--no-tags", "origin")
    parents = [git(bea, "rev-parse", name) for name in ("HEAD", "HEAD~1", "origin/main")]
    (bea / ".git/info/grafts").write_text(" ".join(parents) + "\n")
    git(bea, "merge-base", "--is-ancestor", "origin/main", "HEAD")  # git believes it
    refused(harness(finished, "bea", "task-close-ready", "1.5"), "does not have origin/main")
    (bea / ".git/info/grafts").unlink()
    still_paired(finished)


def test_the_gate_reads_the_main_that_origin_has(finished: World) -> None:
    """Another fetch, started earlier, ends after ours: origin/main here goes back."""
    merge_close(finished, "1.3")
    update_from_main(finished, "bea")
    bea = finished.clone("bea")
    old = git(bea, "rev-parse", "origin/main")
    finished.merge("docs/other.md", "x\n")
    real = lock._fetch_main

    def fetch() -> str:
        found = real()
        git(bea, "update-ref", "refs/remotes/origin/main", old)
        return found

    finished.patch.setattr(lock, "_fetch_main", fetch)
    refused(harness(finished, "bea", "task-close-ready", "1.5"), "does not have origin/main")
    still_paired(finished)


def test_a_merge_during_the_fetch_counts(finished: World) -> None:
    merge_close(finished, "1.3")
    update_from_main(finished, "bea")
    real = registry._git

    def run(*args: str, **kwargs: Any) -> Any:
        if args[0] == "fetch" and any("refs/heads/main" in arg for arg in args):
            finished.patch.setattr(registry, "_git", real)
            finished.merge("docs/other.md", "x\n")
        return real(*args, **kwargs)

    finished.patch.setattr(registry, "_git", run)
    refused(harness(finished, "bea", "task-close-ready", "1.5"), "does not have origin/main")
    assert git(finished.origin, "ls-tree", "--name-only", "main", "docs/other.md")
    still_paired(finished)


def test_the_lock_reads_one_commit_of_main(finished: World) -> None:
    """A fetch of another worktree moves origin/main while the lock is reading it."""
    merge_close(finished, "1.3")
    update_from_main(finished, "bea")
    found, bea = finished.registered(), finished.clone("bea")
    assert found
    before = git(bea, "rev-parse", "origin/main~2")

    def move() -> None:
        git(bea, "update-ref", "refs/remotes/origin/main", before)

    once_before(finished, lock, "receipt_of", move)
    with finished.at("bea"):
        assert lock.close_lock_problems("1.5", found) == []
        assert lock.close_lock_problems("1.5", found) != []  # the next look sees it
    still_paired(finished)


def test_the_close_of_the_lower_task_in_this_tree_proves_nothing(finished: World) -> None:
    approve_here(finished, "bea", "1.3")
    save(finished.clone("bea"), "approved here, not in main")
    refused(harness(finished, "bea", "task-close-ready", "1.5"), "1.3 (ana)")
    still_paired(finished)


def test_the_lock_goes_by_number_not_by_who_opened_the_pair(world: World) -> None:
    """1.2 runs later than 1.3, and it is still the lower one: 1.3 waits for it."""
    git(world.clone("bea"), "switch", "-q", "-c", "feat/1.2-task-1-2")
    git(world.clone("bea"), "branch", "-qD", B_BRANCH)
    world.ok("ana", "register", "1.3", "1.2", "--for", "bea")
    world.ok("bea", "join", "1.2")
    finish(world, "ana", "1.3")
    finish(world, "bea", "1.2")
    refused(harness(world, "ana", "task-close-ready", "1.3"), "1.2 (bea)")
    silent(harness(world, "bea", "task-close-ready", "1.2"))
    world.holds("1.3 ana active", "1.2 bea active", ana=("1.3",), bea=("1.2",))


def test_ten_is_higher_than_nine() -> None:
    entries = [
        registry.Line("task", tid, f"feat/{tid}-x", "ana", "a" * 12, f"{n}" * 8)
        for n, tid in enumerate(("1.10", "1.9"))
    ]
    found = registry.Registry("01", "0" * 40, (entries[0], entries[1]))
    assert lock.lower_task("1.10", found) == entries[1]
    assert lock.lower_task("1.9", found) is None


def test_the_lock_stays_when_the_lower_task_is_abandoned(finished: World) -> None:
    finished.forget_branch("ana", A_BRANCH)
    finished.ok("bea", "release", "--abandon", "1.3")
    refused(harness(finished, "bea", "task-close-ready", "1.5"), "1.3 (ana)")
    finished.holds("1.3 ana abandoned", "1.5 bea active", bea=("1.5",))


def test_an_issue_in_the_pair_locks_nothing(world: World) -> None:
    world.ok("ana", "register", "1.3", "ISS-14", "--for", "bea")
    finish(world, "ana", "1.3")
    silent(harness(world, "ana", "task-close-ready", "1.3"))
    world.holds("1.3 ana active", "ISS-14 bea reserved", ana=("1.3",))


def test_the_other_checks_of_the_close_are_still_there(joined: World) -> None:
    rc, out = harness(joined, "ana", "task-close-ready", "1.3")
    assert rc == 1 and "task 1.3 is not finished: 1.3.1 not done" in out
    still_paired(joined)


def test_a_close_with_no_pair_looks_at_nobody(world: World) -> None:
    finish(world, "ana", "1.3")
    silent(harness(world, "ana", "task-close-ready", "1.3"))
    world.holds()


def test_the_lock_can_be_asked_with_the_registry_already_read(finished: World) -> None:
    """The contract of the publication (step 8c): it only reads, main is already here."""
    found = finished.registered()
    assert found
    with finished.at("bea"):
        problems = lock.close_lock_problems("1.5", found)
        assert [type(problem) for problem in problems] == [_parallel.Refusal]
        assert lock.close_lock_problems("1.3", found) == []
    with finished.at("ana"):
        assert lock.close_lock_problems("1.3", found) == []
    still_paired(finished)


def test_the_receipt_is_the_one_the_gate_writes() -> None:
    data = CLOSE.encode()
    line = _verdict.receipt_line(
        hashlib.sha256(data).hexdigest(), "progress/task_close_1.3.md", "task-close"
    )
    assert lock.approved_close("1.3", data, line)
    assert _verdict.receipt_rel("progress/task_close_1.3.md") == lock.receipt_of("1.3")


# ── origin that cannot be read, or that is not there ─────────────────────────

GATES: tuple[tuple[str, ...], ...] = (
    ("task-close-ready", "1.3"),
    ("task-ready", "1.3"),
    ("roadmap-ready",),
    ("phase-ready", "01"),
    ("phase-close-ready", "01"),
)


@pytest.mark.parametrize("gate", GATES, ids=lambda gate: gate[0])
def test_an_unreachable_origin_refuses(finished: World, gate: tuple[str, ...]) -> None:
    git(finished.clone("ana"), "remote", "set-url", "origin", str(finished.tmp / "gone.git"))
    refused(harness(finished, "ana", *gate), "cannot reach origin")
    git(finished.clone("ana"), "remote", "set-url", "origin", str(finished.origin))
    still_paired(finished)


def test_a_registry_that_cannot_be_read_refuses(finished: World) -> None:
    git(finished.origin, "update-ref", registry.REF, "refs/heads/main")
    refused(harness(finished, "ana", "task-close-ready", "1.3"), "cannot read the registry")


def outcomes(world: World) -> dict[str, tuple[int, str]]:
    return {gate[0]: harness(world, "ana", *gate) for gate in GATES}


def test_without_a_pair_every_gate_answers_as_without_an_origin(world: World) -> None:
    """In the queue nothing changes: the same answer, word for word, and nothing written."""
    finish(world, "ana", "1.3")
    before = outcomes(world)
    assert not any("parallel" in out for _, out in before.values())
    world.holds()
    git(world.clone("ana"), "remote", "remove", "origin")
    assert outcomes(world) == before


def test_outside_a_repository_there_is_no_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert lock.live_pair() is None


# ── the PR of a pair waits for its task-close (D2) ───────────────────────────


def pr_due(world: World, who: str, sid: str) -> tuple[int, str, str]:
    with world.at(who):
        rc = _pr.main(["pr-due", sid])
    out = world.capsys.readouterr()
    return rc, out.out, out.err


def test_the_pr_of_a_pair_waits_for_the_task_close(finished: World) -> None:
    rc, out, err = pr_due(finished, "ana", "1.3.1")
    assert (rc, out) == (1, "")
    assert "the PR of task 1.3 waits for its task-close" in err and "[FAIL]" not in err
    still_paired(finished)


def test_the_pr_of_a_pair_is_due_once_its_close_has_a_receipt(finished: World) -> None:
    approve_here(finished, "ana", "1.3")
    seal = finished.clone("ana") / "progress/verdict_task_close_1.3.md.sha256"
    seal.rename(seal.with_suffix(".away"))
    assert pr_due(finished, "ana", "1.3.1")[:2] == (1, "")
    seal.with_suffix(".away").rename(seal)
    assert pr_due(finished, "ana", "1.3.1") == (0, "1.3\n", "")
    (finished.clone("ana") / "progress/task_close_1.3.md").write_text(CLOSE + "edited\n")
    assert pr_due(finished, "ana", "1.3.1")[:2] == (1, "")
    git(finished.clone("ana"), "clean", "-qfd")
    still_paired(finished)


def test_the_pr_of_a_task_out_of_the_pair_does_not_wait(world: World) -> None:
    finish(world, "ana", "1.3")
    assert pr_due(world, "ana", "1.3.1") == (0, "1.3\n", "")
    world.holds()


def test_a_pr_that_is_not_due_does_not_ask_origin(joined: World) -> None:
    git(joined.clone("ana"), "remote", "set-url", "origin", str(joined.tmp / "gone.git"))
    assert pr_due(joined, "ana", "1.3.1") == (1, "", "")  # its subtask is not done
    finish(joined, "ana", "1.3")
    rc, out, err = pr_due(joined, "ana", "1.3.1")
    assert (rc, out) == (1, "") and FAIL_LINE.search(err) and "pr 1.3" in err


# ── C8: a third line, and the gates of the whole plan ────────────────────────


def carla(world: World) -> World:
    """A third person, in a clone of her own."""
    git(world.tmp, "clone", "-q", str(world.origin), "carla")
    return world


@pytest.mark.parametrize("tid", ["1.2", "1.4"])
def test_a_kickoff_out_of_the_pair_is_a_third_line(joined: World, tid: str) -> None:
    carla(joined)
    for who in ("carla", "ana"):
        refused(harness(joined, who, "task-ready", tid), tid, "third line", "1.3 ana, 1.5 bea")
    still_paired(joined)


@pytest.mark.parametrize("line", ["1.3", "1.5"])
def test_a_kickoff_of_the_pair_is_not_a_third_line(joined: World, line: str) -> None:
    assert "third line" not in harness(joined, "ana", "task-ready", line)[1]
    still_paired(joined)


@pytest.mark.parametrize("gate", GATES[2:], ids=lambda gate: gate[0])
def test_the_gates_of_the_whole_plan_are_closed(joined: World, gate: tuple[str, ...]) -> None:
    carla(joined)
    for who in ("carla", "bea"):
        refused(harness(joined, who, *gate), "1.3 ana, 1.5 bea", "release")
    still_paired(joined)


def main_of(world: World, who: str, module: Any, *args: str) -> tuple[int, str]:
    world.patch.setattr(module, "ROOT", world.clone(who))
    with world.at(who):
        rc = module.main(list(args))
    return rc, world.capsys.readouterr().out


SEALED = [
    (module, command)
    for module in (_oracle, _contract)
    for command in ("baseline-create", "baseline-seal", "contract-review", "contract-approve")
]


@pytest.mark.parametrize(
    ("module", "command"), SEALED, ids=[f"{m.__name__} {c}" for m, c in SEALED]
)
def test_the_sealed_baselines_do_not_change_during_a_pair(
    joined: World, module: Any, command: str
) -> None:
    def never(_: list[str]) -> int:
        raise AssertionError("it ran")

    joined.patch.setitem(module.COMMANDS, command, never)
    refused(main_of(joined, "bea", module, command), "1.3 ana, 1.5 bea")
    still_paired(joined)


@pytest.mark.parametrize(
    ("module", "command"), SEALED, ids=[f"{m.__name__} {c}" for m, c in SEALED]
)
def test_the_sealed_baselines_are_as_before_without_a_pair(
    world: World, module: Any, command: str
) -> None:
    world.patch.setitem(module.COMMANDS, command, lambda rest: 7)
    assert main_of(world, "bea", module, command, "x") == (7, "")
    world.holds()


def test_the_commands_that_only_read_never_ask_origin(joined: World) -> None:
    git(joined.clone("bea"), "remote", "set-url", "origin", str(joined.tmp / "gone.git"))
    for module in (_oracle, _contract):
        assert main_of(joined, "bea", module, "inventory")[0] == 0


@pytest.mark.parametrize("gate", ["stack", "releases"])
def test_the_shell_asks_before_the_gates_without_a_plan_rule(joined: World, gate: str) -> None:
    with joined.at("bea"):
        assert lock.main(["gate", gate]) == 1
    refused((1, joined.capsys.readouterr().out), gate, "1.3 ana, 1.5 bea")
    text = (TOOLKIT / "lib/review_with_codex.sh").read_text()
    assert re.search(
        rf'^ +{gate}\) +python3 "\$HARNESS_DIR/_parallel_lock.py" gate {gate} ', text, re.M
    )
    still_paired(joined)


def test_the_command_line_of_the_lock(world: World) -> None:
    with world.at("bea"):
        assert lock.main(["gate", "stack"]) == 0
        assert lock.main([]) == lock.main(["gate"]) == lock.main(["gate", "x", "y"]) == 2
    world.holds()


# ── C8 and D5: issues ────────────────────────────────────────────────────────


def start(world: World, who: str, n: int = 14) -> tuple[int, str]:
    """`make issue-start`, whose fake `gh` accepts the edits of the issue."""
    with world.at(who):
        rc = _issue.main(["start", str(n)])
    out = world.capsys.readouterr()
    return rc, out.out + out.err


def queue(world: World, priority: str) -> None:
    world.gh(issue={"labels": [{"name": "bug"}, {"name": f"priority:{priority}"}]})
    real = _issue.gh

    def gh(*args: str) -> str:
        return "" if args[:2] in (("issue", "edit"), ("label", "create")) else real(*args)

    world.patch.setattr(_issue, "gh", gh)
    world.patch.setattr(_issue, "_ensure_labels", lambda *names: None)


def committed(world: World, who: str) -> None:
    """Nothing is in progress in the clone: it is between two subtasks."""
    finish(world, who, "1.3" if who == "ana" else "1.5")


@pytest.mark.parametrize("priority", ["next", "backlog", "now"])
def test_an_issue_from_another_clone_is_a_third_line(joined: World, priority: str) -> None:
    carla(joined)
    queue(joined, priority)
    refused(start(joined, "carla"), "ISS-14", "1.3 ana, 1.5 bea")
    assert not (joined.clone("carla") / ".git/harness-claim-ISS-14").exists()
    assert git(joined.clone("carla"), "branch", "--show-current") == "main"
    still_paired(joined)


@pytest.mark.parametrize("priority", ["next", "backlog"])
def test_only_a_now_issue_starts_from_a_task_of_the_pair(joined: World, priority: str) -> None:
    committed(joined, "ana")
    queue(joined, priority)
    refused(start(joined, "ana"), "ISS-14", "1.3 ana, 1.5 bea")
    still_paired(joined)


def test_a_now_issue_pauses_a_task_of_the_pair(joined: World) -> None:
    committed(joined, "ana")
    queue(joined, "now")
    rc, out = start(joined, "ana")
    assert rc == 0, out
    ana = joined.clone("ana")
    assert git(ana, "branch", "--show-current") == "fix/ISS-14-fix-thing"
    header = next((ana / "docs/plan/issues").glob("ISS-14-*.md"))
    assert f"- interrupts: {A_BRANCH}" in header.read_text()
    refs = git(joined.origin, "for-each-ref", "--format=%(refname)").splitlines()
    assert sorted(refs) == [registry.REF, "refs/heads/main", "refs/tags/claim/ISS-14"]


def test_a_now_issue_needs_the_token_of_the_task_not_only_its_branch(joined: World) -> None:
    carla(joined)
    git(joined.clone("carla"), "switch", "-q", "-c", A_BRANCH)
    git(joined.clone("carla"), "commit", "-q", "--allow-empty", "-m", "x")
    (joined.clone("carla") / "a").write_text("a\n")
    save(joined.clone("carla"), "a")
    queue(joined, "now")
    refused(start(joined, "carla"), "ISS-14", "worktree")
    still_paired(joined)


def test_the_issue_of_the_pair_is_not_a_third_line(world: World) -> None:
    world.ok("ana", "register", "1.3", "ISS-14", "--for", "bea")
    git(world.clone("bea"), "switch", "-q", "--detach", "origin/main")
    git(world.clone("bea"), "branch", "-qD", B_BRANCH)
    queue(world, "next")
    rc, out = start(world, "bea")
    assert rc == 0, out


def test_an_issue_with_no_pair_starts_as_before(world: World) -> None:
    carla(world)
    queue(world, "next")
    rc, out = start(world, "carla")
    assert rc == 0 and "parallel" not in out, out


@pytest.mark.parametrize("crash", [None, "_push_claim"])
def test_an_issue_that_meets_a_new_pair_gives_its_claim_back(
    world: World, crash: str | None
) -> None:
    """Both write first and look afterwards: the pair that appears between the first look
    of the issue and its claim is seen in the second one, also after a crash."""
    carla(world)
    queue(world, "next")

    def rival() -> None:
        with world.patch.context() as patch:
            patch.setattr(_issue, "_push_claim", push)
            world.ok("ana", "register", "1.3", "1.5", "--for", "bea")

    push = _issue._push_claim
    once_before(world, _issue, "_push_claim", rival)
    if crash:
        with world.patch.context() as patch, pytest.raises(Crash):
            crash_after(patch, _issue, crash)
            start(world, "carla")
        world.capsys.readouterr()
    refused(start(world, "carla"), "ISS-14", "1.3 ana, 1.5 bea")
    assert not (world.clone("carla") / ".git/harness-claim-ISS-14").exists()
    assert git(world.clone("carla"), "for-each-ref", "refs/tags") == ""
    world.holds("1.3 ana active", "1.5 bea reserved", ana=("1.3",))


def test_a_look_that_fails_after_the_claim_is_finished_by_the_retry(world: World) -> None:
    carla(world)
    queue(world, "next")
    real, looks = lock.live_pair, []

    def flaky() -> registry.Registry | None:
        looks.append(1)
        if len(looks) == 2:
            raise registry.RegistryError("cannot reach origin", "retry")
        return real()

    world.patch.setattr(lock, "live_pair", flaky)
    refused(start(world, "carla"), "cannot reach origin")
    rc, out = start(world, "carla")
    assert rc == 0, out


@pytest.mark.parametrize("priority", ["next", "backlog"])
def test_an_issue_that_stops_being_now_meanwhile_gives_its_claim_back(
    joined: World, priority: str
) -> None:
    """Also when the task has no commit of its own yet, so that no task looks open."""
    ana = joined.clone("ana")
    git(ana, "reset", "-q", "--hard", "origin/main")
    queue(joined, "now")
    labels = [{"name": "bug"}, {"name": f"priority:{priority}"}]
    once_before(joined, _issue, "_claim_on_github", lambda: joined.gh(issue={"labels": labels}))
    refused(start(joined, "ana"), "ISS-14", "third line")
    assert not (ana / ".git/harness-claim-ISS-14").exists()
    assert git(ana, "branch", "--show-current") == A_BRANCH
    joined.holds(*BOTH, bea=("1.5",))


def test_an_issue_gives_back_only_its_own_claim(world: World) -> None:
    """Somebody releases it and claims the issue again while it is being given back."""
    carla(world)
    queue(world, "next")
    tag = "refs/tags/claim/ISS-14"
    real_run, real_push = _issue._run, _issue._push_claim

    def rival() -> None:
        world.patch.setattr(_issue, "_push_claim", real_push)
        world.ok("ana", "register", "1.3", "1.5", "--for", "bea")

    def run(*args: str) -> Any:
        if args[:2] == ("git", "push") and args[-1] == f":{tag}":
            world.patch.setattr(_issue, "_run", real_run)
            world.drop(tag)
            world.put(tag)
        return real_run(*args)

    once_before(world, _issue, "_push_claim", rival)
    world.patch.setattr(_issue, "_run", run)
    refused(start(world, "carla"), "ISS-14")
    assert tag in world.extra  # the other claim was written, and it is still there
    world.holds("1.3 ana active", "1.5 bea reserved", ana=("1.3",))


def test_a_claim_copied_here_by_another_worktree_is_not_ours(world: World) -> None:
    """It fetches the new claim between the look at the token and the delete."""
    carla(world)
    root, tag = world.clone("carla"), "refs/tags/claim/ISS-14"
    git(root, "tag", "-a", "claim/ISS-14", "-m", "carla host 1", "origin/main")
    git(root, "push", "-q", "origin", tag)
    git(root, "tag", "-d", "claim/ISS-14")
    real = _issue.git

    def reading(*args: str) -> str | None:
        if args[0] == "rev-parse":
            world.patch.setattr(_issue, "git", real)
            world.put(tag)
            git(root, "update-ref", "refs/harness/claim/ISS-14", "origin/main")
        return real(*args)

    world.patch.setattr(_issue, "git", reading)
    with world.at("carla"):
        _issue._delete_own_claim(14, "carla host 1")
    world.holds()
    assert tag in world.extra


@pytest.mark.parametrize("mode", ["lost", "fail"])
def test_a_claim_that_cannot_be_given_back_is_kept_for_the_retry(world: World, mode: str) -> None:
    carla(world)
    queue(world, "next")
    real, push = _issue._abandon, _issue._push_claim

    def rival() -> None:
        world.patch.setattr(_issue, "_push_claim", push)
        world.ok("ana", "register", "1.3", "1.5", "--for", "bea")

    def abandon(*args: Any) -> None:
        world.fault(mode)
        real(*args)

    once_before(world, _issue, "_push_claim", rival)
    with world.patch.context() as patch:
        patch.setattr(_issue, "_abandon", abandon)
        rc, out = start(world, "carla")
    assert rc == 1, out
    world.heal()
    refused(start(world, "carla"), "ISS-14")
    world.holds("1.3 ana active", "1.5 bea reserved", ana=("1.3",))


def issue_specs(world: World, who: str, path: str, priority: str = "now") -> None:
    folder = world.clone(who) / "docs/plan/issues/ISS-14-x"
    folder.mkdir(parents=True, exist_ok=True)
    folder.with_suffix(".md").write_text(
        "# ISS-14 Fix\n- issue: https://github.com/acme/app/issues/14\n- type: fix\n"
        f"- origin: 1.1\n- priority: {priority}\n- goal: g.\n"
    )
    (folder / "ISS-14.1-s.md").write_text(
        "# ISS-14.1 Sub\n- status: pending\n- layer: domain\n- depends: none\n"
        f"- files:\n  - {path}\n- acceptance:\n"
        "  - AC1 | works | tests/acceptance/test_ISS-14.1.py::test_ac1_works\n"
    )
    res = Plan.run_py(_Rooted(world.clone(who)), "sync_plan.py")  # type: ignore[arg-type]
    assert res.returncode == 0, res.stdout + res.stderr
    save(world.clone(who), "specs of ISS-14")


@pytest.mark.parametrize(
    ("path", "clashes"), [("src/app/m131.py", True), ("src/app/other.py", False)]
)
def test_a_now_issue_touches_no_file_of_the_pair(joined: World, path: str, clashes: bool) -> None:
    issue_specs(joined, "ana", path)
    result = harness(joined, "ana", "issue-ready", "ISS-14")
    if clashes:
        refused(result, "ISS-14", "1.3", path)
    else:
        assert "parallel" not in result[1]
    still_paired(joined)


def test_a_now_issue_does_not_reach_a_file_of_the_pair_through_a_link(joined: World) -> None:
    ana = joined.clone("ana")
    (ana / "src").mkdir(exist_ok=True)
    (ana / "alias").symlink_to("src")
    issue_specs(joined, "ana", "alias/app/m131.py")
    refused(harness(joined, "ana", "issue-ready", "ISS-14"), "ISS-14", "1.3", "src/app/m131.py")
    (ana / "src/app/sub").mkdir(parents=True)
    (ana / "pivot").symlink_to("src/app/sub")
    (ana / "other").symlink_to("pivot/..")  # src/app, not the root of the project
    issue_specs(joined, "ana", "other/m131.py")
    refused(harness(joined, "ana", "issue-ready", "ISS-14"), "ISS-14", "1.3", "src/app/m131.py")
    (ana / "loop").symlink_to("loop")
    issue_specs(joined, "ana", "loop/x.py")
    refused(harness(joined, "ana", "issue-ready", "ISS-14"), "symlinks")
    still_paired(joined)


def test_an_issue_that_is_not_now_has_no_gate_during_a_pair(joined: World) -> None:
    issue_specs(joined, "ana", "src/app/other.py", "next")
    refused(harness(joined, "ana", "issue-ready", "ISS-14"), "ISS-14", "third line")
    still_paired(joined)


# ── the claim of a task goes with the task ───────────────────────────────────


def claim(world: World, who: str, tid: str) -> None:
    with world.at(who):
        assert task.main(["claim", tid]) == 0
    world.capsys.readouterr()


def test_abandoning_a_line_takes_its_claim_whoever_made_it(joined: World) -> None:
    claim(joined, "ana", "1.3")
    joined.forget_branch("ana", A_BRANCH)
    joined.ok("bea", "release", "--abandon", "1.3")
    joined.holds("1.3 ana abandoned", "1.5 bea active", bea=("1.5",))


def test_abandoning_does_not_take_the_claim_of_a_line_that_goes_on(world: World) -> None:
    """The pair never got confirmed: 1.3 continues alone, and its claim shows it."""
    claim(world, "ana", "1.3")
    with world.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, registry, "create")
        world.run("ana", "register", "1.3", "1.5", "--for", "bea")
    world.ok("ana", "release", "--abandon", "1.3")
    world.extra.add(CLAIM_3)
    world.holds()


def test_a_refused_abandon_leaves_the_claim(joined: World) -> None:
    claim(joined, "ana", "1.3")
    joined.fails("ana", "release", "--abandon", "1.3")  # its branch is still here
    joined.extra.add(CLAIM_3)
    still_paired(joined)


@pytest.mark.parametrize("step", ["give_up", "claimed"])
def test_abandon_goes_on_after_a_crash_around_the_claim(joined: World, step: str) -> None:
    claim(joined, "ana", "1.3")
    joined.forget_branch("ana", A_BRANCH)
    with joined.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, task, step)
        joined.run("bea", "release", "--abandon", "1.3")
    assert joined.entry("1.3").state == "active"  # the pair still says that it is a line
    joined.ok("bea", "release", "--abandon", "1.3")
    joined.holds("1.3 ana abandoned", "1.5 bea active", bea=("1.5",))


def test_an_abandon_that_died_is_not_about_the_next_attempt(joined: World) -> None:
    """bea dies after deleting the claim, ana finishes it, and carla does 1.3 again."""
    claim(joined, "ana", "1.3")
    joined.forget_branch("ana", A_BRANCH)
    with joined.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, task, "give_up")
        joined.run("bea", "release", "--abandon", "1.3")
    joined.ok("ana", "release", "--abandon", "1.3")
    carla(joined)
    git(joined.clone("carla"), "switch", "-q", "-c", A_BRANCH)
    joined.ok("carla", "join", "1.3")
    claim(joined, "carla", "1.3")
    assert "another attempt" in joined.fails("bea", "release", "--abandon", "1.3")
    joined.extra.add(CLAIM_3)
    joined.holds("1.3 carla active", "1.5 bea active", bea=("1.5",))


def test_abandon_does_not_go_on_with_a_claim_that_cannot_be_deleted(joined: World) -> None:
    claim(joined, "ana", "1.3")
    joined.forget_branch("ana", A_BRANCH)
    joined.fault("fail")
    assert "could not be deleted" in joined.fails("bea", "release", "--abandon", "1.3")
    assert joined.entry("1.3").state == "active"
    joined.fault("lost")
    joined.ok("bea", "release", "--abandon", "1.3")
    joined.holds("1.3 ana abandoned", "1.5 bea active", bea=("1.5",))


def test_a_claim_of_a_newer_attempt_survives_an_old_abandon(joined: World) -> None:
    claim(joined, "ana", "1.3")
    joined.forget_branch("ana", A_BRANCH)

    def rival() -> None:
        joined.drop(CLAIM_3)
        joined.put(CLAIM_3)

    once_before(joined, task, "give_up", rival)
    joined.ok("bea", "release", "--abandon", "1.3")
    joined.holds("1.3 ana abandoned", "1.5 bea active", bea=("1.5",))


def test_a_claim_that_changes_while_the_old_one_is_deleted_survives(joined: World) -> None:
    """The new attempt writes its claim after the last look at the old one."""
    claim(joined, "ana", "1.3")
    joined.forget_branch("ana", A_BRANCH)

    def rival() -> None:
        joined.drop(CLAIM_3)
        joined.put(CLAIM_3)

    real = _issue._run

    def run(*args: str) -> Any:
        if args[:2] in (("git", "push"), ("git", "fetch")) and CLAIM_3 in args[-1]:
            joined.patch.setattr(_issue, "_run", real)
            rival()
        return real(*args)

    joined.patch.setattr(_issue, "_run", run)
    joined.ok("bea", "release", "--abandon", "1.3")
    assert CLAIM_3 in joined.extra  # the rival did run
    joined.holds("1.3 ana abandoned", "1.5 bea active", bea=("1.5",))


def test_the_clone_that_lost_a_claim_makes_another_one(joined: World) -> None:
    """The same token, but not the same tag: an old abandon cannot take the new claim."""
    claim(joined, "ana", "1.3")
    old = git(joined.origin, "rev-parse", CLAIM_3)
    joined.drop(CLAIM_3)  # bea abandoned the attempt
    claim(joined, "ana", "1.3")
    assert git(joined.origin, "rev-parse", CLAIM_3) != old
    with joined.at("bea"):
        task.give_up("1.3", old)
    with joined.at("ana"):
        task.give_up("1.3", old)
        assert task._load("1.3")  # still able to release the new one
    joined.extra.add(CLAIM_3)
    still_paired(joined)


def test_abandon_forgets_the_claim_in_the_clone_that_made_it(joined: World) -> None:
    claim(joined, "ana", "1.3")
    joined.forget_branch("ana", A_BRANCH)
    joined.ok("ana", "release", "--abandon", "1.3")
    assert not (joined.clone("ana") / ".git/harness-claim-task-1.3").exists()
    joined.holds("1.3 ana abandoned", "1.5 bea active", bea=("1.5",))


def test_a_claim_on_a_line_that_nobody_joined_is_not_of_the_pair(registered: World) -> None:
    registered.forget_branch("bea", B_BRANCH)
    registered.put("refs/tags/claim/task-1.5")
    registered.ok("ana", "release", "--abandon", "1.5")
    registered.holds("1.3 ana active", "1.5 bea abandoned", ana=("1.3",))


# ── the real gate, with a fake reviewer ──────────────────────────────────────

CODEX = """#!/usr/bin/env bash
cat > /dev/null
echo run >> "$CODEX_RUNS"
printf '# Close\\n\\n**Verdict:** %s\\n\\n## Traceability\\n\\n' "$CODEX_TOKEN" > "$CODEX_VERDICT"
printf '| Point | Test | Status |\\n|---|---|---|\\n| goal | t | met |\\n' >> "$CODEX_VERDICT"
"""


def gate(
    world: World, who: str, *args: str, token: str = "TASK_CLOSE_APPROVED", kind: str = "task_close"
) -> subprocess.CompletedProcess[str]:
    root = world.clone(who)
    (root / ".git/info/exclude").write_text("/harness\n/.claude\n/progress/\n/Makefile\n")
    if not (root / "harness").exists():
        (root / "harness").symlink_to(TOOLKIT / "lib")
        (root / ".claude").mkdir()
        (root / ".claude/codex").symlink_to(TOOLKIT / "codex")
        (root / "Makefile").write_text("check:\n\t@true\n")
        script = world.tmp / "bin/codex"
        script.write_text(CODEX)
        script.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("HARNESS_")}
    env |= {"CLAUDE_PROJECT_DIR": str(root), "CODEX_TOKEN": token, "PYTHONDONTWRITEBYTECODE": "1"}
    env |= {"CODEX_RUNS": str(world.tmp / "runs"), "FAKE_GH_ME": who}
    env["CODEX_VERDICT"] = f"progress/{kind}_{args[-1]}.md"
    return subprocess.run(
        ["bash", str(root / "harness/review_with_codex.sh"), *args],
        cwd=root,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def reviewed(world: World) -> bool:
    return (world.tmp / "runs").exists()


@pytest.mark.e2e
@pytest.mark.parametrize(
    "args", [("task-close", "1.5"), ("task", "1.4"), ("stack",), ("releases",)]
)
def test_the_gate_refuses_before_the_reviewer(finished: World, args: tuple[str, ...]) -> None:
    res = gate(finished, "bea", *args)
    refused((res.returncode, res.stdout), "1.3")
    assert not reviewed(finished)
    still_paired(finished)


@pytest.mark.e2e
def test_the_gate_closes_the_lower_task_and_gives_its_claim_back(finished: World) -> None:
    claim(finished, "ana", "1.3")
    res = gate(finished, "ana", "task-close", "1.3")
    assert res.returncode == 0, res.stdout + res.stderr
    assert reviewed(finished)
    assert pr_due(finished, "ana", "1.3.1") == (0, "1.3\n", "")  # with its receipt
    still_paired(finished)


@pytest.mark.e2e
def test_a_rejected_close_keeps_the_claim(finished: World) -> None:
    claim(finished, "ana", "1.3")
    res = gate(finished, "ana", "task-close", "1.3", token="CHANGES_REQUESTED")
    assert res.returncode == 0, res.stdout + res.stderr
    finished.extra.add(CLAIM_3)
    still_paired(finished)


@pytest.mark.e2e
def test_a_claim_that_cannot_be_given_back_only_warns(finished: World) -> None:
    claim(finished, "ana", "1.3")
    finished.fault("fail")
    res = gate(finished, "ana", "task-close", "1.3")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "_parallel_task.py release 1.3" in res.stderr
    finished.heal()
    with finished.at("ana"):
        assert task.main(["release", "1.3"]) == 0
    finished.capsys.readouterr()
    still_paired(finished)
