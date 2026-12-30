"""A planned subtask that leaves the plan leaves the Project too: its card is deleted,
not kept as Superseded (user decision, 2026-12-28).

A deletion cannot be undone, so it needs proof: the subtask was never started, nobody
touched its card, the approved plan of this checkout dropped it (git shows it), and
this checkout is not behind origin. Anything short of that keeps today's behaviour
(Superseded, or left alone). Phases are never deleted; tasks: test_project_sync_delete_tasks.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import _plan_seal as seal
import project_sync
import pytest
from test_project_sync import PROJECT_TOML, FakeGitHub, TaskSpec, _write_plan, _write_plan_sync
from test_project_sync_team import (
    A_BRANCH,
    MAP,
    Plan,
    Team,
    commit,
    git,
    make_team,
    set_status,
)

FULL: list[tuple[str, str, list[str]]] = [("1.1.1", "pending", []), ("1.1.2", "pending", [])]
GRAPH: TaskSpec = ("1.2", "Graph", [("1.2.1", "pending", [])])


def _plan(parser: list[tuple[str, str, list[str]]], *others: TaskSpec) -> Plan:
    return {"01": ("Foundations", [("1.1", "Parser", parser), *(others or (GRAPH,))])}


def _seal(root: Path) -> None:
    """Every level approved and sealed as the gates leave it (this very plan)."""
    progress = root / "progress"
    for old in progress.glob("plan_task_*.sha256"):
        old.unlink()
    seal.write(seal.roadmap_manifest(root), seal.roadmap_entries(root))
    seal.write(
        seal.phase_manifest(root, "01"),
        {k: v for k, v in seal.phase_entries(root, "01").items() if k.count("/") == 2},
    )
    for tid in ("1.1", "1.2", "1.3"):
        if entries := seal.task_entries(root, tid):
            seal.write(seal.task_manifest(root, tid), entries)


def _replan(root: Path, plan: Plan, message: str = "plan: re-plan") -> None:
    _write_plan(root, plan)
    _seal(root)
    if message:
        commit(root, message)


@pytest.fixture
def team(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Team:
    """A on 1.1's branch, its two subtasks approved, committed, pushed and mirrored."""
    team = make_team(tmp_path, monkeypatch)
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    _replan(team.a, _plan(FULL), "plan: kickoff 1.1")
    assert team.sync(team.a) == 0
    return team


def _push(team: Team, root: Path | None = None) -> None:
    git(root or team.a, "push", "-q", "-u", "origin", A_BRANCH)


def _ids(team: Team) -> list[str]:
    return sorted(str(i["values"].get("Plan ID")) for i in team.gh.items.values())


def _status(team: Team, plan_id: str) -> str:
    return str(team.card(plan_id)["values"]["Status"])


def _deletes(team: Team) -> list[list[str]]:
    return [c for c in team.gh.calls if c[1:3] == ["project", "item-delete"]]


# ── deleted ──────────────────────────────────────────────────────────────────


def test_a_dropped_planned_subtask_is_deleted(team: Team) -> None:
    gone = team.card("1.1.2")["id"]
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _ids(team) == ["01", "1.1", "1.1.1", "1.2", "1.2.1"]
    assert not (team.a / MAP / f"{gone}.json").exists()
    team.gh.calls.clear()
    assert team.sync(team.a) == 0
    assert team.gh.writes == []


def test_a_drop_approved_but_not_committed_yet_is_deleted(team: Team) -> None:
    """The gates sync before the close commits the re-plan."""
    _replan(team.a, _plan(FULL[:1]), "")
    assert team.sync(team.a) == 0
    assert "1.1.2" not in _ids(team)


def test_a_subtask_never_committed_is_deleted_too(team: Team) -> None:
    _replan(team.a, _plan([*FULL, ("1.1.3", "pending", [])]), "")
    assert team.sync(team.a) == 0
    assert "1.1.3" in _ids(team)
    _replan(team.a, _plan(FULL), "")
    assert team.sync(team.a) == 0
    assert "1.1.3" not in _ids(team)


def test_a_card_superseded_while_in_doubt_is_deleted_once_it_is_clear(team: Team) -> None:
    _write_plan(team.a, _plan(FULL[:1]))  # not approved yet
    assert team.sync(team.a) == 0
    assert _status(team, "1.1.2") == "Superseded"
    _seal(team.a)
    commit(team.a, "plan: re-plan")
    git(team.a, "push", "-q", "origin", A_BRANCH)
    assert team.sync(team.a) == 0
    assert "1.1.2" not in _ids(team)


