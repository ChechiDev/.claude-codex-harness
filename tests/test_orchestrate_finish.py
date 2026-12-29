"""After the user's OK: task-close, PR, green CI, merge and cleaning, each step once."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import _guard
import _orchestrate_clean as cleaning
import _orchestrate_finish as finishing
import _orchestrate_github as github
import _parallel_publish as publish
import _resume
import pytest
from _orchestrate_base import Halt, base_branch, base_ref
from _orchestrate_herdr import State
from _orchestrate_store import Entry, Kind, alone
from _parallel import Refused
from orchestrate_world import BRANCH, TID, Lab, git, lab, lab_template

__all__ = ["lab", "lab_template"]

FAKE_GH = """#!{python}
import json, subprocess, sys
from pathlib import Path
path = Path({state!r})
state = json.loads(path.read_text())
args = sys.argv[1:]
state["calls"].append(args)
def sha(ref):
    out = subprocess.run(["git", "--git-dir", state["origin"], "rev-parse", "-q", "--verify", ref],
                         capture_output=True, text=True)
    return out.stdout.strip()
def save():
    path.write_text(json.dumps(state))
if args[:2] == ["pr", "view"]:
    odd = state["answers"].pop(0) if state["answers"] else {{}}
    if "error" in odd:
        save(); sys.exit(odd["error"])
    if not state["pr"]:
        save(); sys.exit("no pull requests found for branch")
    if len(state["rollups"]) > 1:
        state["rollup"] = state["rollups"].pop(0)
    else:
        state["rollup"] = state["rollups"][0]
    head = state["merged_head"] or sha("refs/heads/" + state["branch"])
    print(json.dumps({{"number": 7, "state": state["pr"], "headRefOid": head,
        "baseRefName": "main", "url": "https://x/pull/7", "isCrossRepository": False,
        "isDraft": False, "mergeStateStatus": state["merge_state"],
        "statusCheckRollup": state["rollup"], **odd}}))
elif args[:2] == ["pr", "merge"]:
    head = args[args.index("--match-head-commit") + 1]
    if head != sha("refs/heads/" + state["branch"]) or state["refuse_merge"]:
        save(); sys.exit("merge refused")
    subprocess.run(["git", "--git-dir", state["origin"], "update-ref", "refs/heads/main", head],
                   check=True)
    state["pr"], state["merged_head"] = "MERGED", head
elif args[:2] == ["run", "rerun"]:
    pass
else:
    save(); sys.exit("unsupported " + " ".join(args))
save()
"""
GREEN = [{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS", "name": "ci"}]
PENDING = [{"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": "", "name": "ci"}]
URL = "https://github.com/a/b/actions/runs/55/job/9"
RED = [
    {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE", "name": "ci",
     "detailsUrl": URL}
]  # fmt: skip


class Hub:
    """The state of the fake GitHub."""

    def __init__(self, path: Path, origin: Path) -> None:
        self.path = path
        self.save(calls=[], pr="", branch=BRANCH, merged_head="", rollups=[GREEN],
                  merge_state="CLEAN", answers=[], origin=str(origin),
                  refuse_merge=False)  # fmt: skip

    def load(self) -> dict[str, Any]:
        found: dict[str, Any] = json.loads(self.path.read_text())
        return found

    def save(self, **changes: object) -> None:
        old = self.load() if self.path.exists() else {}
        self.path.write_text(json.dumps({**old, **changes}))

    def calls(self, *start: str) -> list[list[str]]:
        return [call for call in self.load()["calls"] if call[: len(start)] == list(start)]


@pytest.fixture
def hub(lab: Lab, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Hub:
    program = tmp_path / "gh"
    path = tmp_path / "hub.json"
    program.write_text(FAKE_GH.format(python=sys.executable, state=str(path)))
    program.chmod(0o755)
    monkeypatch.setattr(github, "_program", lambda: str(program))
    return Hub(path, tmp_path / "origin.git")


@pytest.fixture
def gates(lab: Lab, hub: Hub, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The gates of the harness: they leave what the real ones do, and say what ran."""
    ran: list[tuple[str, str]] = []

    def run(args: tuple[str, str], log: Path) -> int:
        ran.append(args)
        if args[0] == "task-close":
            lab.judge()
        else:
            assert git(lab.root, "status", "--porcelain") == ""
            git(lab.root, "push", "-q", "-u", "origin", BRANCH)
            hub.save(pr="OPEN")
        return 0

    monkeypatch.setattr(finishing, "run_gate", run)
    return ran


