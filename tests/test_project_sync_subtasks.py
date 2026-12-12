"""`make project-sync`: every subtask of the plan is a row of the Project.

Decided by the user (2026-12-12): each subtask is a draft item of its own, with
`Level = Subtask` and the same fields as a task (those without meaning for a
subtask left empty); the Project lists phase, its tasks and under each task its
subtasks, in the plan's order (the sync places the items; a list already in order
costs no write); no real issues nor sub-issues; the task's checklist and its
`Subtasks` field stay. Every guarantee of phases and tasks holds for subtasks:
identity and re-plan, teams (owner by branch, never back), idempotence, budget.

A Project whose `Level` field predates subtasks (Phase | Task only) keeps its
phases and tasks in sync and gets no subtask rows (a WARN says how to add the
option: the sync never rewrites a field's options).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import project_sync
import pytest
from test_project_sync import (
    BASIC,
    PROJECT_TOML,
    FakeGitHub,
    TaskSpec,
    _write_plan,
    _write_plan_sync,
)
from test_project_sync_assignees import AssigneeGitHub
from test_project_sync_gates import Clock, _slow
from test_project_sync_team import A_BRANCH, ENV, Team, commit, git, make_team, merge, set_status

MAP_DIR = Path("progress/project_items")


@pytest.fixture
def team(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Team:
    return make_team(tmp_path, monkeypatch)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    _write_plan(root, BASIC)
    (root / "harness.toml").write_text(PROJECT_TOML)
    monkeypatch.chdir(root)
    return root


def _run(gh: FakeGitHub, *args: str) -> int:
    return project_sync.main(list(args), runner=gh)


def _old_level(gh: FakeGitHub) -> None:
    """A Project mirrored before subtasks were rows: its Level has Phase and Task only."""
    options = [{"id": f"O_level_{n}", "name": n} for n in ("Phase", "Task")]
    gh.fields.append(
        {"id": "F_level", "name": "Level", "dataType": "SINGLE_SELECT", "options": options}
    )


# ── the rows ─────────────────────────────────────────────────────────────────


def test_every_subtask_is_a_row_with_its_fields(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert [o["name"] for o in gh.field_named("Level")["options"]] == ["Phase", "Task", "Subtask"]
    assert len(gh.items) == 7  # phases 01, 02; tasks 1.1, 1.2; subtasks 1.1.1, 1.1.2, 1.2.1
    s111, s112, s121 = gh.one("1.1.1"), gh.one("1.1.2"), gh.one("1.2.1")
    assert s111["title"] == "1.1.1 Sub 1.1.1"
    assert s111["values"] == {
        "Status": "Done",  # complete, its task not closed yet
        "Level": "Subtask",
        "Phase": "01",
        "Plan ID": "1.1.1",
    }
    assert s112["values"]["Status"] == "In progress"
    assert s121["values"]["Status"] == "Planned"
    assert "Subtasks" not in s111["values"]  # no meaning on a subtask: empty
    t11_id = gh.one("1.1")["id"]
    marker = f"<!-- project-sync: Subtask 1.1.1 branch=feat/1.1-parser parent={t11_id} -->"
    assert s111["body"].endswith(marker)  # its task's card: the pairing anchor
    assert "Subtask 1.1.1 of task 1.1." in s111["body"]
    # the task keeps its checklist and its Subtasks count
    t11 = gh.one("1.1")
    assert "- [x] 1.1.1 Sub 1.1.1" in t11["body"] and t11["values"]["Subtasks"] == "1/2"
    entries = [json.loads(p.read_text()) for p in sorted((project / MAP_DIR).glob("*.json"))]
    sub = next(e for e in entries if e["plan_id"] == "1.1.1")
    assert sub["level"] == "Subtask" and sub["branch"] == "feat/1.1-parser"
    assert sub["item"] == s111["id"]


def test_the_project_lists_phase_task_subtasks_in_plan_order(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.plan_order() == ["01", "1.1", "1.1.1", "1.1.2", "1.2", "1.2.1", "02"]


def test_second_run_writes_nothing_and_moves_nothing(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == [] and gh.moves == []


def test_a_card_out_of_place_is_moved_back_with_one_write(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    s121 = gh.one("1.2.1")["id"]
    gh.items = {s121: gh.items[s121], **{k: v for k, v in gh.items.items() if k != s121}}
    gh.calls.clear()
    assert _run(gh) == 0
    assert len(gh.moves) == 1
    assert gh.plan_order() == ["01", "1.1", "1.1.1", "1.1.2", "1.2", "1.2.1", "02"]


def test_items_the_mirror_does_not_own_keep_their_place(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    note = {"id": "PVTI_900", "content_id": "DI_900", "title": "Note", "body": "", "values": {}}
    ids = list(gh.items)
    ids.insert(3, "PVTI_900")
    everything = {**gh.items, "PVTI_900": note}
    gh.items = {i: everything[i] for i in ids}
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.moves == []  # the mirror's cards are still in plan order among themselves
    assert list(gh.items).index("PVTI_900") == 3


def test_a_new_subtask_is_placed_under_its_task(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    plan: dict[str, tuple[str, list[TaskSpec]]] = {
        "01": (
            "Foundations",
            [
                ("1.1", "Parser", [("1.1.1", "done", []), ("1.1.2", "in_progress", [])]),
                ("1.2", "Graph", [("1.2.1", "pending", []), ("1.2.2", "pending", [])]),
            ],
        ),
        "02": ("Delivery", []),
    }
    _write_plan(project, plan)
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.plan_order() == ["01", "1.1", "1.1.1", "1.1.2", "1.2", "1.2.1", "1.2.2", "02"]
    assert len(gh.moves) == 1  # only the new card (created last) moves


def test_dry_run_moves_nothing(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    s121 = gh.one("1.2.1")["id"]
    gh.items = {s121: gh.items[s121], **{k: v for k, v in gh.items.items() if k != s121}}
    gh.calls.clear()
    assert _run(gh, "--dry-run") == 0
    assert gh.moves == []
    assert "would move item 1.2.1 after 1.2" in capsys.readouterr().out


# ── statuses ─────────────────────────────────────────────────────────────────


def test_subtasks_of_a_closed_task_are_closed(project: Path) -> None:
    spec = project / "docs/plan/phase-01-p01/1.1.2-s.md"
    spec.write_text(spec.read_text().replace("status: in_progress", "status: done"))
    _write_plan_sync(project)
    (project / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Status"] == "Closed"
    assert gh.one("1.1.1")["values"]["Status"] == "Closed"
    assert gh.one("1.1.2")["values"]["Status"] == "Closed"
    assert gh.one("1.2.1")["values"]["Status"] == "Planned"


def test_gate_rounds_and_area_of_a_subtask(project: Path) -> None:
    (project / "harness.toml").write_text(
        PROJECT_TOML + '\n[[areas]]\nname = "Input"\npaths = ["src/app/m111.py"]\n'
    )
    history = project / "progress/review_history"
    history.mkdir(parents=True)
    (history / "1.1.1.md").write_text(
        "## Round 1: code gate, CHANGES_REQUESTED (2026-12-02 10:00)\n\nx\n"
        "\n## Round 2: code gate, APPROVED (2026-12-03 09:00)\n\nx\n"
    )
    gh = FakeGitHub()
    assert _run(gh) == 0
    s111, s112 = gh.one("1.1.1")["values"], gh.one("1.1.2")["values"]
    assert s111["Gate"] == "code 1.1.1: APPROVED" and s111["Rounds"] == 2.0
    assert s111["Area"] == "Input"  # its own files
    assert s112["Area"] == "General" and "Gate" not in s112


# ── a Level field from before subtasks ───────────────────────────────────────


def test_an_old_level_field_keeps_phases_and_tasks_and_warns(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    _old_level(gh)
    assert _run(gh) == 0
    assert [o["name"] for o in gh.field_named("Level")["options"]] == ["Phase", "Task"]
    assert sorted(i["values"]["Plan ID"] for i in gh.items.values()) == ["01", "02", "1.1", "1.2"]
    err = capsys.readouterr().err
    assert 'field "Level" lacks the option Subtask' in err
    assert "subtasks are not mirrored" in err
    assert "Settings > Level > Add option > Subtask > Save options" in err
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == []  # still idempotent without subtask rows


def test_subtask_rows_appear_once_the_option_is_added(project: Path) -> None:
    gh = FakeGitHub()
    _old_level(gh)
    assert _run(gh) == 0
    gh.field_named("Level")["options"].append({"id": "O_level_Subtask", "name": "Subtask"})
    assert _run(gh) == 0
    assert gh.one("1.1.1")["values"]["Level"] == "Subtask"
    assert gh.plan_order() == ["01", "1.1", "1.1.1", "1.1.2", "1.2", "1.2.1", "02"]


# ── identity and re-plans ────────────────────────────────────────────────────


def test_a_renumbered_subtask_keeps_its_card(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    old = gh.one("1.1.2")["id"]
    plan: dict[str, tuple[str, list[TaskSpec]]] = {
        "01": (
            "Foundations",
            [
                ("1.1", "Parser", [("1.1.1", "done", []), ("1.1.3", "in_progress", [])]),
                ("1.2", "Graph", [("1.2.1", "pending", [])]),
            ],
        ),
        "02": ("Delivery", []),
    }
    _write_plan(project, plan)
    spec = project / "docs/plan/phase-01-p01/1.1.3-s.md"
    spec.write_text(spec.read_text().replace("# 1.1.3 Sub 1.1.3", "# 1.1.3 Sub 1.1.2"))
    _write_plan_sync(project)
    assert _run(gh) == 0
    assert gh.one("1.1.3")["id"] == old  # paired by its title, renumbered
    assert gh.one("1.1.3")["title"] == "1.1.3 Sub 1.1.2"
    assert not [i for i in gh.items.values() if i["values"].get("Status") == "Superseded"]


def test_a_dropped_subtask_is_superseded_never_deleted(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    dropped = gh.one("1.1.2")["id"]
    plan: dict[str, tuple[str, list[TaskSpec]]] = {
        "01": (
            "Foundations",
            [
                ("1.1", "Parser", [("1.1.1", "done", [])]),
                ("1.2", "Graph", [("1.2.1", "pending", [])]),
            ],
        ),
        "02": ("Delivery", []),
    }
    _write_plan(project, plan)
    assert _run(gh) == 0
    assert gh.items[dropped]["values"]["Status"] == "Superseded"
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == []


def test_same_subtask_titles_in_two_tasks_pair_without_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    plan: dict[str, tuple[str, list[TaskSpec]]] = {
        "01": (
            "Foundations",
            [
                ("1.1", "Parser", [("1.1.1", "pending", [])]),
                ("1.2", "Graph", [("1.2.1", "pending", [])]),
            ],
        )
    }
    _write_plan(root, plan)
    for sid in ("1.1.1", "1.2.1"):
        spec = root / f"docs/plan/phase-01-p01/{sid}-s.md"
        spec.write_text(spec.read_text().replace(f"# {sid} Sub {sid}", f"# {sid} Tests"))
    _write_plan_sync(root)
    (root / "harness.toml").write_text(PROJECT_TOML)
    monkeypatch.chdir(root)
    gh = FakeGitHub()
    assert _run(gh) == 0
    first = (gh.one("1.1.1")["id"], gh.one("1.2.1")["id"])
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == []
    assert (gh.one("1.1.1")["id"], gh.one("1.2.1")["id"]) == first
    assert "matches several cards" not in capsys.readouterr().err


def test_a_map_entry_of_a_subtask_parses() -> None:
    entry = project_sync.Entry("acme/7", "PVTI_1", "Subtask", "1.1.1", "Sub", "feat/1.1-x")
    assert project_sync.parse_entry(entry.as_json(), "PVTI_1", "x") == entry


def test_a_card_identified_by_its_fields_is_a_subtask() -> None:
    item = project_sync.Item(
        "PVTI_1", None, "1.1.1 Sub", "", {"level": "subtask", "plan id": "1.1.1"}
    )
    card = project_sync.card_of(item)
    assert card is not None and card.level == "Subtask" and card.title == "Sub"


# ── teams ────────────────────────────────────────────────────────────────────


def test_another_branch_never_moves_a_subtask_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team = make_team(tmp_path, monkeypatch, FakeGitHub(page_size=100))
    team.start_a()  # 1.1.1 done on A's branch
    assert _card(team, "1.1.1")["values"]["Status"] == "Done"
    team.start_b()  # B's checkout still says 1.1.1 pending
    assert _card(team, "1.1.1")["values"]["Status"] == "Done"
    assert _card(team, "1.2.1")["values"]["Status"] == "In progress"
    team.gh.calls.clear()
    assert team.sync(team.a) == 0
    assert team.gh.writes == []  # no ping-pong


def test_a_subtask_of_another_branch_gets_only_its_empty_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team = make_team(tmp_path, monkeypatch, FakeGitHub(page_size=100))
    assert team.sync(team.b) == 0  # on main: nobody's task, cards created
    card = _card(team, "1.1.1")
    card["body"] = card["body"].replace("Subtask 1.1.1 of task 1.1.", "Edited by hand.")
    del card["values"]["Phase"]
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph")
    set_status(team.b, "1.2.1", "in_progress")
    commit(team.b, "wip")
    assert team.sync(team.b) == 0
    assert card["body"].startswith("Edited by hand.")  # A's subtask: not B's to rewrite
    assert card["values"]["Phase"] == "01"  # but an empty field is filled
    assert _card(team, "1.2.1")["values"]["Status"] == "In progress"  # B's own


def test_a_merged_task_licences_its_subtasks(team: Team) -> None:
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
    merge(team.b, "origin/main")
    assert team.sync(team.b) == 0  # B's branch, with 1.1's close merged into the base
    assert _card(team, "1.1")["values"]["Status"] == "Closed"
    assert _card(team, "1.1.1")["values"]["Status"] == "Closed"
    assert _card(team, "1.1.1")["values"]["PR"] == "#5"


def _card(team: Team, plan_id: str) -> dict[str, Any]:
    return team.card(plan_id)


# ── a big plan: calls and budget ─────────────────────────────────────────────


def _big(phases: int, tasks: int, subs: int) -> dict[str, tuple[str, list[TaskSpec]]]:
    plan: dict[str, tuple[str, list[TaskSpec]]] = {}
    for p in range(1, phases + 1):
        pid = f"{p:02d}"
        rows: list[TaskSpec] = []
        for t in range(1, tasks + 1):
            tid = f"{p}.{t}"
            leaves: list[tuple[str, str, list[str]]] = [
                (f"{tid}.{s}", "pending", []) for s in range(1, subs + 1)
            ]
            rows.append((tid, f"Task {tid}", leaves))
        plan[pid] = (f"Phase {pid}", rows)
    return plan


def test_a_big_plan_measures_its_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """3 phases x 4 tasks x 5 subtasks: 75 rows. The first run costs a create, a value
    write per non-empty field and at most a move per row; the next one only reads."""
    root = tmp_path / "proj"
    root.mkdir()
    _write_plan(root, _big(3, 4, 5))
    (root / "harness.toml").write_text(PROJECT_TOML)
    monkeypatch.chdir(root)
    gh = FakeGitHub(page_size=100)
    assert _run(gh) == 0
    rows = 3 + 3 * 4 + 3 * 4 * 5
    assert len(gh.items) == rows
    creates = [c for c in gh.writes if c[2:3] == ["item-create"]]
    assert len(creates) == rows
    assert len(gh.moves) == 0  # created in plan order: already in place
    assert len(gh.writes) <= rows * 7 + 12  # create + up to 5 values (+ the fields)
    first = (len(gh.calls), len(gh.writes))
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == []
    assert len(gh.calls) <= 3  # one page of the Project, the PR list
    with capsys.disabled():
        print(f"\n[measure] {rows} rows: first run {first[0]} gh calls ({first[1]} writes);")
        print(f"[measure] second run {len(gh.calls)} gh calls, 0 writes")


def test_a_run_cut_by_a_write_failure_resumes_without_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    _write_plan(root, _big(1, 3, 4))
    (root / "harness.toml").write_text(PROJECT_TOML)
    monkeypatch.chdir(root)
    gh = FakeGitHub(page_size=100, fail_at_write=40)
    assert _run(gh) == 1
    gh.fail_at_write = None
    assert _run(gh) == 0
    ids = [i["values"].get("Plan ID") for i in gh.items.values()]
    assert len(ids) == len(set(ids)) == 1 + 3 + 12
    assert gh.plan_order()[:3] == ["01", "1.1", "1.1.1"]
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == []


def test_the_gate_budget_cuts_a_big_first_sync_and_the_next_run_finishes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    _write_plan(root, _big(2, 3, 4))
    (root / "harness.toml").write_text(PROJECT_TOML)
    monkeypatch.chdir(root)
    clock = Clock(step=1.0)  # every gh call costs a second
    monkeypatch.setattr(project_sync, "monotonic", clock)
    gh = FakeGitHub(page_size=100)
    gh.new_on_top = True  # and new drafts land first: the order is fixed afterwards
    assert project_sync.main(["--gate", "--budget", "60"], runner=_slow(gh, clock)) == 3
    assert "budget" in capsys.readouterr().err
    assert 0 < len(gh.items) < 2 + 6 + 24
    assert project_sync.main([], runner=_slow(gh, clock)) == 0
    ids = [i["values"].get("Plan ID") for i in gh.items.values()]
    assert len(ids) == len(set(ids)) == 2 + 6 + 24  # no duplicates
    expected = [
        x
        for p in ("01", "02")
        for x in [
            p,
            *(
                y
                for t in range(1, 4)
                for y in [f"{int(p)}.{t}", *(f"{int(p)}.{t}.{k}" for k in range(1, 5))]
            ),
        ]
    ]
    assert gh.plan_order() == expected
    gh.calls.clear()
    assert project_sync.main([], runner=_slow(gh, clock)) == 0
    assert gh.writes == []


def test_new_drafts_landing_anywhere_still_end_in_plan_order(project: Path) -> None:
    gh = FakeGitHub(new_on_top=True)
    assert _run(gh) == 0
    assert gh.plan_order() == ["01", "1.1", "1.1.1", "1.1.2", "1.2", "1.2.1", "02"]
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == []


def test_dry_run_shows_where_new_drafts_go(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    plan: dict[str, tuple[str, list[TaskSpec]]] = {
        "01": (
            "Foundations",
            [
                ("1.1", "Parser", [("1.1.1", "done", []), ("1.1.2", "in_progress", [])]),
                ("1.2", "Graph", [("1.2.1", "pending", []), ("1.2.2", "pending", [])]),
            ],
        ),
        "02": ("Delivery", []),
    }
    _write_plan(project, plan)
    capsys.readouterr()
    gh.calls.clear()
    assert _run(gh, "--dry-run") == 0
    assert gh.writes == []
    assert "would move item 1.2.2 after 1.2.1" in capsys.readouterr().out


def test_a_move_anchored_on_a_foreign_item_names_it(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    note = {"id": "PVTI_900", "content_id": "DI_900", "title": "Note", "body": "", "values": {}}
    gh.items["PVTI_900"] = note  # a card of the human's, first in the Project
    assert _run(gh) == 0
    first = gh.one("01")["id"]
    ids = [i for i in gh.items if i not in (first, "PVTI_900")]
    everything = dict(gh.items)
    gh.items = {i: everything[i] for i in ["PVTI_900", *ids[:3], first, *ids[3:]]}
    capsys.readouterr()
    assert _run(gh, "--dry-run") == 0
    out = capsys.readouterr().out
    assert "would move item 01 after item PVTI_900" in out


# ── the order in a team: the base's plan decides ─────────────────────────────


def _misplace(gh: FakeGitHub, item: str) -> None:
    """A card dragged to the top of the Project by hand."""
    gh.items = {item: gh.items[item], **{k: v for k, v in gh.items.items() if k != item}}


def test_a_clone_with_the_base_plan_puts_a_card_back_in_place(team: Team) -> None:
    team.start_a()  # A's branch: only statuses differ from the base's plan
    _misplace(team.gh, _card(team, "1.2.1")["id"])
    team.gh.calls.clear()
    assert team.sync(team.a) == 0
    assert len(team.gh.moves) == 1
    assert team.gh.plan_order() == ["01", "1.1", "1.1.1", "1.2", "1.2.1"]


def test_a_branch_with_a_replan_never_moves_cards(team: Team) -> None:
    team.start_a()
    team.start_b()
    replan: dict[str, tuple[str, list[TaskSpec]]] = {
        "01": (
            "Foundations",
            [
                ("1.2", "Graph", [("1.2.1", "in_progress", [])]),
                ("1.1", "Parser", [("1.1.1", "done", [])]),
            ],
        )
    }
    _write_plan(team.a, replan)  # A swaps the two tasks on its branch
    commit(team.a, "plan: graph first")
    team.gh.calls.clear()
    assert team.sync(team.a) == 0
    assert team.gh.moves == []  # A's plan is not the base's: the order waits for its merge
    assert team.gh.plan_order() == ["01", "1.1", "1.1.1", "1.2", "1.2.1"]
    team.gh.calls.clear()
    assert team.sync(team.b) == 0
    assert team.gh.moves == []  # B's plan is the base's, already in its order


def test_plan_rows_follow_the_mirror_order() -> None:
    plan: dict[str, list[dict[str, Any]]] = {
        "phases": [{"id": "01", "title": "A"}, {"id": "02", "title": "B"}],
        "features": [
            {"id": "2.1", "phase": "02", "title": "Z", "subtasks": []},
            {"id": "1.1", "phase": "01", "title": "X", "subtasks": [{"id": "1.1.1", "title": "s"}]},
        ],
    }
    assert project_sync.plan_rows(json.dumps(plan)) == [
        ("Phase", "01", "A"),
        ("Task", "1.1", "X"),
        ("Subtask", "1.1.1", "s"),
        ("Phase", "02", "B"),
        ("Task", "2.1", "Z"),
    ]
    assert project_sync.plan_units(json.dumps(plan)) == set(
        project_sync.plan_rows(json.dumps(plan)) or []
    )
    plan["features"][1]["subtasks"] = [{"title": "no id"}]
    assert project_sync.plan_rows(json.dumps(plan)) is None
    assert project_sync.plan_units(json.dumps(plan)) is None
    assert project_sync.plan_rows("[]") is None


def test_increasing_keeps_the_longest_run_in_order() -> None:
    assert project_sync.increasing([]) == set()
    assert project_sync.increasing([0, 1, 2]) == {0, 1, 2}
    assert project_sync.increasing([0, 1, 4, 5, 2, 6, 3]) in ({0, 1, 2, 3, 5}, {0, 1, 4, 6})
    assert len(project_sync.increasing([3, 2, 1, 0])) == 1


def test_a_subtask_id_passed_to_another_task_keeps_each_card_with_its_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Parser 1.1 and Graph 1.2 both have a `Tests` subtask; a re-plan puts Graph first:
    Graph's subtask takes the id 1.1.1. Each card stays with its own task's subtask."""
    root = tmp_path / "proj"
    root.mkdir()
    tasks: list[TaskSpec] = [
        ("1.1", "Parser", [("1.1.1", "pending", [])]),
        ("1.2", "Graph", [("1.2.1", "pending", [])]),
    ]
    _write_tests_plan(root, tasks)
    (root / "harness.toml").write_text(PROJECT_TOML + '[git]\nbranch = "feat/{slug}"\n')
    monkeypatch.chdir(root)
    gh = FakeGitHub()
    assert _run(gh) == 0
    parser_tests, graph_tests = gh.one("1.1.1")["id"], gh.one("1.2.1")["id"]
    swapped: list[TaskSpec] = [
        ("1.1", "Graph", [("1.1.1", "pending", [])]),
        ("1.2", "Parser", [("1.2.1", "pending", [])]),
    ]
    _write_tests_plan(root, swapped)
    assert _run(gh) == 0
    assert gh.one("1.1.1")["id"] == graph_tests  # Graph's Tests, now 1.1.1
    assert gh.one("1.2.1")["id"] == parser_tests
    assert "branch=feat/graph" in gh.one("1.1.1")["body"]
    assert "matches several cards" not in capsys.readouterr().err


