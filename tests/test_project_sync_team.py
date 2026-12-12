"""`make project-sync` for a team: several clones, one GitHub Project.

Each person works in their own clone, on their own task branch, and the gates of
every clone mirror the plan into the same Project. The rule (approved by the user):

- identity from the Project itself (the card's marker, Plan ID, title and PR), never
  from a local map: a fresh clone, or one with another map, finds the same cards;
- a run rewrites a task only when it is the task of the branch it runs on, or when
  the task is Closed (merged into the base) in its checkout; any other card it only
  creates when missing or fills where a field is empty, and a phase never goes back;
- it supersedes only a card this checkout had and that is its own (its branch) or no
  longer in the base's plan (and nobody started); an ambiguity is a WARN, not a FAIL;
- the map (progress/project_items/) stays local: it ignores itself in git.

Real git repositories (an origin and its clones) and the in-memory fake GitHub of
test_project_sync behind the injected runner: nothing reaches the network.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import project_sync
import pytest
from conftest import TOOLKIT
from test_project_sync import PROJECT_TOML, FakeGitHub, TaskSpec, _write_plan
from test_project_sync_assignees import AssigneeGitHub

Plan = dict[str, tuple[str, list[TaskSpec]]]
PLAN: Plan = {
    "01": (
        "Foundations",
        [
            ("1.1", "Parser", [("1.1.1", "pending", [])]),
            ("1.2", "Graph", [("1.2.1", "pending", [])]),
        ],
    )
}
A_BRANCH, B_BRANCH = "feat/1.1-parser", "feat/1.2-graph"
MAP = Path("progress/project_items")
ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@e",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@e",
}


def git(root: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=root, env=ENV, text=True, capture_output=True)
    assert res.returncode == 0, (args, res.stderr)
    return res.stdout


def set_status(root: Path, sid: str, status: str) -> None:
    """A subtask's status in its spec, then `make plan` (sync_plan.py)."""
    for spec in (root / "docs/plan").rglob(f"{sid}-s.md"):
        text = spec.read_text()
        for old in ("pending", "in_progress", "done"):
            text = text.replace(f"- status: {old}\n", f"- status: {status}\n")
        spec.write_text(text)
    plan(root)


def plan(root: Path) -> None:
    res = subprocess.run(
        ["python3", str(TOOLKIT / "lib" / "sync_plan.py")], cwd=root, text=True, capture_output=True
    )
    assert res.returncode == 0, res.stdout + res.stderr


def commit(root: Path, message: str) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)


def merge(root: Path, ref: str) -> None:
    """Merge <ref>; feature_list.json is generated: a conflict there is regenerated."""
    subprocess.run(["git", "merge", "-q", "--no-edit", ref], cwd=root, env=ENV, capture_output=True)
    plan(root)
    git(root, "add", "-A")
    if git(root, "status", "--porcelain"):
        git(root, "commit", "-qm", f"Merge {ref}")


@dataclass
class Team:
    tmp: Path
    origin: Path
    a: Path
    b: Path
    gh: FakeGitHub
    monkeypatch: pytest.MonkeyPatch

    def clone(self, name: str) -> Path:
        root = self.tmp / name
        git(self.tmp, "clone", "-q", str(self.origin), str(root))
        return root

    def sync(self, root: Path, *args: str) -> int:
        self.monkeypatch.chdir(root)
        return project_sync.main(list(args), runner=self.gh)

    def card(self, plan_id: str) -> dict[str, Any]:
        found = [i for i in self.gh.items.values() if i["values"].get("Plan ID") == plan_id]
        assert len(found) == 1, found
        return found[0]

    def titled(self, title: str) -> dict[str, Any]:
        found = [i for i in self.gh.items.values() if i["title"] == title]
        assert len(found) == 1, (title, [i["title"] for i in self.gh.items.values()])
        return found[0]

    def start_a(self) -> None:
        """A: task 1.1 done on its branch, a code gate round, its PR #5 open."""
        git(self.a, "checkout", "-q", "-b", A_BRANCH)
        set_status(self.a, "1.1.1", "done")
        history = self.a / "progress/review_history"
        history.mkdir(parents=True, exist_ok=True)
        (history / "1.1.1.md").write_text("## Round 1: code gate, APPROVED (2026-12-01 10:00)\n")
        commit(self.a, "feat: parser [1.1.1]")
        git(self.a, "push", "-q", "origin", A_BRANCH)
        self.gh.prs.append({"number": 5, "headRefName": A_BRANCH, "state": "OPEN"})
        assert self.sync(self.a) == 0

    def start_b(self) -> None:
        """B: task 1.2 in progress on its own branch (its clone never fetched A's)."""
        git(self.b, "checkout", "-q", "-b", B_BRANCH)
        set_status(self.b, "1.2.1", "in_progress")
        commit(self.b, "wip: graph")
        assert self.sync(self.b) == 0


