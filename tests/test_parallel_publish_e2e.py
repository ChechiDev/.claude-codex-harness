"""The gates publish a line of the pair (step 8c): `review_with_codex.sh pr` and the
task-close gate, for real, from the two clones of test_parallel_pair, with a fake Codex and a
fake `gh` that keeps the PRs. Every test looks at origin (registry and branches), at the PRs
and at the clones."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import _parallel_ledger as ledger
import pytest
from conftest import TOOLKIT
from test_parallel_pair import (
    A_BRANCH,
    B_BRANCH,
    ISOLATED,
    World,
    git,
    joined,
    registered,
    save,
    template,
    world,
)
from test_parallel_publish import WHO, approve, head, trio

__all__ = ["joined", "registered", "template", "world"]  # fixtures of the module of the pair

pytestmark = pytest.mark.e2e  # real make check

GH = """#!/usr/bin/env python3
import json, os, subprocess, sys

path = os.environ["FAKE_GH_STATE"]
state = json.loads(open(path).read())
args = sys.argv[1:]
pulls = state.setdefault("pulls", [])

def value(flag):
    return args[args.index(flag) + 1]

if state.get("fail"):
    sys.exit("gh: network down")
if args[1] in state.get("blind", []):  # GitHub does not show it there yet
    pulls = []
if args[:2] == ["pr", "list"]:
    if "--head" in args:
        pulls = [p for p in pulls if p["headRefName"] == value("--head")]
    if value("--state") == "open":
        pulls = [p for p in pulls if p["state"] == "OPEN"]
    print(json.dumps([{f: p[f] for f in value("--json").split(",")} for p in pulls]))
elif args[:2] == ["pr", "view"]:
    mine = [p for p in pulls if args[2] in (p["headRefName"], str(p["number"]))]
    if not mine:
        sys.exit("no pull requests found")
    last, jq = mine[-1], value("--jq") if "--jq" in args else ""
    if not jq:
        shown = last | {"url": f"https://github.com/o/r/pull/{last['number']}"}
        print(json.dumps({f: shown[f] for f in value("--json").split(",")}))
    elif jq == ".state":
        print(last["state"])
    elif last["state"] == "OPEN":  # select(.state == "OPEN") | .number
        print(last["number"])
elif args[:2] == ["pr", "create"]:
    if state.get("create") == "fail":
        sys.exit("gh: 502")
    ref = "refs/heads/" + value("--head")
    oid = subprocess.run(["git", "--git-dir", state["origin"], "rev-parse", ref],
                         capture_output=True, text=True, check=True).stdout.strip()
    pulls.append({"headRefName": value("--head"), "headRefOid": oid, "state": "OPEN",
                  "isCrossRepository": False, "number": len(pulls) + 1})
    open(path, "w").write(json.dumps(state))
    if state.get("create") == "lost":
        sys.exit("gh: timeout")
    print("https://github.com/acme/app/pull/%d" % len(pulls))
elif args[:2] == ["api", "user"]:
    print(os.environ["FAKE_GH_ME"])
else:
    sys.exit("fake gh: unsupported " + " ".join(args))