@pytest.fixture
def ready(lab: Lab, gates: list[tuple[str, str]]) -> Lab:
    """Every subtask closed, and the user's OK."""
    lab.finish_subtasks()
    lab.journal.add(Entry(Kind.APPROVED, TID, sha=lab.head()))
    return lab


def _finish(lab: Lab) -> str:
    return finishing.finish(TID, lab.journal, lab.panes, lab.clock)


def test_the_whole_way(ready: Lab, hub: Hub, gates: list[tuple[str, str]]) -> None:
    ready.panes.states["w1:p1"] = State.IDLE
    ready.journal.add(Entry(Kind.LAUNCHED, "1.2.2", "subtask", pane="w1:p1"))
    said = _finish(ready)
    assert gates == [("task-close", TID), ("pr", TID)]
    merged = hub.load()["merged_head"]
    assert git(ready.root, "log", "-1", "--format=%s", merged) == (
        f"chore(parallel): close task {TID} [{TID}]"
    )
    assert hub.calls("pr", "merge")[0][2:] == ["7", "--merge", "--match-head-commit", merged]
    assert git(ready.root, "branch", "--show-current") == "main"
    assert git(ready.root, "rev-parse", "HEAD") == merged
    assert git(ready.root, "branch", "--list", BRANCH) == ""
    assert git(ready.root, "ls-remote", "--heads", "origin", BRANCH) == ""
    assert ready.panes.asked("close") == [("close", "w1:p1")]
    assert "merged" in said


def test_run_again_it_merges_nothing_twice(ready: Lab, hub: Hub, gates: list[Any]) -> None:
    _finish(ready)
    assert "merged" in _finish(ready)
    assert len(hub.calls("pr", "merge")) == 1
    assert len(gates) == 2


def test_without_the_ok_nothing_runs(lab: Lab, gates: list[Any]) -> None:
    lab.finish_subtasks()
    with pytest.raises(Halt, match="OK"):
        _finish(lab)
    assert gates == []


def test_a_change_after_the_ok_is_not_merged(ready: Lab, hub: Hub, gates: list[Any]) -> None:
    (ready.root / "late.py").write_text("x = 1\n")
    ready.save("late")
    with pytest.raises(Halt, match="OK"):
        _finish(ready)
    assert gates == [] and hub.calls("pr", "merge") == []