def make_team(tmp: Path, monkeypatch: pytest.MonkeyPatch, gh: FakeGitHub | None = None) -> Team:
    origin = tmp / "origin.git"
    git(tmp, "init", "-q", "--bare", "-b", "main", str(origin))
    seed = tmp / "seed"
    seed.mkdir()
    _write_plan(seed, PLAN)
    (seed / "harness.toml").write_text(PROJECT_TOML)
    git(seed, "init", "-q", "-b", "main")
    commit(seed, "plan")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "main")
    team = Team(tmp, origin, tmp / "A", tmp / "B", gh or FakeGitHub(page_size=100), monkeypatch)
    for root in (team.a, team.b):
        git(tmp, "clone", "-q", str(origin), str(root))
    return team


@pytest.fixture
def team(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Team:
    return make_team(tmp_path, monkeypatch)


REPLAN: Plan = {
    "01": (
        "Foundations",
        [
            ("1.1", "Parser", [("1.1.1", "done", [])]),
            ("1.2", "Cache", [("1.2.1", "pending", [])]),
            ("1.3", "Graph", [("1.3.1", "pending", [])]),
        ],
    )
}


# ── one person's branch never moves another's task back ──────────────────────


def test_another_branch_never_moves_a_task_back(team: Team) -> None:
    team.start_a()
    before = dict(team.card("1.1")["values"])
    assert before["Status"] == "In review" and before["Gate"] == "code 1.1.1: APPROVED"
    team.start_b()
    assert team.card("1.1")["values"] == before  # B's checkout says Planned: not B's task
    assert team.card("1.2")["values"]["Status"] == "In progress"
    team.gh.calls.clear()
    assert team.sync(team.a) == 0
    assert team.gh.writes == []  # no ping-pong: B's 1.2 and the phase stay as B left them
    assert team.card("1.2")["values"]["Status"] == "In progress"


def test_a_task_on_a_branch_with_another_name_waits_for_its_merge(team: Team) -> None:
    assert team.sync(team.b) == 0
    git(team.b, "checkout", "-q", "-b", "wip/graph")  # not 1.2's branch (feat/1.2-graph)
    set_status(team.b, "1.2.1", "in_progress")
    commit(team.b, "wip: graph")
    assert team.sync(team.b) == 0
    assert team.card("1.2")["values"]["Status"] == "Planned"


def test_a_phase_never_goes_back(team: Team) -> None:
    team.start_a()
    phase = team.card("01")
    phase["values"]["Status"] = "In review"
    team.start_b()
    assert phase["values"]["Status"] == "In review"


def test_empty_fields_of_another_task_are_filled(team: Team) -> None:
    team.start_a()
    del team.card("1.1")["values"]["PR"]
    team.start_b()
    assert team.card("1.1")["values"]["PR"] == "#5"  # empty: filled from what B knows
    assert team.card("1.1")["values"]["Status"] == "In review"


def test_merged_work_is_updated_by_whoever_has_it(team: Team) -> None:
    team.start_a()
    team.start_b()
    (team.a / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    commit(team.a, "chore: close task 1.1")
    git(team.a, "checkout", "-q", "main")
    git(
        team.a, "merge", "-q", "--no-ff", A_BRANCH, "-m", f"Merge pull request #5 from x/{A_BRANCH}"
    )
    git(team.a, "push", "-q", "origin", "main")
    team.gh.prs[0] = {
        "number": 5,
        "headRefName": A_BRANCH,
        "state": "MERGED",
        "baseRefName": "main",
    }
    git(team.b, "fetch", "-q", "origin")
    assert team.sync(team.b) == 0
    assert team.card("1.1")["values"]["Status"] == "In review"  # not in B's checkout yet
    merge(team.b, "origin/main")
    assert team.sync(team.b) == 0
    assert team.card("1.1")["values"]["Status"] == "Closed"  # merged: B's view is the base's


def test_the_runner_is_assigned_only_to_its_own_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team = make_team(
        tmp_path,
        monkeypatch,
        AssigneeGitHub(page_size=100, viewer="hubot", users={"hubot": "U_hubot"}),
    )
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    set_status(team.a, "1.1.1", "in_progress")
    commit(team.a, "wip: parser")
    git(team.a, "push", "-q", "origin", A_BRANCH)
    git(team.b, "checkout", "-q", "-b", B_BRANCH)
    git(team.b, "fetch", "-q", "origin")
    merge(team.b, f"origin/{A_BRANCH}")  # B builds on A's work
    set_status(team.b, "1.2.1", "in_progress")
    commit(team.b, "wip: graph")
    assert team.sync(team.b) == 0
    gh = team.gh
    assert isinstance(gh, AssigneeGitHub)
    assert gh.assignees("1.2") == ["hubot"]
    assert gh.assignees("1.1") == []  # in progress in B's checkout, but A's task


# ── re-plans on a branch and maps that differ ────────────────────────────────


def test_a_replan_on_a_branch_never_renumbers_others_cards(team: Team) -> None:
    team.start_a()
    team.start_b()
    _write_plan(team.a, REPLAN)  # on A's branch: Graph 1.2 -> 1.3, a new 1.2 Cache
    commit(team.a, "plan: re-plan")
    assert team.sync(team.a) == 0
    graph, cache = team.titled("1.2 Graph"), team.titled("1.2 Cache")
    assert graph["values"]["Plan ID"] == "1.2" and graph["values"]["Status"] == "In progress"
    assert cache["values"]["Status"] == "Planned"
    team.gh.calls.clear()
    assert team.sync(team.b) == 0  # B's plan has no Cache: never superseded
    assert team.gh.writes == []
    assert team.titled("1.2 Cache")["values"]["Status"] == "Planned"
    assert team.sync(team.a) == 0
    assert team.gh.writes == []
    # the base's 5 cards + Cache 1.2, its subtask 1.2.1 and Graph's new 1.3.1
    assert len(team.gh.items) == 8


def test_a_fresh_clone_finds_the_cards_without_a_map(team: Team) -> None:
    team.start_a()
    team.start_b()
    _write_plan(team.a, REPLAN)
    commit(team.a, "plan: re-plan")
    assert team.sync(team.a) == 0
    team.gh.calls.clear()
    fresh = team.clone("C")  # a third person, or a new machine: no map at all
    assert team.sync(fresh) == 0
    assert len(team.gh.items) == 8  # no duplicate, no crossed card
    assert team.titled("1.2 Cache")["values"]["Plan ID"] == "1.2"
    assert team.titled("1.2 Graph")["values"]["Status"] == "In progress"
    assert team.gh.writes == []
    assert (
        len(list((fresh / MAP).glob("*.json"))) == 5
    )  # its own local memory (phase, 2 tasks, 2 subtasks)


def test_a_replan_dropping_a_task_never_supersedes_it_elsewhere(team: Team) -> None:
    team.start_a()
    team.start_b()
    dropped: Plan = {"01": ("Foundations", [("1.1", "Parser", [("1.1.1", "done", [])])])}
    _write_plan(team.a, dropped)  # A drops B's 1.2 on A's branch
    commit(team.a, "plan: drop graph")
    assert team.sync(team.a) == 0
    assert team.card("1.2")["values"]["Status"] == "In progress"
    team.gh.calls.clear()
    assert team.sync(team.b) == 0
    assert team.gh.writes == []


def test_a_task_dropped_by_the_base_is_superseded_once_nobody_started_it(team: Team) -> None:
    assert team.sync(team.b) == 0  # B's map knows 1.1 and 1.2
    dropped: Plan = {"01": ("Foundations", [("1.1", "Parser", [("1.1.1", "pending", [])])])}
    _write_plan(team.a, dropped)
    commit(team.a, "plan: drop graph")
    git(team.a, "push", "-q", "origin", "main")  # the re-plan reaches the base
    assert team.sync(team.a) == 0
    git(team.b, "pull", "-q", "--ff-only", "origin", "main")
    assert team.sync(team.b) == 0
    graph = team.titled("1.2 Graph")
    assert graph["values"]["Status"] == "Superseded"


def test_a_task_dropped_by_the_base_while_someone_works_on_it_stays(team: Team) -> None:
    assert team.sync(team.b) == 0
    team.card("1.2")["values"]["Status"] = "In progress"  # somebody else's work
    dropped: Plan = {"01": ("Foundations", [("1.1", "Parser", [("1.1.1", "pending", [])])])}
    _write_plan(team.a, dropped)
    commit(team.a, "plan: drop graph")
    git(team.a, "push", "-q", "origin", "main")
    git(team.b, "pull", "-q", "--ff-only", "origin", "main")
    assert team.sync(team.b) == 0
    assert team.card("1.2")["values"]["Status"] == "In progress"


def test_own_task_renumbered_on_its_branch_keeps_its_card(team: Team) -> None:
    team.start_a()
    card = team.card("1.1")["id"]
    renumbered: Plan = {
        "01": (
            "Foundations",
            [
                ("1.1", "Lexer", [("1.1.1", "pending", [])]),
                ("1.2", "Parser", [("1.2.1", "done", [])]),
                ("1.3", "Graph", [("1.3.1", "pending", [])]),
            ],
        )
    }
    _write_plan(team.a, renumbered)
    commit(team.a, "plan: lexer first")
    git(team.a, "checkout", "-q", "-b", "feat/1.2-parser")  # its branch follows the id
    assert team.sync(team.a) == 0
    assert team.gh.items[card]["title"] == "1.2 Parser"  # by its title
    assert team.gh.items[card]["values"]["Plan ID"] == "1.2"


def test_several_cards_for_one_unit_warn_and_are_left_alone(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    assert team.sync(team.a) == 0
    first = team.card("1.2")
    twin = {**first, "id": "PVTI_999", "content_id": "DI_999", "values": dict(first["values"])}
    team.gh.items["PVTI_999"] = twin
    first["values"]["Status"] = twin["values"]["Status"] = "In review"
    team.gh.calls.clear()
    capsys.readouterr()
    assert team.sync(team.b) == 0  # a WARN, never a FAIL (the gates go on)
    err = capsys.readouterr().err
    assert "[WARN]" in err and "PVTI_999" in err and first["id"] in err
    assert team.gh.writes == []
    assert len(team.gh.items) == 6  # 5 cards and the twin


# ── the map: local memory, ignored by git ────────────────────────────────────


def test_the_map_ignores_itself(team: Team) -> None:
    assert team.sync(team.a) == 0
    assert (team.a / MAP / ".gitignore").read_text() == "*\n"
    assert git(team.a, "status", "--porcelain", "--untracked-files=all") == ""
    assert len(list((team.a / MAP).glob("*.json"))) == 5  # the phase, 2 tasks and their 2 subtasks


def test_a_map_already_committed_keeps_working(team: Team) -> None:
    assert team.sync(team.a) == 0
    (team.a / MAP / ".gitignore").unlink()
    commit(team.a, "chore: the map, as the first releases kept it")
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    set_status(team.a, "1.1.1", "in_progress")
    assert team.sync(team.a) == 0
    assert team.card("1.1")["values"]["Status"] == "In progress"
    tracked = git(team.a, "ls-files", str(MAP)).split()
    assert len(tracked) == 5  # still tracked: never removed from git by the sync
    for name in tracked:
        json.loads((team.a / name).read_text())


def test_marker_carries_the_branch(team: Team) -> None:
    assert team.sync(team.a) == 0
    body = team.card("1.2")["body"]
    assert project_sync.marker("Task", "1.2", B_BRANCH) in body
    assert project_sync.marker("Phase", "01") in team.card("01")["body"]


# ── pairing from the Project (pure) ──────────────────────────────────────────


def _card(item: str, plan_id: str, title: str, **kw: Any) -> project_sync.Card:
    return project_sync.Card(item, kw.pop("level", "Task"), plan_id, title, **kw)


def _unit(plan_id: str, title: str, **kw: Any) -> project_sync.Unit:
    return project_sync.Unit("Task", plan_id, title, f"{plan_id} {title}", "", **kw)


def test_pairing_order_pr_branch_title() -> None:
    units = [_unit("1.2", "Actual", branch="reused", pr=42)]
    cards = [
        _card("A", "1.2", "Actual", branch="reused", pr=21),
        _card("B", "1.1", "Other", branch="old", pr=42),
        _card("C", "1.2", "Actual"),
    ]
    found = project_sync.pair(units, cards)
    assert found.paired[0].item == "B" and not found.ambiguous


def test_pairing_by_title_prefers_the_same_plan_id_and_a_live_card() -> None:
    units = [_unit("1.2", "Graph")]
    cards = [
        _card("A", "1.3", "Graph"),
        _card("B", "1.2", "Graph", superseded=True),
        _card("C", "1.2", "Graph"),
    ]
    assert project_sync.pair(units, cards).paired[0].item == "C"


def test_pairing_never_takes_another_title_for_the_same_plan_id() -> None:
    found = project_sync.pair([_unit("1.2", "Graph")], [_card("Z", "1.2", "Cache")])
    assert found.paired == {} and not found.ambiguous


def test_pairing_tie_is_ambiguous() -> None:
    found = project_sync.pair(
        [_unit("1.2", "Graph")], [_card("A", "1.2", "Graph"), _card("B", "1.2", "Graph")]
    )
    assert found.paired == {}
    assert found.ambiguous == {0: ["A", "B"]}


def test_a_card_without_a_readable_title_pairs_by_its_plan_id() -> None:
    issue = project_sync.Item("X", None, "", "", {"level": "Task", "plan id": "1.2"})
    card = project_sync.card_of(issue)
    assert card is not None and card.title == ""
    assert project_sync.pair([_unit("1.2", "Graph")], [card]).paired[0].item == "X"
    assert project_sync.pair([_unit("1.3", "Graph")], [card]).paired == {}


def test_items_the_mirror_never_made_are_no_cards() -> None:
    by_hand = project_sync.Item("H", "DI_H", "1.2 Graph", "notes", {"status": "Planned"})
    assert project_sync.card_of(by_hand) is None


# ── Codex review, round 1 ────────────────────────────────────────────────────


def test_pairing_reserves_the_most_specific_match_first() -> None:
    first = project_sync.Unit("Phase", "01", "Same", "Phase 01 — Same", "")
    second = project_sync.Unit("Phase", "02", "Same", "Phase 02 — Same", "")
    card = _card("C", "02", "Same", level="Phase")
    found = project_sync.pair([first, second], [card])
    assert found.paired == {1: card} and not found.ambiguous


def test_one_card_two_equal_units_is_ambiguous() -> None:
    units = [_unit("1.2", "Graph"), _unit("1.2", "Graph")]
    found = project_sync.pair(units, [_card("C", "1.2", "Graph")])
    assert found.paired == {} and found.ambiguous == {0: ["C"], 1: ["C"]}


def test_title_pairs_before_a_branch_name_reused_by_a_renumbering() -> None:
    # [git] branch = "feat/{task}": after the re-plan 1.2 is Cache, Graph moved to 1.3
    units = [_unit("1.2", "Cache", branch="feat/1.2"), _unit("1.3", "Graph", branch="feat/1.3")]
    graph = _card("G", "1.2", "Graph", branch="feat/1.2")
    found = project_sync.pair(units, [graph])
    assert found.paired == {1: graph}


@pytest.mark.parametrize("value", ["#²", "#12345678901234", "#-1", "12", "#"])
def test_odd_pr_values_in_the_project_never_break_the_sync(value: str) -> None:
    item = project_sync.Item("X", "DI", "1.2 Graph", project_sync.marker("Task", "1.2"), {})
    item.values["pr"] = value
    card = project_sync.card_of(item)
    assert card is not None and card.pr is None


def test_a_long_phase_title_finds_its_own_card_again(team: Team) -> None:
    long: Plan = {"01": ("x" * 300, [("1.1", "Parser", [("1.1.1", "pending", [])])])}
    _write_plan(team.a, long)
    assert team.sync(team.a) == 0
    assert team.sync(team.a) == 0
    assert len(team.gh.items) == 3  # the phase, its task and its subtask


def test_closed_without_proof_of_the_merge_is_not_a_licence(team: Team) -> None:
    team.start_a()
    before = dict(team.card("1.1")["values"])
    # B has A's close in its checkout (it merged A's branch), A's branch is gone and no
    # PR is listed: git cannot prove the merge into the base
    git(team.b, "checkout", "-q", "-b", B_BRANCH)
    (team.a / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    commit(team.a, "chore: close task 1.1")
    git(team.b, "pull", "-q", "--no-rebase", "--no-edit", str(team.a), A_BRANCH)
    team.gh.prs.clear()
    assert team.sync(team.b) == 0
    assert team.card("1.1")["values"]["Status"] == before["Status"]


def test_a_closed_phase_never_goes_back_either(team: Team) -> None:
    assert team.sync(team.a) == 0
    phase = team.card("01")["values"]
    phase.update(Status="Closed", Subtasks="5/5")
    git(team.b, "checkout", "-q", "-b", "wip/close")  # no task branch: both tasks Closed
    for sid in ("1.1.1", "1.2.1"):
        set_status(team.b, sid, "done")
    (team.b / "progress").mkdir(exist_ok=True)
    for tid in ("1.1", "1.2"):
        (team.b / f"progress/task_close_{tid}.md").write_text(
            "# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n"
        )
    (team.b / "progress/phase_close_01.md").write_text("# R\n\n**Verdict:** PHASE_CLOSE_APPROVED\n")
    commit(team.b, "close")
    assert team.sync(team.b) == 0
    assert team.card("01")["values"]["Subtasks"] == "5/5"  # B's Closed 2/2 is not further


def test_a_started_card_is_never_superseded_by_the_base(team: Team) -> None:
    assert team.sync(team.b) == 0
    team.card("1.2")["values"]["Started"] = "2026-12-01"  # Status still Planned
    dropped: Plan = {"01": ("Foundations", [("1.1", "Parser", [("1.1.1", "pending", [])])])}
    _write_plan(team.a, dropped)
    commit(team.a, "plan: drop graph")
    git(team.a, "push", "-q", "origin", "main")
    git(team.b, "pull", "-q", "--ff-only", "origin", "main")
    assert team.sync(team.b) == 0
    assert team.card("1.2")["values"]["Status"] == "Planned"


@pytest.mark.parametrize("kind", ["empty", "other", "link", "directory"])
def test_a_broken_gitignore_in_the_map_is_repaired_or_refused(
    team: Team, kind: str, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = team.a / MAP
    folder.mkdir(parents=True)
    path = folder / ".gitignore"
    if kind == "empty":
        path.write_text("")
    elif kind == "other":
        path.write_text("!*.json\n")
    elif kind == "link":
        (team.tmp / "elsewhere").write_text("keep\n")
        path.symlink_to(team.tmp / "elsewhere")
    else:
        path.mkdir()
    rc = team.sync(team.a)
    if kind == "directory":
        assert rc == 1 and ".gitignore" in capsys.readouterr().err
        return
    assert rc == 0
    assert not path.is_symlink() and path.read_text() == "*\n"
    assert git(team.a, "status", "--porcelain", "--untracked-files=all") == ""
    if kind == "link":
        assert (team.tmp / "elsewhere").read_text() == "keep\n"


# ── Codex review, round 2 ────────────────────────────────────────────────────


def test_an_inherited_pr_never_beats_another_units_exact_title() -> None:
    # feat/{task}: Cache inherits Graph's branch feat/1.2, and with it Graph's PR #42
    units = [
        _unit("1.2", "Cache", branch="feat/1.2", pr=42),
        _unit("1.3", "Graph", branch="feat/1.3"),
    ]
    graph = _card("G", "1.2", "Graph", branch="feat/1.2", pr=42)
    assert project_sync.pair(units, [graph]).paired == {1: graph}


def test_an_old_merge_of_the_same_branch_name_is_no_licence(team: Team) -> None:
    git(team.a, "checkout", "-q", "-b", A_BRANCH)  # an earlier task with that branch name
    (team.a / "old.txt").write_text("old")
    commit(team.a, "old work")
    git(team.a, "checkout", "-q", "main")
    git(
        team.a, "merge", "-q", "--no-ff", A_BRANCH, "-m", f"Merge pull request #3 from x/{A_BRANCH}"
    )
    git(team.a, "push", "-q", "origin", "main")
    git(team.a, "branch", "-q", "-D", A_BRANCH)
    git(team.a, "checkout", "-q", "-b", A_BRANCH)  # 1.1's own work, on the same name
    set_status(team.a, "1.1.1", "done")
    (team.a / "progress").mkdir(exist_ok=True)
    (team.a / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    commit(team.a, "feat: parser [1.1.1]")
    git(team.a, "push", "-q", "origin", A_BRANCH)
    team.gh.prs.append(
        {"number": 3, "headRefName": A_BRANCH, "state": "MERGED", "baseRefName": "main"}
    )
    assert team.sync(team.a) == 0
    team.card("1.1")["values"]["Status"] = "In review"  # as A's own sync would leave it
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", "-b", "wip/x", f"origin/{A_BRANCH}")
    assert team.sync(team.b) == 0
    assert team.card("1.1")["values"]["Status"] == "In review"  # its close is not in main


@pytest.mark.parametrize("title", ["Cache", "Foundations"])  # also the phase's title
def test_a_card_the_base_never_had_is_never_superseded(team: Team, title: str) -> None:
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    extra = PLAN["01"][1] + [("1.3", title, [("1.3.1", "pending", [])])]
    _write_plan(team.a, {"01": ("Foundations", extra)})  # a new 1.3 Cache on A's branch
    commit(team.a, "plan: cache")
    git(team.a, "push", "-q", "origin", A_BRANCH)
    assert team.sync(team.a) == 0
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", "-b", "look", f"origin/{A_BRANCH}")
    assert team.sync(team.b) == 0  # B's map now knows Cache
    git(team.b, "checkout", "-q", "-b", "other", "origin/main")
    assert team.sync(team.b) == 0
    assert team.titled(f"1.3 {title}")["values"]["Status"] == "Planned"


def test_an_incomplete_base_plan_is_unknown() -> None:
    assert project_sync.plan_units('{"phases": []}') is None
    assert project_sync.plan_units('{"phases": [], "features": []}') == set()


def test_a_card_with_two_identities_is_left_alone(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    assert team.sync(team.a) == 0
    card = team.card("1.2")
    card["body"] += "\n" + project_sync.marker("Task", "1.1")  # pasted by hand
    card["values"]["Status"] = "In review"
    team.gh.calls.clear()
    capsys.readouterr()
    assert team.sync(team.a) == 0
    assert "[WARN]" in capsys.readouterr().err
    assert card["values"]["Status"] == "In review"
    assert len(team.gh.items) == 5  # no new card for 1.1 nor 1.2
    assert team.gh.writes == []


def test_a_superseded_phase_is_never_revived_by_another_clone() -> None:
    phase = project_sync.Unit(
        "Phase", "01", "Old", "Phase 01 — Old", "", values={"Status": "Planned"}, own=False
    )
    card = _card("P", "01", "Old", level="Phase", superseded=True, status="Superseded")
    assert project_sync.may_rewrite(phase, card, lambda branch: True) is False


def test_a_phase_rewrite_writes_its_progress_last(team: Team) -> None:
    team.start_a()
    phase = team.card("01")
    phase["values"].update(Status="Planned", Subtasks="0/2", Gate="stale")
    team.gh.calls.clear()
    git(team.b, "checkout", "-q", "-b", "wip/b")
    git(team.b, "fetch", "-q", "origin")
    merge(team.b, f"origin/{A_BRANCH}")
    assert team.sync(team.b) == 0  # sees the phase further along: rewrites it
    fields = [
        project_sync_opt(c, "field-id")
        for c in team.gh.writes
        if project_sync_opt(c, "id") == phase["id"]
    ]
    assert fields[-2:] == ["F_Subtasks", "F_status"] and len(fields) > 2


def project_sync_opt(args: list[str], name: str) -> str | None:
    found = [a.split("=", 1)[1] for a in args if a.startswith(f"--{name}=")]
    return found[-1] if found else None


# ── Codex review, round 3 ────────────────────────────────────────────────────


def test_own_branch_needs_the_cards_branch_to_take_over_its_card() -> None:
    unit = _unit("1.3", "Graph", branch="feat/1.3-graph", own=True)
    card = _card("G", "1.2", "Graph", branch="feat/1.2-graph")
    assert project_sync.may_rewrite(unit, card, lambda branch: False) is False
    assert project_sync.may_rewrite(unit, card, lambda branch: branch == "feat/1.2-graph")
    same = _card("G", "1.2", "Graph", branch="feat/1.3-graph")
    assert project_sync.may_rewrite(unit, same, lambda branch: False)


def test_two_people_on_one_task_under_two_numbers_never_flap(team: Team) -> None:
    team.start_b()  # B on feat/1.2-graph
    git(team.a, "checkout", "-q", "-b", "feat/1.3-graph")
    renumbered: Plan = {
        "01": ("Foundations", [*PLAN["01"][1][:1], ("1.3", "Graph", [("1.3.1", "done", [])])])
    }
    _write_plan(team.a, renumbered)
    commit(team.a, "plan: graph is 1.3")
    assert team.sync(team.a) == 0
    graph = team.titled("1.2 Graph")  # still B's: A's branch never carried B's
    assert graph["values"]["Status"] == "In progress" and graph["values"]["Plan ID"] == "1.2"


def test_a_close_changed_in_the_tree_is_no_licence(team: Team) -> None:
    set_status(team.a, "1.1.1", "done")
    (team.a / "progress").mkdir(exist_ok=True)
    close = team.a / "progress/task_close_1.1.md"
    close.write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    commit(team.a, "close 1.1")
    git(team.a, "push", "-q", "origin", "main")
    team.gh.prs.append(
        {"number": 4, "headRefName": A_BRANCH, "state": "MERGED", "baseRefName": "main"}
    )
    assert team.sync(team.a) == 0
    assert team.card("1.1")["values"]["Status"] == "Closed"  # the base's close: a licence
    team.card("1.1")["values"]["Status"] = "In review"
    git(team.b, "pull", "-q", "--ff-only", "origin", "main")
    git(team.b, "checkout", "-q", "-b", "wip/b")
    (team.b / "progress/task_close_1.1.md").write_text(
        "# R2\n\n**Verdict:** TASK_CLOSE_APPROVED\n"
    )  # a new close, not committed: not the record the base has
    assert team.sync(team.b) == 0
    assert team.card("1.1")["values"]["Status"] == "In review"


@pytest.mark.parametrize("evidence", ["pr", "branch"])
def test_work_on_the_cards_branch_keeps_it_from_superseding(team: Team, evidence: str) -> None:
    assert team.sync(team.b) == 0
    if evidence == "pr":  # someone opened a PR, their clone did not sync yet
        team.gh.prs.append({"number": 9, "headRefName": B_BRANCH, "state": "OPEN"})
    else:  # someone pushed the branch
        git(team.a, "checkout", "-q", "-b", B_BRANCH)
        (team.a / "g.txt").write_text("g")
        commit(team.a, "wip: graph")
        git(team.a, "push", "-q", "origin", B_BRANCH)
        git(team.a, "checkout", "-q", "main")
    dropped: Plan = {"01": ("Foundations", [("1.1", "Parser", [("1.1.1", "pending", [])])])}
    _write_plan(team.a, dropped)
    commit(team.a, "plan: drop graph")
    git(team.a, "push", "-q", "origin", "main")
    git(team.b, "pull", "-q", "--ff-only", "origin", "main")  # no fetch of the branch
    assert team.sync(team.b) == 0
    assert team.card("1.2")["values"]["Status"] == "Planned"


def test_two_markers_of_one_task_with_two_branches_conflict(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    assert team.sync(team.a) == 0
    card = team.card("1.2")
    card["body"] += "\n" + project_sync.marker("Task", "1.2", "feat/other")
    team.gh.calls.clear()
    capsys.readouterr()
    assert team.sync(team.a) == 0
    assert "[WARN]" in capsys.readouterr().err
    assert team.gh.writes == [] and len(team.gh.items) == 5


def test_an_untracked_legacy_map_gets_its_ignore_file_back(team: Team) -> None:
    assert team.sync(team.a) == 0
    (team.a / MAP / ".gitignore").unlink()
    assert team.sync(team.a) == 0  # nothing to change: still made ignored again
    assert (team.a / MAP / ".gitignore").read_text() == "*\n"


# ── Codex review, round 4 ────────────────────────────────────────────────────


def test_a_merged_task_never_takes_back_a_card_renumbered_elsewhere() -> None:
    old = _unit("1.2", "Graph", branch="feat/1.2-graph", own=False, merged=True)
    moved = _card("G", "1.3", "Graph", branch="feat/1.3-graph")
    assert project_sync.may_rewrite(old, moved, lambda branch: False) is False
    same = _card("G", "1.2", "Graph", branch="feat/1.2-graph")
    assert project_sync.may_rewrite(old, same, lambda branch: False)


def test_a_task_the_base_replaced_under_the_same_id_is_superseded(team: Team) -> None:
    assert team.sync(team.b) == 0
    replaced: Plan = {
        "01": (
            "Foundations",
            [
                ("1.1", "Parser", [("1.1.1", "pending", [])]),
                ("1.2", "Cache", [("1.2.1", "pending", [])]),
            ],
        )
    }
    _write_plan(team.a, replaced)
    commit(team.a, "plan: cache instead of graph")
    git(team.a, "push", "-q", "origin", "main")
    git(team.b, "pull", "-q", "--ff-only", "origin", "main")
    assert team.sync(team.b) == 0
    assert team.titled("1.2 Graph")["values"]["Status"] == "Superseded"
    assert team.titled("1.2 Cache")["values"]["Status"] == "Planned"


@pytest.mark.parametrize("plan_id", ["1.2\x1b[31m", "1.2\x07"])
def test_control_characters_in_a_marker_make_no_card(plan_id: str) -> None:
    body = f"<!-- project-sync: Task {plan_id} -->"
    assert project_sync.card_of(project_sync.Item("X", "DI", "t", body, {})) is None
    fields: dict[str, project_sync.Value] = {"level": "Task", "plan id": plan_id}
    assert project_sync.card_of(project_sync.Item("X", "DI", "t", "", fields)) is None