def _write_tests_plan(root: Path, tasks: list[TaskSpec]) -> None:
    """The plan with every subtask titled `Tests`."""
    _write_plan(root, {"01": ("Foundations", tasks)})
    for spec in (root / "docs/plan").rglob("*-s.md"):
        sid = spec.name.split("-")[0]
        spec.write_text(spec.read_text().replace(f"# {sid} Sub {sid}", f"# {sid} Tests"))
    _write_plan_sync(root)


def test_a_clone_that_has_not_fetched_a_reorder_never_undoes_it(team: Team) -> None:
    assert team.sync(team.a) == 0
    git(team.b, "checkout", "-q", "main")
    swapped: dict[str, tuple[str, list[TaskSpec]]] = {
        "01": (
            "Foundations",
            [
                ("1.2", "Graph", [("1.2.1", "pending", [])]),
                ("1.1", "Parser", [("1.1.1", "pending", [])]),
            ],
        )
    }
    _write_plan(team.a, swapped)  # merged on main: Graph first
    commit(team.a, "plan: graph first")
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    order = team.gh.plan_order()
    assert order.index("1.2") < order.index("1.1")
    team.gh.calls.clear()
    assert team.sync(team.b) == 0  # B's plan is its stale base's: still no move
    assert team.gh.moves == []
    git(team.b, "pull", "-q", "--ff-only", "origin", "main")
    assert team.sync(team.b) == 0
    assert team.gh.moves == []  # now B agrees with the base