"""

CODEX = r"""#!/usr/bin/env bash
cat >/dev/null
{
  printf '# Task close\n\n**Verdict:** %s\n\n## Traceability\n\n' "$FAKE_VERDICT"
  printf '| Point | Test | Status |\n|---|---|---|\n| goal | t.py::test_x | %s |\n' "$FAKE_STATUS"
} > "progress/task_close_$FAKE_TASK.md"
"""


@pytest.fixture
def gates(joined: World) -> World:
    """The pair, with what the gates need: a green check in main and the fakes on PATH."""
    joined.merge("Makefile", "check:\n\t@echo ok\n")
    joined.merge(".gitignore", ".claude/\nharness\n")
    for who in ("ana", "bea"):
        clone = joined.clone(who)
        git(clone, "pull", "-q", "--no-edit", "--no-rebase", "origin", "main")
        (clone / ".claude").mkdir()
        (clone / ".claude/codex").symlink_to(TOOLKIT / "codex")
        (clone / "harness").symlink_to(TOOLKIT / "lib")
    for name, text in (("gh", GH), ("codex", CODEX)):
        (joined.tmp / "bin" / name).write_text(text)
        (joined.tmp / "bin" / name).chmod(0o755)
    joined.gh(origin=str(joined.origin))
    return joined


def gate(world: World, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    """One gate, as the person of that line runs it."""
    who = WHO[args[1]][0]
    with world.at(who):
        full = {**os.environ, "CLAUDE_PROJECT_DIR": str(world.clone(who)), **env}
        full |= {"FAKE_TASK": args[1]}
        return subprocess.run(
            ["bash", str(TOOLKIT / "lib/review_with_codex.sh"), *args],
            cwd=world.clone(who),
            env=full,
            text=True,
            capture_output=True,
            check=False,
        )


def step(world: World, *args: str) -> subprocess.CompletedProcess[str]:
    """_parallel_publish.py, as ana runs it."""
    with world.at("ana"):
        return subprocess.run(
            ["python3", str(TOOLKIT / "lib/_parallel_publish.py"), *args],
            cwd=world.clone("ana"),
            text=True,
            capture_output=True,
            check=False,
        )


def close(world: World, tid: str) -> subprocess.CompletedProcess[str]:
    return gate(world, "task-close", tid, FAKE_VERDICT="TASK_CLOSE_APPROVED", FAKE_STATUS="met")


def finish(world: World, tid: str) -> None:
    """The last subtask of <tid> is done, committed as the harness close does."""
    clone = world.clone(WHO[tid][0])
    for path in [*clone.glob(f"docs/plan/**/{tid}.*.md")]:
        path.write_text(path.read_text().replace("status: in_progress", "status: done"))
    subprocess.run(["python3", str(TOOLKIT / "lib/sync_plan.py")], cwd=clone, check=True)
    save(clone, f"feat(domain): it works [{tid}.1]")


def update(clone: Path) -> None:
    """Merge origin/main; the ledger is the union (step 10 does it for the person)."""
    git(clone, "fetch", "-q", "--no-tags", "origin")
    sides = [git(clone, "show", f"{ref}:{ledger.PATH}") for ref in ("HEAD", "origin/main")]
    subprocess.run(["git", "merge", "-q", "origin/main"], cwd=clone, capture_output=True)
    (clone / ledger.PATH).write_text(ledger.union(*sides))
    save(clone, "merge origin/main")


def pulls(world: World) -> list[tuple[str, str, str]]:
    data = json.loads((world.tmp / "gh.json").read_text())
    return [(p["headRefName"], p["headRefOid"], p["state"]) for p in data.get("pulls", [])]


def reserved(world: World) -> tuple[str, str, str] | None:
    found = world.registered()
    assert found
    if found.pr is None:
        return None
    if found.pr.state == "open":  # the very PR it is
        assert found.pr.number == len(pulls(world))
    return found.pr.id, found.pr.head, found.pr.state


def pushed(world: World, branch: str) -> str:
    return git(world.origin, "for-each-ref", f"refs/heads/{branch}", "--format=%(objectname)")


def only_branch_pushes_fail(world: World, mode: str) -> None:
    """The registry gets its pushes; the branch does not (`lost`: it does, unanswered)."""
    path = world.tmp / "bin/git"
    real = str(path) + ".real"
    if not Path(real).exists():
        path.rename(real)
    then = f'"{real}" "$@"; ' if mode == "lost" else ""
    path.write_text(
        f'#!/bin/sh\ncase "$*" in\n  "push "*:refs/heads/*) {then}exit 128 ;;\nesac\n'
        f'exec "{real}" "$@"\n'
    )
    path.chmod(0o755)


def whole(world: World, tid: str) -> None:
    """Published to the end: PR, branch and registry say the same commit, and it has the
    close as its last commit. No I8 warning on it."""
    who, branch = WHO[tid]
    commit = head(world, tid)
    assert pushed(world, branch) == commit
    assert pulls(world)[-1] == (branch, commit, "OPEN")
    assert reserved(world) == (tid, commit, "open")
    clone = world.clone(who)
    assert git(clone, "status", "--porcelain") == ""
    assert git(clone, "diff", "--name-only", "HEAD^", "HEAD").splitlines() == trio(tid)
    res = subprocess.run(
        ["python3", str(TOOLKIT / "lib/_guard.py"), "integrity"],
        cwd=clone,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(clone)},
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0 and "Traceback" not in res.stderr, res.stdout + res.stderr
    strays = [ln for ln in res.stdout.splitlines() if "not made by the harness close" in ln]
    assert not [ln for ln in strays if "close task" in ln], res.stdout


# ── the task-close gate ──────────────────────────────────────────────────────


def test_the_approved_close_commits_the_trio_and_opens_the_pr(gates: World) -> None:
    finish(gates, "1.3")
    before = head(gates, "1.3")
    res = close(gates, "1.3")
    assert res.returncode == 0, res.stdout + res.stderr
    assert git(gates.clone("ana"), "rev-parse", "HEAD^") == before
    whole(gates, "1.3")
    again = gate(gates, "pr", "1.3")
    assert again.returncode == 0, again.stdout + again.stderr
    assert len(pulls(gates)) == 1
    whole(gates, "1.3")


def test_without_auto_pr_the_close_is_only_committed(gates: World) -> None:
    gates.merge("harness.toml", ISOLATED + "\n[pr]\nauto = false\n")
    git(gates.clone("ana"), "pull", "-q", "--no-edit", "--no-rebase", "origin", "main")
    finish(gates, "1.3")
    res = close(gates, "1.3")
    assert res.returncode == 0, res.stdout + res.stderr
    ana = gates.clone("ana")
    assert git(ana, "diff", "--name-only", "HEAD^", "HEAD").splitlines() == trio("1.3")
    assert (pulls(gates), reserved(gates), pushed(gates, A_BRANCH)) == ([], None, "")
    assert gate(gates, "pr", "1.3").returncode == 0  # the person asks for it
    whole(gates, "1.3")


def test_a_rejected_close_publishes_nothing(gates: World) -> None:
    finish(gates, "1.3")
    before = head(gates, "1.3")
    res = gate(gates, "task-close", "1.3", FAKE_VERDICT="CHANGES_REQUESTED", FAKE_STATUS="gap")
    assert res.returncode == 0, res.stdout + res.stderr
    assert head(gates, "1.3") == before
    assert (pulls(gates), reserved(gates), pushed(gates, A_BRANCH)) == ([], None, "")


# ── pr ───────────────────────────────────────────────────────────────────────


def test_pr_before_the_close_of_the_task_is_refused(gates: World) -> None:
    res = gate(gates, "pr", "1.3")
    assert res.returncode == 1
    assert "[FAIL]  parallel: task 1.3 is not TASK_CLOSE_APPROVED" in res.stderr, res.stderr
    assert (pulls(gates), reserved(gates), pushed(gates, A_BRANCH)) == ([], None, "")


def test_pr_commits_a_close_that_a_crash_left_behind(gates: World) -> None:
    approve(gates, "1.3")
    res = gate(gates, "pr", "1.3")
    assert res.returncode == 0, res.stdout + res.stderr
    whole(gates, "1.3")


def test_the_higher_task_waits_for_the_merge_of_the_lower_one(gates: World) -> None:
    approve(gates, "1.5")
    res = gate(gates, "pr", "1.5")
    assert res.returncode == 1
    assert "1.3" in res.stderr and "origin/main" in res.stderr, res.stderr
    assert (pulls(gates), reserved(gates), pushed(gates, B_BRANCH)) == ([], None, "")


def test_from_the_first_pr_to_the_second(gates: World) -> None:
    approve(gates, "1.3")
    assert gate(gates, "pr", "1.3").returncode == 0
    mate = gates.tmp / "mate"
    git(mate, "fetch", "-q", "origin")
    git(mate, "merge", "-q", "--no-ff", "--no-edit", f"origin/{A_BRANCH}")
    git(mate, "push", "-q", "origin", "HEAD:main")
    data = json.loads((gates.tmp / "gh.json").read_text())
    data["pulls"][0]["state"] = "MERGED"
    gates.gh(pulls=data["pulls"])
    approve(gates, "1.5")
    res = gate(gates, "pr", "1.5")
    assert res.returncode == 1 and "origin/main" in res.stderr, res.stderr
    assert reserved(gates) == ("1.3", head(gates, "1.3"), "open")
    update(gates.clone("bea"))
    res = gate(gates, "pr", "1.5")
    assert res.returncode == 0, res.stdout + res.stderr
    assert pushed(gates, B_BRANCH) == head(gates, "1.5")
    assert reserved(gates) == ("1.5", head(gates, "1.5"), "open")
    assert [state for _, _, state in pulls(gates)] == ["MERGED", "OPEN"]


# ── faults ───────────────────────────────────────────────────────────────────


def test_gh_that_fails_after_creating_the_pr(gates: World) -> None:
    gates.gh(create="lost")
    approve(gates, "1.3")
    res = gate(gates, "pr", "1.3")
    assert res.returncode == 0, res.stdout + res.stderr
    whole(gates, "1.3")


def test_a_lost_creation_that_the_list_does_not_show_yet_is_recorded(gates: World) -> None:
    gates.gh(create="lost", blind=["list"])
    approve(gates, "1.3")
    res = gate(gates, "pr", "1.3")
    assert res.returncode == 0, res.stdout + res.stderr
    whole(gates, "1.3")


def test_a_lost_creation_that_only_the_list_shows_is_recorded(gates: World) -> None:
    gates.gh(create="lost", blind=["view"])
    approve(gates, "1.3")
    res = gate(gates, "pr", "1.3")
    assert "PR opened" in res.stdout, res.stdout + res.stderr
    whole(gates, "1.3")


def test_a_lost_creation_whose_number_does_not_load_is_recorded_from_the_list(
    gates: World,
) -> None:
    gates.gh(create="lost")
    fails = """if args[:2] == ["pr", "view"] and args[2].isdigit():
    sys.exit("HTTP 502")