def test_a_dry_run_says_it_and_deletes_nothing(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    _replan(team.a, _plan(FULL[:1]))
    capsys.readouterr()
    assert team.sync(team.a, "--dry-run") == 0
    assert "would delete item" in capsys.readouterr().out
    assert "1.1.2" in _ids(team)


def test_after_the_merge_the_base_deletes_what_it_dropped(team: Team) -> None:
    """The base had 1.2.1 (planned, nobody started 1.2) and drops it."""
    git(team.b, "checkout", "-q", "main")
    assert team.sync(team.b) == 0
    git(team.a, "checkout", "-q", "main")
    two: TaskSpec = ("1.2", "Graph", [("1.2.2", "pending", [])])
    _replan(team.a, _plan(FULL[:1], two))
    git(team.a, "push", "-q", "origin", "main")
    git(team.b, "pull", "-q", "--ff-only", "origin", "main")
    assert team.sync(team.b) == 0
    assert "1.2.1" not in _ids(team) and "1.2.2" in _ids(team)


# ── never deleted ────────────────────────────────────────────────────────────


def _touch_field(name: str, value: Any) -> Callable[[Team, dict[str, Any]], None]:
    def touch(team: Team, card: dict[str, Any]) -> None:
        if name not in {f["name"] for f in team.gh.fields}:
            team.gh.fields.append({"id": f"F_{name}", "name": name, "dataType": "TEXT"})
        card["values"][name] = value

    return touch


def _touch(key: str, value: Any) -> Callable[[Team, dict[str, Any]], None]:
    return lambda team, card: card.__setitem__(key, value)


ITERATION = {"__typename": "ProjectV2ItemFieldIterationValue"}


@pytest.mark.parametrize(
    "touch",
    [
        _touch_field("Status", "In progress"),
        _touch_field("Status", "Done"),
        _touch_field("Gate", "code 1.1.2: CHANGES_REQUESTED"),
        _touch_field("Rounds", 1.0),
        _touch_field("PR", "#5"),
        _touch_field("Finished", "2026-12-01"),
        _touch_field("Priority", "high"),  # a field of the human's
        _touch_field("Subtasks", "1/2"),  # the mirror's, but never on a subtask
        _touch_field("Area", "Core"),  # the mirror's only with areas configured
        _touch("archived", True),
        _touch("assignees", ["ana"]),
        _touch("other_nodes", [ITERATION]),
    ],
    ids=[
        "started",
        "done",
        "gate",
        "rounds",
        "pr",
        "finished",
        "field",
        "subtasks",
        "area",
        "archived",
        "assignee",
        "iteration",
    ],
)
def test_a_card_with_work_or_a_human_touch_is_superseded(
    team: Team, touch: Callable[[Team, dict[str, Any]], None]
) -> None:
    touch(team, team.card("1.1.2"))
    _replan(team.a, _plan(FULL[:1]))
    for _ in range(2):  # nor by the next run, which finds it Superseded
        assert team.sync(team.a) == 0
        assert _deletes(team) == []
        assert _status(team, "1.1.2") == "Superseded"


@pytest.mark.parametrize("where", ["below", "inside", "title"])
def test_a_text_edited_by_hand_keeps_the_card(team: Team, where: str) -> None:
    card = team.card("1.1.2")
    if where == "below":
        card["body"] += "\n\nAna: please keep this idea"
    elif where == "inside":
        card["body"] = card["body"].replace("**Depends on:**", "Ana: keep it.\n\n**Depends on:**")
    else:
        card["title"] += " (Ana: keep)"
    _replan(team.a, _plan(FULL[:1]))
    for _ in range(2):
        assert team.sync(team.a) == 0
        assert _deletes(team) == []


def test_a_card_of_an_earlier_release_has_no_proof_and_stays(team: Team) -> None:
    """Its map entry has no fingerprint: nobody can tell whether it was touched."""
    card = team.card("1.1.2")
    card["values"]["Status"] = "Superseded"
    path = team.a / MAP / f"{card['id']}.json"
    old = {**json.loads(path.read_text()), "superseded": True}
    path.write_text(json.dumps({k: v for k, v in old.items() if k not in ("digest", "planned")}))
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.1.2") == "Superseded"


@pytest.mark.parametrize(("key", "value"), [("assignees", ["ana"]), ("archived", True)])
def test_a_card_touched_right_before_the_deletion_stays(team: Team, key: str, value: Any) -> None:
    team.gh.before_delete = lambda item: item.__setitem__(key, value)
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and "1.1.2" in _ids(team)


@pytest.mark.parametrize("pushed", [True, False])
def test_an_older_checkout_deletes_nothing(team: Team, pushed: bool) -> None:
    """HEAD goes back to before 1.1.2 existed: it was not dropped there."""
    if pushed:
        _push(team)
    git(team.a, "reset", "-q", "--hard", "origin/main")
    _seal(team.a)
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and "1.1.2" in _ids(team)


def test_a_clone_behind_its_branch_deletes_nothing(team: Team) -> None:
    """The same person's second machine: origin has the branch further along."""
    _push(team)
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", A_BRANCH)
    assert team.sync(team.b) == 0
    (team.a / "note.txt").write_text("x")
    commit(team.a, "note")
    git(team.a, "push", "-q", "origin", A_BRANCH)
    _replan(team.b, _plan(FULL[:1]))
    assert team.sync(team.b) == 0
    assert _deletes(team) == [] and "1.1.2" in _ids(team)


def test_a_plan_not_approved_deletes_nothing(team: Team) -> None:
    _write_plan(team.a, _plan(FULL[:1]))  # edited after its seal, no gate yet
    commit(team.a, "wip: plan")
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.1.2") == "Superseded"


def test_a_plan_without_seals_deletes_nothing(team: Team) -> None:
    _replan(team.a, _plan(FULL[:1]), "")
    for path in (team.a / "progress").glob("*.sha256"):
        path.unlink()
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


def test_an_empty_plan_deletes_nothing(team: Team) -> None:
    _write_plan(team.a, {})
    commit(team.a, "oops")
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


def test_a_drop_not_pushed_waits_while_origin_still_lists_it(team: Team) -> None:
    """The branch is on origin: a second clone of it would make the card again."""
    _push(team)
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", A_BRANCH)
    _replan(team.a, _plan(FULL[:1]))
    for root in (team.a, team.b, team.a):
        assert team.sync(root) == 0
    assert _deletes(team) == [] and _ids(team).count("1.1.2") == 1
    _push(team)
    assert team.sync(team.a) == 0
    assert "1.1.2" not in _ids(team)


def test_the_base_with_that_subtask_under_another_number_keeps_it(team: Team) -> None:
    git(team.a, "checkout", "-q", "main")
    moved: TaskSpec = ("1.3", "Parser", [("1.3.2", "pending", [])])
    _write_plan(team.a, {"01": ("Foundations", [("1.1", "Lexer", []), GRAPH, moved])})
    path = team.a / "docs/plan/phase-01-p01/1.3.2-s.md"
    path.write_text(path.read_text().replace("# 1.3.2 Sub 1.3.2", "# 1.3.2 Sub 1.1.2"))
    _write_plan_sync(team.a)
    commit(team.a, "plan: renumber")
    git(team.a, "push", "-q", "origin", "main")
    git(team.a, "checkout", "-q", A_BRANCH)
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


def test_a_base_plan_with_broken_subtasks_is_unknown(team: Team) -> None:
    for broken in ("{}", '"x"', "0", "[3]"):
        text = (
            f'{{"phases": [], "features": [{{"id": "1.1", "title": "P", "subtasks": {broken}}}]}}'
        )
        assert project_sync.plan_units(text) is None, broken
    git(team.a, "checkout", "-q", "main")
    data = json.loads((team.a / "feature_list.json").read_text())
    data["features"][0]["subtasks"] = {}
    (team.a / "feature_list.json").write_text(json.dumps(data))
    commit(team.a, "oops")
    git(team.a, "push", "-q", "origin", "main")
    git(team.a, "checkout", "-q", A_BRANCH)
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


@pytest.mark.parametrize(
    "broken", ["remote", "ls-remote", "log", "show", "rev-parse", "merge-base"]
)
def test_a_git_failure_is_never_a_proof(
    team: Team, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    _push(team)
    _replan(team.a, _plan(FULL[:1]))
    _push(team)
    real = project_sync.GitFacts._run

    def flaky(self: project_sync.GitFacts, *args: str) -> str | None:
        return None if args[0] == broken else real(self, *args)

    monkeypatch.setattr(project_sync.GitFacts, "_run", flaky)
    # without rev-parse nobody can tell a repository from a folder: the sync stops
    assert team.sync(team.a) == (1 if broken == "rev-parse" else 0)
    assert _deletes(team) == []


def test_a_clone_that_never_had_the_card_deletes_nothing(team: Team) -> None:
    _replan(team.a, _plan(FULL[:1]))
    _push(team)
    fresh = team.clone("C")
    git(fresh, "checkout", "-q", A_BRANCH)
    assert team.sync(fresh) == 0
    assert _deletes(team) == [] and _status(team, "1.1.2") == "Planned"


def test_another_persons_live_subtask_is_never_deleted(team: Team) -> None:
    """The base drops 1.2.1 while B works on 1.2 on its pushed branch."""
    git(team.a, "checkout", "-q", "main")
    assert team.sync(team.a) == 0
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph")
    set_status(team.b, "1.2.1", "in_progress")
    commit(team.b, "wip")
    git(team.b, "push", "-q", "origin", "feat/1.2-graph")
    two: TaskSpec = ("1.2", "Graph", [("1.2.2", "pending", [])])
    _replan(team.a, _plan(FULL[:1], two))
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    assert "1.2.1" in _ids(team) and _deletes(team) == []


def test_while_the_base_still_has_it_the_card_waits(team: Team) -> None:
    """Deleted on the branch only: the other clones, on the base's plan, would create
    it again."""
    git(team.a, "checkout", "-q", "main")
    git(team.a, "merge", "-q", "--ff-only", A_BRANCH)
    git(team.a, "push", "-q", "origin", "main")
    git(team.a, "checkout", "-q", A_BRANCH)
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.1.2") == "Superseded"


def test_outside_git_it_is_superseded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "solo"
    root.mkdir()
    _write_plan(root, _plan(FULL))
    (root / "harness.toml").write_text(PROJECT_TOML)
    monkeypatch.chdir(root)
    gh = FakeGitHub()
    assert project_sync.main([], runner=gh) == 0
    _write_plan(root, _plan(FULL[:1]))
    assert project_sync.main([], runner=gh) == 0
    assert [i["values"]["Status"] for i in gh.by_plan_id("1.1.2")] == ["Superseded"]


def test_a_refused_deletion_only_warns(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    team.gh.fail_delete = True
    _replan(team.a, _plan(FULL[:1]))
    capsys.readouterr()
    assert team.sync(team.a) == 0
    err = capsys.readouterr().err
    assert "[WARN]" in err and "not deleted" in err
    assert "1.1.2" in _ids(team)


# ── nobody brings it back ────────────────────────────────────────────────────


def test_a_clone_behind_its_own_branch_does_not_recreate_it(team: Team) -> None:
    _push(team)
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", A_BRANCH)
    _replan(team.a, _plan(FULL[:1]))
    _push(team)
    assert team.sync(team.a) == 0
    assert team.sync(team.b) == 0  # B has not pulled: its plan still lists 1.1.2
    assert "1.1.2" not in _ids(team)
    git(team.b, "pull", "-q", "--ff-only")
    assert team.sync(team.b) == 0
    assert "1.1.2" not in _ids(team)


def test_a_clone_on_an_older_base_does_not_recreate_it(team: Team) -> None:
    git(team.a, "checkout", "-q", "main")
    assert team.sync(team.a) == 0
    two: TaskSpec = ("1.2", "Graph", [("1.2.2", "pending", [])])
    _replan(team.a, _plan(FULL[:1], two))
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    assert "1.2.1" not in _ids(team)
    git(team.b, "checkout", "-q", "-b", "feat/9.9-other")  # B: the base before the drop
    assert team.sync(team.b) == 0
    assert "1.2.1" not in _ids(team)
    git(team.b, "fetch", "-q", "origin")  # the base is known now, B's branch still old
    assert team.sync(team.b) == 0
    assert "1.2.1" not in _ids(team)


def test_a_missing_subtask_card_of_the_base_is_still_created(team: Team) -> None:
    team.gh.items.pop(team.card("1.2.1")["id"])
    assert team.sync(team.b) == 0
    assert "1.2.1" in _ids(team)


def test_a_changelog_value_set_by_hand_keeps_the_card(team: Team) -> None:
    (team.a / ".harness").mkdir(exist_ok=True)
    (team.a / ".harness/changelog.json").write_text('{"finished": []}\n')
    commit(team.a, "chore: changelog")
    assert team.sync(team.a) == 0
    team.card("1.1.2")["values"]["Changelog"] = "yes"
    _replan(team.a, _plan(FULL[:1]))
    for _ in range(2):
        assert team.sync(team.a) == 0
        assert _deletes(team) == []


@pytest.mark.parametrize("fetched", [True, False])
def test_a_clone_that_carries_the_branch_does_not_recreate_what_it_dropped(
    team: Team, fetched: bool
) -> None:
    """B's own task grew out of A's branch, which later dropped 1.1.2."""
    _push(team)
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph", f"origin/{A_BRANCH}")
    _replan(team.a, _plan(FULL[:1]))
    _push(team)
    assert team.sync(team.a) == 0
    assert "1.1.2" not in _ids(team)
    if fetched:
        git(team.b, "fetch", "-q", "origin")
    assert team.sync(team.b) == 0
    assert "1.1.2" not in _ids(team)


def test_origin_not_answering_makes_no_missing_card(
    team: Team, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gone = team.card("1.1.2")["id"]
    del team.gh.items[gone]
    monkeypatch.setattr(project_sync.GitFacts, "origin_tip", lambda *_: None)
    capsys.readouterr()
    assert team.sync(team.a) == 0
    assert "1.1.2" not in _ids(team)
    assert "[SKIP]" in capsys.readouterr().out
    monkeypatch.undo()
    team.monkeypatch.chdir(team.a)
    assert team.sync(team.a) == 0
    assert "1.1.2" in _ids(team)  # origin answers and has nothing newer


def test_a_plan_with_a_subtask_without_its_title_is_unknown() -> None:
    for title in ("", ', "title": null', ', "title": 3', ', "title": " "'):
        sub = f'{{"id": "1.1.2"{title}}}'
        text = f'{{"phases": [], "features": [{{"id": "1.1", "title": "P", "subtasks": [{sub}]}}]}}'
        assert project_sync.plan_units(text) is None, title


def test_a_phase_emptied_without_approval_deletes_nothing(team: Team) -> None:
    """Its task, specs and seals are gone; the other phase is still sealed."""
    other: TaskSpec = ("2.1", "Render", [("2.1.1", "pending", [])])
    both: Plan = {**_plan(FULL), "02": ("Drawing", [other])}
    git(team.a, "checkout", "-q", "main")
    _write_plan(team.a, both)
    _seal(team.a)
    seal.write(
        seal.phase_manifest(team.a, "02"),
        {k: v for k, v in seal.phase_entries(team.a, "02").items() if k.count("/") == 2},
    )
    commit(team.a, "plan: two phases")
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    _write_plan(team.a, {**both, "02": ("Drawing", [])})
    seal.phase_manifest(team.a, "02").unlink()
    commit(team.a, "plan: wip")
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and "2.1.1" in _ids(team)


def test_a_closed_task_whose_branch_plans_it_again_keeps_the_card(team: Team) -> None:
    """The base once had 1.2.1 and dropped it; 1.2's branch on origin has it back."""
    git(team.a, "checkout", "-q", "main")
    assert team.sync(team.a) == 0
    team.card("1.2")["values"]["Status"] = "Closed"
    git(team.a, "checkout", "-q", "-b", "feat/1.2-graph")
    git(team.a, "push", "-q", "origin", "feat/1.2-graph")
    git(team.a, "checkout", "-q", "main")
    _replan(team.a, _plan(FULL[:1], ("1.2", "Graph", [("1.2.2", "pending", [])])))
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and "1.2.1" in _ids(team)


def test_a_shallow_clone_deletes_nothing(team: Team, monkeypatch: pytest.MonkeyPatch) -> None:
    _replan(team.a, _plan(FULL[:1]))
    real = project_sync.GitFacts._run

    def shallow(self: project_sync.GitFacts, *args: str) -> str | None:
        return "true\n" if "--is-shallow-repository" in args else real(self, *args)

    monkeypatch.setattr(project_sync.GitFacts, "_run", shallow)
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


@pytest.mark.parametrize("broken", ["show", "log"])
def test_a_git_failure_makes_no_missing_card(
    team: Team, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    """On 1.2's branch, 1.1.2 has no card: deleted by a newer plan, for all this run knows."""
    git(team.a, "checkout", "-q", "-b", "feat/1.2-graph")
    del team.gh.items[team.card("1.1.2")["id"]]
    real = project_sync.GitFacts._run

    def flaky(self: project_sync.GitFacts, *args: str) -> str | None:
        return None if args[0] == broken else real(self, *args)

    monkeypatch.setattr(project_sync.GitFacts, "_run", flaky)
    assert team.sync(team.a) == 0
    assert "1.1.2" not in _ids(team)


@pytest.mark.parametrize("pruned", [True, False])
def test_an_old_checkout_of_a_merged_branch_does_not_recreate_it(team: Team, pruned: bool) -> None:
    """1.1's branch dropped 1.1.2, was merged and deleted on origin; B is still on it."""
    _push(team)
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", A_BRANCH)
    _replan(team.a, _plan(FULL[:1]))
    _push(team)
    assert team.sync(team.a) == 0
    git(team.a, "checkout", "-q", "main")
    git(team.a, "merge", "-q", "--no-ff", A_BRANCH, "-m", "Merge 1.1")
    git(team.a, "push", "-q", "origin", "main", f":{A_BRANCH}")
    if pruned:
        git(team.b, "fetch", "-q", "--prune", "origin")
    assert team.sync(team.b) == 0
    assert "1.1.2" not in _ids(team)


def test_a_started_card_left_half_written_is_never_deleted(
    team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its first field write failed: GitHub shows no status, but the plan knew."""
    _replan(team.a, _plan([*FULL, ("1.1.3", "in_progress", [])]))
    real = team.gh._item_edit

    def flaky(args: list[str]) -> project_sync.Result:
        made = any(i["title"].startswith("1.1.3") for i in team.gh.items.values())
        return project_sync.Result(1, "", "HTTP 502") if made else real(args)

    monkeypatch.setattr(team.gh, "_item_edit", flaky)
    assert team.sync(team.a) == 1
    monkeypatch.setattr(team.gh, "_item_edit", real)
    half = [i for i in team.gh.items.values() if i["title"].startswith("1.1.3")]
    assert half and not half[0]["values"].get("Status")
    _replan(team.a, _plan(FULL))
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


def test_a_subtask_started_since_loses_its_fingerprint(team: Team) -> None:
    path = team.a / MAP / f"{team.card('1.1.2')['id']}.json"
    assert json.loads(path.read_text())["digest"]
    set_status(team.a, "1.1.2", "in_progress")
    assert team.sync(team.a) == 0
    assert json.loads(path.read_text())["digest"] == project_sync.STARTED


def test_unreadable_branches_are_no_proof(team: Team, monkeypatch: pytest.MonkeyPatch) -> None:
    _replan(team.a, _plan(FULL[:1]))
    git(team.a, "remote", "set-head", "origin", "main")
    real = project_sync.GitFacts._run

    def flaky(self: project_sync.GitFacts, *args: str) -> str | None:
        return None if args[0] == "for-each-ref" else real(self, *args)

    monkeypatch.setattr(project_sync.GitFacts, "_run", flaky)
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


def test_a_failing_git_never_turns_a_team_into_one_person(
    team: Team, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    real = project_sync.GitFacts._run

    def flaky(self: project_sync.GitFacts, *args: str) -> str | None:
        return None if "--is-inside-work-tree" in args else real(self, *args)

    monkeypatch.setattr(project_sync.GitFacts, "_run", flaky)
    team.gh.calls.clear()
    assert team.sync(team.a) != 0
    assert team.gh.writes == []


def test_a_squash_merged_branch_does_not_bring_it_back(team: Team) -> None:
    """B's task grew out of 1.1's branch; that branch dropped 1.1.2 and is gone."""
    _push(team)
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph", f"origin/{A_BRANCH}")
    _replan(team.a, _plan(FULL[:1]))
    _push(team)
    assert team.sync(team.a) == 0
    git(team.a, "checkout", "-q", "main")
    git(team.a, "merge", "-q", "--squash", A_BRANCH)
    commit(team.a, "feat: 1.1")
    team.gh.prs.append({"number": 5, "headRefName": A_BRANCH, "state": "MERGED"})
    git(team.a, "push", "-q", "origin", "main", f":{A_BRANCH}")
    git(team.b, "fetch", "-q", "origin")
    assert team.sync(team.b) == 0
    assert "1.1.2" not in _ids(team)


def test_one_failed_read_of_the_history_is_unknown(
    team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(team.a)
    facts = project_sync.GitFacts()
    assert facts.ever("Parser", "Sub 1.1.2", "HEAD") is True
    assert facts.ever("Parser", "No such", "HEAD") is False
    real = facts._run
    failed: list[tuple[str, ...]] = []

    def once(*args: str) -> str | None:
        if args[0] == "show" and not failed:
            failed.append(args)
            return None
        return real(*args)

    monkeypatch.setattr(facts, "_run", once)
    assert facts.ever("Parser", "Sub 1.1.2", "HEAD") is not False


def test_an_open_rename_not_approved_yet_deletes_nothing(team: Team) -> None:
    """The seals only warn about the spec whose plan gate is open: not a proof."""
    path = team.a / "docs/plan/phase-01-p01/1.1.2-s.md"
    set_status(team.a, "1.1.2", "in_progress")
    path.write_text(path.read_text().replace("# 1.1.2 Sub 1.1.2", "# 1.1.2 Another name"))
    _write_plan_sync(team.a)
    commit(team.a, "wip: rename")
    problems, warnings = seal.verify(team.a)
    assert not problems and warnings
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


@pytest.mark.parametrize("name", ["Phase", "Plan ID", "Level"])
def test_a_value_changed_by_hand_keeps_the_card(team: Team, name: str) -> None:
    team.card("1.1.2")["values"][name] = "Task" if name == "Level" else "77"
    _replan(team.a, _plan(FULL[:1]))
    for _ in range(2):
        assert team.sync(team.a) == 0
        assert _deletes(team) == []


def test_a_new_branch_from_an_old_base_does_not_recreate_it(team: Team) -> None:
    """main dropped 1.2.1; B starts 1.2 from the main it had, and has not fetched."""
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph")
    git(team.a, "checkout", "-q", "main")
    assert team.sync(team.a) == 0
    _replan(team.a, _plan(FULL[:1], ("1.2", "Graph", [("1.2.2", "pending", [])])))
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    assert "1.2.1" not in _ids(team)
    assert team.sync(team.b) == 0
    assert "1.2.1" not in _ids(team)


def test_a_second_unanswered_question_is_unknown_too(
    team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The branch had a PR, and the first question about it says it is not on origin."""
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph")
    _write_plan(team.b, _plan(FULL))
    commit(team.b, "plan: as 1.1's branch had it")
    del team.gh.items[team.card("1.1.2")["id"]]
    team.gh.prs.append({"number": 5, "headRefName": A_BRANCH, "state": "MERGED"})
    real = project_sync.GitFacts.origin_tip

    def flaky(self: project_sync.GitFacts, branch: str) -> str | None:
        return None if branch == A_BRANCH else real(self, branch)

    monkeypatch.setattr(project_sync.GitFacts, "dropped_on", lambda *_: False)
    monkeypatch.setattr(project_sync.GitFacts, "origin_tip", flaky)
    assert team.sync(team.b) == 0
    assert "1.1.2" not in _ids(team)


@pytest.mark.parametrize("title", ["Use @dataclass", "Wide   gap", "A (b) [c] *d* 1.5", 'Say "hi"'])
def test_any_title_is_found_in_the_history(team: Team, title: str) -> None:
    path = team.a / "docs/plan/phase-01-p01/1.1.2-s.md"
    path.write_text(path.read_text().replace("# 1.1.2 Sub 1.1.2", f"# 1.1.2 {title}"))
    _write_plan_sync(team.a)
    commit(team.a, "plan: title")
    team.monkeypatch.chdir(team.a)
    facts = project_sync.GitFacts()
    shown = project_sync.plan_unit("Subtask", {"id": "1.1.2", "title": title})[2]
    assert facts.ever("Parser", shown, "HEAD") is True
    assert not facts.never_committed(shown)


def test_an_old_checkout_of_a_squashed_branch_does_not_recreate_it(team: Team) -> None:
    """B is on 1.1's own branch, pushed without an upstream, squashed, deleted, pruned."""
    _push(team)
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", "--no-track", "-b", A_BRANCH, f"origin/{A_BRANCH}")
    _replan(team.a, _plan(FULL[:1]))
    _push(team)
    assert team.sync(team.a) == 0
    git(team.a, "checkout", "-q", "main")
    git(team.a, "merge", "-q", "--squash", A_BRANCH)
    commit(team.a, "feat: 1.1")
    team.gh.prs.append({"number": 5, "headRefName": A_BRANCH, "state": "MERGED"})
    git(team.a, "push", "-q", "origin", "main", f":{A_BRANCH}")
    git(team.b, "fetch", "-q", "--prune", "origin")
    assert team.sync(team.b) == 0
    assert "1.1.2" not in _ids(team)


def test_a_superseded_status_github_refused_is_no_proof(
    team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write failed, then a person set Superseded: it is their decision to keep it."""
    _write_plan(team.a, _plan(FULL[:1]))  # not approved yet: superseded, not deleted
    real = team.gh._item_edit
    monkeypatch.setattr(
        team.gh, "_item_edit", lambda _: project_sync.Result(1, "", "HTTP 502: server error")
    )
    assert team.sync(team.a) == 1
    monkeypatch.setattr(team.gh, "_item_edit", real)
    team.card("1.1.2")["values"]["Status"] = "Superseded"
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


def test_a_card_moved_by_hand_after_it_was_superseded_stays(team: Team) -> None:
    """Superseded while planned, then somebody takes it up again in the web."""
    _write_plan(team.a, _plan(FULL[:1]))  # not approved yet: superseded, not deleted
    assert team.sync(team.a) == 0
    team.card("1.1.2")["values"]["Status"] = "In progress"
    assert team.sync(team.a) == 0
    assert _status(team, "1.1.2") == "Superseded"
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


def _hand(team: Team, field: str, value: str) -> None:
    """Somebody touches 1.1.2 in the web."""
    team.card("1.1.2")["values"][field] = value


def test_an_older_checkout_of_its_own_branch_does_not_forget_it_was_started(team: Team) -> None:
    """Superseded while started; then its own branch, a commit behind, makes it Planned."""
    _hand(team, "Status", "In progress")
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _status(team, "1.1.2") == "Superseded"
    new = git(team.a, "rev-parse", "HEAD").strip()
    git(team.a, "reset", "-q", "--hard", "HEAD~1")
    assert team.sync(team.a) == 0
    assert _status(team, "1.1.2") == "Planned"
    git(team.a, "reset", "-q", "--hard", new)
    for _ in range(2):
        assert team.sync(team.a) == 0
        assert _deletes(team) == [] and _status(team, "1.1.2") == "Superseded"


@pytest.mark.parametrize(
    ("field", "value"),
    [("Status", "In progress"), ("Started", "2026-12-01")],
    ids=["status", "date"],
)
def test_a_card_seen_started_and_put_back_by_the_sync_stays(
    team: Team, field: str, value: str
) -> None:
    """The owner's sync writes the plan's values over it: that somebody began it is not lost."""
    _hand(team, field, value)
    assert team.sync(team.a) == 0
    assert _status(team, "1.1.2") == "Planned"
    assert "Started" not in team.card("1.1.2")["values"]
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.1.2") == "Superseded"


def test_a_subtask_the_plan_started_and_took_back_stays(team: Team) -> None:
    """Never committed, so only this clone's map remembers it."""
    set_status(team.a, "1.1.2", "in_progress")
    assert team.sync(team.a) == 0
    set_status(team.a, "1.1.2", "pending")
    assert team.sync(team.a) == 0
    assert _status(team, "1.1.2") == "Planned"
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.1.2") == "Superseded"


def test_a_run_cut_short_does_not_forget_it_was_started(
    team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It put the card back to Planned and died before the map's last write."""
    _hand(team, "Status", "In progress")
    real = project_sync.Sync._remember

    def cut(self: project_sync.Sync, unit: project_sync.Unit, *rest: Any) -> None:
        if unit.plan_id == "1.1.2":
            raise project_sync.SyncError("cut short")
        real(self, unit, *rest)

    with monkeypatch.context() as patch:
        patch.setattr(project_sync.Sync, "_remember", cut)
        assert team.sync(team.a) == 1
    assert _status(team, "1.1.2") == "Planned"
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == []


@pytest.mark.parametrize("twice", [False, True], ids=["not-in-the-plan", "ambiguous"])
def test_a_card_this_run_leaves_alone_is_still_seen_started(team: Team, twice: bool) -> None:
    """From another branch, whose plan lacks it, or with a copy of it in the Project."""
    if twice:
        team.gh.items["PVTI_copy"] = {**team.card("1.1.2"), "id": "PVTI_copy"}
        card = next(c for i, c in team.gh.items.items() if i != "PVTI_copy" and _is(c, "1.1.2"))
    else:
        git(team.a, "checkout", "-q", "-b", "feat/9.9-other", "origin/main")
        card = team.card("1.1.2")
    card["values"]["Status"] = "In progress"
    assert team.sync(team.a) == 0
    assert card["values"]["Status"] == "In progress"
    card["values"]["Status"] = "Planned"
    team.gh.items.pop("PVTI_copy", None)
    git(team.a, "checkout", "-q", A_BRANCH)
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.1.2") == "Superseded"


@pytest.mark.parametrize("why", ["ambiguous", "renamed-card", "waiting"])
def test_a_start_only_the_plan_shows_counts_though_the_run_skips_its_card(
    team: Team, why: str
) -> None:
    """1.1.2 starts and goes back, uncommitted, while the sync cannot tell its card."""
    card, title = team.card("1.1.2"), str(team.card("1.1.2")["title"])
    task = team.card("1.1")
    if why == "ambiguous":
        team.gh.items["PVTI_copy"] = {**card, "id": "PVTI_copy", "values": dict(card["values"])}
    elif why == "renamed-card":
        card["title"] = "1.1.2 Mine"
    else:
        team.gh.items["PVTI_copy"] = {**task, "id": "PVTI_copy", "values": dict(task["values"])}
    set_status(team.a, "1.1.2", "in_progress")
    assert team.sync(team.a) == 0
    path = team.a / MAP / f"{card['id']}.json"
    assert json.loads(path.read_text())["digest"] == project_sync.STARTED
    card["title"] = title
    card["values"]["Status"] = "Planned"
    kept = {card["id"], task["id"], *(team.card(i)["id"] for i in ("01", "1.1.1", "1.2", "1.2.1"))}
    team.gh.items = {i: c for i, c in team.gh.items.items() if i in kept}
    set_status(team.a, "1.1.2", "pending")
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and card["id"] in team.gh.items


def test_a_start_counts_while_the_project_has_no_subtask_option(team: Team) -> None:
    """Somebody took the option off the Level field: no subtask is synced meanwhile."""
    options = team.gh.field_named("Level")["options"]
    option = next(o for o in options if o["name"] == "Subtask")
    options.remove(option)
    set_status(team.a, "1.1.2", "in_progress")
    assert team.sync(team.a) == 0
    assert _status(team, "1.1.2") == "Planned"
    options.append(option)
    set_status(team.a, "1.1.2", "pending")
    _replan(team.a, _plan(FULL[:1]))
    assert team.sync(team.a) == 0
    assert _deletes(team) == [] and _status(team, "1.1.2") == "Superseded"


def _is(card: dict[str, Any], plan_id: str) -> bool:
    return bool(card["values"].get("Plan ID") == plan_id)


def test_a_shallow_clone_makes_no_missing_card(team: Team, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its history may start after the plan that dropped it."""
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph")
    _write_plan(team.b, _plan(FULL))
    commit(team.b, "plan: as 1.1's branch had it")
    del team.gh.items[team.card("1.1.2")["id"]]
    real = project_sync.GitFacts._run

    def shallow(self: project_sync.GitFacts, *args: str) -> str | None:
        return "true\n" if "--is-shallow-repository" in args else real(self, *args)

    monkeypatch.setattr(project_sync.GitFacts, "_run", shallow)
    assert team.sync(team.b) == 0
    assert "1.1.2" not in _ids(team)


def _shallow(team: Team) -> Path:
    """A real `git clone --depth 1` of the base."""
    root = team.tmp / "shallow"
    git(team.tmp, "clone", "-q", "--depth", "1", team.origin.as_uri(), str(root))
    assert git(root, "rev-parse", "--is-shallow-repository").strip() == "true"
    return root


def test_a_shallow_clone_makes_the_missing_card_of_a_unit_the_base_lists(team: Team) -> None:
    git(team.a, "push", "-q", "origin", f"{A_BRANCH}:main")
    root = _shallow(team)
    for plan_id in ("1.1.2", "1.2", "1.2.1"):
        del team.gh.items[team.card(plan_id)["id"]]
    assert team.sync(root) == 0
    assert {"1.1.2", "1.2", "1.2.1"} <= set(_ids(team))


def test_a_shallow_clone_makes_the_missing_card_of_a_merged_unit(team: Team) -> None:
    """Its base is behind origin's, so any other unit's card waits; 1.1 is merged."""
    for sid in ("1.1.1", "1.1.2"):
        set_status(team.a, sid, "done")
    (team.a / "progress/task_close_1.1.md").write_text("**Verdict:** TASK_CLOSE_APPROVED\n")
    commit(team.a, "feat: parser [1.1.1] [1.1.2]")
    git(team.a, "checkout", "-q", "main")
    merged = f"Merge pull request #5 from x/{A_BRANCH}"
    git(team.a, "merge", "-q", "--no-ff", A_BRANCH, "-m", merged)
    git(team.a, "push", "-q", "origin", "main")
    pr = {"number": 5, "headRefName": A_BRANCH, "state": "MERGED", "baseRefName": "main"}
    team.gh.prs.append(pr)
    root = _shallow(team)
    git(team.a, "commit", "-q", "--allow-empty", "-m", "later")
    git(team.a, "push", "-q", "origin", "main")
    for plan_id in ("1.1.2", "1.2.1"):
        del team.gh.items[team.card(plan_id)["id"]]
    assert team.sync(root) == 0
    assert "1.1.2" in _ids(team) and "1.2.1" not in _ids(team)


def test_a_value_changed_only_in_its_case_counts(team: Team) -> None:
    before = project_sync.fingerprint("t", "b", {"Release": "v1 - Maps"})
    assert before != project_sync.fingerprint("t", "b", {"Release": "v1 - MAPS"})