def test_a_new_subtask_never_takes_a_dropped_one_of_another_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parser's `Tests` leaves the plan and Graph gets a `Tests`: Graph's is new work,
    it never adopts Parser's card (nor its assignee or history)."""
    root = tmp_path / "proj"
    root.mkdir()
    _write_tests_plan(
        root,
        [("1.1", "Parser", [("1.1.1", "done", [])]), ("1.2", "Graph", [("1.2.1", "pending", [])])],
    )
    (root / "harness.toml").write_text(PROJECT_TOML)
    monkeypatch.chdir(root)
    gh = FakeGitHub()
    assert _run(gh) == 0
    parser_tests = gh.one("1.1.1")["id"]
    graph_tests = gh.one("1.2.1")["id"]
    _write_tests_plan(
        root,
        [
            ("1.1", "Parser", []),
            ("1.2", "Graph", [("1.2.1", "pending", []), ("1.2.2", "pending", [])]),
        ],
    )
    assert _run(gh) == 0
    assert gh.items[parser_tests]["values"]["Status"] == "Superseded"
    assert gh.one("1.2.1")["id"] == graph_tests
    assert gh.one("1.2.2")["id"] not in (parser_tests, graph_tests)


SWAP_BEFORE: list[TaskSpec] = [
    ("1.1", "Parser", [("1.1.1", "pending", [])]),
    ("1.2", "Graph", [("1.2.1", "in_progress", [])]),
]
SWAP_AFTER: list[TaskSpec] = [
    ("1.1", "Graph", [("1.1.1", "in_progress", [])]),
    ("1.2", "Parser", [("1.2.1", "pending", [])]),
]