"""
    (gates.tmp / "bin/gh").write_text(
        GH.replace('if state.get("fail")', fails + 'if state.get("fail")')
    )
    approve(gates, "1.3")
    res = gate(gates, "pr", "1.3")
    assert "does not say it yet" not in res.stderr, res.stderr
    whole(gates, "1.3")


def test_gh_that_creates_nothing_keeps_it_pending_until_the_retry(gates: World) -> None:
    gates.gh(create="fail")
    approve(gates, "1.3")
    res = gate(gates, "pr", "1.3")
    assert "retry with" in res.stderr
    assert reserved(gates) == ("1.3", head(gates, "1.3"), "pending")
    assert (pulls(gates), pushed(gates, A_BRANCH)) == ([], head(gates, "1.3"))
    gates.gh(create="")
    assert gate(gates, "pr", "1.3").returncode == 0
    whole(gates, "1.3")


@pytest.mark.parametrize("mode", ["fail", "lost"])
def test_a_branch_push_that_fails_frees_the_pr(gates: World, mode: str) -> None:
    approve(gates, "1.3")
    only_branch_pushes_fail(gates, mode)
    res = gate(gates, "pr", "1.3")
    assert "could not push" in res.stderr, res.stderr
    assert (pulls(gates), reserved(gates)) == ([], None)
    assert pushed(gates, A_BRANCH) == (head(gates, "1.3") if mode == "lost" else "")
    (gates.tmp / "bin/git").unlink()
    (gates.tmp / "bin/git.real").rename(gates.tmp / "bin/git")
    assert gate(gates, "pr", "1.3").returncode == 0
    whole(gates, "1.3")


def test_a_retry_with_the_pr_open_only_says_so(gates: World) -> None:
    approve(gates, "1.3")
    assert gate(gates, "pr", "1.3").returncode == 0
    res = gate(gates, "pr", "1.3")
    assert res.returncode == 0 and "PR already open" in res.stdout, res.stdout + res.stderr
    assert "WARN" not in res.stderr.replace("[WARN]  run_check", ""), res.stderr
    assert len(pulls(gates)) == 1
    whole(gates, "1.3")


@pytest.mark.parametrize("asks", ["", " and '--jq' in args and '.state' in args"])
def test_a_retry_that_cannot_look_at_the_branch_asks_for_the_pr(gates: World, asks: str) -> None:
    """Not at all, or only not at its state in the end."""
    approve(gates, "1.3")
    assert gate(gates, "pr", "1.3").returncode == 0
    fails = f"""if args[:2] == ["pr", "view"] and not args[2].isdigit(){asks}:
    sys.exit("HTTP 502")
