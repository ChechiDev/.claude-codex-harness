"""A task that leaves the plan before anybody started it leaves the Project too, under
the same proofs as a planned subtask (user decision, 2026-12-29). One subtask of it
started, touched by hand or in doubt keeps the task's card. Phases stay Superseded.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import _plan_seal as seal
import project_sync
import pytest
from test_project_sync import TaskSpec, _write_plan, _write_plan_sync
from test_project_sync_delete import (
    FULL,
    GRAPH,
    ITERATION,
    _deletes,
    _ids,
    _plan,
    _replan,
    _seal,
    _status,
    _touch,
    _touch_field,
)
from test_project_sync_team import MAP, Plan, Team, commit, git, make_team, set_status

RENDER: TaskSpec = ("1.3", "Render", [])  # not broken down yet: no subtasks
B_BRANCH = "feat/1.2-graph"
Touch = Callable[[Team, dict[str, Any]], None]


@pytest.fixture
def team(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Team:
    """A on main, the plan approved, pushed and mirrored: 1.1, 1.2 (one subtask), 1.3."""
    team = make_team(tmp_path, monkeypatch)
    git(team.a, "checkout", "-q", "main")
    _publish(team, _plan(FULL, GRAPH, RENDER), "plan: all")
    assert team.sync(team.a) == 0
    return team


def _publish(team: Team, plan: Plan, message: str = "plan: re-plan") -> None:
    _replan(team.a, plan, message)
    git(team.a, "push", "-q", "origin", "main")


def _pull(root: Path) -> None:
    git(root, "pull", "-q", "--ff-only", "origin", "main")


# ── deleted ──────────────────────────────────────────────────────────────────


def test_a_dropped_task_goes_with_its_planned_subtasks(team: Team) -> None:
    gone = [team.card(i)["id"] for i in ("1.2", "1.2.1")]
    _publish(team, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    assert _ids(team) == ["01", "1.1", "1.1.1", "1.1.2", "1.3"]
    assert not any((team.a / MAP / f"{item}.json").exists() for item in gone)
    team.gh.calls.clear()
    assert team.sync(team.a) == 0
    assert team.gh.writes == []


def test_a_dropped_task_without_subtasks_goes(team: Team) -> None:
    _publish(team, _plan(FULL, GRAPH))
    assert team.sync(team.a) == 0
    assert "1.3" not in _ids(team)


def test_a_dry_run_names_the_task_and_its_subtask(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    _publish(team, _plan(FULL, RENDER))
    capsys.readouterr()
    assert team.sync(team.a, "--dry-run") == 0
    out = capsys.readouterr().out
    assert "(was Subtask 1.2.1: no longer" in out and "(was Task 1.2: no longer" in out
    assert _deletes(team) == []


def test_a_task_superseded_while_in_doubt_goes_once_it_is_clear(team: Team) -> None:
    _write_plan(team.a, _plan(FULL, RENDER))  # in the base, not approved yet
    commit(team.a, "plan: wip")
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    assert _status(team, "1.2") == "Superseded"
    _seal(team.a)
    commit(team.a, "plan: approved")
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    assert "1.2" not in _ids(team) and "1.2.1" not in _ids(team)


def test_a_card_whose_text_got_old_still_goes(team: Team) -> None:
    """The plan gave 1.2 one more subtask and only its owner may rewrite the card: it is
    still exactly as the mirror left it."""
    two: TaskSpec = ("1.2", "Graph", [*GRAPH[2], ("1.2.2", "pending", [])])
    _publish(team, _plan(FULL, two, RENDER), "plan: 1.2.2")
    assert team.sync(team.a) == 0
    assert "1.2.2" not in team.card("1.2")["body"]
    _publish(team, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    assert "1.2" not in _ids(team)


def test_a_dropped_phase_stays_and_its_unstarted_task_goes(team: Team) -> None:
    drawing: Plan = {"02": ("Drawing", [("2.1", "Canvas", [])])}
    both: Plan = {**_plan(FULL, GRAPH, RENDER), **drawing}
    _write_plan(team.a, both)
    _seal(team.a)
    entries = {k: v for k, v in seal.phase_entries(team.a, "02").items() if k.count("/") == 2}
    seal.write(seal.phase_manifest(team.a, "02"), entries)
    commit(team.a, "plan: two phases")
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    seal.phase_manifest(team.a, "02").unlink()
    _publish(team, _plan(FULL, GRAPH, RENDER))
    assert team.sync(team.a) == 0
    assert _status(team, "02") == "Superseded"
    assert "2.1" not in _ids(team)


# ── never deleted ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "touch",
    [
        _touch_field("Status", "In progress"),
        _touch_field("Gate", "task 1.2: TASK_APPROVED"),
        _touch_field("Rounds", 1.0),
        _touch_field("PR", "#5"),
        _touch_field("Started", "2026-12-01"),
        _touch_field("Finished", "2026-12-01"),
        _touch_field("Subtasks", "1/1"),
        _touch_field("Changelog", "yes"),
        _touch_field("Priority", "high"),
        _touch("archived", True),
        _touch("assignees", ["ana"]),
        _touch("other_nodes", [ITERATION]),
        _touch("title", "1.2 Graph (Ana: keep)"),
        _touch("body", "Ana: keep\n<!-- project-sync: Task 1.2 branch=feat/1.2-graph -->"),
    ],
    ids=[
        "status",
        "gate",
        "rounds",
        "pr",
        "started",
        "finished",
        "subtasks",
        "changelog",
        "field",
        "archived",
        "assignee",
        "iteration",
        "title",
        "body",
    ],
)
def test_a_task_with_work_or_a_human_touch_stays(team: Team, touch: Touch) -> None:
    card = team.card("1.2")
    touch(team, card)
    _publish(team, _plan(FULL, RENDER))
    for _ in range(2):
        assert team.sync(team.a) == 0
        assert card["id"] in team.gh.items


@pytest.mark.parametrize(
    "touch",
    [
        _touch_field("Status", "In progress"),
        _touch_field("Status", "Done"),
        _touch_field("Gate", "plan 1.2.1: PLAN_APPROVED"),
        _touch_field("Started", "2026-12-01"),
        _touch("assignees", ["ana"]),
    ],
    ids=["started", "done", "gate", "date", "assignee"],
)
def test_one_subtask_with_work_keeps_its_task(team: Team, touch: Touch) -> None:
    touch(team, team.card("1.2.1"))
    _publish(team, _plan(FULL, RENDER))
    for _ in range(2):
        assert team.sync(team.a) == 0
        assert _deletes(team) == []
        assert {"1.2", "1.2.1"} <= set(_ids(team))


def test_a_subtask_github_did_not_delete_keeps_its_task(team: Team) -> None:
    team.gh.fail_delete = True
    _publish(team, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    assert [c for c in _deletes(team) if team.card("1.2")["id"] in " ".join(c)] == []
    assert _status(team, "1.2") == "Superseded"


def test_a_subtask_card_that_lost_its_marker_keeps_its_task(team: Team) -> None:
    team.card("1.2.1")["body"] = "turned into an issue"
    _publish(team, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.2") == "Superseded"


@pytest.mark.parametrize("known", [True, False], ids=["map", "title"])
def test_a_subtask_card_nobody_can_read_keeps_its_task(team: Team, known: bool) -> None:
    """No marker and no Plan ID: this clone's map, or its title, still says whose it is."""
    card = team.card("1.2.1")
    card["body"] = "mine now"
    card["values"].pop("Plan ID")
    if known:
        card["title"] = "Something else"
    else:
        (team.a / MAP / f"{card['id']}.json").unlink()
    _publish(team, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.2") == "Superseded"


def test_a_task_somebody_pushed_a_branch_for_stays(team: Team) -> None:
    """B started 1.2 and pushed; A never fetched it and no card shows it."""
    _pull(team.b)
    git(team.b, "checkout", "-q", "-b", B_BRANCH)
    set_status(team.b, "1.2.1", "in_progress")
    commit(team.b, "wip")
    git(team.b, "push", "-q", "origin", B_BRANCH)
    _publish(team, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.2") == "Planned"


@pytest.mark.parametrize("kept", [True, False], ids=["branch", "reflog"])
def test_work_git_has_and_no_card_shows_keeps_them(team: Team, kept: bool) -> None:
    """1.2.1 was started and committed here; the sync never told the Project."""
    name = "scratch"  # not the task's branch: nothing else says it was begun
    git(team.a, "checkout", "-q", "-b", name)
    set_status(team.a, "1.2.1", "in_progress")
    commit(team.a, "wip")
    git(team.a, "checkout", "-q", "main")
    if not kept:
        git(team.a, "branch", "-q", "-D", name)
    _publish(team, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and {"1.2", "1.2.1"} <= set(_ids(team))


def test_a_task_the_base_still_has_waits(team: Team) -> None:
    """Dropped on a branch only: the clones on the base's plan would make it again."""
    git(team.a, "checkout", "-q", "-b", "feat/1.1-parser")
    _replan(team.a, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.2") == "Planned"


def test_a_plan_not_approved_deletes_no_task(team: Team) -> None:
    _write_plan(team.a, _plan(FULL, RENDER))
    commit(team.a, "wip: plan")
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.2") == "Superseded"


@pytest.mark.parametrize("broken", ["remote", "ls-remote", "log", "show", "for-each-ref"])
def test_a_git_failure_deletes_no_task(
    team: Team, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    git(team.a, "remote", "set-head", "origin", "main")
    _publish(team, _plan(FULL, RENDER))
    real = project_sync.GitFacts._run

    def flaky(self: project_sync.GitFacts, *args: str) -> str | None:
        return None if args[0] == broken else real(self, *args)

    monkeypatch.setattr(project_sync.GitFacts, "_run", flaky)
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


def test_an_entry_from_before_has_no_proof(team: Team) -> None:
    """The map of the earlier release kept no fingerprint of a task."""
    card = team.card("1.2")
    card["values"]["Status"] = "Superseded"
    path = team.a / MAP / f"{card['id']}.json"
    old = {**json.loads(path.read_text()), "superseded": True}
    path.write_text(json.dumps({k: v for k, v in old.items() if k not in ("digest", "planned")}))
    _publish(team, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    assert card["id"] in team.gh.items and _status(team, "1.2") == "Superseded"


def test_an_older_checkout_of_its_own_branch_does_not_forget_it_was_started(team: Team) -> None:
    """Somebody moved 1.2 in the web; its own branch superseded it, then, a commit behind,
    made it Planned again. The branch is gone when the base drops it for good."""
    team.card("1.2")["values"]["Status"] = "In progress"
    _publish(team, _plan(FULL, RENDER))
    git(team.a, "checkout", "-q", "-b", B_BRANCH)
    assert team.sync(team.a) == 0
    assert _status(team, "1.2") == "Superseded"
    git(team.a, "reset", "-q", "--hard", "HEAD~1")
    assert team.sync(team.a) == 0
    assert _status(team, "1.2") == "Planned"
    git(team.a, "checkout", "-q", "main")
    git(team.a, "branch", "-q", "-D", B_BRANCH)
    for _ in range(2):
        assert team.sync(team.a) == 0
        assert _status(team, "1.2") == "Superseded"


# ── nobody brings it back ────────────────────────────────────────────────────


@pytest.mark.parametrize("fetched", [True, False])
def test_a_clone_behind_does_not_make_the_task_again(
    team: Team, capsys: pytest.CaptureFixture[str], fetched: bool
) -> None:
    _pull(team.b)
    git(team.b, "checkout", "-q", "-b", "feat/9.9-other")  # its plan: before the drop
    _publish(team, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    if fetched:
        git(team.b, "fetch", "-q", "origin")
    capsys.readouterr()
    assert team.sync(team.b) == 0
    assert "1.2" not in _ids(team) and "1.2.1" not in _ids(team)
    assert "project-sync: 1.2 has no card" in capsys.readouterr().out


def test_a_clone_from_before_the_plan_does_not_make_it_again(team: Team) -> None:
    """B's base has no plan at all yet; its branch carries the plan that had 1.2."""
    plan = "feature_list.json"
    git(team.b, "fetch", "-q", "origin")
    first = git(team.a, "rev-list", "--max-parents=0", "HEAD").strip()
    git(team.b, "checkout", "-q", "-b", "feat/9.9-other", "origin/main")
    _publish(team, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    git(team.b, "update-ref", "refs/remotes/origin/main", _without(team.b, first, plan))
    assert team.sync(team.b) == 0
    assert "1.2" not in _ids(team)


def _without(root: Path, commit_id: str, path: str) -> str:
    """A commit like <commit_id> with no <path>."""
    git(root, "checkout", "-q", "--detach", commit_id)
    git(root, "rm", "-q", "--cached", path)
    git(root, "commit", "-qm", "before the plan")
    made = git(root, "rev-parse", "HEAD").strip()
    git(root, "checkout", "-q", "-f", "feat/9.9-other")
    return made


def test_a_new_task_of_a_branch_still_gets_its_card(team: Team) -> None:
    git(team.a, "checkout", "-q", "-b", "feat/1.1-parser")
    _replan(team.a, _plan(FULL, GRAPH, RENDER, ("1.4", "Export", [("1.4.1", "pending", [])])))
    assert team.sync(team.a) == 0
    assert {"1.4", "1.4.1"} <= set(_ids(team))


def test_a_missing_task_card_of_the_base_is_still_made(team: Team) -> None:
    for plan_id in ("1.2.1", "1.2"):
        team.gh.items.pop(team.card(plan_id)["id"])
    assert team.sync(team.a) == 0
    assert {"1.2", "1.2.1"} <= set(_ids(team))


def test_a_clone_behind_a_renamed_phase_does_not_make_it_again(team: Team) -> None:
    """Its phase has no card by that name any more: the task is still not a new one."""
    _pull(team.b)
    git(team.b, "checkout", "-q", "-b", "feat/9.9-other")
    _publish(team, {"01": ("Basics", [("1.1", "Parser", FULL), RENDER])})
    assert team.sync(team.a) == 0
    assert "1.2" not in _ids(team)
    old = [i for i, card in team.gh.items.items() if "Foundations" in card["title"]]
    for item in old:
        del team.gh.items[item]
    assert team.sync(team.b) == 0
    assert "1.2" not in _ids(team) and "1.2.1" not in _ids(team)


def test_a_clone_whose_plan_has_no_card_left_makes_none(team: Team) -> None:
    """Every unit of its plan was dropped or renamed since."""
    _pull(team.b)
    git(team.b, "checkout", "-q", "-b", "feat/9.9-other")
    _publish(team, {"01": ("Basics", [("1.1", "Lexer", [])])})
    assert team.sync(team.a) == 0
    team.gh.items = {i: c for i, c in team.gh.items.items() if "Lexer" in c["title"]}
    assert team.sync(team.b) == 0
    assert not {"1.2", "1.3", "1.2.1"} & set(_ids(team))


def test_a_pr_beyond_the_list_is_asked_for(team: Team, monkeypatch: pytest.MonkeyPatch) -> None:
    """gh lists its latest 1000 PRs: 1.2's is older, and its branch is gone."""
    old = {"number": 5, "headRefName": B_BRANCH, "state": "CLOSED"}
    others = [{"number": n, "headRefName": f"x/{n}", "state": "CLOSED"} for n in range(6, 1006)]
    team.gh.prs = [*others, old]
    real = team.gh._pr_list

    def capped(args: list[str]) -> project_sync.Result:
        res = real(args)
        return project_sync.Result(0, json.dumps(json.loads(res.stdout)[:1000]), "")

    monkeypatch.setattr(team.gh, "_pr_list", capped)
    _publish(team, _plan(FULL, RENDER))
    assert team.sync(team.a) == 0
    assert "1.2" in _ids(team)


def test_a_planned_task_does_not_start_with_the_work_of_another(team: Team) -> None:
    """1.2 was other work, closed, before the re-plan gave the number to Cache."""
    spec = team.a / "docs/plan/phase-01-p01/1.2.1-s.md"
    set_status(team.a, "1.2.1", "done")
    commit(team.a, "feat: graph [1.2.1]")
    _write_plan(team.a, _plan(FULL, ("1.2", "Cache", [("1.2.1", "pending", [])]), RENDER))
    spec.write_text(spec.read_text().replace("# 1.2.1 Sub 1.2.1", "# 1.2.1 Store"))
    _write_plan_sync(team.a)
    _seal(team.a)
    commit(team.a, "plan: cache")
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    assert "Started" not in team.titled("1.2 Cache")["values"]