def test_gaps_go_back_to_the_plan(ready: Lab, hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(args: tuple[str, str], log: Path) -> int:
        ready.judge("CHANGES_REQUESTED")
        return 0

    monkeypatch.setattr(finishing, "run_gate", run)
    with pytest.raises(Halt, match="gaps"):
        _finish(ready)
    gaps = ready.journal.last(Kind.GAPS)
    assert gaps is not None and gaps.sha == ready.head()
    assert hub.calls("pr") == []


def test_a_gate_that_dies_stops_with_its_words(ready: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(args: tuple[str, str], log: Path) -> int:
        log.write_text("[FAIL] the reviewer exited 1\n")
        return 1

    monkeypatch.setattr(finishing, "run_gate", run)
    with pytest.raises(Halt, match="the reviewer exited 1"):
        _finish(ready)


def test_the_quota_of_codex_is_waited_for(ready: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    normal, tries = finishing.run_gate, [1]

    def run(args: tuple[str, str], log: Path) -> int:
        if tries:
            tries.pop()
            log.write_text("You've hit your usage limit, or try again at 1:00 PM.\n")
            return 1
        return normal(args, log)

    monkeypatch.setattr(finishing, "run_gate", run)
    assert "merged" in _finish(ready)
    assert sum(ready.clock.slept) >= 3600


def test_ci_is_waited_for_until_it_is_green_twice(ready: Lab, hub: Hub) -> None:
    hub.save(rollups=[PENDING, PENDING, GREEN, PENDING, GREEN, GREEN])
    _finish(ready)
    assert len(ready.clock.slept) >= 5
    assert len(hub.calls("pr", "merge")) == 1


def test_a_red_ci_runs_again_once_and_is_told(ready: Lab, hub: Hub) -> None:
    hub.save(rollups=[GREEN[:0], RED, PENDING, GREEN, GREEN])
    _finish(ready)
    assert hub.calls("run", "rerun") == [["run", "rerun", "55", "--failed"]]
    doubt = ready.journal.last(Kind.DOUBT)
    assert doubt is not None and "ci" in doubt.text


def test_a_ci_that_stays_red_is_never_merged(ready: Lab, hub: Hub) -> None:
    hub.save(rollups=[RED])
    with pytest.raises(Halt, match="CI is red"):
        _finish(ready)
    assert hub.calls("pr", "merge") == []
    assert len(hub.calls("run", "rerun")) == 1


def test_no_ci_is_no_green(ready: Lab, hub: Hub) -> None:
    hub.save(rollups=[[]])
    with pytest.raises(Halt, match="no CI"):
        _finish(ready)
    assert hub.calls("pr", "merge") == []


@pytest.mark.parametrize("state", ["BLOCKED", "BEHIND", "DIRTY"])
def test_what_github_does_not_let_through_is_the_users(ready: Lab, hub: Hub, state: str) -> None:
    hub.save(merge_state=state)
    with pytest.raises(Halt, match=state):
        _finish(ready)
    assert hub.calls("pr", "merge") == []


def test_a_merge_that_fails_cleans_nothing(ready: Lab, hub: Hub) -> None:
    hub.save(refuse_merge=True)
    with pytest.raises(Halt, match="merge refused"):
        _finish(ready)
    assert git(ready.root, "branch", "--show-current") == BRANCH
    assert git(ready.root, "ls-remote", "--heads", "origin", BRANCH)


def test_a_closed_pr_is_not_opened_again(ready: Lab, hub: Hub) -> None:
    git(ready.root, "push", "-q", "origin", BRANCH)
    hub.save(pr="CLOSED")
    with pytest.raises(Halt, match="CLOSED"):
        _finish(ready)


def test_a_remote_branch_with_more_work_is_kept(ready: Lab, hub: Hub, tmp_path: Path) -> None:
    _finish(ready)
    git(ready.root, "branch", BRANCH, "main")
    git(ready.root, "switch", "-q", BRANCH)
    (ready.root / "more.py").write_text("x = 1\n")
    ready.save("more")
    git(ready.root, "push", "-q", "origin", BRANCH)
    git(ready.root, "switch", "-q", "main")
    _finish(ready)
    assert git(ready.root, "ls-remote", "--heads", "origin", BRANCH)
    assert git(ready.root, "branch", "--list", BRANCH)


def test_a_line_in_its_own_worktree_keeps_it(ready: Lab, hub: Hub, tmp_path: Path) -> None:
    git(ready.root, "switch", "-q", "main")
    second = tmp_path / "app-1.2"
    git(ready.root, "worktree", "add", "-q", str(second), BRANCH)
    said = cleaning.clean(TID, second, ready.journal, ready.panes)
    assert second.exists() and str(second) in said
    assert git(ready.root, "branch", "--list", BRANCH)


def test_the_close_of_a_task_alone_is_the_commit_of_the_harness(
    ready: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same commit as in a pair, so `make check` does not report it as a stray one."""
    monkeypatch.setattr(_guard, "ROOT", ready.root)  # set at import, elsewhere
    ready.judge()
    (ready.root / "loose.txt").write_text("x")
    publish.commit_close(TID, BRANCH)
    head = ready.head()
    changed = git(ready.root, "show", "--name-only", "--format=", head).splitlines()
    assert sorted(changed) == sorted(publish.close_files(TID))
    subject = git(ready.root, "log", "-1", "--format=%s", head)
    assert _guard._is_task_close(head, f"{head}^", subject)
    publish.commit_close(TID, BRANCH)
    assert ready.head() == head  # once


def test_a_rejected_close_is_never_committed(ready: Lab) -> None:
    ready.judge("CHANGES_REQUESTED")
    before = ready.head()
    with pytest.raises(Refused, match="not TASK_CLOSE_APPROVED"):
        publish.commit_close(TID, BRANCH)
    assert ready.head() == before


# ── what may change while it finishes ────────────────────────────────────────


def _late(lab: Lab) -> None:
    (lab.root / "late.py").write_text("x = 1\n")
    lab.save("late")


def test_a_commit_made_during_the_task_close_is_not_merged(
    ready: Lab, hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    normal = finishing.run_gate

    def run(args: tuple[str, str], log: Path) -> int:
        if args[0] == "task-close":
            _late(ready)
        return normal(args, log)

    monkeypatch.setattr(finishing, "run_gate", run)
    with pytest.raises(Halt, match="after the user's OK"):
        _finish(ready)
    assert hub.calls("pr", "merge") == []


def test_a_commit_pushed_during_the_ci_is_not_merged(ready: Lab, hub: Hub) -> None:
    def push() -> None:
        _late(ready)
        git(ready.root, "push", "-q", "origin", BRANCH)

    ready.clock.events = [push]
    with pytest.raises(Halt, match="other commits"):
        _finish(ready)
    assert hub.calls("pr", "merge") == []


def test_a_pr_that_changes_its_base_is_not_merged(ready: Lab, hub: Hub) -> None:
    hub.save(answers=[{}, {}, {"baseRefName": "dev"}])
    with pytest.raises(Halt, match="goes to dev"):
        _finish(ready)
    assert hub.calls("pr", "merge") == []


def test_a_github_that_fails_is_asked_again_and_is_no_green(ready: Lab, hub: Hub) -> None:
    hub.save(answers=[{}, {}, {"error": "HTTP 502"}])
    _finish(ready)
    assert len(ready.clock.slept) == 3  # green, no answer, and two greens in a row
    assert len(hub.calls("pr", "merge")) == 1


def test_a_github_that_never_answers_stops(ready: Lab, hub: Hub) -> None:
    hub.save(answers=[{}, {}, *[{"error": "HTTP 502"}] * 20])
    with pytest.raises(Halt, match="HTTP 502"):
        _finish(ready)


def test_the_ci_is_asked_of_that_pr_and_no_other(ready: Lab, hub: Hub) -> None:
    _finish(ready)
    asked = [call[2] for call in hub.calls("pr", "view")]
    assert asked[:2] == [BRANCH, BRANCH] and set(asked[2:]) == {"7"}


def test_an_old_merged_pr_of_the_branch_is_not_this_one(ready: Lab, hub: Hub) -> None:
    hub.save(pr="MERGED", merged_head="0" * 40, answers=[{}, {"state": "MERGED"}])
    with pytest.raises(Halt, match="PR #7"):
        _finish(ready)
    assert ready.journal.last(Kind.MERGED) is None
    assert git(ready.root, "branch", "--list", BRANCH)


def test_what_github_calls_merged_has_to_be_in_the_base(ready: Lab, hub: Hub) -> None:
    git(ready.root, "push", "-q", "origin", BRANCH)
    hub.save(answers=[{}, {"state": "MERGED"}])
    with pytest.raises(Halt, match="origin/main does not have"):
        _finish(ready)
    assert git(ready.root, "branch", "--list", BRANCH)


def test_the_safeguards_of_the_pr_step_run_for_a_pr_that_is_open(
    ready: Lab, hub: Hub, gates: list[Any]
) -> None:
    git(ready.root, "push", "-q", "origin", BRANCH)
    hub.save(pr="OPEN")
    _finish(ready)
    assert ("pr", TID) in gates


def test_only_the_branch_of_the_task_is_finished(ready: Lab, hub: Hub, gates: list[Any]) -> None:
    git(ready.root, "switch", "-q", "-c", "feat/other")
    with pytest.raises(Halt, match="feat/other"):
        _finish(ready)
    assert gates == []


@pytest.mark.parametrize("where", ["here", "origin"])
def test_a_branch_that_moves_while_it_is_deleted_is_kept(
    ready: Lab, hub: Hub, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    normal, target = cleaning.is_inside, git(ready.root, "rev-parse", "HEAD~1")
    ref = f"refs/heads/{BRANCH}" if where == "here" else f"refs/remotes/origin/{BRANCH}"

    def inside(sha: str, base: str) -> bool:
        found = normal(sha, base)
        looks.append(sha)
        if where == "origin" and len(looks) == 1:  # the look at the local branch
            return found
        git(ready.root, "update-ref", ref, target)
        if where == "origin":
            git(ready.root, "push", "-q", "-f", "origin", f"{target}:refs/heads/{BRANCH}")
        return found

    looks: list[str] = []
    monkeypatch.setattr(cleaning, "is_inside", inside)
    said = _finish(ready)
    assert "stays" in said
    kept = git(ready.root, "ls-remote", "--heads", "origin", BRANCH) if where == "origin" else ""
    assert kept or git(ready.root, "branch", "--list", BRANCH)


def test_a_tab_that_is_not_over_stays_at_the_end(ready: Lab, hub: Hub) -> None:
    for pane, state in (("w1:p1", State.BLOCKED), ("w1:p2", State.WORKING)):
        ready.panes.states[pane] = state
        ready.journal.add(Entry(Kind.LAUNCHED, "1.2.2", "subtask", pane=pane))
    said = _finish(ready)
    assert ready.panes.asked("close") == []
    assert "w1:p1" in said and "w1:p2" in said


def test_two_finishes_do_not_run_at_once(ready: Lab, gates: list[Any]) -> None:
    with alone("finish"), pytest.raises(Halt, match="another finish"):
        _finish(ready)
    assert gates == []


def test_gh_is_the_one_of_the_project(lab: Lab) -> None:
    (lab.root / "harness.toml").write_text('[pr]\ngh = "/opt/gh"\n')
    assert github._program() == "/opt/gh"


def test_a_pr_step_that_did_nothing_stops(
    ready: Lab, hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It ends with 0 when a project-sync is busy, before any of its safeguards."""
    git(ready.root, "push", "-q", "origin", BRANCH)
    hub.save(pr="OPEN")
    monkeypatch.setattr(_resume, "failed_prs", lambda: [TID])
    monkeypatch.setattr(_resume, "last_failure_reason", lambda *_: "a project-sync is running")
    with pytest.raises(Halt, match="a project-sync is running"):
        _finish(ready)
    assert hub.calls("pr", "merge") == []


@pytest.mark.parametrize("when", [1, 2], ids=["after-the-step", "while-waiting"])
def test_another_pr_of_the_branch_is_not_this_one(ready: Lab, hub: Hub, when: int) -> None:
    git(ready.root, "push", "-q", "origin", BRANCH)
    hub.save(pr="OPEN", answers=[*[{}] * when, {"number": 8}])
    with pytest.raises(Halt, match="PR #8"):
        _finish(ready)
    assert hub.calls("pr", "merge") == []


def test_other_work_with_the_same_task_done_is_not_our_merge(
    ready: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(github, "merge", lambda pr: None)
    monkeypatch.setattr(finishing, "in_main", lambda tid: True)
    with pytest.raises(Halt, match="origin/main does not have"):
        _finish(ready)
    assert git(ready.root, "branch", "--list", BRANCH)


@pytest.mark.parametrize("crash", ["switched", "deleted-here"])
def test_a_cleaning_that_was_cut_goes_on(ready: Lab, hub: Hub, crash: str) -> None:
    ready.judge()
    publish.commit_close(TID, BRANCH)
    git(ready.root, "push", "-q", "origin", BRANCH, f"{BRANCH}:main")
    ready.journal.add(Entry(Kind.CLEANING, TID, BRANCH))
    git(ready.root, "switch", "-q", "main")
    if crash == "deleted-here":
        git(ready.root, "branch", "-q", "-D", BRANCH)
    _finish(ready)
    assert git(ready.root, "rev-parse", "main") == git(ready.root, "rev-parse", "origin/main")
    assert git(ready.root, "ls-remote", "--heads", "origin", BRANCH) == ""


def test_a_local_branch_with_the_name_of_the_base_is_not_the_base(ready: Lab) -> None:
    """`origin/main` may be a branch of somebody, and git would take it first."""
    git(ready.root, "branch", "origin/main", BRANCH)
    there = git(ready.root, "ls-remote", "--heads", "origin", "main").split()[0]
    assert base_branch() == "main"
    assert git(ready.root, "rev-parse", base_ref()) == there
    assert not cleaning.is_inside(BRANCH, base_ref())


def test_a_branch_left_only_in_origin_is_still_deleted(
    ready: Lab, hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cleaning stops between the two copies, and nobody wrote that it was merged."""
    ready.judge()
    publish.commit_close(TID, BRANCH)
    git(ready.root, "push", "-q", "origin", BRANCH, f"{BRANCH}:main")

    def crash(name: str, base: str) -> bool:
        raise Halt("cut", "")

    with monkeypatch.context() as cut:
        cut.setattr(cleaning, "_drop_there", crash)
        with pytest.raises(Halt, match="cut"):
            _finish(ready)
    assert git(ready.root, "branch", "--list", BRANCH) == ""
    _finish(ready)
    assert git(ready.root, "ls-remote", "--heads", "origin", BRANCH) == ""


def test_the_base_is_read_from_origin_whatever_the_clone_fetches(ready: Lab, hub: Hub) -> None:
    """The base went back in origin, and this clone fetches only the branches of features."""
    before = git(ready.root, "rev-parse", "origin/main")
    git(ready.root, "push", "-q", "origin", BRANCH, f"{BRANCH}:main")
    git(ready.root, "fetch", "-q")
    git(
        ready.root, "config", "remote.origin.fetch", "+refs/heads/feat/*:refs/remotes/origin/feat/*"
    )
    git(ready.root, "push", "-q", "-f", "origin", f"{before}:refs/heads/main")
    git(ready.root, "update-ref", "refs/remotes/origin/main", BRANCH)
    said = cleaning.clean(TID, ready.root, ready.journal, ready.panes)
    assert "stays" in said
    assert git(ready.root, "branch", "--list", BRANCH)
    assert git(ready.root, "ls-remote", "--heads", "origin", BRANCH)