"""
    (gates.tmp / "bin/gh").write_text(
        GH.replace('if state.get("fail")', fails + 'if state.get("fail")')
    )
    res = gate(gates, "pr", "1.3")
    assert "PR already open" in res.stdout, res.stdout + res.stderr
    assert "closed meanwhile" not in res.stderr
    folder = gates.clone("ana") / ".git/harness-gate-runs"
    runs = "".join(path.read_text() for path in folder.rglob("*") if path.is_file())
    assert "PR open" in runs and "is not open" not in runs, runs
    assert len(pulls(gates)) == 1
    whole(gates, "1.3")


def test_a_pr_closed_during_a_retry_is_not_replaced_by_another(gates: World) -> None:
    """Closed between `ready` and the look at it, it is free for the other line: this
    attempt had it reserved as open, so it creates none."""
    approve(gates, "1.3")
    assert gate(gates, "pr", "1.3").returncode == 0
    closes = """if args[:2] == ["pr", "view"] and not args[2].isdigit():  # not that of `ready`
    pulls[-1]["state"] = "CLOSED"
    open(path, "w").write(json.dumps(state))
"""
    (gates.tmp / "bin/gh").write_text(
        GH.replace('if state.get("fail")', closes + 'if state.get("fail")')
    )
    res = gate(gates, "pr", "1.3")
    assert "closed meanwhile" in res.stderr, res.stderr
    assert reserved(gates) == ("1.3", head(gates, "1.3"), "open")  # as `ready` left it
    assert [state for _, _, state in pulls(gates)] == ["CLOSED"]
    (gates.tmp / "bin/gh").write_text(GH)
    assert gate(gates, "pr", "1.3").returncode == 0
    assert [state for _, _, state in pulls(gates)] == ["CLOSED", "OPEN"]
    whole(gates, "1.3")


def test_a_second_attempt_waits_while_the_first_one_creates_the_pr(gates: World) -> None:
    """While gh is creating the PR another `pr` of the line starts, and a `drop`: neither
    may free the reservation."""
    approve(gates, "1.3")
    seen = gates.tmp / "seen"
    script = TOOLKIT / "lib"
    slow = f"""if args[:2] == ["pr", "create"] and not os.path.exists("{seen}"):
    open("{seen}", "w").close()
    runs = [["bash", "{script}/review_with_codex.sh", "pr", "1.3"],
            ["python3", "{script}/_parallel_publish.py", "drop", "1.3"]]
    out = [subprocess.run(run, capture_output=True, text=True, close_fds=True) for run in runs]
    open("{seen}", "w").write("".join(f"{{r.returncode}} {{r.stderr}}" for r in out))