def _swap_project(root: Path, monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    """A synced project whose branches reuse the task number (`feat/{task}`)."""
    root.mkdir()
    _write_tests_plan(root, SWAP_BEFORE)
    (root / "harness.toml").write_text(PROJECT_TOML + '[git]\nbranch = "feat/{task}"\n')
    monkeypatch.chdir(root)
    gh = FakeGitHub(page_size=100)
    assert project_sync.main([], runner=gh) == 0
    return gh


def test_a_swap_cut_at_any_write_still_keeps_each_subtask_with_its_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With `feat/{task}` both task cards carry `feat/1.1` half way through the
    rewrite: the subtasks' parent card (not the branch) keeps each one in place."""
    probe_root = tmp_path / "probe"
    gh = _swap_project(probe_root, monkeypatch)
    _write_tests_plan(probe_root, SWAP_AFTER)
    gh.calls.clear()
    assert _run(gh) == 0
    total = len(gh.writes)
    assert total > 3
    for cut in range(1, total + 1):
        root = tmp_path / f"cut{cut}"
        gh = _swap_project(root, monkeypatch)
        parser_tests, graph_tests = gh.one("1.1.1")["id"], gh.one("1.2.1")["id"]
        parser, graph = gh.one("1.1")["id"], gh.one("1.2")["id"]
        _write_tests_plan(root, SWAP_AFTER)
        gh.calls.clear()
        gh.fail_at_write = cut
        assert _run(gh) == 1
        gh.fail_at_write = None
        assert _run(gh) == 0, cut
        assert (gh.one("1.1")["id"], gh.one("1.2")["id"]) == (graph, parser), cut
        assert (gh.one("1.1.1")["id"], gh.one("1.2.1")["id"]) == (graph_tests, parser_tests), cut
        gh.calls.clear()
        assert _run(gh) == 0
        assert gh.writes == [], cut


def test_the_base_is_current_only_for_the_commit_its_plan_was_read_from(team: Team) -> None:
    git(team.b, "checkout", "-q", "main")
    team.monkeypatch.chdir(team.b)
    facts = project_sync.GitFacts()
    assert facts.base_plan() is not None
    assert facts.base_current()
    (team.a / "x.txt").write_text("x")
    commit(team.a, "chore: x")
    git(team.a, "push", "-q", "origin", "main")
    assert not facts.base_current()  # origin moved on
    git(team.b, "fetch", "-q", "origin")
    assert not facts.base_current()  # fetched since: the plan read is still the old one
    assert project_sync.GitFacts().base_plan() is not None


# ── subtasks whose identity is in doubt are left alone ───────────────────────


def test_the_subtasks_of_an_ambiguous_task_are_left_alone(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    task = gh.one("1.2")
    gh.items["PVTI_999"] = {**task, "id": "PVTI_999", "content_id": "DI_999", "values": {}}
    sub = gh.one("1.2.1")
    before = json.dumps(sub, sort_keys=True)
    spec = project / "docs/plan/phase-01-p01/1.2.1-s.md"
    spec.write_text(spec.read_text().replace("status: pending", "status: in_progress"))
    _write_plan_sync(project)
    gh.calls.clear()
    capsys.readouterr()
    assert _run(gh) == 0
    err = capsys.readouterr().err
    assert "Task 1.2 matches several cards" in err and "Subtask 1.2.1 matches" in err
    assert json.dumps(gh.items[sub["id"]], sort_keys=True) == before  # held, untouched
    assert len(gh.by_plan_id("1.2.1")) == 1  # and no second card for it


def test_a_subtask_card_without_its_marker_is_never_paired_nor_touched(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = AssigneeGitHub()
    assert _run(gh) == 0
    lost = gh.one("1.2.1")
    lost["issue"] = True  # turned into an issue: only its fields say who it is
    before = json.dumps(lost, sort_keys=True)
    gh.calls.clear()
    capsys.readouterr()
    assert _run(gh) == 0
    err = capsys.readouterr().err
    assert f"item {lost['id']} is a subtask card without its marker" in err
    assert "Subtask 1.2.1 matches several cards" in err  # no second card meanwhile
    assert json.dumps(lost, sort_keys=True) == before
    assert len(gh.by_plan_id("1.2.1")) == 1


def test_markers_disagreeing_on_the_parent_are_a_conflict(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    sub = gh.one("1.1.1")
    sub["body"] += "\n" + project_sync.marker("Subtask", "1.1.1", "feat/1.1-parser", "PVTI_888")
    sub["values"]["Status"] = "Planned"  # the sync would set it back to Done
    gh.calls.clear()
    capsys.readouterr()
    assert _run(gh) == 0
    assert f"item {sub['id']} carries several markers" in capsys.readouterr().err
    assert sub["values"]["Status"] == "Planned"
    touched = {a for c in gh.writes for a in c}
    assert f"--id={sub['id']}" not in touched and f"--id={sub['content_id']}" not in touched


def test_a_subtask_marker_pasted_on_a_task_card_holds_its_children(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    task, sub = gh.one("1.2"), gh.one("1.2.1")
    task["body"] += "\n" + project_sync.marker("Subtask", "1.2.1", "feat/1.2-graph", "PVTI_777")
    before = json.dumps(sub, sort_keys=True)
    gh.calls.clear()
    capsys.readouterr()
    assert _run(gh) == 0
    assert f"item {task['id']} carries several markers" in capsys.readouterr().err
    assert json.dumps(gh.items[sub["id"]], sort_keys=True) == before  # held: not superseded
    assert len(gh.items) == 7  # and no second card for 1.2 nor 1.2.1


def test_a_subtask_whose_task_card_stays_superseded_waits(team: Team) -> None:
    """B (on main) has a new subtask under 1.2, whose card A's own re-plan superseded:
    B cannot revive that card, so the subtask gets no card (never one without its
    task's card) until the plans meet."""
    git(team.a, "checkout", "-q", "-b", "feat/1.2-graph")
    assert team.sync(team.a) == 0
    graph = team.card("1.2")["id"]
    dropped: dict[str, tuple[str, list[TaskSpec]]] = {
        "01": ("Foundations", [("1.1", "Parser", [("1.1.1", "pending", [])])])
    }
    _write_plan(team.a, dropped)
    commit(team.a, "plan: drop graph")
    assert team.sync(team.a) == 0
    assert team.gh.items[graph]["values"]["Status"] == "Superseded"
    grown: dict[str, tuple[str, list[TaskSpec]]] = {
        "01": (
            "Foundations",
            [
                ("1.1", "Parser", [("1.1.1", "pending", [])]),
                ("1.2", "Graph", [("1.2.1", "pending", []), ("1.2.2", "pending", [])]),
            ],
        )
    }
    _write_plan(team.b, grown)
    assert team.sync(team.b) == 0
    assert not [i for i in team.gh.items.values() if i["values"].get("Plan ID") == "1.2.2"]
    orphans = [
        i for i in team.gh.items.values() if "Subtask" in i["body"] and "parent=" not in i["body"]
    ]
    assert orphans == []


def test_a_reused_subtask_id_finishes_on_its_latest_close(project: Path) -> None:
    """1.1.1 was closed once by work a re-plan dropped, then again by the new 1.1.1."""
    git(project, "init", "-q", "-b", "main")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "chore: plan")
    for when, subject in (
        ("2026-01-01T10:00:00", "old [1.1.1]"),
        ("2026-03-01T10:00:00", "new [1.1.1]"),
    ):
        subprocess.run(
            ["git", "commit", "-q", "--allow-empty", "-m", subject],
            cwd=project,
            check=True,
            capture_output=True,
            env={**ENV, "GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when},
        )
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1.1")["values"]["Finished"] == "2026-03-01"


def test_a_task_disputed_by_a_pasted_marker_holds_its_children(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two cards for Graph, and a subtask marker pasted on the one with the children:
    the clean duplicate never takes Graph, and Graph's children stay where they are."""
    gh = FakeGitHub()
    assert _run(gh) == 0
    task, sub = gh.one("1.2"), gh.one("1.2.1")
    twin = {**task, "id": "PVTI_999", "content_id": "DI_999", "values": dict(task["values"])}
    twin["body"] = task["body"]
    gh.items["PVTI_999"] = twin
    task["body"] += "\n" + project_sync.marker("Subtask", "9.9.9", "feat/x", "PVTI_777")
    before = json.dumps(sub, sort_keys=True)
    gh.calls.clear()
    capsys.readouterr()
    assert _run(gh) == 0
    err = capsys.readouterr().err
    assert "Task 1.2 matches several cards" in err
    assert json.dumps(gh.items[sub["id"]], sort_keys=True) == before
    assert len(gh.by_plan_id("1.2.1")) == 1


def test_the_children_of_a_task_card_left_superseded_are_left_alone(team: Team) -> None:
    """A run of the owner cut after superseding the task's card, before its children:
    another clone, whose plan still has the task, touches and moves none of them."""
    assert team.sync(team.b) == 0
    task, sub = _card(team, "1.2"), _card(team, "1.2.1")
    task["values"]["Status"] = "Superseded"
    del sub["values"]["Phase"]  # an empty field this clone would otherwise fill
    _misplace(team.gh, sub["id"])
    before = json.dumps(sub, sort_keys=True)
    team.gh.calls.clear()
    assert team.sync(team.b) == 0
    assert json.dumps(team.gh.items[sub["id"]], sort_keys=True) == before
    assert team.gh.moves == [] and team.gh.order[0] == sub["id"]


def test_a_stale_branch_close_of_a_reused_id_never_wins(project: Path) -> None:
    git(project, "init", "-q", "-b", "main")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "chore: plan")
    _dated_commit(project, "2026-03-01T10:00:00", "new [1.1.1]")
    git(project, "checkout", "-q", "-b", "stale", "HEAD~1")
    _dated_commit(project, "2026-05-01T10:00:00", "old [1.1.1]")
    git(project, "checkout", "-q", "main")
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1.1")["values"]["Finished"] == "2026-03-01"


def _dated_commit(root: Path, when: str, subject: str) -> None:
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", subject],
        cwd=root,
        check=True,
        capture_output=True,
        env={**ENV, "GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when},
    )