"""
    (gates.tmp / "bin/gh").write_text(
        GH.replace('if state.get("fail")', slow + 'if state.get("fail")')
    )
    res = gate(gates, "pr", "1.3")
    assert res.returncode == 0, res.stdout + res.stderr
    assert seen.read_text().count("is running") == 2, seen.read_text()
    assert len(pulls(gates)) == 1
    whole(gates, "1.3")


def test_an_attempt_that_cannot_hold_its_lock_publishes_nothing(gates: World) -> None:
    """git fails only when the gate (not python) asks where the token of the line is."""
    approve(gates, "1.3")
    path = gates.tmp / "bin/git"
    real = str(path) + ".real"
    path.rename(real)
    path.write_text(
        f'#!/bin/sh\nif [ "$*" = "rev-parse --git-path harness-parallel-1.3" ] &&\n'
        f'    grep -q bash "/proc/$PPID/comm"; then exit 128; fi\nexec "{real}" "$@"\n'
    )
    path.chmod(0o755)
    res = gate(gates, "pr", "1.3")
    assert res.returncode == 1 and "lock" in res.stderr, res.stderr
    assert (pulls(gates), reserved(gates), pushed(gates, A_BRANCH)) == ([], None, "")


def test_a_lost_creation_that_github_does_not_show_is_never_dropped_alone(gates: World) -> None:
    """The PR exists, nobody can see it, and the retry cannot even push."""
    gates.gh(create="lost", blind=["list", "view"])
    approve(gates, "1.3")
    gate(gates, "pr", "1.3")
    res = step(gates, "drop", "1.3")
    assert res.returncode == 1 and "drop 1.3 none" in res.stderr, res.stderr
    only_branch_pushes_fail(gates, "fail")
    res = gate(gates, "pr", "1.3")
    assert "could not push" in res.stderr and "stays reserved" in res.stderr, res.stderr
    assert reserved(gates) == ("1.3", head(gates, "1.3"), "pending")
    (gates.tmp / "bin/git").unlink()
    (gates.tmp / "bin/git.real").rename(gates.tmp / "bin/git")
    gates.gh(create="", blind=[])
    assert gate(gates, "pr", "1.3").returncode == 0
    assert len(pulls(gates)) == 1
    whole(gates, "1.3")


def test_a_switch_of_branch_during_the_check_publishes_nothing(gates: World) -> None:
    """`pr 1.4` (outside the pair) starts on the branch of 1.3 and somebody leaves it."""
    approve(gates, "1.3")
    ana = gates.clone("ana")
    assert step(gates, "publish", "1.3").returncode == 0
    git(ana, "branch", "elsewhere")
    (gates.tmp / "bin/make").write_text("#!/bin/sh\ngit switch -q elsewhere\necho ok\n")
    (gates.tmp / "bin/make").chmod(0o755)
    with gates.at("ana"):
        res = subprocess.run(
            ["bash", str(TOOLKIT / "lib/review_with_codex.sh"), "pr", "1.4"],
            cwd=ana,
            env={**os.environ, "CLAUDE_PROJECT_DIR": str(ana)},
            text=True,
            capture_output=True,
            check=False,
        )
    assert git(ana, "branch", "--show-current") == "elsewhere", res.stdout + res.stderr
    assert (pulls(gates), pushed(gates, A_BRANCH)) == ([], ""), res.stderr
    assert f"not {A_BRANCH}" in res.stderr, res.stderr


def test_an_old_closed_pr_of_the_branch_does_not_stand_for_the_new_one(gates: World) -> None:
    old: dict[str, Any] = {"headRefName": A_BRANCH, "headRefOid": "0" * 40, "state": "CLOSED"}
    gates.gh(pulls=[old | {"isCrossRepository": False, "number": 1}])
    approve(gates, "1.3")
    assert gate(gates, "pr", "1.3").returncode == 0
    assert [state for _, _, state in pulls(gates)] == ["CLOSED", "OPEN"]
    whole(gates, "1.3")


def test_what_is_pushed_is_the_reserved_commit_even_if_the_branch_moves(gates: World) -> None:
    """A commit that lands between the reservation and the push is not published."""
    approve(gates, "1.3")
    path = gates.tmp / "bin/git"
    real = str(path) + ".real"
    path.rename(real)
    marker = gates.tmp / "moved"
    path.write_text(
        f'#!/bin/sh\ncase "$*" in\n  "push "*:refs/heads/*)\n'
        f'    "{real}" commit -q --allow-empty -m late; touch "{marker}" ;;\nesac\n'
        f'exec "{real}" "$@"\n'
    )
    path.chmod(0o755)
    gate(gates, "pr", "1.3")
    assert marker.exists()
    first = git(gates.clone("ana"), "rev-parse", "HEAD^")
    assert pushed(gates, A_BRANCH) == first
    assert reserved(gates) == ("1.3", first, "open")
